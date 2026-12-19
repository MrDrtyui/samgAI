"""Проверка, подпись и публикация автономной базы. Сетевых операций здесь нет."""

import csv
import hashlib
import io
import json
import os
import re
import secrets
import sqlite3
import sys
import tempfile
import zipfile
from collections import Counter
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path
from xml.etree import ElementTree as ET

FIELDS = {
    "faq": "questions answer ref edition article point",
    "stations": "city number address info",
    "candidates": "election district name",
    "law": "chapter article title point sub text line note",
}
CSV = {
    "faq": "key " + FIELDS["faq"],
    "stations": "key " + FIELDS["stations"],
    "candidates": "key campaign election district name status nominated",
}
MAX = 32_000_000
BUNDLE_LIMIT = 160_000_000
BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f�\u202a-\u202e\u2066-\u2069]")
ARTICLE = re.compile(
    r"^(?:Статья\s+(\d+(?:[-–‑]\d+)*)|(\d+(?:[-–‑]\d+)*)\s*[-–‑]\s*бап)"
    r"(?=\.|\s|$)\.?\s*(.*)",
    re.IGNORECASE,
)
CHAPTER = re.compile(
    r"^(?:Глава\s+[\dIVX]+(?:-\d+)*|[\dIVX]+(?:-\d+)*\s*[-–‑]\s*тарау)\b", re.IGNORECASE
)
NOTE = re.compile(
    r"^(Сноска\b|Примечание (?:ИЗПИ|РЦПИ)|Примечание!|Ескерту\b|Ескертпе\b|(?:ЗҚАИ|РҚАО)\b)",
    re.IGNORECASE,
)
EXCLUDED = re.compile(
    r"^(исключ[её]н|утратил|ал(?:ып|ынып) тастал|күші жойыл|күшiн жой|күшін жой)",
    re.IGNORECASE,
)
NUMBERED = re.compile(r"^(\d+(?:[-–‑]\d+)*)([.)])(?!\d)\s*(.*)")


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def _number(t):
    return t.replace("–", "-").replace("‑", "-")


def parse(text):
    """Сохраняем номера исходных строк, редакционные примечания и все абзацы."""
    rows = []
    chapter = article = title = point = sub = ""
    note = excluded = False
    lines = [s.strip() for s in text.splitlines()]
    start = 0
    heads = [
        i
        for i, s in enumerate(lines)
        if (h := ARTICLE.match(s)) and (h[1] or h[2]) == "1"
    ]
    if len(heads) > 1 and re.search(
        "оглавление|содержание|мазмұны", text, re.IGNORECASE
    ):
        start = heads[-1]
        for j in range(start - 1, -1, -1):
            if CHAPTER.match(lines[j]):
                start = j
                break
    for i, t in enumerate(lines[start:], start + 1):
        if not t or re.search(r"\.{4,}\s*\d*$", t):
            continue
        if t.startswith("©"):
            break
        if CHAPTER.match(t):
            chapter, article = t, ""
            continue
        h = ARTICLE.match(t)
        if h:
            article, title = _number(h[1] or h[2]), h[3]
            point = sub = ""
            excluded = note = bool(EXCLUDED.match(title))
            t = ""
        elif not article:
            continue
        elif NOTE.match(t):
            note = True
        else:
            # Сноска может стоять между абзацами одного действующего пункта.
            note = bool(
                re.fullmatch(
                    r"Президент Республики Казахстан|Қазақстан Республикасының Президент[іi]",
                    t,
                )
            )
            p = NUMBERED.match(t)
            if p:
                num, kind, body = p.groups()
                if kind == ".":
                    point, sub = _number(num), ""
                else:
                    sub = _number(num)
                note = bool(EXCLUDED.match(body))
            if EXCLUDED.match(t) and rows and not rows[-1]["text"]:
                excluded = True
                rows[-1]["note"] = "1"
            elif EXCLUDED.match(t):
                note = True
        rows.append(
            {
                "chapter": chapter,
                "article": article,
                "title": title,
                "point": point,
                "sub": sub,
                "text": t,
                "line": str(i),
                "note": "1" if note or excluded else "",
            }
        )
    live = {r["article"] for r in rows if r["text"] and not r["note"]}
    for row in rows:
        if row["article"] not in live:
            row["note"] = "1"
    return rows


