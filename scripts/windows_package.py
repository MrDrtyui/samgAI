"""Assemble an isolated CPython x64 runtime without running any Windows binaries on macOS."""

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from contextlib import closing
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import materials
import models
from scripts import voice_vosk

BUILD = ROOT / "build"
WHEELS = BUILD / "audio/wheels"
LLAMA = BUILD / "audio/downloads/llama-b12977-bin-win-cpu-x64.zip"
PYTHON = WHEELS / "python-3.12.10-embed-amd64.zip"
DEST = BUILD / "windows/Samgai"
MSVC = "https://files.pythonhosted.org/packages/98/33/be9ef68901200813fc174a06758b4ae48ca4eb58fa783280dd879d5fd048/msvc_runtime-14.51.36231-cp312-cp312-win_amd64.whl"


# The original universal wheels may exist only as unpacked uv caches. Verify their
# unpacked file content independent of compression, timestamps or member order.
def content_digest(path):
    h = hashlib.sha256()
    with zipfile.ZipFile(path) as archive:
        for name in sorted(archive.namelist()):
            if name.endswith("/"):
                continue
            h.update(
                name.encode() + b"\0" + hashlib.sha256(archive.read(name)).digest()
            )
    return h.hexdigest()


PURE = {}
PURE["anyio-4.15.1-py3-none-any.whl"] = (
    "c6c84ef7cd1b940c8021275ea440e60e931c2062ca834ab8548391a227f78e5c"
)
PURE["certifi-2026.10.23-py3-none-any.whl"] = (
    "64489f43304f8277debb09b6361f895a0bc0a5ff367804a4cf2a8601795dfaee"
)
PURE["click-8.5.0-py3-none-any.whl"] = (
    "42459c825be5a2670f929b804cb9bac0d3fe3009115f19fd253ca27fa09e35ff"
)
PURE["faster_whisper-1.2.1-py3-none-any.whl"] = (
    "55e10cf7afe642de24a0d599f00e71473e34c95c44a2a16f55d49a3c60cfd4b5"
)
PURE["filelock-4.2.4-py3-none-any.whl"] = (
    "504c41fefb05cc6d497fc46426ab4205988dbbadececf149b6fe6ba80c88b927"
)
PURE["flatbuffers-25.12.19-py2.py3-none-any.whl"] = (
    "1f7227bbde779b42187891712c8f1d23cfcae2ba9f8613103aed3241afc462f0"
)
PURE["fsspec-2026.9.0-py3-none-any.whl"] = (
    "6eef1344967f6c6a301474affe88d052859fbf67a8e153fd001ec633063f5fbc"
)
PURE["h11-0.16.0-py3-none-any.whl"] = (
    "df1d0e28af7c23f848004877b7eb96e346beeacb222a401ced75c077b577b7b7"
)
PURE["httpcore-1.0.9-py3-none-any.whl"] = (
    "cf446b0b32cb5a10025ef75f21fe3e58ebded259991e77a92bf7a7528232b1a9"
)
PURE["httpx-0.28.1-py3-none-any.whl"] = (
    "d90e9b2a486b3c070e0ae402ed719bff42570467391bcfc85bc73bd2870d5373"
)
PURE["huggingface_hub-1.33.0-py3-none-any.whl"] = (
    "308fb8bbd1cd8f92e404a8b69e8c7f321051b125a9b122d749994f23e60303fb"
)
PURE["idna-3.20-py3-none-any.whl"] = (
    "e0403c6fe330db44056128ade53f374dab091f0c1aa2f44c670f3259928ef26f"
)
PURE["packaging-26.3-py3-none-any.whl"] = (
    "33c037e5c629aa5581d978291d7380c11ab61cbe8461c99cdd909d5e33bff10b"
)
PURE["pathvalidate-3.3.1-py3-none-any.whl"] = (
    "0d75f43cf40973223bf668e1740206823e35eb388f5422c0a9f85e12686f492e"
)
PURE["pycparser-3.12-py3-none-any.whl"] = (
    "9fce1e6a01d94b0e94c49bda1366172c43c0d316e7c88b2eabfef6176227a739"
)
PURE["pypdf-6.21.3-py3-none-any.whl"] = (
    "995c14c512ab53d5c416159975787687331f1537360c3c4361232bb619d6fd47"
)
PURE["setuptools-81.0.0-py3-none-any.whl"] = (
    "abbe915fbe0bb0e96b63fb74fbba7f77432ce63765ba49734efd850b224e7dd3"
)
PURE["tqdm-4.70.1-py3-none-any.whl"] = (
    "5eebf3d8ee3ff782955e3f5e56236af17b2cc86a5a198be462b1f46e814c8b40"
)
PURE["typing_extensions-4.16.0-py3-none-any.whl"] = (
    "da0d104179b450d030e4dd4cdecef9ba08fab13180abc594e612c1e5f78cb696"
)


