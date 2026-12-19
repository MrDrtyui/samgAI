"""Evaluate acoustic entity templates on development data only. No application routing."""

import argparse
import csv
import hashlib
import json
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from speech import Voice, load_wav
from voice_activation import distance, features
from voice_worker import normalized


def digest(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def entries(field, name):
    with (ROOT / "demo" / name).open(encoding="utf8") as f:
        return sorted({row[field] for row in csv.DictReader(f, delimiter=";")})


def evaluate():
    p = argparse.ArgumentParser()
    p.add_argument("--source", type=Path, default=ROOT / "evidence/name-readings")
    p.add_argument("--output", type=Path, default=ROOT / "evidence/lexical-templates")
    args = p.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    prior = json.loads((args.source / "constrained.json").read_bytes())
    targets = entries("name", "candidates.csv") + entries("city", "stations.csv")
    labels = {normalized(s) for s in targets}
    voice = Voice(ROOT)
    voice.allowed = True
    report = dict(origin="synthetic", threshold=0.25, margin=0.06, results={})
    try:
        for lang, speaker, rate in [("ru", 0, 2), ("kk", 4, 0)]:
            enrollments = []
            refs = {}
            for i, label in enumerate(targets):
                wav = args.output / f"{lang}-enroll-{i}.wav"
                if not wav.exists():
                    voice.speak(
                        label + ".", rate, threading.Event(), wav, lang, speaker
                    )
                x = features(load_wav(wav))
                enrollments.append(
                    dict(
                        wav=wav.name,
                        sha256=digest(wav),
                        label=label,
                        valid=x is not None,
                    )
                )
                if x is not None:
                    refs[normalized(label)] = x
            rows = []
            for orig in prior["results"][lang]:
                wav = args.source / orig["wav"]
                x = features(load_wav(wav))
                scores = sorted(
                    (distance(x, r) if x is not None else 1, label)
                    for label, r in refs.items()
                )
                d, nearest = scores[0]
                margin = scores[1][0] - d
                choice = (
                    nearest
                    if d <= report["threshold"] and margin >= report["margin"]
                    else ""
                )
                prompt = normalized(orig["prompt"])
                expected = prompt if prompt in labels else ""
                rows.append(
                    dict(
                        wav=wav.name,
                        sha256=digest(wav),
                        prompt=prompt,
                        expected=expected,
                        accepted=choice,
                        nearest=nearest,
                        distance=d,
                        margin=margin,
                        correct=expected == choice,
                    )
                )
            report["results"][lang] = dict(
                speaker=speaker, rate=rate, enrollments=enrollments, rows=rows
            )
            (args.output / "results.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), "utf8"
            )
            for positive in [True, False]:
                subset = [r for r in rows if bool(r["expected"]) == positive]
                print(
                    lang,
                    positive,
                    sum(r["correct"] for r in subset),
                    len(subset),
                    [(r["prompt"], r["accepted"]) for r in subset if not r["correct"]],
                    flush=True,
                )
    finally:
        voice.close()


if __name__ == "__main__":
    evaluate()
