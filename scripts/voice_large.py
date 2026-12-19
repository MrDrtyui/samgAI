"""Verify an optionally pre-downloaded model and resume the large Kazakh ASR comparison."""

import argparse
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPECTED = 1402452122
MD5 = "7ced5a09d2ae7190d037b6d8c494ef3d"
SHA256 = "3ec71d3b1b1efee07efb22f4db7b37666bc59017f3567b40557af3112ed77a86"
ACOUSTIC = "81ea4f614a0d50fa6720188ac3f0d7ab7b73eb703d689f7c01d150833710c19a"
NAME = "vosk-model-kz-0.42.zip"


def digest(path, method="sha256"):
    with path.open("rb") as f:
        return hashlib.file_digest(f, method).hexdigest()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--cache", type=Path, default=ROOT / "build/audio/downloads")
    p.add_argument(
        "--wait",
        type=int,
        default=0,
        help="Seconds to wait for an active browser download",
    )
    p.add_argument("--voices", type=int, nargs="+", default=[3, 0])
    args = p.parse_args()
    evidence = ROOT / "evidence"
    work = ROOT / "build/audio/experimental"
    work.mkdir(parents=True, exist_ok=True)
    ready = work / "vosk-large-kk/am/final.mdl"
    stage = work / "kz-0.42-stage.json"
    state = dict(
        source="https://alphacephei.com/vosk/models/" + NAME,
        catalog="https://alphacephei.com/vosk/models/model-list.json",
        license="Apache-2.0",
        expected=EXPECTED,
        md5=MD5,
        origin="synthetic",
        finished={},
    )
    jar = args.cache.resolve() / NAME
    temporary = jar.with_name(jar.name + ".download")
    deadline = time.monotonic() + args.wait
    while not jar.is_file() and temporary.is_dir() and time.monotonic() < deadline:
        if (temporary / "Info.plist").is_file():
            raise InterruptedError("Resume interrupted Vosk download")
        part = temporary / NAME
        if part.is_file():
            print("download", part.stat().st_size, EXPECTED, flush=True)
        time.sleep(15)
    if not jar.is_file() or jar.stat().st_size != EXPECTED or digest(jar, "md5") != MD5:
        raise ValueError("Complete archive required")
    state["archive_sha256"] = digest(jar)
    if state["archive_sha256"] != SHA256:
        raise ValueError("Unexpected archive SHA-256")
    if stage.exists():
        old = json.loads(stage.read_text())
        if old["archive_sha256"] != state["archive_sha256"]:
            raise ValueError("Archive changed")
        state = old

    def run(script, *opts):
        command = [sys.executable, str(ROOT / "scripts" / script), *map(str, opts)]
        subprocess.run(command, cwd=ROOT, check=True, timeout=1800)

    if not ready.is_file():
        run(
            "voice_vosk.py",
            "large-kk",
            "--offline",
            "--cache",
            jar.parent,
            "--models",
            work,
        )
    if digest(ready) != ACOUSTIC:
        raise ValueError("Model changed")
    state["model_sha256"] = ACOUSTIC

    def checkpoint():
        stage.write_text(json.dumps(state, indent=2, ensure_ascii=False), "utf8")

    checkpoint()

    def evaluate(script, result, *opts):
        output = evidence / result
        code = digest(ROOT / "scripts" / script)
        previous = state["finished"].get(script, {})
        if (
            previous.get("args") == list(opts)
            and previous.get("script_sha256") == code
            and output.is_file()
            and previous.get("output_sha256") == digest(output)
        ):
            return
        start = time.perf_counter()
        run(script, *opts)
        state["finished"][script] = dict(
            args=opts,
            script_sha256=code,
            output_sha256=digest(output),
            seconds=round(time.perf_counter() - start, 3),
        )
        checkpoint()

    evaluate(
        "voice_compare.py",
        "vosk-large-plain.json",
        "--engine",
        "vosk-large",
        "--voices",
        *args.voices,
    )
    evaluate("voice_names.py", "name-readings/large.json", "--large")
    run("voice_metrics.py")
    (evidence / "vosk-large.json").write_text(
        json.dumps(state, indent=2, ensure_ascii=False), "utf8"
    )


if __name__ == "__main__":
    main()
