"""Observe a macOS test process and direct descendants. Do not store peer addresses.

--isolate refuses to start the probe if the per-process macOS network sandbox
cannot be applied. Without that flag this is only a periodic observation.
"""
import argparse
import ctypes
import json
from pathlib import Path
import subprocess
import sys
import time

PROFILE = ["/usr/bin/sandbox-exec", "-p", "(version 1) (allow default) (deny network*)"]


def descendants(lib, root):
    pending, seen = [root], set()
    truncated = False
    while pending:
        pid = pending.pop()
        if pid in seen:
            continue
        seen.add(pid)
        children = (ctypes.c_int * 128)()
        count = lib.proc_listchildpids(pid, children, ctypes.sizeof(children))
        truncated |= count < 0 or count >= len(children)
        # macOS returns a count. Ignore empty slots and repeated PIDs.
        pending.extend(n for n in children[:max(count, 0)] if n > 0)
    return sorted(seen), truncated


def probe(pids):
    if not pids or min(pids) < 1:
        raise ValueError("Missing child PID")
    check = subprocess.run(
        ["/usr/sbin/lsof", "-nP", "-a", "-p", ",".join(map(str, pids)), "-i", "-Fp"],
        capture_output=True, timeout=10,
    )
    if check.stderr or check.returncode not in (0, 1):
        raise RuntimeError("lsof unavailable")
    return sum(line.startswith(b"p") for line in check.stdout.splitlines())


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--out", type=Path, default=Path("evidence/sockets.json"))
    cli.add_argument("--isolate", action="store_true")
    cli.add_argument("command", nargs="+")
    args = cli.parse_args()
    result = dict(
        samples=0, positive_samples=0, incomplete_samples=0, max_processes=0,
        method="libproc child tree, macOS lsof -nP -a -p <pid-list> -i -Fp",
        limitation="Periodic snapshots miss short-lived sockets and unsuccessful attempts. "
                   "Detached services and WebKit processes outside this tree are not covered.",
        network_deny="NOT_RUN", test_started=False,
    )

    def save():
        args.out.write_text(json.dumps(result, indent=2) + "\n")
        print(result)

    command = args.command
    if args.isolate:
        try:
            test = subprocess.run([*PROFILE, "/usr/bin/true"], capture_output=True, timeout=10)
            result["preflight_exit"] = test.returncode
            if test.returncode:
                raise RuntimeError("sandbox-exec unavailable")
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            result["network_deny"] = "BLOCKED"
            save()
            return 2
        result["network_deny"] = "sandbox-exec deny network*"
        command = [*PROFILE, *command]
    lib = ctypes.CDLL("/usr/lib/libproc.dylib")
    start = time.monotonic()
    child = subprocess.Popen(command)
    result["test_started"] = True
    while child.poll() is None:
        try:
            pids, incomplete = descendants(lib, child.pid)
            result["max_processes"] = max(result["max_processes"], len(pids))
            result["incomplete_samples"] += int(incomplete)
            result["positive_samples"] += int(probe(pids) > 0)
            result["samples"] += 1
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            result["unavailable"] = True
            break
        time.sleep(0.5)
    result["returncode"] = child.wait()
    result["elapsed_s"] = time.monotonic() - start
    save()
    return int(result["returncode"] != 0 or bool(result["positive_samples"])
               or not result["samples"] or result.get("unavailable", False))


if __name__ == "__main__":
    sys.exit(main())
