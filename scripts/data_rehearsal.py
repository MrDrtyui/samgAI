"""Replay a signed demo update and compare two pinned PDF excerpts offline."""

import argparse
import hashlib
import json
import runpy
import shutil
import sys
import tempfile
from contextlib import chdir
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build/offline-update-review"


def require(ok, name):
    if not ok:
        raise ValueError(name)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load(path):
    return json.loads(path.read_bytes())


def cli(script, *args):
    before = sys.argv, sys.path[:]
    sys.argv = [script, *args]
    try:
        runpy.run_path(script, run_name="__main__")
    except SystemExit as exc:
        require(exc.code in (0, None), sys.argv)
    finally:
        sys.argv, sys.path = before


def check_quotes(pinned, draft, manifest):
    from pypdf import PdfReader

    # Plain text from the actual PDF pages, independently of the importer's
    # layout parser. Compare every character between the heading and point 2.
    samples = {}
    for item in draft["materials"]:
        lang = item["lang"]
        source = next(r for r in manifest["items"] if r["id"] == "Z950002464_." + lang)
        pdf = PdfReader(pinned / source["file"], strict=True)
        pages = (52,) if lang == "ru" else (52, 53)
        plain = " ".join(
            " ".join(pdf.pages[i - 1].extract_text().split()) for i in pages
        )
        title = {
            "ru": "Статья 42. Проведение голосования",
            "kk": "42-бап. Дауыс берудi өткiзу",
        }[lang]
        start = plain.index(title) + len(title)
        stop = plain.index(" 2. ", start)
        rows = [
            r
            for r in item["rows"]
            if r["article"] == "42" and r["point"] == "1" and not r["note"]
        ]
        imported = "\n".join(r["text"] for r in rows)
        require(
            plain[start:stop].strip() == " ".join(imported.split()), "PDF quote " + lang
        )
        require(
            [r["sub"] for r in rows] == ["", "1", "2", "3", "4", "5"], "subparagraphs"
        )
        require(
            sha(imported.encode()) == manifest["article_42_1"][lang]["sha256"],
            "answer hash",
        )
        samples[lang] = {
            "pages": pages,
            "chars": len(imported),
            "lines": [r["line"] for r in rows],
            "sha256": sha(imported.encode()),
        }
    require(set(samples) == {"ru", "kk"}, "languages")
    return samples


def originals(source):
    manifest = load(Path("review/manifest.json"))
    path = Path("incoming/fixed")
    pinned = path / "pinned"
    pinned.mkdir(parents=True)
    for row in manifest["items"]:
        name = row["file"]
        require(Path(name).name == name and name.endswith(".pdf"), "PDF name")
        pdf = source / name
        require(sha(pdf.read_bytes()) == row["sha256"], name)
        shutil.copyfile(pdf, pinned / name)
    cli("scripts/get_law.py", "--snapshot", "review/manifest.json", "--out", str(path))
    for stage in ("new", "unchanged"):
        if stage == "unchanged":
            cli("scripts/get_law.py", "--local", str(pinned), "--out", str(path))
        summary = load(path / "last-run.json")
        require(set(summary) == {"Z950002464_", "G26PA00002B"}, "source list")
        for status in summary.values():
            require(
                status["status"] == "review"
                and list(status["changes"].values()) == [stage, stage],
                stage,
            )
    cli("review/verify.py", "--directory", str(path))
    draft = load(path / "law.pending.json")
    require(
        all(not m["enabled"] and not m["approved"] for m in draft["materials"]),
        "official status",
    )
    return {"review": summary, "quotes": check_quotes(pinned, draft, manifest)}


def refuses(func, reason):
    try:
        func()
    except ValueError as exc:
        require(reason in str(exc), str(exc))
        return
    raise AssertionError("Expected rejection: " + reason)


def check_service(index):
    # One second across local midnight using the demo offset UTC+05:00.
    last = datetime(2030, 12, 31, 18, 59, 59, tzinfo=UTC)
    expired = datetime(2030, 12, 31, 19, tzinfo=UTC)
    for lang, query, names in [
        ("ru", "Где участок номер 123?", "Зарегистрированные кандидаты"),
        ("kk", "123-учаске қайда?", "Тіркелген кандидаттар"),
    ]:
        ask = index.answer(query, lang=lang, demo=True)
        require(ask.kind == "city:123" and not ask.source, "city clarification")
        address = index.answer("Янтарск", lang=lang, context="123", demo=True)
        require(
            address.kind == "station"
            and address.source
            and all(s in address.text for s in ("Янтарск", "123", "Лунная", "18")),
            "precinct after clarification",
        )
        result = index.answer(names, now=last, lang=lang, demo=True)
        require(
            result.text.splitlines()[1:] == ["Алина Сказочная", "Данияр Облачный"]
            and result.source,
            "last second of campaign",
        )
        result = index.answer(names, now=expired, lang=lang, demo=True)
        require(result.kind == "empty" and not result.source, "expired list")


