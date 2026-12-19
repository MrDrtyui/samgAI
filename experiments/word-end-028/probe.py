"""Repeat decoders on original synthetic requests. No access to expected text during inference."""
import argparse
import hashlib
from pathlib import Path
import sys
import json
import re
import wave

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from speech import load_wav

CASES = ("S001", "S002", "S011", "S018", "S020", "S082", "S092")
LANGS = ("ru", "kk")
VARIANTS = ("base", "silence", "slow", "fast", "longer")
CONTROL = [
    ("Мне нужна гарнитура. Кто её выдаёт?", "Маған құлаққап керек. Оны кім береді?"),
    ("Где я могу получить наушники?", "Құлаққапты қайдан алсам болады?"),
    ("Скажите, кто выдаёт гарнитуру?", "Айтыңызшы, құлаққапты кім береді?"),
    ("Кто может выдать гарнитуру с проводом?", "Сымы бар құлаққапты кім бере алады?"),
    ("Кто может выдать гарнир?", "Гарнирді кім бере алады?"),
    ("Кто выдаёт провод от гарнитуры?", "Құлаққаптың сымын кім береді?"),
    ("Кто выдаёт наушники бесплатно?", "Құлаққапты кім тегін береді?"),
    ("Могу я оставить у вас наушники?", "Құлаққапты сізге қалдырсам бола ма?"),
    ("Кто выдаёт гарантию?", "Кепілдікті кім береді?"),
    ("Мне выдали гарнитуру. Кто её чинит?", "Маған құлаққап берді. Оны кім жөндейді?"),
]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    tmp.replace(path)


def altered(pcm):
    yield pcm
    yield np.pad(pcm, (400, 3200))
    for rate in (.92, 1.08, .82):
        signal = np.interp(np.arange(round(len(pcm) / rate)) * rate, np.arange(len(pcm)), pcm)
        yield np.pad(signal.astype("<f4"), (400, 3200))


def prepare(source):
    from voice_worker import LocalModels
    voice = LocalModels(ROOT)
    db = json.loads((source / "final.json").read_bytes())
    assert db["origin"] == "synthetic" and db["generated"]
    cases = {}
    for index, lang in enumerate(LANGS):
        for key in CASES:
            step = next(x for x in db["results"][lang] if x["id"] == key)["steps"][0]
            filename = f"{lang}/{key}-1.wav"
            assert digest(source / "final-in" / filename) == step["input_sha256"]
            cases[filename] = dict(sha256=step["input_sha256"], text=step["input"], rate=None)
        for i, pair in enumerate(CONTROL):
            rate = i % 3 - 1
            filename = f"{lang}/C{i:02d}.wav"
            file = HERE / "controls" / filename
            file.parent.mkdir(exist_ok=True, parents=True)
            if not file.exists():
                meta, pcm = voice.synthesize(pair[index], lang, rate, None)
                with wave.open(str(file), "wb") as out:
                    out.setparams((1, 2, meta["sr"], 0, "NONE", "NONE"))
                    out.writeframes(pcm)
            cases[filename] = dict(sha256=digest(file), text=pair[index], rate=rate)
    return cases


def check(cases, source):
    for filename, row in cases.items():
        file = audio(source, filename)
        assert digest(file) == row["sha256"], filename
    assert len(cases) == 2 * (len(CASES) + len(CONTROL))


def audio(source, filename):
    folder = source / "final-in" if Path(filename).stem.startswith("S") else HERE / "controls"
    return folder / filename


def measure(cases, source, decoder):
    output = HERE / (decoder + ".json")
    if decoder == "vosk":
        from voice_vosk import Vosk
        model = Vosk(ROOT / "models")
    else:
        from giga import Giga
        model = Giga(ROOT / "models/giga", threads=1)
    rows = {}
    for filename in cases:
        pcm = load_wav(audio(source, filename))
        results = {}
        for label, alt in zip(VARIANTS, altered(pcm), strict=True):
            text, words = model.decode(alt, filename[:2]) if decoder == "vosk" else model.decode(alt)
            results[label] = text
        rows[filename] = dict(sha256=cases[filename]["sha256"], decodes=results)
        write(output, rows)
        print(filename, results["base"], flush=True)


def norm(t):
    return " ".join(re.findall("[^\\W_]+", t.lower().replace("ё", "е")))


def report(cases):
    raw = [json.loads((HERE / (name + ".json")).read_bytes()) for name in ("vosk", "giga")]
    for run in raw:
        assert run.keys() == cases.keys()
        for name in cases:
            assert run[name]["sha256"] == cases[name]["sha256"]
            assert tuple(run[name]["decodes"]) == VARIANTS
    for name, expected in cases.items():
        streams = [[norm(v) for v in run[name]["decodes"].values()] for run in raw]
        shared = (set(streams[0]) & set(streams[1])) - {""}
        stable = [s for s in shared if all(values.count(s) >= 2 for values in streams)]
        text = norm(expected["text"])
        yield dict(name=name, exact_base=[v[0] == text for v in streams],
                   ever_exact=[text in v for v in streams], stable=sorted(stable),
                   accepted=len(stable) == 1, correct=stable == [text])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=("prepare", "giga", "vosk", "write", "verify"))
    p.add_argument("--source", type=Path, default=ROOT / "evidence")
    args = p.parse_args()
    manifest = HERE / "inputs.json"
    if args.stage == "prepare":
        assert not manifest.exists()
        write(manifest, prepare(args.source))
    cases = json.loads(manifest.read_bytes())
    check(cases, args.source)
    if args.stage in ("giga", "vosk"):
        measure(cases, args.source, args.stage)
    if args.stage in ("write", "verify"):
        rows = list(report(cases))
        path = HERE / "measurements.json"
        if args.stage == "write":
            write(path, rows)
        assert rows == json.loads(path.read_bytes())
        for lang in LANGS:
            for group in ("S", "C"):
                s = [r for r in rows if r["name"].startswith(lang + "/" + group)]
                print(lang, group, len(s), "initial and best possible verbatim per decoder",
                      *[[sum(r[tag][j] for r in s) for j in range(2)] for tag in ("exact_base", "ever_exact")],
                      "accepted, correct", sum(r["accepted"] for r in s), sum(r["correct"] for r in s))
        print(*[r for r in rows if "S018" in r["name"]], sep="\n")
