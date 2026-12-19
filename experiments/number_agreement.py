"""Offline ASR agreement on pre-0.2.3 synthetic inputs only. No response generation."""

import argparse
import ctypes
import hashlib
import json
import os
import re
import statistics
import sys
import time
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "evidence/number-agreement.json"
PRIORITY = [
    "final/ru/S019-1",
    "final/ru/S052-3",
    "interactive/ru/S076-1",
    "final/ru/S010-1",
]
THRESHOLD = 0.90
SUITES = {
    "final": ("final.json", "final-in", "acceptance-v1"),
    "interactive": ("interactive.json", "interactive.audio", "acceptance-v1"),
    "fresh": ("previous-021/fresh-wav.json", "external-v2", "fresh-v2"),
    "unseen": ("previous-021/unseen-wav.json", "external", "unseen"),
    "control": ("previous-021/final.json", "previous-021/final-in", "acceptance-v1"),
}
sys.path.insert(0, str(ROOT))
for key in (
    "MKL_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "RAYON_NUM_THREADS",
):
    os.environ[key] = "1"
os.environ.update(
    OMP_NUM_THREADS="2",
    HF_HUB_OFFLINE="1",
    TRANSFORMERS_OFFLINE="1",
    TOKENIZERS_PARALLELISM="false",
    HF_HUB_DISABLE_TELEMETRY="1",
)


def offline(event, _):
    if event in (
        "socket.connect",
        "socket.bind",
        "socket.getaddrinfo",
        "socket.sendto",
        "subprocess.Popen",
    ):
        raise PermissionError("local CPU ASR only")


sys.addaudithook(offline)
import numpy as np

import engine
import speech
from voice_vosk import Vosk
from voice_worker import ENGINE, recognition


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def normalized(text, lang):
    # Keep all context words, their order and hyphens. Never infer a noun or a number.
    text = engine.normalize(text, lang)
    return {
        "normalized": text,
        "numbers": re.findall(r"\d+(?:-\d+)*", text),
        "context": re.sub(r"\d+(?:-\d+)*", "#", text),
    }


def read_inputs():
    inputs = {}
    sources = {}
    for suite, (name, folder, stem) in SUITES.items():
        path = ROOT / "build" / name
        raw = path.read_bytes()
        data = json.loads(raw)
        header = data.get("metadata", data)
        expected = digest(ROOT / "tests" / (stem + ".json"))
        if header["sha256"] != expected or header["origin"] != "synthetic":
            raise ValueError("Unknown provenance " + suite)
        # These paths get reused by subsequent builds. Prevent accidental replay of a new suite.
        if suite in {"final", "interactive"} and header["files"]["engine.py"] != (
            "4a38d2d972600de6db14b6bfdf5bfcb48652b99467534a3dd613598cc6dffbc6"
        ):
            raise ValueError("Restore the 0.2.2 protocol and WAV files before replay")
        sources[suite] = {
            "path": path.relative_to(ROOT).as_posix(),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "suite_sha256": expected,
            "cases": {l: len(rows) for l, rows in data["results"].items()},
        }
        for lang, rows in data["results"].items():
            for case in rows:
                earlier = []
                code = case["id"]
                if suite == "interactive":
                    if code != "S076":
                        if any(s.get("uncertain_number") for s in case["heard"]):
                            raise ValueError("Additional uncertain interactive case")
                        continue
                    turns = []
                    for item, heard, stream in zip(
                        case["inputs"], case["heard"], case["mic_streams"], strict=True
                    ):
                        turns.append(
                            (
                                int(Path(item["file"]).stem.rsplit("-", 1)[-1]),
                                dict(
                                    heard,
                                    input=item["input"],
                                    input_sha256=item["sha256"],
                                    audio=item["file"],
                                    stream=stream,
                                    transcript=heard["text"],
                                ),
                            )
                        )
                else:
                    turns = list(enumerate(case["steps"], 1))
                selected = lang
                for i, step in turns:
                    key = f"{suite}/{lang}/{code}-{i}"
                    doubtful = bool(step.get("uncertain_number"))
                    negative = step.get("expected") == ["refuse"] and bool(
                        normalized(step["input"], selected)["numbers"]
                    )
                    control = code in {
                        "S010",
                        "S019",
                        "S025",
                        "S027",
                        "S052",
                        "S053",
                        "S093",
                    } and bool(normalized(step["input"], selected)["numbers"])
                    if suite == "control":
                        keep = doubtful and code == "S027"
                    elif suite == "interactive":
                        keep = True
                    else:
                        keep = doubtful or negative or control
                    if keep:
                        file = (
                            ROOT
                            / "build"
                            / folder
                            / lang
                            / step.get("audio", f"{code}-{i}.wav")
                        )
                        if digest(file) != step["input_sha256"]:
                            raise ValueError("Changed input " + key)
                        inputs[key] = {
                            "path": file.relative_to(ROOT).as_posix(),
                            "sha256": step["input_sha256"],
                            "lang": selected,
                            "expected": step["input"],
                            "reference": normalized(step["input"], selected),
                            "previous_turns": earlier.copy(),
                            "expected_actions": step.get("expected"),
                            "stream": step.get("stream"),
                            "negative": negative,
                            "original": {
                                "uncertain_number": doubtful,
                                "confidence": step.get("confidence"),
                                "text": step.get("transcript"),
                            },
                        }
                    earlier.append(
                        {
                            "input": step["input"],
                            "transcript": step.get("transcript"),
                            "action": step.get("action"),
                        }
                    )
                    selected = step.get("lang") or lang
    return sources, sorted(
        inputs.items(),
        key=lambda p: (
            PRIORITY.index(p[0])
            if p[0] in PRIORITY
            else (
                4
                if p[1]["original"]["uncertain_number"]
                else 5
                if p[1]["negative"]
                else 6
            )
        ),
    )