def dependencies():
    for spec in json.loads((ROOT / "scripts/win-deps.json").read_bytes()):
        url = spec["path"]
        yield (
            WHEELS / url.split("/")[-1],
            url,
            spec.get(
                "sha",
                "ccb3751f529c047e2d8a58440d86b205303cf0fe8146f784d1cbcd94f0a28010",
            ),
        )
    yield (
        WHEELS / MSVC.split("/")[-1],
        MSVC,
        "89f70d1a37bb64164cdb09d02dd82d6b1400e1310be2995b4ed5a9f23efe2222",
    )
    vurl, sha = voice_vosk.WHEELS["win"]
    yield WHEELS / vurl.split("/")[-1], vurl, sha
    gui = (ROOT / "scripts/win-gui.txt").read_text(encoding="utf-8").splitlines()
    yield (
        LLAMA,
        next(u for u in gui if u.endswith(LLAMA.name)),
        "1c61e1b217253870cd32b1f8b066c8d9873776b30a3f26720f33468361dd78f8",
    )
    yield (
        PYTHON,
        next(u for u in gui if u.endswith(PYTHON.name)),
        "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3",
    )
    for name, sha in PURE.items():
        yield WHEELS / name, None, sha


def fetch(download):
    found = []
    missing = []
    for path, url, digest in dependencies():
        check = content_digest if path.name in PURE else models.sha
        if not path.exists() and download:
            path.parent.mkdir(exist_ok=True, parents=True)
            if not url:
                package, version, *_ = path.name.split("-")
                with urllib.request.urlopen(
                    f"https://pypi.org/pypi/{package}/{version}/json", timeout=30
                ) as resp:
                    url = next(
                        item["url"]
                        for item in json.load(resp)["urls"]
                        if item["filename"] == path.name
                    )
            if not url.startswith(
                (
                    "https://files.pythonhosted.org/packages/",
                    "https://github.com/ggml-org/llama.cpp/releases/download/",
                    "https://www.python.org/ftp/python/",
                )
            ):
                raise ValueError("Untrusted dependency host")
            temp = path.with_suffix(".part")
            with urllib.request.urlopen(url, timeout=180) as r, temp.open("wb") as f:
                shutil.copyfileobj(r, f)
            if check(temp) != digest:
                raise ValueError("Downloaded content hash " + path.name)
            temp.replace(path)
        if not path.is_file():
            missing.append(path.name)
            continue
        if check(path) != digest:
            raise ValueError("Dependency hash " + path.name)
        found.append(path)
    return found, missing


def unpack(path, target):
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            name = PurePosixPath(info.filename)
            if (
                name.is_absolute()
                or ".." in name.parts
                or ":" in info.filename
                or "\\" in info.filename
            ):
                raise ValueError("Invalid archive path")
            if "tests" in name.parts or "__pycache__" in name.parts:
                continue
            # CPU-only runtime. CTranslate2's wheel also carries this optional GPU library.
            if name.as_posix().casefold() == "ctranslate2/cudnn64_9.dll":
                continue
            if name.parts[0] == "setuptools" and name.suffix == ".exe":
                continue
            if not info.file_size and name.name != "__init__.py":
                continue
            if path == LLAMA and not re.fullmatch(
                r"(?:ggml(?:-base|-cpu-[a-z0-9_-]+)?|llama|libomp)\.dll|LICENSE-[A-Za-z0-9-]+",
                info.filename,
            ):
                continue
            dest = target / name
            if name.parts[0].endswith(".data"):
                if name.parts[1] == "data":
                    if len(name.parts) != 3 or name.suffix != ".dll":
                        continue
                    dest = target.parent.parent / name.name
                elif name.parts[1] in ("purelib", "platlib"):
                    dest = target.joinpath(*name.parts[2:])
                else:
                    continue
            dest.parent.mkdir(exist_ok=True, parents=True)
            if not info.file_size:
                # Preserve the package boundary without a zero-byte release entry.
                dest.write_text(
                    "# Package " + ".".join(name.parts[:-1]) + "\n", encoding="utf-8"
                )
                continue
            with z.open(info) as src, dest.open("wb") as f:
                shutil.copyfileobj(src, f)


