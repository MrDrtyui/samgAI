"""Offline comparison of the 0.2.5 and 0.2.6 article-command decoders."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ARCHIVE = ROOT / "evidence" / "baseline-025"
CODE = ARCHIVE / "code"
MANIFEST = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))
CONTROL_DIR = "evidence/baseline-025/commands-pcm/"
STAGES = ("validation", "worker-check", "regression")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def source(key):
    return ROOT / key


def records(stage):
    return json.loads((HERE / "reference" / (stage + ".json")).read_text(encoding="utf-8"))


def safe_strings(data):
    """Reject external paths, contact details and opaque identifiers in logs."""
    if isinstance(data, list):
        for item in data:
            safe_strings(item)
    elif isinstance(data, dict):
        for key, item in data.items():
            safe_strings(key)
            safe_strings(item)
    elif isinstance(data, str) and not re.fullmatch(r"[0-9a-f]{64}", data):
        if re.search(
            r"(?:^|\s)(?:/|[a-zA-Z]:[\\/])|\\|\.\./|@|://|"
            r"(?:\d[ -]?){9,}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}",
            data, flags=re.I,
        ):
            raise ValueError("Unsafe string in protocol")


def audit():
    safe_strings(MANIFEST)
    for key, expected in MANIFEST["reference"].items():
        if digest(HERE / key) != expected:
            raise ValueError("Changed reference: " + key)
        safe_strings(json.loads((HERE / key).read_text(encoding="utf-8")))
    rows = records("validation")
    if len(rows) != 96 or len({r["wav"] for r in rows}) != 96:
        raise ValueError("Expected 96 distinct comparison files")
    if any(r["sha256"] != MANIFEST["pcm"].get(r["wav"]) for r in rows):
        raise ValueError("Source file digest does not match manifest")
    if len(MANIFEST["pcm"]) != 100:
        raise ValueError("Expected 100 distinct source files")
    return report("validation", rows)


def verify(synthesize=False):
    audit()
    issues = []
    for group in ("code", "assets", "demo", "pcm"):
        for key, expected in MANIFEST[group].items():
            if synthesize and key.startswith(CONTROL_DIR):
                continue
            if not synthesize and key.startswith("models/tts-"):
                continue
            path = source(key)
            if not path.is_file():
                issues.append("missing " + key)
            elif digest(path) != expected:
                issues.append("different SHA-256 " + key)
    if issues:
        raise ValueError("\n".join(issues))


def load_candidate():
    # The frozen worker and dialogue run with the baseline code. Only the
    # recognizer and the method under test come from the candidate file.
    sys.path[:0] = [str(CODE), str(ROOT)]
    os.environ.update(
        HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
        TMPDIR=str(HERE), SQLITE_TMPDIR=str(HERE),
    )
    tempfile.tempdir = str(HERE)
    import engine
    import session
    import voice_vosk
    import voice_worker

    for mod in (engine, session, voice_vosk, voice_worker):
        if Path(mod.__file__).resolve().parent != CODE.resolve():
            raise RuntimeError("Expected the 0.2.5 archive for " + mod.__name__)
    spec = importlib.util.spec_from_file_location("trial_vosk", source("voice_vosk.py"))
    trial = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(trial)
    model = voice_worker.LocalModels(ROOT)
    model.vosk = trial.Vosk(ROOT / "models")
    return model


def variation(samples, rate):
    import numpy as np
    positions = np.arange(round(len(samples) / rate)) * rate
    return np.interp(positions, np.arange(len(samples)), samples).astype("<f4")


def read_pcm(model, meta, synthesize):
    import numpy as np
    import speech
    if not synthesize or meta["kind"] == "target":
        return speech.load_wav(source(meta["wav"]))
    # Piper synthesis is stochastic. Never substitute regenerated data into
    # the exact comparison and never store visitor audio or new WAV files.
    info, data = model.synthesize(
        meta["text"], meta["lang"], meta["speed"], meta["speaker"]
    )
    return speech.resample(np.frombuffer(data, dtype="<i2").astype("float32") / 32768, info["sr"])


def validate(model, synthesize):
    import engine
    import materials
    import session
    import voice_vosk
    import voice_worker

    def action(text, lang):
        if not text:
            return "retry"
        dialogue = session.Dialogue(ix, demo=True)
        dialogue.lang = lang
        dialogue.respond(text)
        return dialogue.action

    def numbers(text, lang):
        return [word for word in voice_worker.reference_path(text, lang) if word[0].isdigit()]

    rows = []
    with tempfile.TemporaryDirectory(dir=HERE) as work:
        ix = engine.Index(
            materials.Store(Path(work) / "demo.sqlite"), new=materials.demo(ROOT)
        )
        for meta in records("validation"):
            pcm = read_pcm(model, meta, synthesize)
            lang = meta["lang"]
            v = model.vosk
            raw, words = v.decode(pcm, lang)
            initial = voice_worker.recognition(lang, raw, words, "vosk")
            old = new = initial["text"]
            elapsed = 0.0
            if old:
                old = voice_vosk.Vosk.recover_legal_word(v, pcm, initial["text"], lang)
                start = time.monotonic()
                new = v.recover_legal_word(pcm, initial["text"], lang)
                elapsed = round((time.monotonic() - start) * 1000, 2)
            if numbers(old, lang) != numbers(new, lang) or numbers(new, lang) != numbers(initial["text"], lang):
                raise ValueError("Changed a numeral in " + meta["wav"])
            row = {key: meta[key] for key in ("lang", "kind", "id", "speed", "speaker", "text", "wav")}
            if synthesize and meta["kind"] != "target":
                row.update(wav=None, pcm_sha256=hashlib.sha256(pcm.tobytes()).hexdigest())
            else:
                row["sha256"] = MANIFEST["pcm"][meta["wav"]]
            row.update(
                raw=raw, conf=[round(p, 3) for _, p in words], accepted=initial,
                old=old, new=new, old_action=action(old, lang), new_action=action(new, lang),
                ms=elapsed,
            )
            rows.append(row)
    return rows


def targets():
    return [r for r in records("validation") if r["kind"] == "target" and (
        r["lang"] == "ru" and r["id"].startswith("S079-")
        or r["lang"] == "kk" and r["id"].startswith("S060-")
    )]


def worker_check(model, synthesize):
    rows = []
    for meta in targets():
        pcm = read_pcm(model, meta, False)
        for rate in (1, 1, 1, 1, 1, .97, 1.03, .95, 1.05):
            result = model.transcribe(variation(pcm, rate), meta["lang"], "vosk", [])
            rows.append(dict(file=meta["id"], scale=rate, **result))
    controls = {Path(row["wav"]).stem: row for row in records("validation")}
    for name in (
        "ru-past-0-0", "ru-past-2--1", "ru-neg-1-0", "ru-other-1-0",
        "kk-other-0-0", "kk-other-1-0", "kk-neg-1-0", "kk-other-2--1",
    ):
        meta = controls[name]
        pcm = read_pcm(model, meta, synthesize)
        rows.append(dict(file=name, scale=1, **model.transcribe(pcm, meta["lang"], "vosk", [])))
    return rows


def regression(model, synthesize):
    import numpy as np
    import speech

    rows = []
    for meta in records("regression"):
        if "snr" in meta:
            continue
        pcm = speech.load_wav(ARCHIVE / "final-in" / "kk" / meta["file"])
        result = model.transcribe(pcm, "kk", "vosk", [])
        rows.append(dict(file=meta["file"], original=meta["original"], **result))
    for meta in targets():
        pcm = read_pcm(model, meta, False)
        rng = np.random.default_rng(305)
        for level in (40, 35, 30, 25):
            noise = rng.normal(size=len(pcm)) * np.sqrt((pcm**2).mean()) * 10 ** (-level / 20)
            noisy = (pcm + noise).astype("<f4")
            result = model.transcribe(noisy, meta["lang"], "vosk", [])
            rows.append(dict(file=meta["id"], snr=level, **result))
    return rows


def report(stage, rows):
    if stage == "validation":
        subsets = {}
        for lang in ("ru", "kk"):
            for name, kinds in (
                ("target", ("target",)), ("issued", ("issued",)), ("negative", ("past", "neg", "other")),
            ):
                subset = [r for r in rows if r["lang"] == lang and r["kind"] in kinds]
                subsets[lang + "-" + name] = dict(
                    n=len(subset),
                    before=sum(r["old_action"] == "search_law" for r in subset),
                    after=sum(r["new_action"] == "search_law" for r in subset),
                    changed=sum(r["old"] != r["new"] for r in subset),
                )
        return subsets
    expected = {(m["lang"], m["id"]): m["new"] for m in targets()}
    counts = Counter()
    for row in rows:
        key = row["lang"], row["file"]
        if key not in expected or (stage == "regression" and "snr" not in row):
            continue
        subset = "noise" if stage == "regression" else "speed" if row["scale"] != 1 else "exact"
        key_name = row["lang"] + "-" + subset
        counts[key_name + "-n"] += 1
        counts[key_name + "-matched"] += int(row["text"] == expected[key])
    return dict(counts)


def differences(stage, rows):
    keys = ("raw", "old", "new", "old_action", "new_action") if stage == "validation" else (
        "file", "lang", "text", "uncertain_number", "scale", "snr"
    )
    return [
        i for i, (observed, ref) in enumerate(zip(rows, records(stage), strict=True), 1)
        if any(observed.get(k) != ref.get(k) for k in keys)
    ]


def main():
    global ROOT, ARCHIVE, CODE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("audit", "verify", *STAGES))
    parser.add_argument("--project", type=Path, default=ROOT,
                        help="Root of the offline 0.2.6 source tree, including evidence/baseline-025.")
    parser.add_argument("--synthesize", action="store_true", help="Generate new controls in memory instead of replaying the archived 92 WAVs.")
    parser.add_argument("--save", action="store_true", help="Save new results under replayed/ without replacing the reference files.")
    args = parser.parse_args()
    ROOT = args.project.resolve()
    ARCHIVE = ROOT / "evidence" / "baseline-025"
    CODE = ARCHIVE / "code"
    if args.stage == "audit":
        print(json.dumps(audit(), ensure_ascii=False, indent=2))
        return
    verify(args.synthesize)
    if args.stage == "verify":
        print("Reference logs and required SHA-256 digests verified")
        return
    model = load_candidate()
    fn = {"validation": validate, "worker-check": worker_check, "regression": regression}[args.stage]
    rows = fn(model, args.synthesize)
    delta = differences(args.stage, rows)
    summary = dict(stage=args.stage, regenerated=args.synthesize, rows=len(rows),
                   different_rows=delta, results=report(args.stage, rows))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.save:
        folder = HERE / "replayed"
        folder.mkdir(exist_ok=True)
        filename = args.stage + ("-new" if args.synthesize else "") + ".json"
        payload = {"summary": summary, "records": rows}
        safe_strings(payload)
        (folder / filename).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if delta and not args.synthesize:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
