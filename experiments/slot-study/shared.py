"""Optional macOS runner. Only substitute a hash-identical local GGUF path to share VM pages."""

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import study


def share(relative):
    root = study.ROOT
    path = (root / relative).resolve()
    study.require(path.is_relative_to(root) and path.name == "qwen3-4b.gguf", "path")
    expected = study.read("freeze.json")["inference"][study.MODEL]
    actual = study.digest(path)
    study.require(actual == expected, "not the same weights")
    size_time = (path.stat().st_size, path.stat().st_mtime_ns)

    def open_runner(cmd, **kwargs):
        study.require(
            cmd[:5]
            == [
                "/usr/bin/nice",
                "-n",
                "16",
                str(study.RUNNER / "route"),
                "../llm/qwen3-4b.gguf",
            ]
            and len(cmd) == 6
            and cmd[-1] in (study.ALPHABET, "".join(study.router.TOOLS)),
            "unexpected runner command",
        )
        study.require(
            size_time == (path.stat().st_size, path.stat().st_mtime_ns), "GGUF changed"
        )
        actual_cmd = [*cmd[:4], str(path), cmd[-1]]
        return subprocess.Popen(actual_cmd, **kwargs)

    study.subprocess = SimpleNamespace(
        PIPE=subprocess.PIPE,
        DEVNULL=subprocess.DEVNULL,
        check_output=subprocess.check_output,
        Popen=open_runner,
    )
    original = study.measure

    def measure(directory, cases):
        with (directory / "trace.jsonl").open("a", encoding="utf-8") as log:
            row = {
                "event": "shared_path",
                "time": study.stamp(),
                "gguf_sha256": actual,
                "path": str(path.relative_to(root)),
                "wrapper_sha256": study.digest(Path(__file__)),
            }
            log.write(json.dumps(row, ensure_ascii=False) + "\n")
        return original(directory, cases)

    study.measure = measure


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("--run", "--repeat"):
        raise SystemExit("shared.py --run|--repeat RELATIVE_GGUF")
    share(sys.argv.pop())
    study.main()
