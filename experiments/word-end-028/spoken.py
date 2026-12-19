"""Report results by actual input voice, including v8 Piper surname controls."""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from padding import ROOT, HERE, TARGET, digest, write, get_records, summarize, load_wav

frozen = ROOT / "tests/fresh-v8.json"
mapped = HERE / "spoken.json"


def measured(archive):
    saved = json.loads(TARGET.read_bytes())
    expected = {k: item for k, _, item in get_records(archive)}
    assert set(saved["results"]) == set(expected)
    assert saved["summary"] == summarize(saved["results"])
    actual = {}
    report = json.loads((archive / "final.json").read_bytes())
    for lang, cases in report["results"].items():
        for case in cases:
            for n, turn in enumerate(case["steps"], 1):
                rel = f"{lang}/{case['id']}-{n}.wav"
                if rel in expected:
                    row = saved["results"][rel]
                    assert all(row[k] == v for k, v in expected[rel].items())
                    actual[rel] = dict(row, language={"kk_KZ-issai-high": "kk", "ru_RU-denis-medium": "ru"}[turn["input_tts"]])
    assert len(actual) == 254
    return summarize(actual)


def v8(folder, run):
    manifest = json.loads((folder / "manifest.json").read_bytes())
    assert manifest["origin"] == "synthetic" and digest(frozen) == manifest["cases_sha256"]
    old = json.loads(mapped.read_bytes())["v8"] if mapped.exists() else {}
    model = None
    out = {}
    for case in json.loads(frozen.read_bytes())["cases"]:
        for language in ("ru", "kk"):
            for i, step in enumerate(case[language], 1):
                rel = f"{language}/{case['id']}-{i}.wav"
                w = folder / rel
                info = manifest["files"][rel]
                assert info["sha256"] == digest(w)
                row = dict(sha256=info["sha256"], language=info["language"], expected=step["input"])
                if not run:
                    assert all(old[rel][k] == v for k, v in row.items())
                    out[rel] = old[rel]
                    continue
                if model is None:
                    from giga import Giga
                    model = Giga(ROOT / "models/giga", threads=1)
                pcm = load_wav(w)
                out[rel] = dict(row, base=model.decode(pcm)[0], padded=model.decode(np.pad(pcm, (400, 3200)))[0])
    assert set(out) == set(manifest["files"]) and len(out) == 50
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=ROOT / "evidence", type=Path)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    controls = ROOT / "evidence/paired-v8-audio"
    results = v8(controls, args.run)
    rep = dict(suite=digest(frozen), manifest=digest(controls / "manifest.json"),
               script=digest(Path(__file__)), padding=digest(TARGET), v8=results,
               summary=dict(main=measured(args.source), v8=summarize(results)))
    if args.run:
        write(mapped, rep)
    assert json.loads(mapped.read_bytes()) == rep
    for suite, rows in rep["summary"].items():
        for name, v in rows.items():
            print(suite, name, v["required"], v["before"], v["after"], "loss", v["loss"], "extra", v["spurious"])