def restore_capture(pcm, stream):
    # tests/interactive.py Device and speech.Voice._capture without sounddevice.
    signal = np.pad(pcm.astype("<f4"), (4 * 800, 40 * 800))
    n = stream["frames"]
    if (
        stream["barge"]
        or len(signal) < n
        or hashlib.sha256(signal[:n].tobytes()).hexdigest() != stream["sha256"]
    ):
        raise ValueError("Virtual PCM stream mismatch")
    lead = deque(maxlen=5)
    chunks = []
    gate = speech.Gate()
    for pos in range(0, n, 800):
        frame = signal[pos : pos + 800]
        end = gate.add(float(np.sqrt(np.mean(frame * frame))))
        (chunks if gate.last else lead).append(frame)
        if end and gate.valid():
            return np.concatenate([*lead, *chunks])
    raise ValueError("Unclosed capture gate")


def details(text, words, lang, name):
    data = normalized(text, lang)
    data.update(raw=text, tokens=[], recognition=recognition(lang, text, words, name))
    for w, p in words:
        tag = normalized(w, lang)
        data["tokens"].append(
            {"token": w, "probability": float(p), "numbers": tag["numbers"]}
        )
    data["number_min"] = min(
        (t["probability"] for t in data["tokens"] if t["numbers"]), default=None
    )
    return data


def run_whisper(model, pcm, lang):
    parts, _ = model.transcribe(
        pcm,
        task="transcribe",
        language=lang,
        condition_on_previous_text=False,
        temperature=0,
        beam_size=3,
        word_timestamps=True,
        hotwords=None,
        initial_prompt=None,
        max_new_tokens=128,
    )
    info = []
    text = []
    words = []
    for part in parts:
        info.append(
            {
                "no_speech_prob": part.no_speech_prob,
                "avg_logprob": part.avg_logprob,
                "compression_ratio": part.compression_ratio,
                "ids": part.tokens,
                "rejected": part.no_speech_prob >= 0.65
                or part.avg_logprob < -1.1
                or part.compression_ratio > 2.4,
            }
        )
        text.append(part.text.strip())
        words.extend((w.word, float(w.probability)) for w in part.words or [])
    data = details(" ".join(text), words, lang, ENGINE)
    data.update(
        segments=info, segments_ok=bool(info) and not any(p["rejected"] for p in info)
    )
    return data