def runtime(dst, packages):
    rt = dst / "runtime"
    site = rt / "Lib/site-packages"
    site.mkdir(parents=True)
    unpack(PYTHON, rt)
    (rt / "python312._pth").write_bytes(
        b"python312.zip\r\n.\r\n..\r\nLib/site-packages\r\nimport site\r\n"
    )
    for path in packages:
        if path.suffix == ".whl" and not path.name.startswith("vosk-"):
            unpack(path, site)
        elif path.suffix == ".gz":
            with tarfile.open(path) as src:
                for name in (
                    "proxy_tools/__init__.py",
                    "proxy_tools.egg-info/PKG-INFO",
                ):
                    target = site / name
                    target.parent.mkdir(exist_ok=True, parents=True)
                    target.write_bytes(
                        src.extractfile("proxy_tools-0.1.0/" + name).read()
                    )
    return rt


def copy_weight(src, dest):
    """Private copy-on-write APFS files during cross-build. No hard links."""
    if sys.platform == "darwin" and os.stat(src).st_size >= 32 * 1024**2:
        subprocess.run(["/bin/cp", "-cp", src, dest], check=True)
        if os.path.samefile(src, dest) or models.sha(Path(src)) != models.sha(Path(dest)):
            raise OSError(f"Incorrect copy of {src}")
        return dest
    return shutil.copy2(src, dest)


def prepare_models(dst, packages, full):
    folder = dst / "models"
    for key in dict.fromkeys(
        ["llm", *models.SOURCES, "vosk-ru", "vosk-kk", "activation"]
    ):
        src = ROOT / "models" / key
        if src.is_dir():
            shutil.copytree(
                src,
                folder / key,
                copy_function=copy_weight,
                ignore=shutil.ignore_patterns(
                    "__pycache__", ".DS_Store", ".cache", "*.part", "*.tmp"
                ),
            )
    runner = folder / "runner"
    runner.mkdir(parents=True)
    unpack(LLAMA, runner)
    shutil.copyfile(BUILD / "pe/route.exe", runner / "route.exe")
    for name in ["LLAMA-LICENSE", "GGML-LICENSE"]:
        src = ROOT / "models/runner" / name
        if src.is_file():
            shutil.copyfile(src, runner / name)
    if any(path.name.startswith("vosk-") for path in packages):
        archive = voice_vosk.fetch(WHEELS, *voice_vosk.WHEELS["win"], True)
        voice_vosk.unpack(archive, "vosk", runner / "vosk", True)
    rt = dst / "runtime"
    for pattern in ["msvcp140*.dll", "vcruntime140*.dll", "concrt140.dll"]:
        for lib in rt.glob(pattern):
            shutil.copyfile(lib, runner / lib.name)
    for src in (rt / "Lib/site-packages").glob(
        "msvc_runtime-*.dist-info/licenses/LICENSE"
    ):
        shutil.copyfile(src, runner / "MSVC-LICENSE.txt")
    models.manifest(folder, partial=not full)
    path = folder / "manifest.json"
    manifest = json.loads(path.read_bytes())
    for rel, row in manifest["files"].items():
        name = Path(rel).name.lower()
        if rel.startswith("runner/vosk/"):
            row.update(
                source=voice_vosk.WHEELS["win"][0],
                revision="0.3.45",
                runtime="Vosk C API Win64",
                license="Apache-2.0 and MinGW runtime notices",
            )
        elif rel.startswith("runner/"):
            if name == "route.exe":
                row.update(
                    source="Samgai native/win_route.c",
                    revision="0.2.8",
                    runtime="Windows x64",
                )
            elif name.startswith(("msvcp", "vcruntime", "concrt", "msvc-")):
                row.update(
                    source=MSVC
                    if not name.startswith("vcruntime") or "threads" in name
                    else "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip",
                    revision="14.51.36231"
                    if not name.startswith("vcruntime") or "threads" in name
                    else "CPython 3.12.10",
                    runtime="MSVC x64",
                    license="MSVC-LICENSE.txt",
                )
            else:
                row.update(
                    runtime="llama.cpp b12977 Windows x64 CPU",
                    license="LICENSE-LLVM-OpenMP"
                    if "omp" in name
                    else "LLAMA-LICENSE and GGML-LICENSE",
                )
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf8")


