"""Isolated acceptance checks for a proposed editorial segmentation, not an approval."""

import json
import re
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

from scope import reading

HERE = Path(__file__).resolve().parent
PIN = "a8139968b23f8bdb74a335f0e872f75476a6afd1ec17ac394ba90877ce3791b9"


def require(value, reason):
    if not value:
        raise ValueError(reason)


def raw_plan():
    raw = (HERE / "review-plan.json").read_bytes()
    require(sha256(raw).hexdigest() == PIN, "Plan changed")
    return raw


def prepare(draft):
    import copy

    plan = raw_plan()
    reading.Trial(draft, plan, PIN)

    # Both the plan and the database have to be bound before reading.
    def invalid(db, data, digest):
        try:
            reading.Trial(db, data, digest)
        except ValueError:
            return
        raise AssertionError("Invalid trial was accepted")

    invalid(draft, plan + b" ", PIN)
    for lang in ("ru", "kk"):
        for change in ("drop_item", "cross_point", "suffix"):
            x = json.loads(plan)
            first = x["languages"][lang]["lists"][0]
            if change == "drop_item":
                first["items"].pop()
            elif change == "cross_point":
                first["lead"] = [30]
            else:
                first["suffix_offset"] = 0
            raw = json.dumps(x).encode()
            invalid(draft, raw, sha256(raw).hexdigest())
        for field in ("rows", "original", "sha256", "edition", "enabled"):
            db = copy.deepcopy(draft)
            m = next(x for x in db["materials"] if x["lang"] == lang)
            if field == "rows":
                m[field][5]["text"] += "!"
            elif field == "enabled":
                m[field] = False
            elif field == "original":
                m[field] = m[field].replace("1.", "1!", 1)
            else:
                m[field] += "!"
            invalid(db, plan, PIN)
    return {
        "proposal_sha256": PIN,
        "review": "pending_staff_review",
        "attached_to_in_memory_index_only": True,
        "rejected_modified_inputs": 17,
        "prototype_sha256": sha256(Path(reading.__file__).read_bytes()).hexdigest(),
        "checker_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
    }


def expected(m, r):
    """Independent line expectations for the four specific PDF regions.

    Line offsets are local to this fixed exercise. No such numbers appear in
    the application or in the scope reader.
    """
    kk = m["lang"] == "kk"
    a, p, s = r["article"], r["point"], r["sub"]
    n = int(r["line"])
    delta = {"19": 2, "20-1": 2, "104": 1, "133": -1}[a] if kk else 0
    heading = n - delta
    suffix_line, suffix = None, ""
    end = heading
    tail = []
    if (a, p) == ("19", "6"):
        if heading <= 233:
            lead = [231]
            if kk and heading != 233:
                suffix_line = 235
                suffix = "өз мiндеттерiнен босатылады."
        else:
            lead = [234]
            if kk and heading != 241:
                suffix_line = 243
                suffix = "өз міндеттерінен босатылады."
    elif (a, p) == ("20-1", "1-1"):
        if heading <= 293:
            lead = [289, 290, 291]
            tail = [294]
        else:
            lead = [295]
            tail = [299]
    elif (a, p) == ("104", "3-1"):
        lead = [1186] if heading <= 1191 else [1192]
        tail = [1197]
    elif (a, p) == ("133", ""):
        if heading <= 1599:
            lead = [1597]
        elif heading <= 1653:
            lead = [1603]
            end = {1604: 1612, 1613: 1623, 1624: 1637, 1638: 1652, 1653: 1663}[heading]
            if kk and end != 1663:
                suffix_line = 1662
                suffix = "қолданысы тоқтатыла тұрсын."
        else:
            lead = [1664, 1665]
            tail = [1669]
    else:
        raise ValueError((a, p, s))
    numbers = [i + delta for i in lead + list(range(heading, end + 1)) + tail]
    original = m["original"].splitlines()
    texts = [original[i - 1] for i in numbers]
    if suffix_line:
        require(
            original[suffix_line - 1].endswith(suffix), "Missing common sentence ending"
        )
        texts[numbers.index(end + delta)] += " […] " + suffix
    return numbers, "\n".join(texts), suffix_line


def choice(lang, i):
    return (
        ["первый вариант", "второй вариант", "третий вариант"]
        if lang == "ru"
        else ["бірінші нұсқа", "екінші нұсқа", "үшінші нұсқа"]
    )[i - 1]


