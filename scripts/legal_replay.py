"""Offline comparison against the PDFs through the employee import/check handlers.

From the project root: .venv/bin/python -I -B scripts/legal_replay.py
"""

import argparse
import collections
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.dont_write_bytecode = True
sys.path[:0] = [str(ROOT), str(HERE)]
os.environ["SAMGAI_HOME"] = str(HERE / "never-opened")


def no_network(event, args):
    if event.startswith("socket."):
        raise RuntimeError(event)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def key(r):
    return r["article"], r["point"], r["sub"]


def check_unit(a, m, selected, args, source, whole=False):
    text = "\n".join(
        r["text"]
        if r["text"]
        else (
            ("Статья " + r["article"] if m["lang"] == "ru" else r["article"] + "-бап")
            + ". "
            + r["title"]
        )
        for r in selected
    )
    return (
        a.kind == "law"
        and a.pair == m["pair"]
        and a.args == args
        and a.text == text
        and a.keys == tuple(r["key"] for r in selected if r["text"])
        and a.source == source
        and (
            not whole
            or text == a.full
            and tuple(r["key"] for r in selected) == tuple(x[0] for x in a.article.rows)
        )
    )


def closing_quote(path, m):
    from pypdf import PdfReader

    pdf = PdfReader(path, strict=True)
    text = " ".join(" ".join(page.extract_text().split()) for page in pdf.pages[-2:])
    original = m["original"].splitlines()
    kk = m["lang"] == "kk"
    quotation = 1664 if kk else 1665
    quote = text.index(original[quotation - 1])
    date = text.index("2025 жылғы 1 қаңтарға дейін" if kk else "до 1 января 2025 года")
    point = text.index(original[quotation + 4][:60], quote)
    closing = text.index('".', point)
    require(
        date < quote < point < closing and "113-1" in text[date - 100 : quote],
        "PDF nesting",
    )
    return {
        "pages": [len(pdf.pages) - 1, len(pdf.pages)],
        "year": 2025,
        "quoted_article": "113-1",
        "verified": [
            "date_boundary",
            "exact_opening",
            "point_2_prefix",
            "closing_quote",
        ],
    }


def article_citation(m, rows):
    r = rows[0]
    intervals = []
    for row in rows:
        i = int(row["line"])
        if intervals and intervals[-1][-1] + 1 == i:
            intervals[-1].append(i)
        else:
            intervals.append([i])
    lines = ", ".join(
        str(g[0]) if len(g) == 1 else f"{g[0]}–{g[-1]}" for g in intervals
    )
    if m["lang"] == "ru":
        return f"{m['source']}, редакция {m['edition']}, {r['chapter']}, статья {r['article']} полностью, строки {lines}"
    return f"{m['source']}, {m['edition']} жылғы редакция, {r['chapter']}, {r['article']}-бап толық, {lines}-жолдар"


def point_citation(m, r):
    a, p, _ = key(r)
    if m["lang"] == "ru":
        return f"{m['source']}, редакция {m['edition']}, {r['chapter']}, статья {a}, пункт {p}, строка {r['line']}"
    return f"{m['source']}, {m['edition']} жылғы редакция, {r['chapter']}, {a}-бап, {p}-тармақ, {r['line']}-жол"


