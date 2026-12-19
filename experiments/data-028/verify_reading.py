"""Offline reference check for the active F2/F6/F7 reading in both languages.

No application profiles or real questions. Only the temporary copy is enabled.
"""

import argparse
import hashlib
import json
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
F2 = "повтори"
F6 = "назови источник"
F7 = "прочитай полностью"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(text):
    return sha(" ".join(text.split()).encode())


def load(p):
    return json.loads(p.read_bytes())


def require(condition, msg):
    if not condition:
        raise ValueError(msg)


def expected(m):
    # Independently construct the operative text from the original imported
    # lines, with no editorial notes, rather than trusting Answer.full.
    by_article = defaultdict(list)
    by_point = defaultdict(list)
    source = m["original"].splitlines()
    for row in m["rows"]:
        if row["note"]:
            continue
        line = int(row["line"])
        if row["text"]:
            require(source[line - 1].strip() == row["text"], (m["lang"], line))
        by_article[row["article"]].append(row)
        if row["point"] and row["text"]:
            by_point[(row["article"], row["point"])].append(row)
    return by_article, by_point


def verify_full(d, m, num, rows):
    ru = m["lang"] == "ru"
    title = rows[0]["title"]
    header = (f"Статья {num}. " if ru else f"{num}-бап. ") + title
    expected_text = "\n".join([header] + [r["text"] for r in rows if r["text"]])
    require(
        d.lang == m["lang"] and d.last.article and d.last.full == expected_text,
        (d.lang, num, "all rows"),
    )
    returned = d.respond(F2)
    require(
        d.action == "repeat" and digest(returned) == digest(expected_text),
        (d.lang, num, "F2"),
    )
    first = d.respond(F6)
    require(d.source == first and d.action == "read_source", (d.lang, num, "F6"))
    require(
        m["edition"] in first and m["source"] in first and rows[0]["chapter"] in first,
        (d.lang, num, "source"),
    )
    locator = f"статья {num} полностью, строки " if ru else f"{num}-бап толық, "
    require(
        locator in first and "пункт" not in first and "тармақ" not in first,
        (d.lang, num, "locator"),
    )
    rendered = first.split(locator)[-1]
    if not ru:
        require(rendered.endswith("-жолдар"), (d.lang, num, "line label"))
        rendered = rendered.removesuffix("-жолдар")
    lines = []
    for span in rendered.split(", "):
        nums = list(map(int, span.split("–")))
        require(
            len(nums) in (1, 2) and 1 <= nums[0] <= nums[-1] <= int(rows[-1]["line"]),
            span,
        )
        lines.extend(range(nums[0], nums[-1] + 1))
    require(lines == [int(r["line"]) for r in rows], (d.lang, num, "line numbers"))
    return {
        "text_sha256": sha(expected_text.encode()),
        "source_sha256": sha(first.encode()),
        "lines": lines,
    }


