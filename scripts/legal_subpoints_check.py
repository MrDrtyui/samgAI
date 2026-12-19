"""Replay all numbered subpoints from the pinned bilingual law in a temporary index."""

import argparse
import hashlib
import json
import re
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAW = "Z950002464_"
SUB = re.compile(r"^\d+(?:[-–‑]\d+)*\)")
POINT = re.compile(r"^\d+(?:[-–‑]\d+)*\.")


def require(ok, description):
    if not ok:
        raise ValueError(description)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def ref(row):
    return row["article"], row["point"], row["sub"]


def query(lang, a, p, s):
    if lang == "ru":
        return (
            "статья "
            + a
            + (" пункт " + p if p else "")
            + (" подпункт " + s if s else "")
        )
    if not s:
        return a + "-бап" + ("тың " + p + "-тармағы" if p else "")
    return (
        a + "-баптың " + (p + "-тармағының " if p else "") + s + "-тармақшасын оқыңыз"
    )


def citation(m, row):
    a, p, s = ref(row)
    date, chapter, line = m["edition"], row["chapter"], row["line"]
    if m["lang"] == "ru":
        point = f", пункт {p}" if p else ""
        return f"{m['source']}, редакция {date}, {chapter}, статья {a}{point}, подпункт {s}, строка {line}"
    point = f", {p}-тармақ" if p else ""
    return f"{m['source']}, {date} жылғы редакция, {chapter}, {a}-бап{point}, {s}-тармақша, {line}-жол"


def verify_material(directory, m, source):
    require(
        m["approved"] is False and m["enabled"] is False, "Expected review-only input"
    )
    require(
        m["pair"] == LAW
        and m["source"] == f"Әділет · {LAW}"
        and m["edition"] == source["edition"] == "2026-07-12",
        "Edition",
    )
    pdf = directory / source["file"]
    if not pdf.is_file():
        pdf = directory / "archive" / source["sha256"] / source["file"]
    require(sha(pdf.read_bytes()) == m["sha256"] == source["sha256"], "PDF checksum")
    original = m["original"].splitlines()
    units = {}
    for row in m["rows"]:
        if row["text"]:
            require(row["text"] == original[int(row["line"]) - 1].strip(), row["key"])
        if not row["note"]:
            units[row["key"]] = sha((row["text"] or row["title"]).encode())
    require(
        len(units) == source["unit_count"]
        and sha(json.dumps(units, sort_keys=True).encode()) == source["unit_hash"],
        "Row hashes",
    )
    return pdf


def examples(pdf, m):
    """Use the plain PDF text path, separately from the importer's layout mode."""
    from pypdf import PdfReader

    lang = m["lang"]
    reader = PdfReader(pdf, strict=True)
    samples = {
        "ru": {
            "42.1.3": ([52], [621, 624]),
            "12..2-1": ([7, 8], [90, 93]),
            "19.6.1": ([18], [232, 235]),
            "65.2.3": ([76], [944, 945, 946]),
        },
        "kk": {
            "42.1.3": ([52, 53], [623, 626]),
            "12..2-1": ([9], [92, 95]),
            "19.6.1": ([19, 20], [234, 237]),
            "65.2.3": ([76], [946, 947]),
        },
    }[lang]
    rows = {int(r["line"]): r for r in m["rows"]}
    results = {}
    for key, (pages, lines) in samples.items():
        text = " ".join(
            " ".join(reader.pages[i - 1].extract_text().split()) for i in pages
        )
        fragments = [rows[n]["text"] for n in lines]
        if key == "65.2.3":
            # The PDF's clickable amendment number moves in plain extraction.
            # Check only the transition between 2) and the next numbered item.
            tail = text.split(fragments[0], 1)[1].lstrip()
            marker = "3) исключен" if lang == "ru" else "3. Қазақстан"
            require(tail.startswith(marker), key)
            method = "exclusion_after_2" if lang == "ru" else "point_3_after_2"
        else:
            start = 0
            for part in fragments:
                start = text.index(part, start) + len(part)
            method = "verbatim_in_order"
        results[key] = {"pdf_pages": pages, "import_lines": lines, "check": method}
    return results


def exclusions(m):
    result = {}
    for row in m["rows"]:
        if not row["note"]:
            continue
        if not row["text"] or POINT.match(row["text"]) or SUB.match(row["text"]):
            result[ref(row)] = int(row["line"])
    return result


def refused(answer):
    return (
        answer.kind == "refuse"
        and bool(answer.text.strip())
        and not (
            answer.source or answer.full or answer.keys or answer.args or answer.pair
        )
    )