def all_passages(index, m, api):
    lang = m["lang"]
    original = m["original"].splitlines()
    chapters = [
        i
        for i, s in enumerate(original, 1)
        if re.match(r"^(?:Глава \d|\d+(?:-\d+)?-тарау\b)", s)
    ]
    articles = collections.defaultdict(list)
    points = collections.defaultdict(list)
    expected_excluded_chapter = 965 if lang == "ru" else 966
    require(
        len(chapters) == 18 and expected_excluded_chapter in chapters, "Chapter count"
    )
    require(
        "исключена" in original[expected_excluded_chapter]
        or "алып тасталды" in original[expected_excluded_chapter],
        "Chapter 11",
    )
    for r in m["rows"]:
        line = int(r["line"])
        chapter = original[max(n for n in chapters if n < line) - 1]
        require(chapter == r["chapter"], "Chapter text")
        require(
            r["text"] == original[line - 1]
            if r["text"]
            else original[line - 1].endswith(r["title"]),
            f"{lang} row {line}",
        )
        if r["note"]:
            continue
        articles[r["article"]].append(r)
        if r["point"]:
            points[(r["article"], r["point"])].append(r)
    require(len(articles) == 136 and len(points) == 499, "Unit count")
    require(len({v[0]["chapter"] for v in articles.values()}) == 17, "Active chapters")
    bad_articles = []
    bad_points = []
    for a, rows in articles.items():
        answer = index.answer(api.query(lang, a, "", ""), lang=lang)
        if not check_unit(
            answer, m, rows, (a, "", ""), article_citation(m, rows), True
        ):
            bad_articles.append(a)
    for (a, p), rows in points.items():
        if (a, p) == ("133", "2"):
            continue
        answer = index.answer(api.query(lang, a, p, ""), lang=lang)
        if not check_unit(answer, m, rows, (a, p, ""), point_citation(m, rows[0])):
            bad_points.append([a, p])
    unavailable = [
        i
        for i in range(69, 85)
        if not api.refused(index.answer(api.query(lang, str(i), "", ""), lang=lang))
    ]
    target = index.answer(api.query(lang, "133", "2", ""), lang=lang)
    full = index.answer(api.query(lang, "133", "", ""), lang=lang)
    pointrow = points[("133", "2")][0]
    quote_start = 1665 if lang == "ru" else 1664
    condition = quote_start - 1
    require(
        "2025" in original[condition - 1]
        and original[quote_start - 1].startswith('"1.'),
        "Boundary",
    )
    require(
        original[condition - 1] in full.text and original[quote_start - 1] in full.text,
        "Full text",
    )
    row_source = next(s for k, _, s in full.article.rows if k == pointrow["key"])
    return {
        "all_chapter_headings": len(chapters),
        "chapters_with_live_articles": 17,
        "excluded_chapter_11_line": expected_excluded_chapter,
        "missing_69_to_84_unexpected": unavailable,
        "imported_rows": len(m["rows"]),
        "excluded_note_rows": sum(bool(r["note"]) for r in m["rows"]),
        "retained_headers": sum(not r["text"] for r in m["rows"]),
        "full_article_exact": len(articles) - len(bad_articles),
        "bad_articles": bad_articles,
        "points_exact_except_quoted_133_2": len(points) - 1 - len(bad_points),
        "bad_points": bad_points,
        "hyphenated_article_count": sum("-" in a for a in articles),
        "hyphenated_point_count": sum("-" in p for _, p in points),
        "excluded_chapter_and_notes_omitted": not bad_articles and not unavailable,
        "quote_133_2": {
            "date_condition_line": condition,
            "opening_quote_line": quote_start,
            "point_inside_quote_line": int(pointrow["line"]),
            "request": api.query(lang, "133", "2", ""),
            "isolated_refused": api.refused(target),
            "isolated_source": target.source,
            "full_contains_context": True,
            "full_row_source": row_source,
            "row_false_point": bool(re.search(r"пункт 2|2-тармақ", row_source)),
        },
    }


def import_both(args, app, materials, api):
    import copy

    directory = args.directory
    known = json.loads((ROOT / "data/review/manifest.json").read_bytes())
    pending = json.loads((directory / "law.pending.json").read_bytes())
    draft = materials.empty()
    reports = {}
    messages = []
    ui = app.App.__new__(app.App)
    ui.admin = True
    ui.send = lambda **payload: messages.append(payload)
    for m in pending["materials"]:
        lang = m["lang"]
        source = next(r for r in known["items"] if r["id"] == api.LAW + "." + lang)
        path = api.verify_material(directory, m, source)
        ui.event(
            {
                "op": "import",
                "path": str(path),
                "kind": "law",
                "lang": lang,
                "data": draft,
            }
        )
        draft = messages[-1]["draft"]
        got = draft["materials"][-1]
        require(
            all(
                got[k] == m[k]
                for k in (
                    "rows",
                    "original",
                    "pair",
                    "id",
                    "sha256",
                    "edition",
                    "url",
                    "publisher",
                    "source",
                    "lang",
                )
            ),
            "Employee import differs",
        )
        reports[lang] = {
            "pdf_sha256": sha(path),
            "url": source["url"],
            "pdf_name": source["file"],
            "edition": m["edition"],
            "handler_matches_pending": True,
            "pdf_examples": api.examples(path, m),
            "pdf_quote": closing_quote(path, m),
        }
    ui.event({"op": "check", "data": draft})
    require(not messages[-1]["pairs"], "Pair differences")
    fixture = copy.deepcopy(messages[-1]["draft"])
    return fixture, reports