def compare(v, w):
    # This function never receives expected numbers, scenario IDs or names from the directory.
    same_numbers = bool(v["numbers"]) and v["numbers"] == w["numbers"]
    same_context = v["context"] == w["context"] and bool(
        re.search(r"[^\W\d_]", v["context"])
    )
    agreement = same_numbers and same_context and v["normalized"] == w["normalized"]
    confident = (
        w["recognition"]["confidence"] > THRESHOLD
        and (w["number_min"] or 0) > THRESHOLD
    )
    matched = bool(
        agreement
        and confident
        and w["segments_ok"]
        and w["recognition"]["text"]
        and v["number_min"] is not None
        and v["recognition"]["confidence"] >= 0.14
    )
    return {
        "same_numbers": same_numbers,
        "same_context": same_context,
        "confident": confident,
        "matched": matched,
        "eligible": matched and v["recognition"]["uncertain_number"],
    }


def run_one(vosk, model, row):
    path = ROOT / row["path"]
    if digest(path) != row["sha256"]:
        raise ValueError("audio changed")
    pcm = speech.load_wav(path)
    if row["stream"]:
        pcm = restore_capture(pcm, row["stream"])
    if not speech.speech_like(pcm):
        raise ValueError("non-speech")
    lang = row["lang"]
    t = time.monotonic()
    v = details(*vosk.decode(pcm, lang), lang, "vosk")
    middle = time.monotonic()
    w = run_whisper(model, pcm, lang)
    end = time.monotonic()
    result = compare(v, w)
    result["correct_numbers"] = v["numbers"] == row["reference"]["numbers"]
    result["correct_context"] = v["context"] == row["reference"]["context"]
    return dict(
        row,
        pcm_sha256=hashlib.sha256(pcm.tobytes()).hexdigest(),
        samples=len(pcm),
        vosk=v,
        whisper=w,
        vosk_ms=round(1000 * (middle - t), 1),
        whisper_ms=round(1000 * (end - middle), 1),
        result=result,
    )