def run(args):
    sys.path[:0] = list(map(str, (args.kit, args.source, ROOT)))
    import engine
    import materials
    import ru
    import session
    import voice_worker
    from scripts.legal_subpoints_check import query

    legal = load(args.legal)
    require(
        legal["isolated_index"]
        and not legal["published"]
        and not legal["unexpected_results"],
        "reference baseline",
    )
    require(
        legal["manifest_sha256"]
        == sha((ROOT / "data/review/manifest.json").read_bytes()),
        "review manifest",
    )
    require(
        legal["script_sha256"]
        == sha((ROOT / "scripts/legal_subpoints_check.py").read_bytes()),
        "reference script",
    )
    modules = {}
    for module in (engine, materials, ru, session, voice_worker):
        p = Path(module.__file__).resolve()
        runtime = module in (session, voice_worker)
        require(
            p.parent == (args.source if runtime else args.kit),
            ("unexpected module", p.name),
        )
        h = sha(p.read_bytes())
        if not runtime:
            require(h == legal["module_sha256"][p.name], p.name)
        modules[p.name] = h
    pinned = ROOT / "incoming/review/law.pending.json"
    draft = materials.validate(load(pinned))
    by_lang = {}
    for m in draft["materials"]:
        require(not m["approved"] and not m["enabled"], "expected unpublished draft")
        require(
            m["sha256"] == legal["languages"][m["lang"]]["pdf_sha256"],
            (m["lang"], "source PDF"),
        )
        by_lang[m["lang"]] = m
        m.update(approved=True, enabled=True)
    require(
        set(by_lang) == {"ru", "kk"} and not materials.pair_report(draft),
        "bilingual pairing",
    )
    data = {lang: expected(m) for lang, m in by_lang.items()}
    report = {
        "version": "0.2.8",
        "scope": "isolated text dialogue, published=false, no microphone, TTS or LLM",
        "module_sha256": modules,
        "verification_script_sha256": sha(Path(__file__).read_bytes()),
        "legal_protocol_sha256": sha(args.legal.read_bytes()),
        "draft_sha256": sha(pinned.read_bytes()),
        "languages": {},
    }
    with tempfile.TemporaryDirectory(dir=args.output.parent) as temp:
        ix = engine.Index(materials.Store(Path(temp) / "rehearsal.sqlite"), new=draft)
        for lang, other in (("ru", "kk"), ("kk", "ru")):
            laws, points = data[lang]
            m = by_lang[lang]
            out = report["languages"][lang] = {
                "articles": {},
                "all_points_after_point": {},
                "point_count": 0,
                "embedded_refusals": 0,
                "subpoint_count": 0,
                "refusals": 0,
            }
            for num, rows in laws.items():
                d = session.Dialogue(ix)
                d.lang = lang
                text = d.respond(query(lang, num, "", ""))
                require(
                    d.last.args == (num, "", "")
                    and digest(text) == digest(d.last.full),
                    (lang, num, "article"),
                )
                out["articles"][num] = verify_full(d, m, num, rows)
            for (num, point), rows in points.items():
                d = session.Dialogue(ix)
                d.lang = lang
                text = d.respond(query(lang, num, point, ""))
                if (num, point) == ("133", "2"):
                    # The independent PDF check locates the condition and opening
                    # quotation on pp. 130–131 (RU) and 126–127 (KK). This is
                    # point 2 within a quotation, not a point of article 133.
                    lines = (1664, 1665, 1670) if lang == "ru" else (1663, 1664, 1669)
                    condition, opening, embedded = lines
                    original = m["original"].splitlines()
                    require(
                        int(rows[0]["line"]) == embedded
                        and "113-1" in original[condition - 1]
                        and "2025" in original[condition - 1]
                        and original[opening - 1].strip().startswith(("«1.", '"1.', "“1."))
                        and original[embedded - 1].strip().startswith("2."),
                        (lang, num, point, "quoted boundaries"),
                    )
                    require(
                        text and d.action == "refuse" and d.last.kind == "refuse"
                        and not d.source and not d.last.full and not d.last.keys,
                        (lang, num, point, "no isolated quote"),
                    )
                    d.respond(F6)
                    require(not d.source, (lang, "no false point citation"))
                    d.respond(query(lang, num, "", ""))
                    require(
                        verify_full(d, m, num, laws[num]) == out["articles"][num]
                        and all(i in out["articles"][num]["lines"] for i in lines),
                        (lang, "complete quoted context"),
                    )
                    out["embedded_refusals"] += 1
                    continue
                require(
                    d.last.args == (num, point, "")
                    and digest(text) == digest("\n".join(r["text"] for r in rows)),
                    (lang, num, point, "point"),
                )
                source = d.respond(F6)
                mark = (
                    f"статья {num}, пункт {point},"
                    if lang == "ru"
                    else f"{num}-бап, {point}-тармақ,"
                )
                line = rows[0]["line"]
                require(
                    d.source == source
                    and mark in source
                    and source.endswith(
                        "строка " + line if lang == "ru" else line + "-жол"
                    ),
                    (lang, num, point, "point F6"),
                )
                out["point_count"] += 1
                # Every standalone point should be a valid entry to its article.
                ask_all = (
                    "Прочитайте всю статью со всеми пунктами."
                    if lang == "ru"
                    else "Бапты барлық тармағымен бірге толық оқыңыз."
                )
                expanded = d.respond(ask_all)
                require(
                    d.action == "full" and d.whole
                    and digest(expanded) == digest(d.last.full)
                    and verify_full(d, m, num, laws[num]) == out["articles"][num],
                    (lang, num, point, "all points"),
                )
                d.switch(other)
                require(
                    d.whole and d.action == "switch",
                    (lang, num, point, "all points switch"),
                )
                verify_full(d, by_lang[other], num, data[other][0][num])
                out["all_points_after_point"].setdefault(num, []).append(point)
            for key, info in legal["languages"][lang]["references"].items():
                num, p, s = key.split(".")
                d = session.Dialogue(ix)
                d.lang = lang
                text = d.respond(query(lang, num, p, s))
                if info["status"] != "exact":
                    require(
                        info["status"] in ("duplicate_refused", "same_group_refused")
                        and not d.source
                        and not d.last.full,
                        (lang, key, "refused"),
                    )
                    d.respond(F6)
                    require(not d.source, (lang, key, "stale source"))
                    out["refusals"] += 1
                    continue
                require(
                    d.action == "search_law"
                    and sha(d.last.text.encode()) == info["text_sha256"]
                    and digest(text) == digest(d.last.text),
                    (lang, key, "partial"),
                )
                require(
                    sha(d.respond(F6).encode()) == info["source_sha256"],
                    (lang, key, "partial F6"),
                )
                require(
                    digest(d.respond(F7)) == digest(d.last.full)
                    and d.action == "full"
                    and d.whole,
                    (lang, key, "F7"),
                )
                require(
                    verify_full(d, m, num, laws[num]) == out["articles"][num],
                    (lang, key, "scope"),
                )
                d.switch(other)
                require(d.whole and d.action == "switch", (lang, key, "switch"))
                verify_full(d, by_lang[other], num, data[other][0][num])
                out["subpoint_count"] += 1
            result = (
                len(out["articles"]),
                out["point_count"],
                out["embedded_refusals"],
                out["subpoint_count"],
                out["refusals"],
                len(out["all_points_after_point"]),
                sum(map(len, out["all_points_after_point"].values())),
            )
            require(result == (136, 498, 1, 347, 20, 113, 498), (lang, result))
            print("Reading", lang, result, flush=True)
    report["status"] = "PASS"
    args.output.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf8"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--legal", required=True, type=Path)
    parser.add_argument("--source", default=ROOT, type=Path)
    parser.add_argument("--kit", default=ROOT / "dist/release/data", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output = args.output.resolve()
    args.kit = args.kit.resolve()
    args.source = args.source.resolve()
    require(
        args.output.is_relative_to(HERE) and not args.output.exists(),
        "Use a fresh result path in this rehearsal directory",
    )

    def offline(event, _):
        if event.startswith(("socket.", "urllib.Request", "http.client.connect")):
            raise PermissionError("network disabled")

    sys.addaudithook(offline)
    run(args)