def check(idx, m, excluded, api, session, control):
    lang = m["lang"]
    other = "kk" if lang == "ru" else "ru"
    translated = next(x for x in idx.d["materials"] if x["lang"] == other)
    translated_rows = {x["key"]: x for x in translated["rows"]}
    byline = {int(r["line"]): r for r in m["rows"]}
    idx.readings = None
    baseline = api.evaluate(control, m, excluded, {})
    require(
        baseline["counts"]
        == {"exact": 347, "duplicate_refused": 11, "same_group_refused": 9},
        "Guard baseline",
    )
    idx.readings = reading.Trial(idx.d, raw_plan(), PIN)
    group = defaultdict(list)
    for r in m["rows"]:
        if r["text"] and not r["note"] and api.SUB.match(r["text"]):
            group[api.ref(r)].append(r)
    results = {}
    counts = Counter()
    switch_before = 0
    switch_after = 0
    row_sources = 0
    refused = 0
    for key, heads in group.items():
        request = api.query(lang, *key)
        label = ".".join(key)
        base = baseline["references"][label]
        answer = idx.answer(request, lang=lang)
        if base["status"] == "exact":
            require(
                answer.kind == "law"
                and answer.args == key
                and api.sha(answer.text.encode()) == base["text_sha256"]
                and api.sha(answer.source.encode()) == base["source_sha256"]
                and answer.keys
                == tuple(byline[n]["key"] for n in base["expected_lines"]),
                label,
            )
            counts["original_exact"] += 1
            continue
        records = []
        if len(heads) > 1:
            require(
                answer.kind == "passage?"
                and not (answer.keys or answer.full or answer.source)
                and answer.args == key
                and len(answer.offer[-1]) == len(heads),
                label,
            )
            counts["clarified"] += 1
            for wrong in (
                ["не второй вариант", "первый вариант и третий", "четвёртый вариант"]
                if lang == "ru"
                else [
                    "екінші нұсқа емес",
                    "бірінші нұсқа және екінші",
                    "төртінші нұсқа",
                ]
            ):
                d = session.Dialogue(idx)
                d.lang = lang
                d.respond(request)
                d.respond(wrong)
                require(not d.last.source and d.action == "refuse", wrong)
                refused += 1
            d = session.Dialogue(idx)
            d.lang = lang
            d.respond(request)
            d.switch(other)
            require(d.last.kind == "passage?" and d.last.offer == answer.offer, label)
            d.respond(choice(other, len(heads)))
            require(
                d.last.chosen == heads[-1]["key"], "Translation rebound to another list"
            )
            switch_before += 1
        else:
            require(answer.kind == "law", label)
            counts["new_unique"] += 1
        for i, head in enumerate(heads, 1):
            d = session.Dialogue(idx)
            d.lang = lang
            d.respond(request)
            if len(heads) > 1:
                require(d.action == "clarify" and not d.last.source, label)
                d.respond(choice(lang, i))
            selected = d.last
            numbers, text, suffix = expected(m, head)
            require(
                d.action == "search_law"
                and selected.args == key
                and selected.chosen == head["key"],
                label,
            )
            require(
                selected.keys == tuple(byline[n]["key"] for n in numbers),
                label + " sibling/omission",
            )
            require(selected.text == text, label + " quote")
            require(
                selected.source.startswith(m["source"])
                and m["edition"] in selected.source
                and head["chapter"] in selected.source
                and all(str(n) in selected.source for n in numbers)
                and (not suffix or str(suffix) in selected.source),
                label + " source",
            )
            require(d.respond("назови источник") == selected.source, label + " F6")
            require(d.respond("повтори").split() == text.split(), label + " F2")
            d.switch(other)
            translated_head = translated_rows[head["key"]]
            _, translation, _ = expected(translated, translated_head)
            require(
                d.last.keys == selected.keys
                and d.last.chosen == head["key"]
                and d.last.text == translation,
                label + " translation",
            )
            require(
                d.respond("назови источник") == d.last.source
                and translated_head["line"] in d.last.source,
                label + " source after switch",
            )
            d.switch(lang)
            require(d.last.text == text, label + " roundtrip")
            references = session._article_parts(d.last, False)
            require(len(references) == len(d.parts), label + " segmented reading")
            for position, (stable_key, citation) in enumerate(references):
                row = next(byline[n] for n in numbers if byline[n]["key"] == stable_key)
                require(
                    row["line"] in citation and row["chapter"] in citation,
                    label + " segment citation",
                )
                if position == 1:
                    spoken = d.respond("следующий")
                    require(
                        spoken == d.parts[position]
                        and d.respond("назови источник") == citation,
                        label + " navigation F6",
                    )
                row_sources += 1
            require(
                d.respond("прочитай полностью").split() == selected.full.split(),
                label + " F7",
            )
            require(
                d.respond("назови источник") == selected.article.source,
                label + " complete citation",
            )
            switch_after += 1
            records.append(
                {
                    "position": i,
                    "target_line": int(head["line"]),
                    "lines": numbers,
                    "suffix_line": suffix,
                    "key": selected.chosen,
                    "text_sha256": api.sha(text.encode()),
                    "citation_sha256": api.sha(selected.source.encode()),
                }
            )
        results[label] = records
    require(
        counts == Counter(original_exact=347, new_unique=9, clarified=11), "Coverage"
    )
    require(switch_before == 11 and switch_after == 33, "Dialogue count")
    bad = [
        key
        for key in excluded
        if not api.refused(idx.answer(api.query(lang, *key), lang=lang))
    ]
    # With a pending choice, reject a stale mapping or a changed partner language.
    query = api.query(lang, "19", "6", "1")
    for field in ("edition", "end", "approved", "rows"):
        d = session.Dialogue(idx)
        d.lang = lang
        d.respond(query)
        if field == "rows":
            target = translated["rows"][5]
            name = "text"
        else:
            target = translated
            name = field
        old = target.get(name)
        target[name] = False if name == "approved" else "2001-01-01"
        try:
            d.respond(choice(lang, 1))
            require(d.action == "refuse" and not d.last.source, "Stale prior")
        finally:
            if old is None:
                del target[name]
            else:
                target[name] = old
    idx.readings = None
    return {
        "counts": dict(counts),
        "distinct_references": len(group),
        "numbered_occurrences": sum(map(len, group.values())),
        "new_occurrence_checks": switch_after,
        "switch_before_choice": switch_before,
        "F2_F6_switch_F7_F6_roundtrips": switch_after,
        "segment_citations_checked": row_sources,
        "invalid_choices_refused": refused,
        "stale_partner_refused": 4,
        "exclusions": len(excluded),
        "bad_exclusions": bad,
        "trial_results": results,
    }