def _pdf_paragraphs(text):
    """В ИПС заголовок слева, первая строка абзаца с отступом, далее переносы.

    Для иной вёрстки сохраняем исходные строки для ручной проверки. Режим
    layout важен при кликабельных ссылках. PDF иногда хранит их в конце строки.
    """
    lines = text.splitlines()
    if sum(bool(re.match(r"^ {4,}\S", t)) for t in lines) < 3:
        return text
    out = []
    for raw in lines:
        t = " ".join(raw.split())
        if not t:
            continue
        if (
            not out
            or ARTICLE.match(t)
            or CHAPTER.match(t)
            or NOTE.match(t)
            or raw.startswith("    ")
            or NUMBERED.match(t)
            or t.startswith("©")
        ):
            out.append(t)
        else:
            sep = (
                ""
                if t.startswith((".", ",", ";", ")", ":"))
                or out[-1].endswith(("(", "-"))
                else " "
            )
            out[-1] += sep + t
    return "\n".join(out)


def extract(path):
    ext = path.suffix.lower()
    if ext == ".txt":
        return path.read_text("utf-8-sig")
    if ext == ".docx":
        with zipfile.ZipFile(path) as z:
            require(
                z.getinfo("word/document.xml").file_size < MAX,
                "Слишком большой документ / Құжат тым үлкен",
            )
            xml = z.read("word/document.xml")
            require(b"<!DOCTYPE" not in xml, "DOCX XML")
            root = ET.fromstring(xml)
            return "\n".join(
                "".join(x.text or "" for x in p.findall(".//{*}t"))
                for p in root.findall(".//{*}p")
            )
    if ext == ".pdf":
        from pypdf import PdfReader

        pages = [
            p.extract_text(extraction_mode="layout", layout_mode_space_vertically=False)
            for p in PdfReader(path, strict=True).pages
        ]
        require(
            pages and all(p.strip() for p in pages),
            "Страница без текста. Требуется OCR. / Мәтінсіз бет. OCR қажет.",
        )
        return _pdf_paragraphs("\n".join(pages))
    raise ValueError("Нужен TXT, PDF или DOCX / TXT, PDF немесе DOCX қажет")


def _row_keys(m):
    counts = Counter()
    for r in m["rows"]:
        if m["type"] == "law":
            group = ".".join(
                [
                    r["article"],
                    r["point"],
                    r["sub"],
                    "note" if r["note"] else ("body" if r["text"] else "title"),
                ]
            )
            counts[group] += 1
            r["key"] = f"{group}.{counts[group]}"
        elif "key" not in r:
            # Старые файлы без общей идентификации не сопоставляем по порядку.
            raw = [r[f] for f in FIELDS[m["type"]].split()]
            r["key"] = "legacy-" + hashlib.sha256(_json(raw)).hexdigest()[:20]


def _is_demo_source(kind, sha256):
    """Узнаём неизменённую копию встроенного файла даже после переименования."""
    root = (
        Path(sys.executable if getattr(sys, "frozen", False) else __file__)
        .resolve()
        .parent
    )
    suffix = ".txt" if kind == "law" else ".csv"
    for lang in ("", ".kk"):
        sample = root / "demo" / (kind + lang + suffix)
        if (
            sample.is_file()
            and hashlib.sha256(sample.read_bytes()).hexdigest() == sha256
        ):
            return True
    return False


