"""Оценка сырого выбора инструмента. Здесь нет БД, правил управления и синтеза."""

import argparse
import hashlib
import json
import math
import statistics
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE.parent))
import router


def digest(p):
    h = hashlib.sha256()
    with p.open("rb") as file:
        for b in iter(lambda: file.read(1048576), b""):
            h.update(b)
    return h.hexdigest()


def tool(turn):
    action = turn["expected_action"]
    source = turn["source"]
    # Верификатор отвергает отсутствующие записи уже ПОСЛЕ вызова поиска.
    if action in ("refuse", "clarify"):
        if source.startswith("demo/stations"):
            return "find_precinct"
        if source.startswith("demo/law"):
            return "search_law"
        if source.startswith("demo/candidates") or source == "policy:require-election":
            return "list_candidates"
        if source == "policy:no-history":
            return "read_source"
    return action if action in router.TOOLS.values() else None


def run(model, samples):
    rows = []
    for sample in samples:
        topic = ""
        for i, t in enumerate(sample["turns"]):
            expected = tool(t)
            row = {
                "id": sample["id"],
                "i": i,
                "language": t["lang"],
                "target": expected,
                "action": t["expected_action"],
                "topic": topic,
            }
            rows.append(row)
            if expected is None:
                row["status"] = "external_control"
                continue
            start = time.perf_counter()
            a = model.route(t["input"], t["lang"], topic)
            row.update(
                actual=a.name,
                score=a.confidence,
                ms=round((time.perf_counter() - start) * 1000, 3),
                status="PASS" if a.name == expected else "FAIL",
            )
            topic = a.name
    return rows


def report(rows):
    subset = [r for r in rows if "actual" in r]
    warm = sorted(r["ms"] for r in subset if not r.get("cold"))
    return {
        "n": len(subset),
        "correct": sum(r["status"] == "PASS" for r in subset),
        "external": len(rows) - len(subset),
        "warm_n": len(warm),
        "warm_median_ms": statistics.median(warm) if warm else None,
        "warm_p95_ms": warm[math.ceil(0.95 * len(warm)) - 1] if warm else None,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--splits",
        nargs="+",
        default=["train", "dev"],
        choices=["train", "dev", "test"],
    )
    p.add_argument(
        "--output", default=BASE.parent / "build/router-repeat.json", type=Path
    )
    p.add_argument(
        "--prompt", choices=("baseline", "json", "current"), default="current"
    )
    args = p.parse_args()
    if args.prompt != "current":
        ref = json.loads((BASE / f"router-{args.prompt}.json").read_bytes())["config"]
        # Версия подсказки и допустимые токены берутся из протокола A/B.
        router.PREFIX = ref["prefix"]
        router.SUFFIX = ref["suffix"]
        router.TOOLS = ref["tools"]
    args.output.parent.mkdir(exist_ok=True, parents=True)
    folder = BASE.parent / "models"
    model = router.Router(folder, timeout=90)
    results = {
        "config": router.config(),
        "code_sha256": digest(Path(router.__file__)),
        "model_sha256": digest(folder / "llm/qwen3-4b.gguf"),
        "splits": {},
    }
    try:
        for split in args.splits:
            src = BASE / f"{split}.jsonl"
            samples = [json.loads(s) for s in src.read_text("utf-8").splitlines()]
            cold = model.calls == 0
            rows = run(model, samples)
            if cold:
                next(r for r in rows if "ms" in r)["cold"] = True
            summary = {
                l: report([r for r in rows if r["language"] == l]) for l in ("ru", "kk")
            }
            results["splits"][split] = {
                "sha256": digest(src),
                "summary": summary,
                "rows": rows,
            }
            print(split, summary, flush=True)
    finally:
        model.close()
    args.output.write_text(
        json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