def pe(path):
    """Read PE32+ architecture, subsystem and named imports/exports with no execution."""
    data = path.read_bytes()

    def u32(offset):
        return struct.unpack_from("<I", data, offset)[0]

    def u16(offset):
        return struct.unpack_from("<H", data, offset)[0]

    pos = u32(60)
    if (
        data[:2] != b"MZ"
        or data[pos : pos + 4] != b"PE\0\0"
        or u16(pos + 4) != 0x8664
        or u16(pos + 24) != 0x20B
    ):
        raise ValueError("Expected PE x64 " + str(path))
    table = pos + 24 + u16(pos + 20)

    def offset(rva):
        for i in range(u16(pos + 6)):
            section = table + 40 * i
            rel = rva - u32(section + 12)
            if 0 <= rel < u32(section + 16):
                return u32(section + 20) + rel
        raise ValueError("Invalid PE section")

    def name(rva, skip=0):
        start = offset(rva) + skip
        return data[start : data.index(b"\0", start)].decode("ascii")

    exports = set()
    imports = {}
    export_rva = u32(pos + 24 + 112)
    if export_rva:
        d = offset(export_rva)
        n = u32(d + 24)
        if n:
            ptr = offset(u32(d + 32))
            exports = {name(u32(ptr + 4 * i)) for i in range(n)}
    import_rva = u32(pos + 24 + 120)
    if import_rva:
        d = offset(import_rva)
        while u32(d + 12):
            symbols = set()
            ptr = offset(u32(d) or u32(d + 16))
            while u32(ptr) or u32(ptr + 4):
                if not u32(ptr + 4) & 0x80000000:
                    symbols.add(name(u32(ptr), 2))
                ptr += 8
            imports[name(u32(d + 12)).lower()] = symbols
            d += 20
    return {"subsystem": u16(pos + 24 + 68), "imports": imports, "exports": exports}


def check_index(dst, full=True):
    """Exercise the shipped snapshot, vector and FTS integrity checks in a private copy."""
    with tempfile.TemporaryDirectory() as temp:
        copy = Path(temp) / "Көшірме Samgai.sqlite"
        shutil.copyfile(dst / "demo.sqlite", copy)
        with closing(sqlite3.connect(copy)) as db:
            if db.execute("pragma integrity_check").fetchall() != [("ok",)]:
                raise ValueError("demo.sqlite integrity")
        version, data, vectors = materials.Store(copy).load()
        if not version or data != materials.demo(dst):
            raise ValueError("demo.sqlite data")
        if full and not vectors:
            raise ValueError("demo.sqlite vectors")


