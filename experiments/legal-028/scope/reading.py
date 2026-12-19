"""Isolated prototype. A review plan selects source spans, never replacement text.

Only a caller with an explicit local plan fingerprint can opt into this experiment.
No profile, automatic approval, code for saving, or network path is provided.
"""

import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256


def require(value, reason):
    if not value:
        raise ValueError(reason)


def digest(obj):
    return sha256(
        json.dumps(
            obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


@dataclass(frozen=True)
class Passage:
    lead: tuple
    item: tuple
    after: tuple
    suffix: tuple | None

    @property
    def identity(self):
        return tuple(
            tuple(r["key"] for r in chunk)
            for chunk in (self.lead, self.item, self.after)
        )


def marker(r):
    m = re.match(r"^(\d+(?:[-–‑]\d+)*)\)(?!\d)", r["text"])
    if not m:
        return ""
    value = re.sub("[-–‑]", "-", m[1])
    require(value == r["sub"], "Marker differs from record")
    return value


def compile_language(m, source):
    require(
        m["sha256"] == source["pdf_sha256"]
        and sha256(m["original"].encode()).hexdigest() == source["original_sha256"]
        and digest(m["rows"]) == source["rows_sha256"],
        "Source changed",
    )
    original = m["original"].splitlines()
    rows = {int(r["line"]): r for r in m["rows"] if r["text"] and not r["note"]}
    for n, row in rows.items():
        require(
            original[n - 1].strip() == row["text"],
            "The imported row differs from its original",
        )
    active = Counter(
        (r["article"], r["point"], marker(r)) for r in rows.values() if marker(r)
    )
    repeated = {key[:2] for key, count in active.items() if count > 1}
    expected = {
        n
        for n, r in rows.items()
        if (r["article"], r["point"]) in repeated and marker(r)
    }
    seen = set()
    result = defaultdict(list)
    for block in source["lists"]:
        a, p = block["article"], block["point"]
        require((a, p) in repeated, "Single list override")

        def span(lines, parent=(a, p)):
            require(
                all(
                    type(n) is int
                    and n in rows
                    and (rows[n]["article"], rows[n]["point"]) == parent
                    for n in lines
                ),
                "Invalid parent",
            )
            require(
                not lines or lines == list(range(lines[0], lines[-1] + 1)),
                "Broken span",
            )
            return tuple(rows[n] for n in lines)

        lead = span(block["lead"])
        after = span(block["after"])
        require(
            lead
            and lead[-1]["text"].endswith(":")
            and not any(marker(r) for r in lead + after),
            "Unexpected heading",
        )
        items = [span(item) for item in block["items"]]
        require(items and all(items), "Empty list")
        prev = int(lead[-1]["line"])
        suffix = None
        if "suffix_offset" in block:
            row = items[-1][-1]
            offset = block["suffix_offset"]
            require(
                type(offset) is int
                and 0 < offset < len(row["text"])
                and row["text"][offset - 1].isspace()
                and row["text"][offset].isalpha(),
                "Invalid continuation offset",
            )
            suffix = (row["line"], row["text"][offset:])
        numbers = set()
        for item in items:
            first = int(item[0]["line"])
            require(
                first == prev + 1 and first not in seen,
                "Repeated or unordered occurrence",
            )
            seen.add(first)
            prev = int(item[-1]["line"])
            sub = marker(item[0])
            require(
                sub and sub not in numbers and not any(marker(r) for r in item[1:]),
                "Nested list",
            )
            numbers.add(sub)
            require(
                not after or int(after[0]["line"]) > prev, "Postscript overlaps list"
            )
            result[a, p, sub].append(
                Passage(lead, item, after, suffix if item != items[-1] else None)
            )
    require(set(seen) == expected, "Partial treatment of repeated numbers")
    return {key: tuple(items) for key, items in result.items()}


def stamp(m):
    return digest(
        {
            k: m.get(k)
            for k in (
                "id",
                "lang",
                "source",
                "pair",
                "type",
                "edition",
                "start",
                "end",
                "enabled",
                "approved",
                "partial",
                "sha256",
                "rows",
                "original",
            )
        }
    )


class Trial:
    """Read-only attachment for a two-language test index. Never auto-discovered."""

    def __init__(self, data, raw, fingerprint):
        self.identity = sha256(raw).hexdigest()
        require(fingerprint == self.identity, "Unexpected plan")
        plan = json.loads(raw)
        require(
            plan["schema"] == 1 and plan["status"] == "pending_staff_review",
            "Trial format required",
        )
        self.pair = plan["pair"]
        pair = self.documents(data)
        self.bindings = {}
        self.stamps = {}
        for lang, m in pair.items():
            require(
                m["edition"] == plan["edition"]
                and m["enabled"]
                and m.get("approved", True)
                and not m.get("partial"),
                "Not enabled in this local test",
            )
            self.bindings[lang] = compile_language(m, plan["languages"][lang])
            self.stamps[lang] = stamp(m)
        signatures = [
            {
                k: tuple(x.identity for x in group)
                for k, group in self.bindings[lang].items()
            }
            for lang in ("ru", "kk")
        ]
        require(signatures[0] == signatures[1], "Different record boundaries")
        require(
            all(
                pair["ru"][field] == pair["kk"][field]
                for field in ("edition", "start", "end")
            ),
            "Different dates",
        )

    def documents(self, data):
        docs = [
            m
            for m in data["materials"]
            if m["type"] == "law" and m["pair"] == self.pair
        ]
        require(
            len(docs) == 2 and {m["lang"] for m in docs} == {"ru", "kk"}, "Unpaired law"
        )
        return {m["lang"]: m for m in docs}

    def resolve(self, data, m, ref):
        if m["pair"] != self.pair:
            return None
        options = self.bindings[m["lang"]].get(ref)
        if not options:
            return None
        try:
            current = self.documents(data)
            if any(
                stamp(source) != self.stamps[lang] for lang, source in current.items()
            ):
                return ()
        except (KeyError, ValueError, TypeError):
            return ()
        return options
