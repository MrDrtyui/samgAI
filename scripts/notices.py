"""Retain third-party notices in the frozen runtime, independent of its import graph."""

import shutil
import sys
from pathlib import Path
from sysconfig import get_paths

ROOT = Path(__file__).resolve().parents[1]


def include(target):
    shutil.copyfile(ROOT / "docs/NOTICES.md", target / "NOTICES.md")
    base = target / "runtime/Lib/site-packages"
    if not base.is_dir():
        base = Path(get_paths()["purelib"])
    destination = target / "licenses"
    destination.mkdir(exist_ok=True)
    # The CTranslate2 wheel lacks a bundled MIT text on macOS. The same
    # upstream release is pinned for Windows and macOS.
    shutil.copyfile(
        ROOT / "docs/windows-licenses/CTranslate2-4.7.1-MIT.txt",
        destination / "CTranslate2-4.7.1-MIT.txt",
    )
    for name in (
        "Whisper-MIT.txt",
        "PyAV-17.0.0-origin.json",
        "COPYING.GPLv2",
        "COPYING.GPLv3",
        "COPYING.LGPLv2.1",
        "COPYING.LGPLv3",
    ):
        shutil.copyfile(ROOT / "docs/runtime-licenses" / name, destination / name)
    # Retain the original MIT text with the graph and in the runtime notices.
    giga = target / "models/giga"
    if (giga / "LICENSE").is_file():
        shutil.copyfile(giga / "LICENSE", destination / "GigaAM-Multilingual.txt")
    if sys.platform == "darwin":
        for origin in ("python@3.12", "go"):
            name = Path("/opt/homebrew/opt") / origin / "LICENSE"
            if name.exists():
                shutil.copyfile(name, destination / (origin + ".txt"))
    for folder in [*base.glob("*.dist-info"), base / "onnxruntime", base / "piper_tts"]:
        for path in folder.rglob("*"):
            if (
                path.name.upper().startswith(
                    ("LICENSE", "NOTICE", "COPYING", "THIRDPARTYNOTICES")
                )
                and path.is_file()
                and path.stat().st_size
            ):
                out = destination / path.relative_to(base)
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, out)
    for cache in target.rglob("__pycache__"):
        if cache.is_dir() and not cache.is_symlink():
            shutil.rmtree(cache)
    for p in target.rglob("*"):
        if p.is_symlink() or not p.is_file() or p.stat().st_size:
            continue
        if p.name == "__init__.py":
            p.write_text("# Package boundary.\n")
        elif p.name in ("py.typed", "REQUESTED"):
            p.unlink()
        else:
            raise ValueError("Empty file " + str(p))


if __name__ == "__main__":
    include(Path(sys.argv[1]))