def static_check(dst, full=True):
    runner = dst / "models/runner"
    rt = dst / "runtime"
    site = rt / "Lib/site-packages"
    problems = []
    if list(rt.rglob("cudnn*.dll")):
        raise ValueError("Unexpected GPU library in the CPU distribution")
    binaries = [
        dst / "Samgai.exe",
        rt / "python.exe",
        rt / "python312.dll",
        rt / "sqlite3.dll",
        runner / "route.exe",
        *runner.rglob("*.dll"),
    ]
    tables = {p.name.lower(): pe(p) for p in binaries}
    # Windows-only client assets include .NET AnyCPU, ARM and x86 alternatives.
    # Only evaluate binaries selected for the packaged x64 process.
    for lib in rt.rglob("*"):
        if lib.suffix.lower() not in (".pyd", ".dll"):
            continue
        if set(lib.parts) & {"x86", "win-arm64", "win-x86"} or lib.name in {
            "Python.Runtime.dll",
            "WebBrowserInterop.x64.dll",
            "WebBrowserInterop.x86.dll",
            "Microsoft.Web.WebView2.Core.dll",
            "Microsoft.Web.WebView2.WinForms.dll",
        }:
            continue
        tables[lib.name.lower()] = pe(lib)
    if tables["samgai.exe"]["subsystem"] != 2:
        raise ValueError("not a GUI executable")
    if any("rpc" in p.name for p in runner.rglob("*")):
        raise ValueError("Unexpected RPC backend")
    for name, table in tables.items():
        for lib, symbols in table["imports"].items():
            if lib in tables:
                missing = symbols - tables[lib]["exports"]
                if missing:
                    raise ValueError(f"{name} missing {lib}: {missing}")
            elif lib.startswith(
                (
                    "ggml",
                    "llama",
                    "msvcp",
                    "vcruntime",
                    "libomp",
                    "python",
                    "libwinpthread",
                    "libgcc",
                    "libstdc++",
                    "vcomp",
                    "libcrypto",
                    "libssl",
                    "libffi",
                    "onnxruntime",
                    "ctranslate",
                    "cudnn",
                    "libvosk",
                )
            ):
                problems.append(f"{name} -> {lib}")
    if b"ENABLE_FTS5" not in (rt / "sqlite3.dll").read_bytes():
        raise ValueError("FTS5 absent")
    if ".." not in (rt / "python312._pth").read_text().splitlines():
        raise ValueError("app path")
    for name in [
        "app.py",
        "windows_entry.py",
        "checks.py",
        "giga.py",
        "Check.cmd",
        "demo.sqlite",
        "index.html",
        "models/runner/ggml-cpu-x64.dll",
        "models/runner/vosk/libvosk.dll",
        "models/runner/LLAMA-LICENSE",
        "models/runner/GGML-LICENSE",
    ]:
        if not (dst / name).is_file():
            problems.append(name)
    for name in [
        "webview",
        "pythonnet",
        "clr_loader",
        "proxy_tools",
        "webview/lib/runtimes/win-x64/native/WebView2Loader.dll",
        "bottle.py",
        "sounddevice.py",
        "cffi",
        "pypdf",
        "cryptography",
        "av",
        "numpy",
        "piper_tts",
        "ctranslate2",
        "faster_whisper",
        "onnxruntime",
        "tokenizers",
    ]:
        if not (site / name).exists():
            problems.append(name)
    for src in dst.glob("*.py"):
        compile(src.read_bytes(), src.name, "exec")
    if (dst / "demo.sqlite").is_file():
        check_index(dst, full)
    report_file = dst / "windows-build.json"
    if report_file.is_file():
        for rel, digest in json.loads(report_file.read_bytes())["sha256"].items():
            if Path(rel).is_absolute() or ".." in Path(rel).parts:
                raise ValueError("Invalid Windows build path")
            models.check_file(dst / rel, digest)
    model_dir = dst / "models"
    manifest = json.loads((model_dir / "manifest.json").read_bytes())
    problems.extend(
        sorted(set(models.required("runner/route.exe")) - set(manifest["files"]))
    )
    for key, record in manifest["files"].items():
        if Path(key).is_absolute() or ".." in Path(key).parts:
            raise ValueError("Invalid manifest path")
        p = model_dir / key
        if p.stat().st_size != record["bytes"]:
            raise ValueError(key)
        models.check_file(p, record["sha256"])
    if problems and full:
        raise ValueError(problems)
    return {
        "static": "incomplete" if problems else "pass",
        "architecture": "amd64",
        "native": "NOT_RUN",
        "checked_pe": len(tables),
        "missing": problems,
    }


