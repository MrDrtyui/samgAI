"""macOS socket sampling during the packaged test. Does not retain peer addresses."""

import argparse
import json
from pathlib import Path
import subprocess
import time


def probe():
    check = subprocess.run(
        ["/usr/sbin/lsof", "-nP", "-a", "-c", "Samgai", "-c", "route", "-i", "-Fp"],
        capture_output=True,
        timeout=10,
    )
    if check.stderr or check.returncode not in (0, 1):
        raise RuntimeError("lsof unavailable")
    return sum(line.startswith(b"p") for line in check.stdout.splitlines())


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--out", type=Path, default=Path("evidence/sockets.json"))
    cli.add_argument("command", nargs="+")
    args = cli.parse_args()
    start = time.monotonic()
    result = dict(
        samples=0,
        positive_samples=0,
        method="macOS lsof -nP -a -c Samgai -c route -i -Fp",
        limitation="Process names Samgai and route only. No PID ancestry or WebKit/Host coverage. Periodic observations. Unable to exclude short-lived sockets or observe all connection attempts.",
    )
    child = subprocess.Popen(args.command)
    while child.poll() is None:
        try:
            result["positive_samples"] += int(probe() > 0)
            result["samples"] += 1
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            result["unavailable"] = True
            break
        time.sleep(1)
    result["returncode"] = child.wait()
    result["elapsed_s"] = time.monotonic() - start
    args.out.write_text(json.dumps(result, indent=2))
    print(result)
    return int(
        result["returncode"] != 0
        or bool(result["positive_samples"])
        or not result["samples"]
        or result.get("unavailable", False)
    )


if __name__ == "__main__":
    raise SystemExit(main())
