"""Closed vocabulary re-check on old audio. Never read fresh-v2, never open a device."""

import csv
import json
import hashlib
import threading
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from speech import Voice, load_wav
from voice_activation import features, distance

OUT = ROOT / "build/city-probe"
LOG = ROOT / "evidence/city-probe.json"
SOURCE = ROOT / "evidence/baseline-02"


def sha(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()


def forms(name, lang):
    if lang == "ru":
        yield name
        if name[-1].lower() not in "аеёиоуыэюяьй":
            yield "в " + name + "е"
    else:
        yield name
        yield name + " қаласында"
        yield name + " қаласы"


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    records = []
    log = dict(
        source_sha256=sha(SOURCE / "final.json"),
        origin="synthetic",
        prototype="city or locative, whole short response",
        limit=0.18,
        margin=0.06,
        results=records,
    )
    voice = Voice(ROOT)
    voice.allowed = True
    control = threading.Event()
    try:
        for lang in ["ru", "kk"]:
            with (
                ROOT / ("demo/stations" + (".kk" if lang == "kk" else "") + ".csv")
            ).open(encoding="utf-8-sig") as f:
                names = sorted({r["city"] for r in csv.DictReader(f, delimiter=";")})

            def generate(text, sp):
                f = OUT / (
                    lang
                    + str(sp)
                    + "-"
                    + hashlib.sha256(text.encode()).hexdigest()[:14]
                    + ".wav"
                )
                if not f.exists():
                    voice.speak(text, 0, control, f, lang, sp)
                return f

            refs = [
                (n, features(load_wav(generate(s, sp)), 165))
                for n in names
                for s in forms(n, lang)
                for sp in ([0] if lang == "ru" else [0, 2, 3, 4])
            ]

            def probe(f, text, label, group):
                sample = features(load_wav(f), 165)
                if sample is None:
                    return
                scores = {
                    n: min(distance(sample, t) for k, t in refs if k == n)
                    for n in names
                }
                first, second = sorted(names, key=scores.get)[:2]
                diff = scores[second] - scores[first]
                predicted = (
                    first
                    if scores[first] <= log["limit"] and diff >= log["margin"]
                    else ""
                )
                records.append(
                    dict(
                        lang=lang,
                        group=group,
                        input=text,
                        expected=label,
                        predicted=predicted,
                        nearest=first,
                        best=scores[first],
                        margin=diff,
                        sha256=sha(f),
                    )
                )

            for source, folder, group in [
                (SOURCE / "final.json", SOURCE / "final-in", "main"),
                (SOURCE / "unseen-wav.json", SOURCE / "external", "espeak"),
            ]:
                if not folder.exists():
                    continue
                for item in json.loads(source.read_bytes())["results"][lang]:
                    for i, step in enumerate(item["steps"], 1):
                        text = step["input"]
                        f = folder / lang / (item["id"] + "-" + str(i) + ".wav")
                        if not f.is_file() or "input_sha256" not in step:
                            continue
                        assert sha(f) == step["input_sha256"]
                        label = next(
                            (n for n in names if n.lower() in text.lower()), ""
                        )
                        # Goal is only a short answer at a city clarification, never a whole address.
                        if label and len(text.split()) > 3:
                            continue
                        probe(f, text, label, group)
            # Include near neighbours and negation with seen speakers as a safety check.
            for sp in [0] if lang == "ru" else [0, 3]:
                for n in names:
                    for alt in (
                        n[:-1],
                        n + "ий",
                        n + "а",
                        n + " или нет",
                        n + " емес",
                        "нет " + n,
                        n[:-2] + "ов",
                        n[:-2] + "ец",
                        n + " не надо",
                        "не " + n,
                        n + " емес пе",
                        n + " жоқ",
                        n + " емес қой",
                    ):
                        probe(generate(alt, sp), alt, "", "near")
            for sp in [0] if lang == "ru" else [1, 5]:
                for n in names:
                    for s in forms(n, lang):
                        if lang == "ru":
                            # Denis has a single speaker. Use a separate take at a different rate.
                            f = OUT / (
                                "rate-"
                                + hashlib.sha256(s.encode()).hexdigest()[:14]
                                + ".wav"
                            )
                            if not f.exists():
                                voice.speak(s, 2, control, f, lang, sp)
                        else:
                            f = generate(s, sp)
                        probe(f, s, n, "speaker" if lang == "kk" else "rate")
                    for s in (
                        [
                            "не " + n,
                            "не в " + n + "е",
                            n + " или нет",
                            n + " и Алматы",
                            n[:-1],
                        ]
                        if lang == "ru"
                        else [
                            n + " емес",
                            n + " қаласында емес",
                            n + " ме",
                            n + " және Алматы",
                            n[:-1],
                        ]
                    ):
                        probe(generate(s, sp), s, "", "negative")
                for n in (
                    "Алматы",
                    "Астана",
                    "Астанада",
                    "Атырау",
                    "Тараз",
                    "Янтарь",
                    "Жантас",
                    "Лазурный",
                    "Теміртау",
                    "Павлодар",
                    "Екібастұз",
                    "Орал",
                    "Петропавл",
                    "Түркістан",
                    "Караганда",
                ):
                    probe(generate(n, sp), n, "", "negative")
            LOG.write_text(json.dumps(log, ensure_ascii=False, indent=2) + "\n")
            for g in ["main", "espeak", "rate", "speaker", "negative", "near"]:
                case = [r for r in records if r["group"] == g and r["lang"] == lang]
                pos = [r for r in case if r["expected"]]
                print(
                    lang,
                    g,
                    len(case),
                    len(pos),
                    "hits",
                    sum(r["expected"] == r["predicted"] for r in pos),
                    "unsafe",
                    sum(
                        bool(r["predicted"]) and r["predicted"] != r["expected"]
                        for r in case
                    ),
                    flush=True,
                )
    finally:
        voice.close()


if __name__ == "__main__":
    main()