def transfer(semantic):
    import engine
    import materials as m

    for module in (engine, m):
        require(
            Path(module.__file__).parent == Path.cwd(),
            "not packaged " + module.__name__,
        )
    enc = None
    if semantic:
        # Encoder imports the project's models.sha utility, absent in the
        # standalone PDF kit. Keep that dependency out of the offline PDF test.
        sys.path.append(str(ROOT))
        enc = engine.Encoder(semantic)
    publisher = Path("Издатель")
    receiver = Path("Получатель")
    publisher.mkdir()
    receiver.mkdir()
    for base in (publisher, receiver):
        shutil.copyfile("demo.sqlite", base / "demo.sqlite")
    sender = m.Store(publisher / "demo.sqlite")
    store = m.Store(receiver / "demo.sqlite")
    before = store.load()
    require(before[0] == 1 and before == sender.load(), "shipped demo")
    v1 = publisher / "base-1.json"
    trust = m.export_bundle(v1, "demo", sender.load()[1], publisher)
    require(m.import_bundle(v1, "demo", receiver, trust) == before[1], "backup")
    draft = sender.load()[1]
    for lang, tail in [
        ("ru", "Статья 5. Гардероб\n1. Гардероб находится рядом с лифтом."),
        ("kk", "5-бап. Киім ілетін орын\n1. Киім ілетін орын лифт жанында."),
    ]:
        original = Path("demo") / ("law.txt" if lang == "ru" else "law.kk.txt")
        edited = publisher / f"law.{lang}.txt"
        edited.write_text(
            original.read_text("utf8").rstrip() + "\n" + tail + "\n", "utf8"
        )
        law = m.read(edited, "law")
        old = next(item for item in draft["materials"] if item["id"] == law["id"])
        law.update(source=old["source"], edition="2026-05-31", synthetic=True)
        draft["materials"].remove(old)
        draft["materials"].append(law)
        m.validate(draft)
        require(bool(m.pair_report(draft)) == (lang == "ru"), "pair consistency")
    faq = [
        r for item in draft["materials"] if item["type"] == "faq" for r in item["rows"]
    ]
    require(len(faq) == 6 and all(r["review"] for r in faq), "FAQ review flags")
    require(
        all(item["type"] != "faq" for item, *_ in engine.chunks(draft)),
        "stale FAQ indexed",
    )
    refuses(lambda: m.check_work(draft), "Демонстрационные данные")
    version = engine.Index(sender, enc, draft)
    require(version.v == 2, "new sender revision")
    bundle = publisher / "base-2.json"
    require(
        m.export_bundle(bundle, "demo", version.d, publisher) == trust, "key changed"
    )
    refuses(lambda: m.import_bundle(bundle, "demo", receiver), "отпечаток")
    refuses(lambda: m.import_bundle(bundle, "work", receiver, trust), "режим")
    refuses(
        lambda: m.import_bundle(
            Path("incoming/fixed/law.pending.json"), "work", receiver, trust
        ),
        "формат",
    )
    for field in ("signature", "data"):
        altered = load(bundle)
        if field == "signature":
            sig = bytearray.fromhex(altered["signature"])
            sig[0] ^= 1
            altered["signature"] = sig.hex()
        else:
            altered["data"]["offset"] += 1
        f = receiver / "invalid.json"
        f.write_text(json.dumps(altered), "utf8")
        refuses(lambda f=f: m.import_bundle(f, "demo", receiver, trust), "подпись")
        require(store.load() == before, "rejected update changed receiver")
    copied = receiver / bundle.name
    shutil.copyfile(bundle, copied)
    received = m.import_bundle(copied, "demo", receiver, trust)
    require(store.load() == before and received == draft, "unconfirmed update")
    require(not (receiver / "publisher.ed25519").exists(), "private key on receiver")
    updated = engine.Index(store, enc, received)
    require(updated.v == 2, "installed revision")
    rows = []
    for version in (2, 3):
        ix = engine.Index(m.Store(store.path), enc)
        require(ix.v == version, "reopen changed revision")
        check_service(ix)
        for lang, query, token in [
            ("ru", "статья 5", "Гардероб"),
            ("kk", "5-бап", "Киім"),
        ]:
            answer = ix.answer(query, lang=lang, demo=True)
            require(
                bool(store.find(version, engine.terms(token))) == (version == 2),
                "FTS rollback",
            )
            if version == 2:
                require(
                    token in answer.text and "2026-05-31" in answer.source,
                    "missing new answer",
                )
            else:
                require(not answer.source and token not in answer.text, "stale answer")
        rows.append(
            [version, len(ix.entries), None if ix.vec is None else list(ix.vec.shape)]
        )
        if version == 2:
            previous = store.load(True)
            require(previous == before and store.load()[0] == 2, "rollback draft")
            engine.Index(store, enc, m.validate(previous[1]))
    after = store.load()
    require(after[1] == before[1], "rollback contents")
    if enc:
        require(after[2] == before[2], "rollback vectors")
    return {"versions": rows, "pending_faq": len(faq), "restored": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, default=ROOT / "dist/release")
    parser.add_argument("--originals", type=Path, default=ROOT / "incoming/review")
    parser.add_argument(
        "--semantic", action="store_true", help="Rebuild vectors with local MiniLM"
    )
    args = parser.parse_args()
    release = args.release.resolve()
    source = args.originals.resolve()
    OUT.mkdir(parents=True, exist_ok=True)
    network = []

    def offline(event, _):
        if event.startswith(("socket.", "urllib.Request", "http.client.connect")):
            network.append(event)
            raise PermissionError("Network disabled for rehearsal")

    sys.addaudithook(offline)
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        tempfile.tempdir = tmp
        work = Path(tmp) / "Копия комплекта"
        shutil.copytree(release / "data", work)
        sys.path.insert(0, str(work))
        with chdir(work):
            files = {
                str(p): sha(p.read_bytes())
                for p in sorted(Path().rglob("*"))
                if p.is_file()
            }
            report = originals(source)
            report["demo"] = transfer(
                release / "models/semantic" if args.semantic else None
            )
            require(not network, network)
            require(
                all(sha(Path(p).read_bytes()) == digest for p, digest in files.items()),
                "input changed",
            )
            report.update(
                utc=datetime.now(UTC).isoformat(),
                python=sys.version.split()[0],
                files=files,
                network_events=network,
            )
    result = OUT / ("semantic.json" if args.semantic else "standalone.json")
    result.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", "utf8")
    print("OK", result, sha(result.read_bytes()))


if __name__ == "__main__":
    main()
