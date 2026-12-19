"""Verify the original checkpoint. Inference needs explicit --resume."""

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

HOME = Path(__file__).resolve().parent
ROOT = HOME.parents[1]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(value, description):
    if not value:
        raise SystemExit(description)


def verify():
    cp = json.loads((HOME / "checkpoint.json").read_bytes())
    frozen = (HOME / "freeze.json").read_bytes()
    require(sha(frozen) == cp["freeze_sha256"], "freeze mismatch")
    data = json.loads(frozen)
    for base, names in [
        (ROOT, data["source"]),
        (HOME, data["local"]),
        (HOME, cp["auxiliary"]),
    ]:
        for name, expected in names.items():
            require(
                sha((base / name).read_bytes()) == expected, "changed file: " + name
            )
    trace = (HOME / "trace.jsonl").read_bytes()
    require(
        sha(trace[: cp["prefix_bytes"]]) == cp["prefix_sha256"],
        "original trace prefix changed",
    )
    rows = [json.loads(x) for x in trace.splitlines()]
    for event in rows:
        if event["event"] == "run":
            require(event["freeze"] == cp["freeze_sha256"], "run provenance changed")
        if event["event"] == "shared_path":
            require(
                event["wrapper_sha256"] == cp["auxiliary"]["shared.py"]
                and event["gguf_sha256"]
                == data["inference"]["models/llm/qwen3-4b.gguf"],
                "shared GGUF provenance changed",
            )
    completed = [(e["id"], e["test"]) for e in rows if e["event"] == "inference"]
    require(
        len(set(completed)) == len(completed) and len(completed) <= 384, "invalid count"
    )
    print(
        f"Original partial trace verified. Now {len(completed)}/384. No GGUF read by preflight.",
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    verify()
    if args.resume:
        mode = "--check" if (HOME / "results.json").exists() else "--run"
        os.execv(
            sys.executable, [sys.executable, "-I", "-B", str(HOME / "study.py"), mode]
        )