def all_point_requests(index, m, session, api):
    """Test explicit collective scope through Dialogue, including its rendered reply."""
    lang = m["lang"]
    ru = lang == "ru"
    articles = collections.defaultdict(list)
    numbered = set()
    original = m["original"].splitlines()
    for r in m["rows"]:
        if r["note"]:
            continue
        a = r["article"]
        articles[a].append(r)
        # Article 133 contains an embedded, date-limited quotation. No
        # separately retrievable point belongs to its outer numbering.
        if a != "133" and re.match(r"^\d+(?:-\d+)*\.\s", original[int(r["line"]) - 1]):
            numbered.add(a)
    unnumbered = set(articles) - numbered - {"133"}
    require(
        len(numbered) == 113 and len(unnumbered) == 22 and "133" in articles,
        (lang, "collective scope counts"),
    )
    template = (
        "Прочитайте статью {} со всеми пунктами."
        if ru
        else "{}-бапты барлық тармағымен бірге оқыңыз."
    )
    f6 = "Назови источник." if ru else "Дереккөзді атаңыз."
    f2 = "Повтори." if ru else "Қайтала."
    checked = {}
    refused = []
    bad = []
    for a in sorted(numbered | {"133"}):
        rows = articles[a]
        d = session.Dialogue(index)
        d.lang = lang
        response = d.respond(template.format(a))
        citation = article_citation(m, rows)
        if not (
            d.action == "search_law"
            and check_unit(d.last, m, rows, (a, "", ""), citation, True)
            and response.split() == d.last.text.split()
            and d.respond(f6) == citation == d.source
            and d.action == "read_source"
            and d.respond(f2).split() == response.split()
            and d.action == "repeat"
            and d.source == citation
        ):
            bad.append(a)
            continue
        checked[a] = {
            "scope": "whole_with_nested_quote" if a == "133" else "whole_numbered",
            "text_sha256": hashlib.sha256(d.last.text.encode()).hexdigest(),
            "source_sha256": hashlib.sha256(citation.encode()).hexdigest(),
        }
    negatives = {
        a: template.format(a)
        for a in sorted(unnumbered | {str(i) for i in range(69, 85)})
    }
    negatives.update(
        {
            "two_articles": "Прочитайте статью 42 и статью 43 со всеми пунктами.",
            "exception": "Прочитайте статью 42 со всеми пунктами, кроме пункта 1.",
            "extra_point": "Прочитайте статью 42 со всеми пунктами и пунктом 999.",
        }
        if ru
        else {
            "two_articles": "42-бапты және 43-бапты барлық тармағымен бірге оқыңыз.",
            "exception": "42-бапты 1-тармақтан басқа барлық тармағымен бірге оқыңыз.",
            "extra_point": "42-бапты барлық тармағымен бірге және 999-тармақты оқыңыз.",
        }
    )
    require(len(negatives) == 41, (lang, "negative count"))
    for label, question in negatives.items():
        d = session.Dialogue(index)
        d.lang = lang
        d.respond(api.query(lang, "42", "1", ""))
        require(d.last.args == ("42", "1", "") and d.source, (lang, "prime"))
        if not (
            d.respond(question)
            and d.action == "refuse"
            and api.refused(d.last)
            and not d.source
            and d.respond(f6)
            and d.action == "read_source"
            and not d.source
        ):
            bad.append(label)
            continue
        refused.append(label)
    return {
        "all_points": {
            "question": template,
            "f6": f6,
            "f2": f2,
            "numbered_articles": sorted(numbered),
            "without_numbered_points": sorted(unnumbered),
            "complete": checked,
            "negative_queries": negatives,
            "refused_after_42_1": refused,
        },
        "bad_all_points": bad,
    }