def pdf_anchors(path, material):
    """A second PDF extraction path verifies every list boundary and heading.

    Old Әділет links can move their anchor after the colon in plain extraction.
    Those cases are reported separately from verbatim matches.
    """
    from pypdf import PdfReader

    lang = material["lang"]
    pages = {
        "ru": {"19": (18, 18), "20-1": (22, 24), "104": (95, 97), "133": (125, 131)},
        "kk": {"19": (19, 20), "20-1": (24, 25), "104": (93, 95), "133": (121, 127)},
    }[lang]
    plan = json.loads(raw_plan())["languages"][lang]["lists"]
    pdf = PdfReader(path, strict=True)
    text = material["original"].splitlines()
    audit = {}
    for a, (first, last) in pages.items():
        blocks = [v for v in plan if v["article"] == a]
        heads = [item[0] for v in blocks for item in v["items"]]
        intros = [line for v in blocks for line in v["lead"]]
        all_lines = sorted(
            {
                line
                for v in blocks
                for piece in [v["lead"], *v["items"], v["after"]]
                for line in piece
            }
        )
        plain = "".join(
            "".join(pdf.pages[i - 1].extract_text().split())
            for i in range(first, last + 1)
        )
        layout = "".join(
            "".join(
                pdf.pages[i - 1]
                .extract_text(
                    extraction_mode="layout", layout_mode_space_vertically=False
                )
                .split()
            )
            for i in range(first, last + 1)
        )
        cursor = 0
        for n in all_lines:
            exact = "".join(text[n - 1].split())
            pos = layout.find(exact, cursor)
            require(pos >= cursor, (lang, a, n, "layout order"))
            cursor = pos + len(exact)
        cursor = 0
        cases = {}
        for n in sorted(heads + intros):
            exact = "".join(text[n - 1].split())
            variant = exact
            method = "plain_verbatim"
            if plain.find(variant, cursor) < 0:
                if a == "133" and n in heads and exact.endswith(":"):
                    variant = re.sub(r"^(\d+\)(?:в)?)(.+):$", r"\1:\2", exact)
                    method = "plain_colon_moved_before_link"
                elif a == "133" and lang == "ru" and "2025" in exact:
                    variant = exact.replace(
                        "пунктов1и2статьи113-1", "истатьи113-1пунктов12"
                    )
                    method = "plain_link_order_changed"
                else:
                    raise ValueError((lang, a, n, "Unexpected plain order"))
            pos = plain.find(variant, cursor)
            require(pos >= cursor, (lang, a, n, "plain order"))
            cursor = pos + len(variant)
            cases[str(n)] = method
        audit[a] = {
            "pages": [first, last],
            "lead_lines": intros,
            "heading_lines": heads,
            "plain_check": cases,
            "all_selected_lines_layout_in_order": all_lines,
        }
    return audit
