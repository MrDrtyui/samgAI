"""Measure the effect of fixed 25/200 ms silence on every remaining baseline WAV.

Adoption criterion before running: no newly lost or newly spurious number or surname,
and strictly more verbatim requests on each language than without this padding.
The review is diagnostic only. It never supplies candidates to the live application.
"""
import argparse
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from probe import ROOT, HERE, write, digest, load_wav, norm
from acceptance import entities

TARGET = HERE / "padding.json"


def get_records(evidence):
    data = json.loads((evidence / "final.json").read_bytes())
    assert data["origin"] == "synthetic" and data["generated"]
    prior = json.loads((HERE / "inputs.json").read_bytes())
    for language, rows in data["results"].items():
        for row in rows:
            for i, step in enumerate(row["steps"], 1):
                name = f"{language}/{row['id']}-{i}.wav"
                wav = evidence / "final-in" / name
                checksum = digest(wav)
                assert checksum == step["input_sha256"], name
                if name in prior:
                    assert checksum == prior[name]["sha256"] and prior[name]["text"] == step["input"]
                    continue
                yield name, wav, dict(sha256=checksum, language=step.get("input_lang") or language,
                                     expected=step["input"])


def summarize(measured):
    summary = {}
    for lang in ("ru", "kk"):
        group = [(key, row) for key, row in measured.items() if row["language"] == lang]
        for field in ("verbatim", "number", "surname"):
            key = lang + "-" + field
            stats = dict(records=len(group), required=0, before=0, after=0,
                         loss=[], gain=[], spurious=[], changed_error=[])
            summary[key] = stats
            for filename, row in group:
                refs = [row[v] for v in ("expected", "base", "padded")]
                a, b, c = ([norm(v) for v in refs] if field == "verbatim"
                           else [entities(v, lang)[field] for v in refs])
                if not a:
                    if not b and c:
                        stats["spurious"].append(filename)
                    continue
                stats["required"] += 1
                stats["before"] += a == b
                stats["after"] += a == c
                if a == b and b != c:
                    stats["loss"].append(filename)
                if a == c and b != c:
                    stats["gain"].append(filename)
                if c and a != c and a != b and b != c:
                    stats["changed_error"].append(filename)
    return summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, default=ROOT / "evidence")
    p.add_argument("--run", action="store_true")
    args = p.parse_args()
    existing = json.loads(TARGET.read_bytes()) if TARGET.exists() else {}
    fixed = dict(probe_sha256=digest(HERE / "probe.py"), classifier_sha256=digest(ROOT / "giga.py"),
                 analysis_sha256=digest(Path(__file__)), detector_sha256=digest(ROOT / "acceptance.py"),
                 normalize_sha256=digest(ROOT / "engine.py"))
    if existing:
        assert existing["configuration"] == fixed
    data = existing.get("results", {})
    all_inputs = list(get_records(args.source))
    assert len(all_inputs) == 254
    model = None
    for key, wav, meta in all_inputs:
        if key in data:
            assert all(data[key][k] == v for k, v in meta.items()), key
            continue
        assert args.run, key
        if model is None:
            from giga import Giga
            model = Giga(ROOT / "models/giga", threads=1)
        raw = load_wav(wav)
        left = model.decode(raw)[0]
        right = model.decode(np.pad(raw, (400, 3200)))[0]
        data[key] = dict(**meta, base=left, padded=right)
        write(TARGET, dict(configuration=fixed, results=data))
        if len(data) % 20 == 0:
            print(len(data), key, flush=True)
    assert len(data) == len(all_inputs)
    summary = summarize(data)
    if args.run:
        write(TARGET, dict(configuration=fixed, results=data, summary=summary))
    assert json.loads(TARGET.read_bytes())["summary"] == summary
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