def run(args):
    import app
    import engine
    import legal_subpoints_check as api
    import materials
    import ru
    import session
    import voice_worker

    sys.addaudithook(no_network)
    require(Path(engine.__file__).resolve().parent == ROOT, "Unexpected engine")
    require(Path(session.__file__).resolve().parent == ROOT, "Unexpected session")
    require(
        Path(voice_worker.__file__).resolve().parent == ROOT, "Unexpected voice worker"
    )
    draft, reports = import_both(args, app, materials, api)
    require(
        [m["lang"] for m in draft["materials"]] == ["ru", "kk"]
        and set(reports) == {"ru", "kk"},
        "Incomplete bilingual import",
    )
    output = {
        "variant": "0.2.8",
        "script_sha256": sha(Path(__file__)),
        "temporary_index": True,
        "app_events": ["import", "import", "check"],
        "gui": False,
        "models": False,
        "approved_originals": False,
        "deployed": False,
        "network": False,
        "module_sha256": {
            Path(m.__file__).name: sha(Path(m.__file__))
            for m in (app, materials, engine, session, api, ru, voice_worker)
        },
        "pending_sha256": sha(args.directory / "law.pending.json"),
        "manifest_sha256": sha(ROOT / "data/review/manifest.json"),
        "languages": reports,
    }
    excluded = set().union(*(api.exclusions(m) for m in draft["materials"]))
    with tempfile.TemporaryDirectory() as temp:
        idx = engine.Index(materials.Store(Path(temp) / "temp.sqlite"), new=draft)
        for m in draft["materials"]:
            lang = m["lang"]
            result = reports[lang]
            result.update(all_passages(idx, m, api))
            result.update(all_point_requests(idx, m, session, api))
            result.update(api.evaluate(idx, m, excluded, result["pdf_examples"]))
            result["bad_exclusions"] = [
                k for k, v in result["exclusion_tests"].items() if not v["refused"]
            ]
            print(
                lang,
                result["full_article_exact"],
                result["points_exact_except_quoted_133_2"],
                result["counts"],
                result["quote_133_2"]["isolated_refused"],
                "all points incl. 133",
                len(result["all_points"]["complete"]),
                "refused",
                len(result["all_points"]["refused_after_42_1"]),
                flush=True,
            )
    output["errors"] = []
    baseline = None
    if getattr(args, "baseline", None):
        baseline = json.loads(args.baseline.read_bytes())
        require(
            baseline["variant"] == "0.2.7"
            and not baseline["errors"]
            and set(baseline["languages"]) == {"ru", "kk"}
            and baseline["pending_sha256"] == output["pending_sha256"]
            and baseline["manifest_sha256"] == output["manifest_sha256"],
            "Wrong reference baseline",
        )
        output["baseline_sha256"] = sha(args.baseline)
    for lang, record in reports.items():
        if baseline is not None:
            old = baseline["languages"][lang]
            changes = sorted(name for name in old if old[name] != record.get(name))
            if changes:
                output["errors"].append([lang, "baseline mismatch", changes])
        if len(record["exclusion_tests"]) != 81 or len(record["references"]) != 367:
            output["errors"].append([lang, "reference or exclusion count"])
        for f in (
            "bad_articles",
            "bad_points",
            "bad_exclusions",
            "bad_all_points",
            "missing_69_to_84_unexpected",
        ):
            if record[f]:
                output["errors"].append([lang, f, record[f]])
        if (
            record["quote_133_2"]["row_false_point"]
            or not record["quote_133_2"]["isolated_refused"]
        ):
            output["errors"].append([lang, "quote_133_2"])
        if record["counts"] != {
            "exact": 347,
            "duplicate_refused": 11,
            "same_group_refused": 9,
        }:
            output["errors"].append([lang, "counts"])
    file = args.output
    file.write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n", "utf8")
    print(file.name, sha(file), output["errors"])
    return int(bool(output["errors"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=ROOT / "incoming/review")
    parser.add_argument(
        "--baseline",
        type=Path,
        help="Compare every existing language field with the pinned 0.2.7 result",
    )
    parser.add_argument(
        "--output", type=Path, default=ROOT / "evidence/legal-replay-028.json"
    )
    raise SystemExit(run(parser.parse_args()))
