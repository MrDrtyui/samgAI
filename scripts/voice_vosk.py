"""Build machine only. Download and unpack Vosk native runtime and bilingual acoustic models."""

import argparse
import hashlib
import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WHEELS = {
    "mac": (
        "https://files.pythonhosted.org/packages/44/19/5e8299237bc2005c3d155d3b48adba6fd6484465ad5c970302fc1d37947d/vosk-0.3.44-py3-none-macosx_10_6_universal2.whl",
        "029d0b3d6a5cff874c575b8a5814a4cccfb37608cff52e846c02a8c67a882801",
    ),
    "win": (
        "https://files.pythonhosted.org/packages/c0/4c/deb0861f7da9696f8a255f1731bb73e9412cca29c4b3888a3fcb2a930a59/vosk-0.3.45-py3-none-win_amd64.whl",
        "6994ddc68556c7e5730c3b6f6bad13320e3519b13ce3ed2aa25a86724e7c10ac",
    ),
}
MODELS = {
    "kk": (
        "vosk-model-small-kz-0.42",
        "b6d6bfe6195c866805bd18b1f56723e4d2ba4866e81df1481006d0c5704fda4f",
    ),
    "ru": (
        "vosk-model-small-ru-0.22",
        "961d5ff98a17f4aa6de69864d0aa71fa5bac682301d2b5d17a3f24c5c99a46d4",
    ),
    "large-kk": (
        "vosk-model-kz-0.42",
        "3ec71d3b1b1efee07efb22f4db7b37666bc59017f3567b40557af3112ed77a86",
    ),
}
# Size and legacy digest in the upstream catalog, in addition to the local SHA-256.
# https://alphacephei.com/vosk/models/model-list.json
LARGE_SIZE = 1_402_452_122
LARGE_MD5 = "7ced5a09d2ae7190d037b6d8c494ef3d"


def fetch(cache, url, expected, offline):
    path = cache / url.rsplit("/", 1)[1]
    if not path.exists():
        if offline:
            raise FileNotFoundError(path.name)
        cache.mkdir(exist_ok=True, parents=True)
        temp = path.with_suffix(".part")
        with urllib.request.urlopen(url, timeout=120) as r, temp.open("wb") as f:
            shutil.copyfileobj(r, f)
        temp.replace(path)
    with path.open("rb") as f:
        actual = hashlib.file_digest(f, "sha256").hexdigest()
    print(path.name, actual)
    if expected and actual != expected:
        raise ValueError("SHA256 " + path.name)
    if path.name == MODELS["large-kk"][0] + ".zip":
        with path.open("rb") as f:
            catalog_hash = hashlib.file_digest(f, "md5").hexdigest()
        if path.stat().st_size != LARGE_SIZE or catalog_hash != LARGE_MD5:
            raise ValueError("Vosk upstream checksum " + path.name)
    return path


def unpack(archive, prefix, dest, binary=False):
    dest.parent.mkdir(parents=True, exist_ok=True)
    with (
        tempfile.TemporaryDirectory(dir=dest.parent) as temp,
        zipfile.ZipFile(archive) as zipf,
    ):
        for entry in zipf.infolist():
            path = Path(entry.filename)
            if entry.is_dir() or not path.parts or path.parts[0] != prefix:
                continue
            if binary and path.suffix not in (".dll", ".dyld", ".dylib"):
                continue
            if not entry.file_size:
                continue
            if path.is_absolute() or ".." in path.parts or len(path.parts) < 2:
                raise ValueError("Unsafe model archive path")
            target = Path(temp).joinpath(*path.parts[1:])
            target.parent.mkdir(parents=True, exist_ok=True)
            with zipf.open(entry) as source, target.open("wb") as f:
                shutil.copyfileobj(source, f)
        if not any(Path(temp).rglob("libvosk.*" if binary else "final.mdl")):
            raise ValueError("Not a Vosk archive")
        if dest.exists():
            raise FileExistsError(dest)
        Path(temp).rename(dest)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("component", choices=list(WHEELS) + list(MODELS))
    parser.add_argument("--models", type=Path)
    parser.add_argument("--cache", type=Path, default=ROOT / "build/audio/downloads")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    if args.models is None:
        args.models = ROOT / (
            "build/audio/experimental" if args.component == "large-kk" else "models"
        )
    if args.component in WHEELS:
        archive = fetch(args.cache, *WHEELS[args.component], args.offline)
        unpack(archive, "vosk", args.models / "runner" / "vosk", True)
    else:
        name, expected = MODELS[args.component]
        archive = fetch(
            args.cache,
            f"https://alphacephei.com/vosk/models/{name}.zip",
            expected,
            args.offline,
        )
        unpack(archive, name, args.models / ("vosk-" + args.component))


if __name__ == "__main__":
    main()