def build(full=True, native_index=False):
    packages, missing = fetch(False)
    if missing and full:
        raise FileNotFoundError(missing)
    DEST.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=DEST.parent) as scratch:
        stage = Path(scratch) / "new"
        stage.mkdir()
        for path in [
            *(
                ROOT / name
                for name in (
                    "app.py",
                    "checks.py",
                    "engine.py",
                    "giga.py",
                    "materials.py",
                    "models.py",
                    "router.py",
                    "ru.py",
                    "session.py",
                    "speech.py",
                    "training.py",
                    "voice_activation.py",
                    "voice_echo.py",
                    "voice_models.py",
                    "voice_text.py",
                    "voice_vosk.py",
                    "voice_worker.py",
                )
            ),
            ROOT / "native/windows_entry.py",
            ROOT / "index.html",
            ROOT / "pronunciation.json",
            BUILD / "pe/Samgai.exe",
        ]:
            shutil.copyfile(path, stage / path.name)
        (stage / "Check.cmd").write_bytes(
            (
                '@echo off\r\nchcp 65001 >nul\r\ncd /d "%~dp0"\r\n'
                "runtime\\python.exe -IB -X utf8 app.py --self-check\r\n"
                "set RESULT=%errorlevel%\r\n"
                'if "%RESULT%"=="0" (echo Проверка пройдена. Тексеру сәтті өтті.) else (echo Ошибка проверки. Тексеру қатесі.)\r\n'
                "pause\r\nexit /b %RESULT%\r\n"
            ).encode()
        )
        for folder in ["demo", "templates"]:
            shutil.copytree(
                ROOT / folder,
                stage / folder,
                ignore=shutil.ignore_patterns(".DS_Store", "__pycache__"),
            )
        runtime(stage, packages)
        if native_index:
            if os.name != "nt":
                raise ValueError("native index requires Windows")
            subprocess.run(
                [
                    str(stage / "runtime/python.exe"),
                    "-IB",
                    "-X",
                    "utf8",
                    str(ROOT / "scripts/index.py"),
                ],
                check=True,
            )
        shutil.copyfile(BUILD / "demo.sqlite", stage / "demo.sqlite")
        prepare_models(stage, packages, full)
        from scripts.notices import include

        include(stage)
        notices = ROOT / "docs/windows-licenses"
        if notices.is_dir():
            shutil.copytree(
                notices,
                stage / "licenses/windows",
                ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"),
            )
        report = static_check(stage, full)
        report["missing_packages"] = missing
        report["dependencies"] = {p.name: models.sha(p) for p in packages}
        report["sha256"] = {
            k: models.sha(stage / k)
            for k in [
                "Samgai.exe",
                "windows_entry.py",
                "giga.py",
                "models/runner/route.exe",
                "runtime/python.exe",
                "demo.sqlite",
                "models/manifest.json",
            ]
        }
        (stage / "windows-build.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8"
        )
        backup = Path(scratch) / "old"
        if DEST.exists():
            if not (DEST / "windows-build.json").exists():
                raise FileExistsError(DEST)
            DEST.rename(backup)
        try:
            stage.rename(DEST)
        except OSError:
            if backup.exists():
                backup.rename(DEST)
            raise
        print(
            "Windows x64 static",
            report["static"],
            "native NOT_RUN",
            "missing",
            report["missing"],
            "packages",
            missing,
        )
    return DEST


def archive():
    static_check(DEST)
    target = ROOT / "dist/release/Samgai-Windows-x64.zip"
    target.parent.mkdir(exist_ok=True, parents=True)
    with zipfile.ZipFile(
        target, "w", zipfile.ZIP_DEFLATED, compresslevel=2, allowZip64=True
    ) as z:
        for path in sorted(DEST.rglob("*")):
            if path.is_file():
                z.write(path, path.relative_to(DEST.parent).as_posix())
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(target) as z:
        dst = Path(tmp) / "Проверка Samgai"
        z.extractall(dst)
        for path in DEST.rglob("*"):
            if path.is_file() and models.sha(path) != models.sha(
                dst / path.relative_to(DEST.parent)
            ):
                raise ValueError(path)
        static_check(dst / "Samgai")
        if os.name == "nt":
            env = os.environ.copy()
            env.update(
                SAMGAI_HOME=str(Path(tmp) / "Профиль"),
                HF_HUB_OFFLINE="1",
                HF_HUB_DISABLE_TELEMETRY="1",
                TRANSFORMERS_OFFLINE="1",
            )
            subprocess.run(
                [str(dst / "Samgai/Samgai.exe"), "--demo", "--self-check"],
                cwd=dst / "Samgai",
                env=env,
                check=True,
                timeout=360,
            )
    print(target, models.sha(target))


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--partial", action="store_true")
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--zip", action="store_true")
    cli.add_argument("--check", type=Path)
    cli.add_argument("--native-index", action="store_true")
    args = cli.parse_args()
    if args.download:
        fetch(True)
    if args.check:
        print(static_check(args.check, not args.partial))
    else:
        build(not args.partial, args.native_index)
    if args.zip:
        archive()
