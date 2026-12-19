"""Подготовительный ПК. Получение и сверка источников без права публикации.

При первом запуске пишем лишь отчёт на проверку. На последующих сравниваем
с предыдущим успешно проверенным снимком. Скрипт не импортируется приложением.
"""

import argparse
import hashlib
import json
import re
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from materials import MAX, empty, pair_report, read, require, validate

ADILET = "https://old.adilet.zan.kz"
LAW = "Z950002464_"
STATIONS = "G26PA00002B"
ARCHIVE_PATH = {
    "z950002464_.12-07-2026.rus.pdf": "104",
    "z950002464_.12-07-2026.kaz.pdf": "904",
    "g26pa00002b.19-10-2026.rus.pdf": "776",
    "g26pa00002b.19-10-2026.kaz.pdf": "232",
}
ALLOWED = {
    "old.adilet.zan.kz",
    "adilet.zan.kz",
    "www.gov.kz",
    "election.gov.kz",
    "www.election.gov.kz",
}
SUFFIX = {"rus": "ru", "kaz": "kk"}
DOC = re.compile(r"^([A-Za-z0-9_]+)\.(\d\d-\d\d-\d{4})\.(rus|kaz)\.pdf$", re.IGNORECASE)
GOV = "https://www.gov.kz/org/"
CSC = "https://election.gov.kz/rus/informatsiya-o-vyborakh-i-referendumakh-v-rk/2026/informatsiya-o-tekushchey-izbiratelnoy-kampanii-akimov-2026.php?data=pavlodar"
ATTACHMENT = re.compile(
    r"""href=["'](https://www\.gov\.kz/(?:api/v1/public/assets|uploads)/[^"'?#]+\.(?:pdf|docx|xlsx?))["']""",
    re.IGNORECASE,
)


def canonical(url):
    parts = urlsplit(url)
    require(
        parts.scheme == "https" and parts.netloc in ALLOWED,
        "Перенаправление за пределы официального сайта",
    )
    # Ссылка выгрузки ИПС может содержать временный идентификатор и давать 404.
    return re.sub(r";jsessionid=[A-Za-z0-9._-]+", "", url, flags=re.IGNORECASE)


class OfficialOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, canonical(newurl))