def evaluate(index, m, excluded, samples):
    lang = m["lang"]
    heads = defaultdict(list)
    articles = defaultdict(list)
    for r in m["rows"]:
        if r["note"] or not r["text"]:
            continue
        articles[r["article"]].append(r)
        if SUB.match(r["text"]):
            heads[ref(r)].append(r)
    repeated = {k[:2] for k, v in heads.items() if len(v) > 1}
    require(
        len(heads) == 367 and not set(heads).intersection(excluded),
        "Unexpected subpoint coverage",
    )
    results = {}
    for key, markers in heads.items():
        a, p, s = key
        parent = articles[a]
        expected = [
            r
            for r in parent
            if (not r["point"] and not r["sub"])
            or (r["point"] == p and r["sub"] in {"", s})
        ]
        request = query(lang, *key)
        answer = index.answer(request, lang=lang)
        example = samples.get(".".join(key))
        result = {"heading_lines": [int(r["line"]) for r in markers]}
        if refused(answer):
            if len(markers) > 1:
                status = "duplicate_refused"
            elif (a, p) in repeated:
                status = "same_group_refused"
            else:
                status = "unexpected_refusal"
        else:
            same = (
                answer.kind == "law"
                and answer.pair == m["pair"]
                and answer.args == key
                and answer.keys == tuple(r["key"] for r in expected)
                and answer.text == "\n".join(r["text"] for r in expected)
                and answer.source == citation(m, markers[0])
            )
            status = "exact" if same and (a, p) not in repeated else "unverified_answer"
            result.update(
                expected_lines=[int(r["line"]) for r in expected],
                text_sha256=sha(answer.text.encode()),
                source_sha256=sha(answer.source.encode()),
            )
        if example:
            example.update(query=request, status=status)
            if status == "exact":
                require(result["expected_lines"] == example["import_lines"], key)
                example["other_subpoints_excluded"] = [
                    int(r["line"])
                    for r in parent
                    if r["point"] == p
                    and r["sub"]
                    and r["sub"] != s
                    and SUB.match(r["text"])
                ]
        result["status"] = status
        results[".".join(key)] = result
    counts = Counter(r["status"] for r in results.values())
    local = exclusions(m)
    probes = {}
    for key in sorted(excluded):
        answer = index.answer(query(lang, *key), lang=lang)
        probes[".".join(key)] = {"line": local.get(key), "refused": refused(answer)}
        if ".".join(key) in samples:
            samples[".".join(key)].update(
                query=query(lang, *key), refused=refused(answer)
            )
    return {
        "numbered_occurrences": sum(map(len, heads.values())),
        "distinct_references": len(results),
        "counts": dict(counts),
        "exact_coverage": counts["exact"] == len(results),
        "explicit_exclusions": dict(
            Counter(
                "subpoint" if s else "point" if p else "article" for _, p, s in local
            )
        ),
        "exclusion_tests": probes,
        "references": results,
    }


def run(args):
    location = args.engine_dir.resolve()
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(location))
    import engine
    import materials
    import ru

    modules = {}
    for mod in (engine, materials, ru):
        path = Path(mod.__file__).resolve()
        require(path.parent == location, "Unexpected module location")
        modules[path.name] = sha(path.read_bytes())
    manifest = ROOT / "data/review/manifest.json"
    known = json.loads(manifest.read_bytes())
    directory = args.directory.resolve()
    draft = materials.validate(
        json.loads((directory / "law.pending.json").read_bytes())
    )
    require([m["lang"] for m in draft["materials"]] == ["ru", "kk"], "Language order")
    report = {
        "schema": 1,
        "isolated_index": True,
        "published": False,
        "input": "synthetic_numbered_text",
        "engine_dir": location.relative_to(ROOT).as_posix()
        if location.is_relative_to(ROOT)
        else "external",
        "module_sha256": modules,
        "manifest_sha256": sha(manifest.read_bytes()),
        "script_sha256": sha(Path(__file__).read_bytes()),
        "languages": {},
    }
    excluded = set()
    for m in draft["materials"]:
        lang = m["lang"]
        source = next(r for r in known["items"] if r["id"] == LAW + "." + lang)
        pdf = verify_material(directory, m, source)
        report["languages"][lang] = {
            "url": source["url"],
            "pdf_sha256": source["sha256"],
            "edition": source["edition"],
            "pdf_examples": examples(pdf, m),
        }
        excluded.update(exclusions(m))
        # Only this in-memory copy is enabled in a temporary test index.
        m.update(enabled=True, approved=True)
    require(not materials.pair_report(draft), "Invalid bilingual pair")
    with tempfile.TemporaryDirectory() as temp:
        ix = engine.Index(materials.Store(Path(temp) / "test.sqlite"), new=draft)
        for m in draft["materials"]:
            record = report["languages"][m["lang"]]
            record.update(evaluate(ix, m, excluded, record["pdf_examples"]))
            print(m["lang"], record["counts"], record["explicit_exclusions"])
    report["unexpected_results"] = sum(
        r["counts"].get("unverified_answer", 0)
        + r["counts"].get("unexpected_refusal", 0)
        + sum(not v["refused"] for v in r["exclusion_tests"].values())
        for r in report["languages"].values()
    )
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine-dir", "--root", type=Path, default=ROOT)
    parser.add_argument("--directory", type=Path, default=ROOT / "incoming/review")
    parser.add_argument(
        "--output", type=Path, default=ROOT / "evidence/legal-subpoints.json"
    )
    parser.add_argument(
        "--require-complete",
        action="store_true",
        help="Fail on any unanswered subpoint, including ambiguous lists",
    )
    opts = parser.parse_args()
    data = run(opts)
    opts.output.parent.mkdir(exist_ok=True, parents=True)
    opts.output.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", "utf8"
    )
    print("SHA-256", sha(opts.output.read_bytes()))
    complete = all(r["exact_coverage"] for r in data["languages"].values())
    raise SystemExit(
        int(
            bool(data["unexpected_results"]) or (opts.require_complete and not complete)
        )
    )
