"""Paired Piper/eSpeak ASR control for the archived fresh-v2 questions only."""

import argparse
import ctypes
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import threading
import time

for name in (
    "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS",
):
    os.environ[name] = "1"
os.environ.update(
    HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", TRANSFORMERS_OFFLINE="1"
)


def offline(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.bind"):
        raise PermissionError("offline test")


sys.addaudithook(offline)
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import speech
from voice_worker import LocalModels
from voice_models import VOICES
from engine import normalize

FIXTURE = ROOT / "tests/fresh-v2.json"
EXPECTED = "1f3ccfdd184d291f967f42cb2514dd9b505e26f757cc50da269174a55d61f913"
PIPER = ROOT / "build/alternate-voices"
EXTERNAL = ROOT / "evidence/external-v2"
REPORT = ROOT / "evidence/NEURAL-CONTROL.json"
LANGS = ("ru", "kk")


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def save(path, obj):
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    tmp.replace(path)


def rows():
    if sha(FIXTURE) != EXPECTED:
        raise ValueError("Unexpected fresh-v2 checksum")
    cases = json.loads(FIXTURE.read_bytes())["cases"]
    for lang in LANGS:
        for case in cases:
            if case["layer"] != "speech":
                continue
            if not re.fullmatch(r"U1\d\d", case["id"]):
                raise ValueError("invalid v2 id")
            for i, step in enumerate(case[lang], 1):
                rel = f"{lang}/{case['id']}-{i}.wav"
                yield rel, lang, step


class SingleProcess:
    """Use the same worker handler without starting an additional process."""

    def __init__(self):
        self.models = LocalModels(ROOT)

    def request(self, packet, cancel, data=b"", timeout=None):
        if cancel.is_set():
            raise InterruptedError()
        is_asr = packet["op"] == "asr"
        meta, raw = self.models.handle(packet, data)
        if is_asr:
            self.vosk = dict(meta)
        return meta, raw

    def close(self):
        self.models = None


def local_voice():
    voice = speech.Voice(Path.cwd())
    voice.allowed = True
    voice._process = SingleProcess()
    return voice


def generate():
    import onnxruntime

    onnxruntime.disable_telemetry_events()
    from scripts.voice_ort import load, SEED

    PIPER.mkdir(parents=True, exist_ok=True)
    manifest = PIPER / "manifest.json"
    info = dict(
        cases_sha256=EXPECTED,
        origin="synthetic",
        synthesizer="Piper",
        seed=SEED,
        processor="CPU",
        ort_threads=2,
        files={},
    )
    if manifest.exists():
        info = json.loads(manifest.read_bytes())
        if info["cases_sha256"] != EXPECTED:
            raise ValueError("stale manifest")
    voice = local_voice()
    try:
        for rel, selected, step in rows():
            out = PIPER / rel
            out.parent.mkdir(exist_ok=True)
            lang = step.get("input_lang", step["voice"])
            rate, speaker = (-1, 0) if lang == "ru" else (0, 5)
            if rel in info["files"]:
                item = info["files"][rel]
                if (sha(out), lang, rate, speaker) != (
                    item["sha256"], item["language"], item["rate"], item["speaker"]
                ):
                    raise ValueError(f"modified WAV {rel}")
                continue
            voices = voice._process.models.piper
            if lang not in voices:
                model = ROOT / "models" / ("tts-" + lang) / (VOICES[lang] + ".onnx")
                voices[lang] = load(model, 2)
            voice.speak(step["input"], rate, threading.Event(), out, lang, speaker)
            info["files"][rel] = dict(
                language=lang, rate=rate, speaker=speaker, model=VOICES[lang],
                duration_s=speech.check_audio(out), sha256=sha(out)
            )
            save(manifest, info)
            print("generated", rel, len(info["files"]), flush=True)
    finally:
        voice.close()
    if len(info["files"]) != 50:
        raise ValueError("incomplete v2 set")
    print("verified", len(info["files"]), "V2 inputs", flush=True)


def distance(reference, transcript):
    previous = list(range(len(transcript) + 1))
    for i, word in enumerate(reference, 1):
        current = [i]
        for j, hypothesis in enumerate(transcript, 1):
            current.append(min(previous[j] + 1, current[-1] + 1,
                               previous[j - 1] + int(word != hypothesis)))
        previous = current
    return previous[-1]


def metrics(reference, text):
    gold, got = normalize(reference), normalize(text)
    pattern = r"\d+(?:-\d+)*"
    expected, actual = re.findall(pattern, gold), re.findall(pattern, got)
    return dict(
        word_edits=distance(gold.split(), got.split()),
        words=len(gold.split()),
        exact=gold == got,
        empty=not got,
        numbers_expected=expected,
        numbers_seen=actual,
        numbers_correct=bool(expected) and expected == actual,
        wrong_numbers_spoken=bool(actual) and expected != actual,
    )


def recognize(voice, name, path, lang, reference, source):
    digest = sha(path)
    if digest != source["sha256"]:
        raise ValueError(f"modified {name} file {path.name}")
    duration = speech.check_audio(path)
    samples = speech.load_wav(path)
    voice._process.vosk = None
    start = time.perf_counter()
    result = voice.transcribe(samples, lang=lang, engine="vosk")
    elapsed = round(1000 * (time.perf_counter() - start), 2)
    vosk = voice._process.vosk
    if not vosk or vosk["engine"] != "vosk":
        raise RuntimeError("Vosk not executed")
    return dict(
        sha256=digest, duration_s=duration, asr_ms=elapsed,
        vosk=vosk, metrics=metrics(reference, vosk["text"]),
        app_asr=asdict(result), app_metrics=metrics(reference, result.text)
    )


def summary(rows, field="metrics"):
    import numpy as np

    out = {}
    for name in ("espeak", "piper"):
        values = [r[name][field] for r in rows]
        edits = sum(v["word_edits"] for v in values)
        words = sum(v["words"] for v in values)
        out[name] = dict(
            n=len(values), edits=edits, words=words,
            wer_percent=round(edits * 100 / words, 2),
            exact=sum(v["exact"] for v in values),
            empty=sum(v["empty"] for v in values),
            with_numbers=sum(bool(v["numbers_expected"]) for v in values),
            correct_numbers=sum(v["numbers_correct"] for v in values),
            wrong_numbers=sum(v["wrong_numbers_spoken"] for v in values),
            acoustic_control_overrides=sum(
                r[name]["app_asr"]["engine"] != "vosk" for r in rows
            ),
        )
    by_case = {}
    changes = []
    for row in rows:
        correction = row["piper"][field]["word_edits"] - row["espeak"][field]["word_edits"]
        changes.append(correction)
        case = row["wav"].split("-")[0]
        group = by_case.setdefault(case, [0, 0])
        group[0] += correction
        group[1] += row["espeak"][field]["words"]
    rng = np.random.default_rng(924)
    idx = rng.integers(0, len(by_case), size=(4000, len(by_case)))
    bootstrap = np.asarray(list(by_case.values()))[idx].sum(axis=1)
    interval = np.percentile(100 * bootstrap[:, 0] / bootstrap[:, 1], [2.5, 97.5])
    out["paired"] = dict(
        cases=len(by_case), piper_better=sum(x < 0 for x in changes),
        piper_worse=sum(x > 0 for x in changes), tied=changes.count(0),
        delta_wer_pp=round(100 * sum(changes) / out["espeak"]["words"], 2),
        bootstrap_ci_pp=interval.round(2).tolist()
    )
    return out


def compare():
    sources = {"espeak": EXTERNAL, "piper": PIPER}
    manifests = {name: json.loads((folder / "manifest.json").read_bytes())
                 for name, folder in sources.items()}
    inputs = list(rows())
    for key, manifest in manifests.items():
        if manifest["cases_sha256"] != EXPECTED:
            raise ValueError(key)
        if set(manifest["files"]) != {r[0] for r in inputs}:
            raise ValueError("incomplete manifest " + key)
    code = [
        "speech.py", "voice_worker.py", "voice_vosk.py", "voice_activation.py",
        "voice_text.py", "voice_models.py", "engine.py", "pronunciation.json",
        "models/manifest.json", "models/activation/templates.npz",
        "models/vosk-kk/am/final.mdl", "models/vosk-ru/am/final.mdl",
        "scripts/voice_neural_control.py", "scripts/voice_ort.py",
    ]
    provenance = dict(
        fixture="fresh-v2", cases_sha256=EXPECTED, origin="synthetic",
        engine="vosk", llm=False, dialogue=False, process_count=1,
        comparison="Piper minus eSpeak NG, paired WAV, 4000 case resamples, seed 924",
        sources={
            key: dict(
                directory=str(folder.relative_to(ROOT)),
                manifest_sha256=sha(folder / "manifest.json"),
                settings={k: v for k, v in manifests[key].items() if k != "files"},
            )
            for key, folder in sources.items()
        },
        file_sha256={k: sha(ROOT / k) for k in code},
    )
    checkpoint = PIPER / "recognitions.json"
    records = []
    if checkpoint.is_file():
        progress = json.loads(checkpoint.read_bytes())
        if progress["provenance"] != provenance:
            raise ValueError("changed inputs or ASR code since last run")
        records = progress["records"]
    voice = local_voice()
    try:
        for index, (rel, selected, step) in enumerate(inputs):
            if index < len(records):
                row = records[index]
                if row["wav"] != rel:
                    raise ValueError("changed order")
                for key, folder in sources.items():
                    if row[key]["sha256"] != sha(folder / rel):
                        raise ValueError("changed " + rel)
                continue
            row = dict(wav=rel, selected=selected, reference=step["input"])
            # Alternate the processing order. Neither pass receives a text prompt.
            for name in (("espeak", "piper") if index % 2 == 0 else ("piper", "espeak")):
                meta = manifests[name]["files"][rel]
                row[name] = recognize(
                    voice, name, sources[name] / rel, selected, step["input"], meta
                )
                if name == "piper":
                    row[name]["voice"] = {k: meta[k] for k in ("model", "speaker", "rate")}
            records.append(row)
            save(checkpoint, dict(provenance=provenance, records=records))
            print("recognized", rel, len(records), flush=True)
    finally:
        voice.close()
    output = dict(provenance=provenance, records=records, vosk={}, app_asr={})
    for lang in LANGS:
        group = [r for r in records if r["selected"] == lang]
        assert len(group) == 25
        output["vosk"][lang] = summary(group)
        output["app_asr"][lang] = summary(group, "app_metrics")
    save(REPORT, output)
    print(json.dumps(output["vosk"], indent=2))


if __name__ == "__main__":
    if Path.cwd().resolve() != ROOT:
        raise SystemExit("Run from the project root")
    if sys.platform == "darwin":
        ctypes.CDLL(None).pthread_set_qos_class_self_np(0x11, 0)
    cli = argparse.ArgumentParser()
    cli.add_argument("operation", choices=["generate", "compare"])
    args = cli.parse_args()
    if args.operation == "generate":
        generate()
    else:
        compare()
