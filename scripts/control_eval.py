"""Check keyword detector on controlled PCM. Reports no user data."""

from pathlib import Path
import sys, json, hashlib, re
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from speech import Voice, load_wav
from voice_activation import Detector, CONTROLS
from voice_worker import normalized


def run(base, out):
    directory = out.parent / "command-inputs"
    directory.mkdir(exist_ok=True, parents=True)
    detector = Detector(ROOT / "models/activation/templates.npz")
    allowed = set(CONTROLS["ru"] + CONTROLS["kk"])
    records = []

    def test(path, query, category):
        target = next(
            (label for label in allowed if normalized(query) == normalized(label)), ""
        )
        heard, score = detector.match(load_wav(path), allowed)
        records.append(
            dict(
                category=category,
                query=query,
                file=path.name,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                target=target,
                observed=heard,
                score=score,
            )
        )

    for f in ["fast", "interactive"]:
        collection = json.loads((base / (f + ".json")).read_bytes())
        for lang, cases in collection["results"].items():
            for case in cases:
                if f == "fast":
                    for index, step in enumerate(case["steps"], 1):
                        path = (
                            base
                            / "fast"
                            / lang
                            / (case["id"] + "-" + str(index) + ".wav")
                        )
                        if path.is_file() and path.stat().st_size < 145000:
                            test(path, step["input"], lang + "-" + f)
                else:
                    for entry in case["inputs"]:
                        test(
                            base / "interactive.audio" / lang / entry["file"],
                            entry["input"],
                            lang + "-" + f,
                        )
    negatives = {
        "ru": [
            "Не надо быстрее",
            "Это быстрее?",
            "Как отвечают по-русски?",
            "На русском языке есть книги?",
            "Русская улица",
            "Папа",
            "Не ставь паузу",
            "Повтори медленнее",
            "Быстрее не надо",
            "Ответь по-казахски",
            "Русский язык не нужен",
            "Где выдают наушники?",
            "Куда ехать?",
            "Вопрос закрыт",
        ],
        "kk": [
            "Кітап",
            "Дәріс",
            "Кідірмеңіз",
            "Қазақша сұрақ бар ма?",
            "Қазақша жауап бермеңіз",
            "Орысша жауап беріңіз",
            "Жалғастырмаңыз",
            "Қазақша кітап бар ма?",
            "Қазақ тілі",
            "Белгі беріңіз",
            "Тезірек емес",
            "Мектеп",
            "Кіру",
            "Қызметкер қайда?",
        ],
    }
    voice = Voice(ROOT)
    voice.allowed = True
    try:
        for lang, speaker in [("ru", 0), ("kk", 1), ("kk", 5), ("kk", 3)]:
            for idx, query in enumerate([*CONTROLS[lang], *negatives[lang]]):
                path = directory / f"{lang}-{speaker}-{idx}.wav"
                if not path.exists():
                    voice.speak(query, 1, threading.Event(), path, lang, speaker)
                test(path, query, lang + "-probe-" + str(speaker))
    finally:
        voice.close()
    summary = {}
    for category in sorted({r["category"] for r in records}):
        group = [r for r in records if r["category"] == category]
        pos = [r for r in group if r["target"]]
        summary[category] = dict(
            n=len(group),
            positive=len(pos),
            hit=sum(r["observed"] == r["target"] for r in pos),
            false=sum(
                bool(r["observed"]) and r["observed"] != r["target"] for r in group
            ),
        )
    out.write_text(
        json.dumps(dict(summary=summary, rows=records), ensure_ascii=False, indent=2)
    )
    print(
        summary,
        [
            (r["query"], r["observed"], r["score"])
            for r in records
            if r["observed"] and r["target"] != r["observed"]
        ],
    )


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
