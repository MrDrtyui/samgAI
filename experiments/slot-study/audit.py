"""Reconstruct the admissions from the archived tokens and recorded engine evidence.
Standard library only. Does not rerun the engine or require source and model files.
"""

import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

BASE = Path(__file__).resolve().parent


def read(name):
    return json.loads((BASE / name).read_bytes())


def sha(name):
    return hashlib.sha256((BASE / name).read_bytes()).hexdigest()


def check(condition, error):
    if not condition:
        raise ValueError(error)


def recover(record, question, raw, cards, contract):
    lang, label = record["lang"], record["positive"]
    expected = ".".join((question["id"], lang, "yes" if label else "no"))
    check(
        record["id"] == expected
        and record["pair"] == question["id"] + "." + lang
        and record["family"] == question["family"],
        "identity",
    )
    number = cards[question["card"]].get("number")
    numeric = record["numbers"] == ([number] if number else [])
    check(numeric == record["numeric"], "number")
    have = record["engine"]["sourced"]
    check(type(have) is bool, "missing engine evidence")
    action = (
        raw["action"]["letter"] == ("B" if number else "A")
        and raw["action"]["prob"] >= contract["baseline_threshold"]
    )
    slots = all(
        raw[t]["letter"] == "Y" and raw[t]["prob"] >= contract["threshold"]
        for t in contract["tests"]
    )
    options = {"action": action, "engine": have, "number": numeric, "slots": slots}
    expected = {
        mode: all(options[atom] for atom in mode.split("_"))
        for mode in contract["baselines"]
    }
    check(expected == record["decisions"], record["id"] + " decisions")


def counts(cases, mode):
    pairs = defaultdict(list)
    matrix = Counter()
    for row in cases:
        actual = row["decisions"][mode]
        correct = row["positive"] == actual
        pairs[row["pair"]].append(correct)
        matrix[("t" if correct else "f") + ("p" if actual else "n")] += 1
    check(all(len(pair) == 2 for pair in pairs.values()), "pair incomplete")
    return {
        **{k: matrix[k] for k in ("tp", "tn", "fp", "fn")},
        "pairs": len(pairs),
        "exact_pairs": sum(all(pair) for pair in pairs.values()),
        "fpr": round(matrix["fp"] / (matrix["fp"] + matrix["tn"]), 5),
        "recall": round(matrix["tp"] / (matrix["tp"] + matrix["fn"]), 5),
    }


def audit():
    frozen = read("freeze.json")
    result = read("results.json")
    contract = read("contract.json")
    cards = read("catalog.json")
    check(sha("trace.jsonl") == result["trace_sha256"], "trace digest")
    check(
        sha("freeze.json")
        == result["lock_sha256"]
        == read("checkpoint.json")["freeze_sha256"],
        "lock",
    )
    for p, h in frozen["local"].items():
        check(sha(p) == h, p)
    with (BASE / "pairs.tsv").open(encoding="utf-8") as f:
        pairs = {r["id"]: r for r in csv.DictReader(f, delimiter="\t")}
    ids = {
        f"{pair}.{lang}.{answer}"
        for pair in pairs
        for lang in ("ru", "kk")
        for answer in ("yes", "no")
    }
    votes = defaultdict(dict)
    for line in (BASE / "trace.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if r["event"] != "inference":
            continue
        key, test = r["id"], r["test"]
        allowed = (
            frozen["baseline"]["tools"] if test == "action" else contract["alphabet"]
        )
        check(
            test not in votes[key]
            and len(r["letter"]) == 1
            and r["letter"] in allowed
            and 0 <= r["prob"] <= 1,
            "vote",
        )
        votes[key][test] = r
    check(len(ids) == 96 and set(votes) == ids and result["n"] == 384, "population")
    cases = result["cases"]
    check(len(cases) == len(ids) and {row["id"] for row in cases} == ids, "cases")
    for r in cases:
        key = r["id"]
        check(set(votes[key]) == {"action", *contract["tests"]}, key)
        recover(r, pairs[key.split(".")[0]], votes[key], cards, contract)
    groups = {"both": cases}
    for field in ("lang", "family"):
        for code in {r[field] for r in cases}:
            groups[code] = [r for r in cases if r[field] == code]
    stats = {
        group: {mode: counts(rows, mode) for mode in contract["baselines"]}
        for group, rows in groups.items()
    }
    check(stats == result["metrics"], "score mismatch")
    main = "engine_slots_number"
    passed = stats["both"][main]["fp"] < stats["both"]["engine"]["fp"] and all(
        stats[lang][main]["fp"] == 0
        and stats[lang]["engine"]["tp"] == stats[lang][main]["tp"]
        for lang in ["ru", "kk"]
    )
    check(passed == result["criteria_met"], "criteria")
    print("Verified 384 votes, 96 cases, 48 pairs.", "criteria_met =", passed)
    for mode, score in stats["both"].items():
        print(mode, score)


if __name__ == "__main__":
    audit()