def fetch(url):
    opener = build_opener(OfficialOnly)
    with opener.open(
        Request(canonical(url), headers={"User-Agent": "Samgai-review/2"}), timeout=45
    ) as response:
        final = canonical(response.geturl())
        raw = response.read(MAX + 1)
        require(0 < len(raw) <= MAX, "Проверьте размер загрузки")
        return final, raw


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def save_bytes(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        tmp = Path(file.name)
        file.write(raw)
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def dump(path, obj):
    save_bytes(
        path,
        (json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode(),
    )


def load(path, default=None):
    return json.loads(path.read_text("utf8")) if path.exists() else default


def receipt(doc, lang, url, publisher, raw, edition="", city="", campaign=""):
    return {
        "id": f"{doc}.{lang}",
        "lang": lang,
        "publisher": publisher,
        "url": canonical(url),
        "received": datetime.now(UTC).isoformat(timespec="seconds"),
        "edition": edition,
        "start": None,
        "end": None,
        "city": city or None,
        "district": None,
        "campaign": campaign or None,
        "bytes": len(raw),
        "sha256": sha(raw),
        "approved": False,
        "status": "review",
    }


def pdf(doc, code, local):
    if local:
        files = [
            p
            for p in local.glob("*.pdf")
            if (m := DOC.fullmatch(p.name))
            and m[1].upper() == doc
            and m[3].lower() == code
        ]
        require(len(files) == 1, f"Ожидается один PDF {doc} · {code}")
        path = files[0]
        require(0 < path.stat().st_size <= MAX, "Размер PDF")
        final = f"{ADILET}/{code}/docs/{doc}"
        raw = path.read_bytes()
        name = path.name
        if name in ARCHIVE_PATH:
            final = f"{ADILET}/files/pdf/{ARCHIVE_PATH[name]}/{name}"
    else:
        final, raw = fetch(f"{ADILET}/{code}/docs/{doc}/download")
        name = urlsplit(final).path.rsplit("/", 1)[-1]
    match = DOC.fullmatch(name)
    require(
        match
        and match[1].upper() == doc
        and match[3].lower() == code
        and raw.startswith(b"%PDF-"),
        "Проверьте название, язык и формат PDF",
    )
    edition = datetime.strptime(match[2], "%d-%m-%Y").date().isoformat()
    row = receipt(
        doc,
        SUFFIX[code],
        final,
        "ИПС «Әділет» · ИЗПИ Министерства юстиции РК",
        raw,
        edition,
        city="Павлодар" if doc == STATIONS else "",
    )
    row.update(
        file=name,
        origin="local" if local else "download",
        canonical=f"https://adilet.zan.kz/{code}/docs/{doc}",
    )
    return row, raw


def store(out, row, raw):
    path = out / "archive" / row["sha256"] / row["file"]
    if not path.exists() or sha(path.read_bytes()) != row["sha256"]:
        save_bytes(path, raw)
    return path


def outline(m):
    rows = m["rows"]
    heads = [r["article"] for r in rows if not r["text"]]
    return {
        "headers": heads,
        "paragraphs": len(rows),
        "chapters": len({r["chapter"] for r in rows}),
        "active_articles": sum(not r["note"] and not r["text"] for r in rows),
        "active_paragraphs": sum(not r["note"] and bool(r["text"]) for r in rows),
        "excluded": [r["article"] for r in rows if not r["text"] and r["note"]],
        "units": {
            r["key"]: sha((r["text"] or r["title"]).encode())
            for r in rows
            if not r["note"]
        },
    }


def compare(old, new):
    a, b = old.get("units", {}), new.get("units", {})
    return {
        "previous": old.get("sha256"),
        "current": new["sha256"],
        "change": "new"
        if not old
        else "changed"
        if old["sha256"] != new["sha256"]
        else "unchanged",
        "added": sorted(b.keys() - a.keys()),
        "removed": sorted(a.keys() - b.keys()),
        "changed": sorted(k for k in b.keys() & a.keys() if a[k] != b[k]),
    }


def pair(doc, out, local):
    entries = []
    d = empty()
    for code in SUFFIX:
        row, raw = pdf(doc, code, local)
        path = store(out, row, raw)
        if doc == LAW:
            m = read(path, "law")
            require(
                m["lang"] == row["lang"] and m["pair"] == doc,
                "Неверная локаль документа",
            )
            require(
                re.search(
                    "Конституционный закон Республики Казахстан"
                    if code == "rus"
                    else "Конституциялық заң",
                    m["original"],
                    re.IGNORECASE,
                ),
                "Проверьте заголовок закона в PDF",
            )
            d["materials"].append(m)
            row.update(outline(m))
        else:
            from materials import extract

            text = extract(path)
            require(
                re.search("Павлодар", text, re.IGNORECASE),
                "Не найдено название региона",
            )
            stations, repeated = station_addresses(text, code)
            row.update(
                stations=stations,
                repeated=repeated,
                units={n: sha(v.encode()) for n, v in stations.items()},
            )
            require(row["stations"], "Не найдены номера участков")
        entries.append(row)
    require(entries[0]["edition"] == entries[1]["edition"], "Разные редакции RU и KK")
    if d["materials"]:
        validate(d)
        require(not pair_report(d), "Проверьте структуру парных статей")
        for entry in entries:
            require(
                len(entry["headers"]) >= 150
                and {"1", "42", "113-1", "133"} <= set(entry["headers"]),
                "Возможно, документ неполный. Требуется сверка новой редакции",
            )
        # Источники остаются вне опубликованного профиля.
        for item in d["materials"]:
            item.update(enabled=False, approved=False)
        dump(out / "law.pending.json", d)
    else:
        require(
            entries[0]["stations"].keys() == entries[1]["stations"].keys(),
            "Несовпадение номеров участков в версиях",
        )
        # Совпадение номера ещё не подтверждает совпадение учреждений.
        # Расхождение сохраняем в отчёте, обе версии остаются на проверке.
        mismatches = station_mismatches(*(entry["stations"] for entry in entries))
        for entry in entries:
            entry["station_number_conflicts"] = mismatches
    return entries


def station_mismatches(ru, kk):
    return sorted(
        (
            n
            for n in ru.keys() & kk.keys()
            if re.findall(r"\d+", ru[n]) != re.findall(r"\d+", kk[n])
        ),
        key=int,
    )


def station_addresses(text, code):
    # Номер должен относиться именно к следующему адресу, а не встречаться
    # в перечне изменений или среди номеров домов на границе участка.
    if code == "rus":
        header = r"Избирательный участок\s*№\s*(\d+)\s*Местонахождение\s*:"
    else:
        header = r"№\s*(\d+)\s*сайлау учаскесі\s*Орналасқан жері\s*:"
    stations = {}
    repeated = []
    parts = re.split(header, text, flags=re.IGNORECASE)
    for n, body in zip(parts[1::2], parts[2::2], strict=True):
        address = " ".join(body.partition("\n")[0].split())
        require(0 < len(address) < 1000, f"Сверьте участок {n}")
        if n in stations:
            require(stations[n] == address, f"Противоречие в адресе участка {n}")
            repeated.append(n)
        stations[n] = address
    return stations, repeated


def portal_sources():
    for lang in ("ru", "kk"):
        for kind, no in (("districts", "1085049"), ("commissions", "1085472")):
            yield kind, lang, GOV + f"pavlodar-pvl/documents/details/{no}?lang={lang}"
        yield (
            "results-2026-11-29",
            lang,
            GOV + "maslihat-pavlodar-pvl/press/news/details/1339882?lang=" + lang,
        )
    yield "cec-akims-2026", "ru", CSC


def portal(out, kind, lang, url):
    final, raw = fetch(url)
    body = raw.decode("utf-8")
    require(
        re.search("Павлодар", body, re.IGNORECASE),
        "Страница не содержит сведений о Павлодаре",
    )
    row = receipt(
        kind,
        lang,
        final,
        "ЦИК РК" if kind.startswith("cec") else "gov.kz · Павлодар",
        raw,
        city="Павлодар",
        campaign=kind if kind.startswith(("results", "cec")) else "",
    )
    row.update(file=row["id"] + ".html", origin="download", attachments=[])
    store(out, row, raw)
    # HTML не выполняется и в комплект посетителя не входит.
    for href in list(dict.fromkeys(ATTACHMENT.findall(body)))[:4]:
        dest, blob = fetch(href)
        require(
            blob.startswith((b"%PDF-", b"PK\x03\x04", b"\xd0\xcf")),
            "Проверьте вложение",
        )
        asset = {
            "file": sha(blob) + Path(urlsplit(dest).path).suffix,
            "sha256": sha(blob),
            "url": dest,
        }
        store(out, asset, blob)
        row["attachments"].append(asset)
    if kind in {"districts", "commissions"}:
        require(
            row["attachments"],
            "Содержимое вложения недоступно. Сверьте публикацию в браузере",
        )
    return [row]


def snapshot(out, manifest):
    """Восстановление известной редакции. Не подменяет проверку обновлений."""
    known = load(manifest)
    require(
        isinstance(known, dict)
        and known.get("approved") is False
        and isinstance(known.get("items"), list)
        and len(known["items"]) == len(ARCHIVE_PATH)
        and all(isinstance(r, dict) for r in known["items"])
        and {r.get("file") for r in known["items"]} == ARCHIVE_PATH.keys(),
        "Нужен реестр всех четырёх оригиналов",
    )
    local = out / "pinned"
    for row in known["items"]:
        name = row["file"]
        require(
            row.get("url") == f"{ADILET}/files/pdf/{ARCHIVE_PATH[name]}/{name}"
            and re.fullmatch(r"[a-f0-9]{64}", row.get("sha256", "")),
            "Неизвестный источник",
        )
    for row in known["items"]:
        name = row["file"]
        path = local / name
        if (
            path.is_file()
            and path.stat().st_size <= MAX
            and sha(path.read_bytes()) == row["sha256"]
        ):
            continue
        _, raw = fetch(row["url"])
        require(sha(raw) == row["sha256"], "Изменился PDF. Сверьте редакцию")
        save_bytes(path, raw)
    return run(out, local)


def run(out, local=None, only_law=False):
    out.mkdir(exist_ok=True, parents=True)
    jobs = {LAW: lambda: pair(LAW, out, local)}
    if not only_law:
        jobs[STATIONS] = lambda: pair(STATIONS, out, local)
        if not local:
            for kind, lang, url in portal_sources():
                jobs[kind + "." + lang] = lambda k=kind, l=lang, u=url: portal(
                    out, k, l, u
                )
    summary = {}
    for name, get in jobs.items():
        try:
            rows = get()
            path = out / (name + ".json")
            old = {r["id"]: r for r in load(path, [])}
            changes = {r["id"]: compare(old.get(r["id"], {}), r) for r in rows}
            dump(out / (name + ".diff.json"), changes)
            dump(path, rows)
            summary[name] = {
                "status": "review",
                "changes": {k: c["change"] for k, c in changes.items()},
            }
            if name == STATIONS:
                summary[name]["station_number_conflicts"] = rows[0][
                    "station_number_conflicts"
                ]
                summary[name]["repeated"] = {r["lang"]: r["repeated"] for r in rows}
        except (OSError, ValueError, ImportError, HTTPError) as error:
            summary[name] = {"status": "blocked", "reason": canonical_error(error)}
        except Exception as error:  # noqa: BLE001
            # Нестандартный PDF не должен мешать проверке региональных источников.
            summary[name] = {"status": "blocked", "reason": type(error).__name__}
        print(name, summary[name], flush=True)
    dump(out / "last-run.json", summary)
    return int(any(s["status"] == "blocked" for s in summary.values()))


def canonical_error(error):
    return re.sub(r";jsessionid=[A-Za-z0-9._-]+", "", str(error), flags=re.IGNORECASE)[
        :350
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument(
        "--local", type=Path, help="Папка официальных PDF для обработки без сети"
    )
    inputs.add_argument(
        "--snapshot",
        type=Path,
        help="Восстановить исходные PDF из манифеста с проверкой хешей",
    )
    parser.add_argument("--out", type=Path, default=Path("incoming/review"))
    parser.add_argument("--law-only", action="store_true")
    args = parser.parse_args()
    if args.snapshot:
        if args.law_only:
            parser.error("--snapshot сверяет все четыре оригинала")
        try:
            return snapshot(args.out, args.snapshot)
        except (ValueError, OSError, TypeError) as exc:
            reason = canonical_error(exc)
            dump(
                args.out / "last-run.json",
                {"snapshot": {"status": "blocked", "reason": reason}},
            )
            print(reason, file=sys.stderr)
            return 1
    return run(args.out, args.local, args.law_only)


if __name__ == "__main__":
    sys.exit(main())