def summarize(results):
    """No positive credits for recognizer agreement alone."""
    rows = list(results.values())
    categories = {
        "all": rows,
        "original_uncertain": [r for r in rows if r["original"]["uncertain_number"]],
        "replay_uncertain": [
            r for r in rows if r["vosk"]["recognition"]["uncertain_number"]
        ],
        "negative": [r for r in rows if r["negative"]],
    }
    table = {}
    for group, batch in categories.items():
        table[group] = {}
        for lang in ("ru", "kk"):
            part = [r for r in batch if r["lang"] == lang]
            if not part:
                continue
            timings = sorted(r["whisper_ms"] for r in part)
            table[group][lang] = {
                "n": len(part),
                "unique_pcm": len({r["pcm_sha256"] for r in part}),
                "same_numbers": sum(r["result"]["same_numbers"] for r in part),
                "same_numbers_and_context": sum(
                    r["result"]["same_numbers"] and r["result"]["same_context"]
                    for r in part
                ),
                "matched": sum(r["result"]["matched"] for r in part),
                "eligible": sum(r["result"]["eligible"] for r in part),
                "eligible_number_or_context_error": sum(
                    r["result"]["eligible"]
                    and not (
                        r["result"]["correct_numbers"]
                        and r["result"]["correct_context"]
                    )
                    for r in part
                ),
                "whisper_strong_wrong_number": sum(
                    (r["whisper"]["number_min"] or 0) > THRESHOLD
                    and r["whisper"]["numbers"] != r["reference"]["numbers"]
                    for r in part
                ),
                "median_whisper_ms": statistics.median(timings),
                "p95_whisper_ms": timings[(len(timings) * 95 - 1) // 100],
            }
    return table


def save(out, items):
    out["complete"] = set(out["results"]) == {k for k, _ in items}
    out["selection_size"] = len(items)
    out["summary"] = summarize(out["results"])
    out["script_sha256"] = digest(Path(__file__))
    REPORT.write_text(
        json.dumps(
            out,
            ensure_ascii=False,
            indent=2,
            default=lambda x: x.item(),
            allow_nan=False,
        )
        + "\n",
        "utf8",
    )


def verify_saved():
    """Recount the frozen log after the original builds have been retired."""
    data = json.loads(REPORT.read_bytes())
    results = data["results"]
    if (
        not data["complete"]
        or len(results) != data["selection_size"]
        or data["settings"]["min_whisper_probability_exclusive"] != THRESHOLD
        or data["summary"] != summarize(results)
    ):
        raise ValueError("Incomplete or inconsistent snapshot")
    for key, row in results.items():
        expected = compare(row["vosk"], row["whisper"])
        for field in ("numbers", "context"):
            expected["correct_" + field] = row["vosk"][field] == row["reference"][field]
        if row["result"] != expected:
            raise ValueError("Decision mismatch " + key)
        for side in ("vosk", "whisper"):
            engine_data = row[side]
            words = engine_data["tokens"]
            overall = min((w["probability"] for w in words), default=0)
            number = min(
                (w["probability"] for w in words if w["numbers"]), default=None
            )
            if (
                overall != engine_data["recognition"]["confidence"]
                or number != engine_data["number_min"]
            ):
                raise ValueError("Probability mismatch " + key)
    print(json.dumps(data["summary"], indent=2))


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_mutually_exclusive_group()
    commands.add_argument("--resume", action="store_true")
    commands.add_argument(
        "--verify",
        action="store_true",
        help="Recount without loading models or WAV files",
    )
    args = parser.parse_args()
    if args.verify:
        verify_saved()
        return
    if sys.platform == "darwin":
        lib = ctypes.CDLL(None)
        if lib.pthread_set_qos_class_self_np(0x09, 0) != 0 or lib.qos_class_self() != 9:
            raise RuntimeError("background qos unavailable")
        low = "QOS_CLASS_BACKGROUND"
    else:
        low = os.nice(12)
    src, items = read_inputs()
    print("inputs", len(items), low, flush=True)
    paths = [
        ROOT / s for s in ("speech.py", "engine.py", "voice_worker.py", "voice_vosk.py")
    ]
    paths.extend(
        p
        for s in ("asr", "vosk-ru", "vosk-kk", "runner/vosk")
        for p in sorted((ROOT / "models" / s).rglob("*"))
        if p.is_file()
    )
    files = {p.relative_to(ROOT).as_posix(): digest(p) for p in paths}
    print("verified", flush=True)
    import importlib.metadata

    from faster_whisper import WhisperModel

    settings = {
        "whisper": ENGINE,
        "cpu_threads": 2,
        "worker_count": 1,
        "device": "cpu",
        "compute_type": "int8",
        "local_files_only": True,
        "priority": low,
        "transcription": "no prompts, fixed language, beam 3",
        "min_whisper_probability_exclusive": THRESHOLD,
        "faster_whisper": importlib.metadata.version("faster-whisper"),
        "ctranslate2": importlib.metadata.version("ctranslate2"),
    }
    out = {"settings": settings, "sources": src, "files": files, "results": {}}
    if args.resume:
        old = json.loads(REPORT.read_bytes())
        if settings != old["settings"] or files != old["files"]:
            raise ValueError("model or settings changed")
        out["results"] = old["results"]
        inputs = dict(items)
        for key, prior in out["results"].items():
            if not all(prior[k] == v for k, v in inputs[key].items()):
                raise ValueError("Source changed " + key)
            if not all(
                prior["result"][k] == v
                for k, v in compare(prior["vosk"], prior["whisper"]).items()
            ):
                raise ValueError("Agreement rule changed " + key)
        if len(items) == len(out["results"]):
            save(out, items)
            print("All rows already verified")
            return
    vosk = Vosk(ROOT / "models")
    model = WhisperModel(
        str(ROOT / "models/asr"),
        device="cpu",
        compute_type="int8",
        local_files_only=True,
        cpu_threads=2,
        num_workers=1,
    )
    print("loaded", flush=True)
    for n, (key, row) in enumerate(items, 1):
        if key in out["results"]:
            continue
        data = out["results"][key] = run_one(vosk, model, row)
        save(out, items)
        print(
            n,
            key,
            [
                (
                    data[m]["raw"],
                    data[m]["number_min"],
                    data[m]["recognition"]["confidence"],
                )
                for m in ("vosk", "whisper")
            ],
            data["result"],
            flush=True,
        )


if __name__ == "__main__":
    main()
