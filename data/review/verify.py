"""Сверка подготовленных материалов на машине владельца. Не публикует данные."""

import argparse
import json
import sys
import tempfile
from pathlib import Path

DATA = Path(__file__).resolve().parents[1]
ROOT = DATA if (DATA / "materials.py").is_file() else DATA.parent
sys.path.insert(0, str(ROOT))
from materials import pair_report, validate
from scripts.get_law import (
    LAW,
    STATIONS,
    dump,
    load,
    outline,
    require,
    sha,
    station_mismatches,
)


def verification(path):
    from pypdf import PdfReader

    from engine import Index
    from materials import Store

    d = validate(load(path / "law.pending.json"))
    require(
        all(not m["enabled"] and m["approved"] is False for m in d["materials"]),
        "Проверка ожидает неопубликованные материалы",
    )
    acts = load(path / (LAW + ".json"))
    stations = load(path / (STATIONS + ".json"))
    for pair in [d["materials"], acts, stations]:
        require(
            len(pair) == 2 and [x["lang"] for x in pair] == ["ru", "kk"],
            "Проверьте обе версии RU и KK",
        )
    for source, material in zip(acts, d["materials"], strict=True):
        require(
            material["sha256"] == source["sha256"]
            and material["edition"] == source["edition"],
            "Черновик не совпадает с реестром",
        )
        require(
            all(source[k] == v for k, v in outline(material).items()),
            "Изменился текст или структура закона",
        )
    conflicts = station_mismatches(*(source["stations"] for source in stations))
    for source in stations:
        require(
            source["units"]
            == {n: sha(value.encode()) for n, value in source["stations"].items()},
            "Изменился адрес участка",
        )
        require(
            source["station_number_conflicts"] == conflicts,
            "Расхождение при сверке участков",
        )
    refs = acts + stations
    for item in refs:
        require(
            item["approved"] is False and item["status"] == "review",
            "Ожидались материалы на проверке",
        )
        raw = path / item["file"]
        if not raw.exists():
            raw = path / "archive" / item["sha256"] / item["file"]
        require(item["sha256"] == sha(raw.read_bytes()), "Файл изменён")
        with raw.open("rb") as handle:
            item["pages"] = len(PdfReader(handle).pages)
        if "stations" in item:
            item["station_count"] = len(item.pop("stations"))
        item["unit_count"] = len(item["units"])
        item["unit_hash"] = sha(json.dumps(item.pop("units"), sort_keys=True).encode())
        item.pop("headers", None)
    # Тестовый снимок живёт лишь в TemporaryDirectory и не виден приложению.
    for m in d["materials"]:
        m.update(enabled=True, approved=True)
    require(not pair_report(d), "Несовпадение пар")
    samples = {}
    with tempfile.TemporaryDirectory() as temp:
        ix = Index(Store(Path(temp) / "temp.db"), new=d)
        for m in d["materials"]:
            lang = m["lang"]
            question = {"ru": "пункт 1 статьи 42", "kk": "42-бап 1-тармақ"}[lang]
            fragment = {
                "ru": "1. Избирательные бюллетени заполняются голосующими в кабине для тайного голосования.",
                "kk": "1. Дауыс берушiлер сайлау бюллетеньдерiн жасырын дауыс беруге арналған кабиналарда толтырады.",
            }[lang]
            answer = ix.answer(question, lang=lang)
            require(
                answer.kind == "law" and answer.text.startswith(fragment),
                "Начало пункта не совпадает с официальным фрагментом",
            )
            rows = [
                r
                for r in m["rows"]
                if r["article"] == "42" and r["point"] == "1" and not r["note"]
            ]
            require(
                [r["sub"] for r in rows] == ["", "1", "2", "3", "4", "5"],
                "Неполный пункт",
            )
            require(
                answer.text == "\n".join(r["text"] for r in rows), "Утеряны условия"
            )
            require(
                all(
                    r["text"] == m["original"].splitlines()[int(r["line"]) - 1]
                    for r in rows
                ),
                "Расхождение с извлечённым оригиналом",
            )
            require(
                m["edition"] in answer.source and m["source"] in answer.source,
                "Источник",
            )
            samples[lang] = {
                "question": question,
                "source": answer.source,
                "chars": len(answer.text),
                "sha256": sha(answer.text.encode()),
                "complete_subitems": 5,
                "web_first_sentence": True,
                "all_extracted_paragraphs": True,
                "web_source": "https://old.adilet.zan.kz/"
                + (
                    "rus/docs/Z950002464_"
                    if lang == "ru"
                    else "kaz/docs/Z950002464_/compare/eng"
                ),
            }
    return {
        "approved": False,
        "verified": "structure_only",
        "items": refs,
        "article_42_1": samples,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=Path("incoming/review"))
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    facts = verification(args.directory)
    if args.report:
        dump(args.report, facts)
    else:
        expected = load(Path(__file__).with_name("manifest.json"))
        for entry in (expected, facts):
            for row in entry["items"]:
                for k in ("origin", "received"):
                    row.pop(k, None)
        require(
            expected == facts,
            "Редакция или результат разбора изменились. Проверьте материалы",
        )
    print("OK", len(facts["items"]), facts["article_42_1"])