def read(path, kind, lang=None, pair=None):
    path = Path(path)
    require(
        0 < path.stat().st_size <= MAX,
        "Пустой или слишком большой файл / Файл бос немесе тым үлкен",
    )
    match = re.fullmatch(r"(.+)\.(ru|kk)", path.stem, re.IGNORECASE)
    archive = re.fullmatch(
        r"([A-Z]\w+)\.(\d\d-\d\d-\d{4})\.(rus|kaz)", path.stem, re.IGNORECASE
    )
    tagged = (
        match[2].lower()
        if match
        else {"rus": "ru", "kaz": "kk"}[archive[3].lower()]
        if archive
        else None
    )
    require(
        not lang or not tagged or lang == tagged,
        "Язык не совпадает с именем файла / Тіл файл атауына сәйкес емес",
    )
    if archive:
        lang = lang or {"rus": "ru", "kaz": "kk"}[archive[3].lower()]
        pair = pair or archive[1].upper()
    lang = lang or (match[2].lower() if match else "ru")
    pair = pair or (match[1] if match else path.stem)
    require(lang in {"ru", "kk"} and kind in FIELDS, "Тип или язык / Түрі немесе тілі")
    m = {
        "id": pair + (".kk" if lang == "kk" else ""),
        "pair": pair,
        "lang": lang,
        "type": kind,
        "source": "",
        "edition": "",
        "start": "",
        "end": "",
        "enabled": True,
        "received": datetime.now(UTC).isoformat(),
        "publisher": "",
        "url": "",
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    if _is_demo_source(kind, m["sha256"]):
        m["synthetic"] = True
    if kind == "law":
        if archive:
            m["edition"] = datetime.strptime(archive[2], "%d-%m-%Y").date().isoformat()
            m["source"] = f"Әділет · {pair}"
            m["publisher"] = "ИЗПИ / ЗҚАИ"
            m["url"] = f"https://old.adilet.zan.kz/{archive[3].lower()}/docs/{pair}"
        m["original"] = extract(path)
        require(
            0 < len(m["original"].encode()) <= MAX and not BAD.search(m["original"]),
            "Повреждённый текст / Мәтін бүлінген",
        )
        m["rows"] = parse(m["original"])
    else:
        require(
            path.suffix.lower() == ".csv", "CSV UTF-8 (;) қажет / Нужен CSV UTF-8 (;)"
        )
        reader = csv.DictReader(
            io.StringIO(path.read_text("utf-8-sig"), newline=""),
            delimiter=";",
            strict=True,
        )
        require(
            reader.fieldnames in [FIELDS[kind].split(), CSV[kind].split()],
            "Сверьте заголовки с шаблоном / Бағандарды үлгімен салыстырыңыз",
        )
        m["rows"] = list(reader)
        for i, row in enumerate(m["rows"], 2):
            require(
                None not in row and None not in row.values(),
                f"Число полей, строка / Өріс саны, жол {i}",
            )
            if "nominated" in row:
                require(row["nominated"] in ("yes", "no"), f"{i} nominated = yes/no")
                row["nominated"] = row["nominated"] == "yes"
            elif kind == "candidates":
                row.update(status="unknown", campaign="", nominated=False)
    require(
        m["rows"],
        "Нет записей. Проверьте формат и заголовки. / Жазба жоқ. Пішім мен тақырыптарды тексеріңіз.",
    )
    _row_keys(m)
    return m


def _json(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf8")


def digest(m):
    tracked = (
        "source",
        "edition",
        "rows",
        "pair",
        "lang",
        "sha256",
        "start",
        "end",
        "url",
        "publisher",
    )
    return hashlib.sha256(_json({k: m.get(k) for k in tracked})).hexdigest()


def _date(s):
    try:
        return date.fromisoformat(s).isoformat() == s
    except (ValueError, TypeError):
        return False


def _text(s):
    return isinstance(s, str) and not BAD.search(s)


def _required(s):
    return _text(s) and bool(s.strip())


def validate(d, old=None):
    require(
        type(d["offset"]) is int and -720 <= d["offset"] <= 840,
        "Смещение в минутах / Уақыт белдеуін минутпен көрсетіңіз",
    )
    require(isinstance(d["materials"], list), "Материалы / Материалдар")
    require("demo_date" not in d or _date(d["demo_date"]), "Дата демо / Демо күні")
    require(
        all(
            _text(d.get(k, ""))
            for k in [
                "city",
                "number",
                "district",
                "election",
                "district_kk",
                "election_kk",
                "city_kk",
                "campaign",
            ]
        )
        and all(k in d for k in ("city", "number", "district", "election"))
        and (not d["number"] or re.fullmatch("[0-9]+", d["number"])),
        "Проверьте настройки / Баптауларды тексеріңіз",
    )
    mats = {}
    for m in d["materials"]:
        k = m["type"]
        require(
            k in FIELDS and type(m["enabled"]) is bool,
            "Некорректный тип или статус / Түрін немесе күйін тексеріңіз",
        )
        m.setdefault("lang", "ru")
        m.setdefault("pair", m["id"])
        require(
            m["lang"] in ("ru", "kk")
            and _required(m["pair"])
            and _required(m["id"])
            and m["id"] not in mats
            and _required(m["source"]),
            "Проверьте id, пару, язык и источник / Код, жұп, тіл және дереккөзді тексеріңіз",
        )
        mats[m["id"]] = m
        require(_date(m["edition"]), "Дата редакции / Редакция күні YYYY-MM-DD")
        for key in ("start", "end"):
            if m[key]:
                require(_date(m[key]), "Период / Мерзім YYYY-MM-DD")
            elif k == "candidates":
                raise ValueError(
                    "Нужны обе даты кампании / Науқанның екі күнін де енгізіңіз"
                )
            else:
                require(m[key] == "", "Период / Мерзім")
        require(
            not m["end"] or m["start"] <= m["end"],
            "Обратный период / Күндер реті дұрыс емес",
        )
        require(isinstance(m["rows"], list) and m["rows"], "Нет записей / Жазба жоқ")
        _row_keys(m)
        keys, seen, bodies = set(), set(), set()
        current = ""
        line = 0
        for i, r in enumerate(m["rows"], 1):
            err = f"{m['id']}, запись / жазба {i}."
            require(_required(r["key"]) and r["key"] not in keys, err + " key")
            keys.add(r["key"])
            fields = FIELDS[k].split()
            for f in fields:
                require(_text(r.get(f)), err + " " + f)
                if f not in [
                    "info",
                    "chapter",
                    "title",
                    "point",
                    "sub",
                    "note",
                    "text",
                ]:
                    require(r[f].strip(), err + " " + f)
            extra = (
                {"stamp", "review"}
                if k == "faq"
                else (
                    {"campaign", "status", "nominated"} if k == "candidates" else set()
                )
            )
            require(
                set(r) <= set(fields) | {"key"} | extra,
                err + " Лишние поля / Артық өріс",
            )
            if k == "candidates":
                # Записям старой схемы нельзя автоматически приписывать статус.
                r.setdefault("campaign", "")
                r.setdefault("status", "unknown")
                r.setdefault("nominated", False)
                require(
                    r["status"] in ("nominated", "registered", "unknown")
                    and type(r["nominated"]) is bool
                    and (r["status"] != "nominated" or r["nominated"])
                    and (r["status"] == "unknown" or _required(r["campaign"])),
                    err + " status/campaign",
                )
                ck = tuple(
                    r[x].strip().casefold()
                    for x in ("campaign", "election", "district", "name")
                )
                require(ck not in seen, err + " Дубль / Қайталанған")
                seen.add(ck)
            if k == "stations":
                key = (r["city"].strip().casefold(), r["number"])
                require(
                    key not in seen and re.fullmatch("[0-9]+", r["number"]),
                    err + " Номер или дубль / Нөмір не қайталанған жазба",
                )
                seen.add(key)
            if k == "law":
                require(
                    r["note"] in ("", "1")
                    and re.fullmatch("[0-9]+", r["line"])
                    and int(r["line"]) > line
                    and re.fullmatch(r"\d+(-\d+)*", r["article"])
                    and all(
                        not r[f] or re.fullmatch(r"\d+(-\d+)*", r[f])
                        for f in ("point", "sub")
                    ),
                    err + " Нумерация / Нөмірлеу",
                )
                line = int(r["line"])
                if not r["text"]:
                    require(
                        r["article"] not in seen,
                        err + " Повтор статьи / Бап қайталанған",
                    )
                    current = r["article"]
                    seen.add(current)
                else:
                    require(r["article"] == current, err + " Статья / Бап")
                    if not r["note"]:
                        bodies.add(current)
        if k == "law":
            require(bodies and bodies <= seen, "Проверьте статьи / Баптарды тексеріңіз")
    stamps = {m["id"]: digest(m) for m in mats.values() if m["type"] == "law"}
    for m in mats.values():
        if m["type"] != "faq":
            continue
        for r in m["rows"]:
            ref = mats.get(r["ref"])
            require(
                ref and ref["type"] == "law" and ref["lang"] == m["lang"],
                "FAQ требует id документа на том же языке / Бір тілдегі құжаттың коды қажет",
            )
            require(
                len(
                    {
                        x.strip().casefold()
                        for x in r["questions"].split("|")
                        if x.strip()
                    }
                )
                >= 2,
                "Нужны две формулировки через | / Екі нұсқаны | арқылы жазыңыз",
            )
            stamp = stamps[r["ref"]]
            if r.get("stamp", stamp) != stamp or r["edition"] != ref["edition"]:
                r["review"] = True
            elif not r.get("review"):
                require(
                    any(
                        a["article"] == r["article"]
                        and (not r["point"] or a["point"] == r["point"])
                        and a["text"]
                        and not a["note"]
                        for a in ref["rows"]
                    ),
                    "Не найден пункт FAQ / FAQ тармағы табылмады",
                )
                r["stamp"] = stamp
    return d


def pair_report(d):
    """Структурные расхождения. Смысл фраз подтверждает сотрудник."""
    pairs = {}
    errors = []
    for m in d["materials"]:
        if not m["enabled"]:
            continue
        pair = pairs.setdefault(m["pair"], {})
        if m["lang"] in pair:
            errors.append(f"{m['pair']} · {m['lang']} × 2")
        pair[m["lang"]] = m
    for code, pair in pairs.items():
        if len(pair) != 2:
            errors.append(f"{code} · {'kk' if 'ru' in pair else 'ru'} —")
            continue
        ru, kk = pair["ru"], pair["kk"]
        if any(ru[f] != kk[f] for f in ("type", "edition", "start", "end")):
            errors.append(f"{code} · type/edition/start/end")
            continue

        def comparable(m):
            # Условные номера групп сохраняют различие между округами и
            # населёнными пунктами без предположений о переводе названий.
            labels = {}

            def group(field, value):
                normalized = value.strip().casefold()
                key = field, normalized
                label = labels.setdefault(key, len(labels))
                return label, tuple(re.findall(r"\d+", normalized))

            fields = {
                "law": ["article", "point", "sub"],
                "stations": ["number"],
                "faq": ["article", "point", "edition"],
                "candidates": ["campaign", "status", "nominated"],
            }[m["type"]]
            result = []
            scope = {"stations": ("city",), "candidates": ("election", "district")}
            context = scope.get(m["type"], ())
            for field in context:
                configured = d.get(field + ("_kk" if m["lang"] == "kk" else ""), "")
                if configured:
                    result.append((field, group(field, configured)))
            for r in m["rows"]:
                if r.get("note") or r.get("review"):
                    continue
                row = tuple(r[f] for f in ["key"] + fields)
                row += tuple(group(field, r[field]) for field in context)
                if m["type"] == "stations":
                    row += (tuple(re.findall(r"\d+", r["address"])),)
                if m["type"] == "faq":
                    target = next(
                        (t for t in d["materials"] if t["id"] == r["ref"]), None
                    )
                    row += (target["pair"] if target else None,)
                result.append(row)
            return result

        if comparable(ru) != comparable(kk):
            errors.append(f"{code} · RU ≠ KK")
    return errors


def _upgrade_snapshot(value):
    """Старый штамп переносим лишь при точном совпадении с исходником.

    Это сохраняет границы записей FTS у неизменившегося документа v1.
    """
    legacy = {
        m["id"]: hashlib.sha256(
            json.dumps([m["source"], m["edition"], m["rows"]], sort_keys=True).encode()
        ).hexdigest()
        for m in value["materials"]
        if m["type"] == "law" and "lang" not in m
    }
    for item in value["materials"]:
        if item["type"] == "faq":
            for row in item["rows"]:
                if "stamp" in row and legacy.get(row["ref"]) == row["stamp"]:
                    del row["stamp"]
    return validate(value)


def campaign_issue(d):
    """A working roster needs one explicit campaign, even before filtering by status."""
    campaigns = set()
    for m in d["materials"]:
        if m["enabled"] and m["type"] == "candidates":
            if m["end"] and m["edition"] > m["end"]:
                return "Редакция позже окончания кампании / Редакция күні науқан аяқталғаннан кейін"
            campaigns.update(r["campaign"] for r in m["rows"])
    if campaigns and (not _required(d.get("campaign")) or d["campaign"] not in campaigns):
        return "Укажите код кампании из включённого списка / Қосулы тізімдегі науқан кодын енгізіңіз"
    return ""


def check_work(d, *, existing=False):
    validate(d)
    require(
        "demo_date" not in d
        and not any(m.get("synthetic") for m in d["materials"])
        and not any(
            r.get("campaign") == "training-2026"
            for m in d["materials"]
            for r in m["rows"]
        ),
        "Демонстрационные данные / Оқу деректері",
    )
    errors = pair_report(d)
    require(not errors, "Сверьте пары / Жұптарды тексеріңіз. " + ", ".join(errors))
    for m in d["materials"]:
        if not m["enabled"]:
            continue
        require(
            m.get("approved") is not False and not m.get("partial"),
            "Непроверенный фрагмент / Тексерілмеген үзінді",
        )
        if m["type"] == "candidates":
            require(
                all(r["status"] != "unknown" for r in m["rows"]),
                "Проверьте статус кандидатов / Кандидаттардың мәртебесін тексеріңіз",
            )
    # Older snapshots remain editable. Index.answer independently excludes
    # unselected campaigns and future editions, including on a language switch.
    if not existing:
        issue = campaign_issue(d)
        require(not issue, issue)
    return d


def active(m, today):
    return (
        m["enabled"]
        and m["start"] <= today
        and (not m["end"] or today <= m["end"])
        and (m["type"] != "candidates" or m["edition"] <= today)
    )


def empty():
    return {
        "offset": 300,
        "city": "",
        "city_kk": "",
        "number": "",
        "election": "",
        "district": "",
        "election_kk": "",
        "district_kk": "",
        "campaign": "",
        "materials": [],
    }


def demo(root):
    d = dict(
        empty(),
        election="Учебные выборы",
        district="Север",
        campaign="training-2026",
        election_kk="Оқу сайлауы",
        district_kk="Солтүстік",
        demo_date="2026-06-01",
    )
    names = {
        "law": ("Учебная памятка", "Оқу жадынамасы"),
        "faq": ("Учебные ответы", "Оқу жауаптары"),
        "stations": ("Учебный справочник участков", "Учаскелердің оқу анықтамалығы"),
        "candidates": ("Учебный список кандидатов", "Кандидаттардың оқу тізімі"),
    }
    for lang in ("ru", "kk"):
        for k in FIELDS:
            stem = k + (".kk" if lang == "kk" else "")
            m = read(root / "demo" / (stem + (".txt" if k == "law" else ".csv")), k)
            m.update(
                source=names[k][lang == "kk"],
                edition="2026-01-01",
                received="2026-12-16",
                publisher="Samgai",
                synthetic=True,
            )
            if k == "candidates":
                m.update(start="2026-01-01", end="2030-12-31")
            d["materials"].append(m)
    # Сохраняем совместимость с инструментами, ожидающими RU FAQ первым и закон последним.
    d["materials"].append(d["materials"].pop(3))
    return validate(d)


def _signature(data, vectors):
    return hashlib.sha256(data.encode() + b"\0" + (vectors or b"")).hexdigest()


def _fingerprint(c, v):
    h = hashlib.sha256()
    for pos, words in c.execute(
        "select pos,words from idx where version=? order by pos", (v,)
    ):
        h.update(_json([pos, words]))
    return h.hexdigest()


class Store:
    """Новая версия вместе с FTS и векторами становится видимой одним коммитом."""

    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as c, c:
            c.execute("BEGIN IMMEDIATE")
            version = c.execute("pragma user_version").fetchone()[0]
            require(version <= 2, "Обновите приложение / Қолданбаны жаңартыңыз")
            c.execute(
                "CREATE TABLE IF NOT EXISTS versions(id INTEGER PRIMARY KEY,data TEXT,vectors BLOB)"
            )
            c.execute("CREATE TABLE IF NOT EXISTS current(id INTEGER)")
            c.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS idx USING fts5(words, version UNINDEXED, pos UNINDEXED)"
            )
            c.execute(
                "CREATE TABLE IF NOT EXISTS hashes(id INTEGER PRIMARY KEY, snapshot TEXT, fts TEXT)"
            )
            if version < 2:
                for v, data, vec in c.execute("select id,data,vectors from versions"):
                    c.execute(
                        "insert or replace into hashes values(?,?,?)",
                        (v, _signature(data, vec), _fingerprint(c, v)),
                    )
                c.execute("pragma user_version=2")

    @staticmethod
    def _load(c, previous, verify):
        row = c.execute(
            "select id,data,vectors from versions where id "
            + ("<" if previous else "=")
            + " (select id from current) order by id desc limit 1"
        ).fetchone()
        if not row:
            require(
                previous or not c.execute("select 1 from versions limit 1").fetchone(),
                "Потеряна активная версия / Белсенді нұсқа жоғалған",
            )
            return 0, empty(), None
        v, data, vec = row
        expected = c.execute(
            "select snapshot,fts from hashes where id=?", (v,)
        ).fetchone()
        require(
            expected and expected[0] == _signature(data, vec),
            "Снимок повреждён / Нұсқа бүлінген",
        )
        if verify:
            require(
                expected[1] == _fingerprint(c, v),
                "Повреждён индекс FTS5 / FTS5 индексі бүлінген",
            )
            c.execute("insert into idx(idx) values('integrity-check')")
        return v, _upgrade_snapshot(json.loads(data)), vec

    def load(self, previous=False):
        with closing(sqlite3.connect(self.path)) as c, c:
            c.execute("BEGIN IMMEDIATE")
            return self._load(c, previous, True)

    def publish(self, d, words, vectors):
        validate(d)
        data = _json(d).decode()
        with closing(sqlite3.connect(self.path)) as c, c:
            c.execute("BEGIN IMMEDIATE")
            v = c.execute(
                "insert into versions(data,vectors) values(?,?)", (data, vectors)
            ).lastrowid
            c.executemany(
                "insert into idx values(?,?,?)",
                ((s, v, i) for i, s in enumerate(words)),
            )
            c.execute(
                "insert into hashes values(?,?,?)",
                (v, _signature(data, vectors), _fingerprint(c, v)),
            )
            c.execute("insert into idx(idx) values('integrity-check')")
            c.execute("delete from current")
            c.execute("insert into current values(?)", (v,))
        return v

    def repair(self, build_words):
        """Восстанавливаем весь индекс из снимков, только если их хеши прежние."""
        with closing(sqlite3.connect(self.path)) as c, c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("drop table idx")
            c.execute(
                "CREATE VIRTUAL TABLE idx USING fts5(words, version UNINDEXED, pos UNINDEXED)"
            )
            for v, data, vec in c.execute("select id,data,vectors from versions"):
                expected = c.execute(
                    "select snapshot from hashes where id=?", (v,)
                ).fetchone()
                require(
                    expected and expected[0] == _signature(data, vec),
                    "Снимок повреждён / Нұсқа бүлінген",
                )
                words = build_words(_upgrade_snapshot(json.loads(data)))
                c.executemany(
                    "insert into idx values(?,?,?)",
                    ((s, v, i) for i, s in enumerate(words)),
                )
                c.execute("update hashes set fts=? where id=?", (_fingerprint(c, v), v))
            c.execute("insert into idx(idx) values('integrity-check')")

    def find(self, v, terms):
        if not terms:
            return set()
        with closing(sqlite3.connect(self.path)) as c, c:
            return {
                r[0]
                for r in c.execute(
                    "select pos from idx where idx match ? and version=?",
                    (
                        " OR ".join(
                            '"' + w.replace('"', '""') + '"*' for w in sorted(terms)
                        ),
                        v,
                    ),
                )
            }


def _publisher(home, create):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    path = Path(home) / "publisher.ed25519"
    if create and not path.exists():
        key = Ed25519PrivateKey.generate()
        with os.fdopen(
            os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
        ) as f:
            f.write(key.private_bytes_raw())
    return Ed25519PrivateKey.from_private_bytes(path.read_bytes())


def export_bundle(path, mode, d, home):
    """Отпечаток открытого ключа сотрудник передаёт по отдельному каналу."""
    key = _publisher(home, True)
    raw = key.public_key().public_bytes_raw()
    obj = {"mode": mode, "format": "Samgai-2", "data": validate(d), "key": raw.hex()}
    obj["signature"] = key.sign(_json(obj)).hex()
    data = _json(obj)
    require(len(data) <= BUNDLE_LIMIT, "Слишком большой пакет / Пакет тым үлкен")
    path = Path(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(data)
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return hashlib.sha256(raw).hexdigest()


def import_bundle(path, mode, home, trusted=""):
    """Не устанавливаем доверие из содержимого самого обновления."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    path = Path(path)
    require(0 < path.stat().st_size <= BUNDLE_LIMIT, "Размер пакета / Пакеттің өлшемі")
    try:
        obj = json.loads(path.read_bytes())
        require(
            set(obj) == {"format", "mode", "data", "key", "signature"}
            and obj["format"] == "Samgai-2"
            and obj["mode"] == mode,
            "Другой режим или формат / Режим немесе пішім сәйкес емес",
        )
        raw = bytes.fromhex(obj["key"])
        if not trusted and (Path(home) / "publisher.ed25519").is_file():
            local = _publisher(home, False).public_key().public_bytes_raw()
            trusted = hashlib.sha256(local).hexdigest()
        require(
            re.fullmatch("[a-fA-F0-9]{64}", trusted.strip())
            and secrets.compare_digest(
                hashlib.sha256(raw).hexdigest(), trusted.strip().lower()
            ),
            "Сверьте отпечаток издателя / Баспагердің кілт таңбасын салыстырыңыз",
        )
        sig = bytes.fromhex(obj.pop("signature"))
        Ed25519PublicKey.from_public_bytes(raw).verify(sig, _json(obj))
        return validate(obj["data"])
    except (
        InvalidSignature,
        KeyError,
        TypeError,
        AttributeError,
        UnicodeError,
        json.JSONDecodeError,
    ) as ex:
        raise ValueError(
            "Неверная подпись или структура / Қолтаңба немесе құрылым қате"
        ) from ex
