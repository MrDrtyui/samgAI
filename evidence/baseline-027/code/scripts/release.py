"""Assemble and verify internal candidates. Never promotes a failed candidate."""

import argparse
import hashlib
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from models import GIGA_SHA256, sha, verify
from scripts import windows_package

OUT = ROOT / "dist/release"
BUILD = ROOT / "build"
MAC = "Samgai-macOS-arm64.zip"
WIN = "Samgai-Windows-x64.zip"
SOURCE = "Samgai-source.zip"
DOCS = [
    "START-HERE.md",
    "MODEL-CARD.md",
    "ARCHITECTURE.md",
    "architecture.html",
    "OPERATOR-ru.md",
    "OPERATOR-kk.md",
    "DATA.md",
    "NOTICES.md",
    "NATIVE-TEST.md",
]
LOG = ROOT / "evidence"
MARKER = ".samgai-package-test"


def require(ok, msg):
    if not ok:
        raise ValueError(str(msg))


def write_json(dst, data):
    tmp = dst.with_suffix(".tmp")
    tmp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )
    tmp.replace(dst)


def valid(path):
    return not set(path.parts) & {
        "__pycache__",
        ".cache",
        ".git",
        ".venv",
        ".DS_Store",
        "node_modules",
    } and path.suffix not in {".pyc", ".partial", ".tmp", ".pyo"}


def paths(base):
    return sorted(
        p for p in base.rglob("*") if valid(p) and (p.is_symlink() or p.is_file())
    )


def write_archive(target, items):
    temp = target.with_suffix(".part")
    with zipfile.ZipFile(temp, "w", allowZip64=True) as zipf:
        for f, rel in items:
            require(".." not in rel.parts and not rel.is_absolute(), rel)
            if f.is_symlink():
                value = os.readlink(f)
                require(not Path(value).is_absolute() and f.exists(), f)
                info = zipfile.ZipInfo(rel.as_posix())
                info.create_system = 3
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                zipf.writestr(info, os.fsencode(value))
            else:
                require(f.stat().st_size > 0, f)
                with f.open("rb") as inp:
                    require(not inp.read(50).startswith(b"version https://git-lfs"), f)
                zipf.write(
                    f,
                    rel.as_posix(),
                    compress_type=zipfile.ZIP_STORED
                    if f.stat().st_size > 5 * 1024**2
                    else zipfile.ZIP_DEFLATED,
                    compresslevel=2,
                )
    temp.replace(target)
    print(target.name, target.stat().st_size, flush=True)


def source():
    items = []
    for pattern in [
        "*.py",
        "*.swift",
        "*.plist",
        "*.html",
        "*.md",
        "requirements*.txt",
        "models/manifest.json",
        "models/giga/LICENSE",
        "pronunciation.json",
        ".gitignore",
        "scripts",
        "native",
        "templates",
        "tests",
        "data",
        "demo",
        "datasets",
        "docs",
        "experiments",
        "evidence",
    ]:
        for name in sorted(ROOT.glob(pattern)):
            if name.name == "CODEX-PROMPT.md":
                continue
            for f in paths(name) if name.is_dir() else [name]:
                require(
                    f.suffix.lower()
                    not in {".zip", ".gguf", ".whl", ".key", ".sqlite", ".ed25519"}
                    and f.name not in ("access", ".env"),
                    f,
                )
                if f.suffix.lower() not in (".wav", ".npz"):
                    import re

                    require(
                        not re.search(
                            rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY|ghp_\w{35,}|sk_(?:live|test)_\w{12,}",
                            f.read_bytes(),
                        ),
                        f,
                    )
                items.append((f, f.relative_to(ROOT)))
    archived = {rel.as_posix() for _, rel in items}
    require({"giga.py", "models/giga/LICENSE"} <= archived, "GigaAM sources and license")
    with tempfile.TemporaryDirectory(dir=BUILD) as temp:
        candidate = Path(temp) / SOURCE
        write_archive(candidate, items)
        restored = Path(temp) / "extracted"
        with zipfile.ZipFile(candidate) as bundle:
            require(
                len(bundle.namelist()) == len(set(bundle.namelist())) == len(items),
                SOURCE,
            )
            bundle.extractall(restored)
        for f, rel in items:
            require(sha(f) == sha(restored / rel), rel)
        candidate.replace(OUT / SOURCE)
    print("Source verified", len(items))


def copy_tree(origin, target):
    if target.exists():
        require(
            target.is_dir()
            and not target.is_symlink()
            and target.resolve().is_relative_to(OUT.resolve()),
            target,
        )
        shutil.rmtree(target)
    if sys.platform == "darwin":
        subprocess.run(["cp", "-Rc", origin, target], check=True)
    else:
        shutil.copytree(
            origin,
            target,
            symlinks=True,
            ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"),
        )
    for p in target.rglob("__pycache__"):
        shutil.rmtree(p)
    for p in target.rglob(".DS_Store"):
        p.unlink()


def model_test():
    # Separate from the application manifest, which is identical to the shipped Mac copy.
    root = OUT / "models"
    manifest = json.loads((root / "manifest.json").read_bytes())
    paths = [
        key for key in sorted(manifest["files"]) if key.startswith(("runner/", "llm/", "giga/"))
    ]
    for key, expected in GIGA_SHA256.items():
        require(manifest["files"].get("giga/" + key, {}).get("sha256") == expected, key)
    require("runner/route" in paths and "llm/qwen3-4b.gguf" in paths, "model test")
    (OUT / "model-files.sha256").write_text(
        "".join(manifest["files"][key]["sha256"] + "  " + key + "\n" for key in paths),
        encoding="utf8",
    )
    shutil.copy2(ROOT / "scripts/Check-model.command", OUT / "Check-model.command")
    # Use the actual shipped Windows CPU binaries. The primary manifest stays
    # byte-identical to the application on Mac. Keep the other platform's
    # metadata alongside its optional native runner, outside the runtime tree.
    with zipfile.ZipFile(OUT / WIN) as bundle:
        entries = json.loads(bundle.read("Samgai/models/manifest.json"))["files"]
        table = {}
        with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
            dest = Path(tmp)
            for key, row in sorted(entries.items()):
                if key.startswith(("llm/", "giga/")):
                    require(row["sha256"] == manifest["files"][key]["sha256"], key)
                    table[key] = row
                elif Path(key).parent.as_posix() == "runner":
                    target = dest / Path(key).name
                    target.write_bytes(bundle.read("Samgai/models/" + key))
                    require(sha(target) == row["sha256"], key)
                    table["windows-cpu/" + target.name] = row
            require("windows-cpu/route.exe" in table, "Windows CPU runner")
            require(all("giga/" + name in table for name in GIGA_SHA256), "Windows GigaAM")
            copy_tree(dest, root / "windows-cpu")
        write_json(OUT / "model-windows.json", dict(files=table))
        (OUT / "model-windows.sha256").write_text(
            "".join(v["sha256"] + "  " + k + "\n" for k, v in table.items()), "utf8"
        )
    shutil.copy2(ROOT / "scripts/Check-model.ps1", OUT / "Check-model.ps1")


def materials():
    import re

    model_test()
    if all(
        (OUT / "samples" / code / "protocol.json").is_file() for code in ("ru", "kk")
    ):
        from scripts.samples import build as sample_player

        sample_player(OUT / "samples")
    copy_tree(ROOT / "data", OUT / "data")
    for path in ("demo", "templates"):
        copy_tree(ROOT / path, OUT / "data" / path)
    for name in (
        "materials.py",
        "engine.py",
        "ru.py",
        "scripts/get_law.py",
        "requirements.txt",
    ):
        dest = OUT / "data" / name
        dest.parent.mkdir(exist_ok=True)
        shutil.copyfile(ROOT / name, dest)
    shutil.copyfile(BUILD / "demo.sqlite", OUT / "data/demo.sqlite")
    # Keep the source tree links intact in Samgai-source.zip. The release is
    # standalone, with source shown as UTF-8 text rather than executable HTML.
    with tempfile.TemporaryDirectory(dir=BUILD) as temp:

        def local_link(match):
            rel = Path(match[1])
            if rel.as_posix() in {"models/manifest.json", "data/README.md"}:
                return "](" + rel.as_posix()
            source = ROOT / rel
            require(
                name == "ARCHITECTURE.md"
                and ".." not in rel.parts
                and rel.suffix in {".py", ".swift", ".html", ".go", ".c", ".cpp"}
                and source.resolve(strict=True).is_relative_to(ROOT)
                and source.is_file(),
                rel,
            )
            text_name = rel.as_posix() + ".txt"
            target = Path(temp) / text_name
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(source, target)
            return "](code/" + text_name

        for name in DOCS:
            source = ROOT / "docs" / name
            if name.endswith(".md"):
                text = re.sub(
                    r"\]\(\.\./([\w.-]+(?:/[\w.-]+)*)(?=[)#])",
                    local_link,
                    source.read_text("utf8"),
                )
                if name == "ARCHITECTURE.md":
                    text = text.replace(
                        "Ссылки на код ниже действуют в папке docs распакованного Samgai-source.zip. "
                        "В папке поставки возьмите одноимённые файлы из этого архива.",
                        "Ссылки на код открывают текстовые копии файлов в папке `code`. "
                        f"Полный проект находится в [{SOURCE}]({SOURCE}).",
                    )
                    require(f"]({SOURCE})" in text, "Missing source archive link")
                if name == "START-HERE.md" and (OUT / "samples/index.html").exists():
                    text = text.replace(
                        "## Короткая проба двух языков",
                        "[Прослушать обе беседы и сверить источники](samples/index.html) · [Қазақша WAV](samples/kk/dialogue.wav) · [Русский WAV](samples/ru/dialogue.wav)\n\n## Короткая проба двух языков",
                    )
                if (
                    name == "START-HERE.md"
                    and (OUT / "samples/review/index.html").exists()
                ):
                    text = text.replace(
                        "[Русский WAV](samples/ru/dialogue.wav)",
                        "[Русский WAV](samples/ru/dialogue.wav) · [Разобрать записи испытаний](samples/review/index.html)",
                    )
                (OUT / name).write_text(text, "utf8")
            else:
                shutil.copyfile(source, OUT / name)
        copy_tree(Path(temp), OUT / "code")


def package():
    from scripts import upstream

    # Extra GPL source archives are provided to the owner beside the apps.
    # They are neither visitor data nor nested archives in Samgai-source.zip.
    upstream_source = BUILD / "upstream"
    if not upstream_source.is_dir():
        upstream_source = OUT / "third-party-src"
    upstream.assemble(upstream_source, OUT / "third-party-src")
    verify(ROOT / "models")
    copy_tree(ROOT / "models", OUT / "models")
    verify(OUT / "models")
    mac = BUILD / "mac"
    require((mac / "Check.command").is_file(), "Check.command")
    write_archive(OUT / MAC, [(f, f.relative_to(mac)) for f in paths(mac)])
    win = windows_package.DEST
    windows_package.static_check(win)
    write_archive(OUT / WIN, [(f, f.relative_to(win.parent)) for f in paths(win)])


def compare(folder, ref):
    reference = {f.relative_to(ref): f for f in paths(ref)}
    require(
        set(reference) == {f.relative_to(folder) for f in paths(folder)},
        "archive inventory mismatch",
    )
    h = hashlib.sha256()
    for name, orig in sorted(reference.items()):
        copy = folder / name
        if orig.is_symlink():
            require(
                copy.is_symlink()
                and copy.readlink() == orig.readlink()
                and copy.resolve().is_relative_to(folder.resolve()),
                name,
            )
            signature = str(copy.readlink())
        else:
            require(not copy.is_symlink() and copy.stat().st_size > 0, name)
            if orig.stat().st_mode & 0o111 and ref.name == "mac":
                require(os.access(copy, os.X_OK), name)
            signature = sha(copy)
            require(signature == sha(orig), name)
        h.update((str(name) + " " + signature + "\n").encode())
    return {"files": len(reference), "inventory_sha256": h.hexdigest()}


def unpack(only_windows=False):
    report = json.loads((LOG / "archives.json").read_bytes()) if only_windows else {}
    common = json.loads((OUT / "models/manifest.json").read_bytes())["files"]
    for win in (True,) if only_windows else (True, False):
        zip_path = OUT / (WIN if win else MAC)
        folder = BUILD / ("Чистая проверка Windows 0.2.7" if win else "Проверка 0.2.7 macOS")
        if folder.exists():
            require((folder / MARKER).is_file() and not folder.is_symlink(), folder)
            shutil.rmtree(folder)
        folder.mkdir()
        (folder / MARKER).write_text("Samgai automated test")
        dest = folder / "Новый пользователь"
        dest.mkdir()
        r = report[zip_path.name] = {
            "bytes": zip_path.stat().st_size,
            "sha256": sha(zip_path),
        }
        if win:
            with zipfile.ZipFile(zip_path) as z:
                z.extractall(dest)
            r.update(compare(dest / "Samgai", windows_package.DEST))
            target = dest / "Samgai"
            r["static"] = windows_package.static_check(target)
            r["native"] = "BLOCKED"
        else:
            subprocess.run(["ditto", "-x", "-k", zip_path, dest], check=True)
            r.update(compare(dest, BUILD / "mac"))
            app = dest / "Samgai.app"
            subprocess.run(["codesign", "--verify", "--verbose", app], check=True)
            target = app / "Contents/Resources"
            verify(target / "models")
            r["signature"] = "ad hoc"
        require(
            sha(target / "demo.sqlite") == sha(BUILD / "demo.sqlite"), "different demo"
        )
        if not win:
            r["runtime_sha256"] = sha(target / "Samgai")
        r["demo_sha256"] = sha(target / "demo.sqlite")
        r["manifest_sha256"] = sha(target / "models/manifest.json")
        files = json.loads((target / "models/manifest.json").read_bytes())["files"]
        identical = lambda mapping: {
            k: v["sha256"] for k, v in mapping.items() if not k.startswith("runner/")
        }
        require(identical(common) == identical(files), "different weights")
        r["shared_files"] = len(identical(files))
        write_json(LOG / "archives.json", report)
        print(zip_path.name, r["files"], r["shared_files"], "OK", flush=True)


def windows_only():
    stage = windows_package.build(full=True)
    write_archive(OUT / WIN, [(f, f.relative_to(stage.parent)) for f in paths(stage)])
    unpack(only_windows=True)


def mac_environment():
    # Store only hardware category and size, never serial number or other IDs.
    import re

    chip = platform.machine()
    memory = None
    try:
        raw = subprocess.check_output(
            ["/usr/sbin/system_profiler", "SPHardwareDataType", "-json"],
            stderr=subprocess.DEVNULL, timeout=15
        )
        hardware = json.loads(raw)["SPHardwareDataType"][0]
        chip = hardware.get("chip_type", chip)
        match = re.search(r"(\d+)\s*(?:GB|ГБ)", hardware.get("physical_memory", ""), re.I)
        if match:
            memory = int(match[1])
    except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError):
        pass
    return {
        "cpu": f"{chip} ({os.cpu_count()} cores)",
        "memory_gib": memory,
        "acceleration": "CPU",
        "python": platform.python_version(),
        "os": platform.platform(),
    }


def run_mac():
    folder = BUILD / "Проверка 0.2.7 macOS"
    base = folder / "Новый пользователь"
    app = base / "Samgai.app"
    data = app / "Contents/Resources"
    home = Path(tempfile.mkdtemp(prefix="Чистый профиль ", dir=folder))
    env = dict(
        PATH="/usr/bin:/bin:/usr/sbin:/sbin",
        HOME=str(home),
        CFFIXED_USER_HOME=str(home),
        SAMGAI_HOME=str(home / "Samgai"),
        TMPDIR=str(home),
        HF_HOME=str(home / "hf"),
        SAMGAI_AUDIT="1",
        LANG="en_US.UTF-8",
    )
    report = dict(
        os=platform.platform(),
        environment=mac_environment(),
        archive_sha256=sha(OUT / MAC),
        tests=[],
        physical_playback=False,
        network="Managed shell sandbox, Python audit. Native process egress monitoring not confirmed.",
    )

    def run(name, missing=None):
        t = time.perf_counter()
        cmd = (
            [base / "Check.command"]
            if name == "restart"
            else [
                app / "Contents/MacOS/Samgai",
                "--demo",
                "--self-check",
            ]
        )
        if name == "first":
            cmd.extend(["--samples", OUT / "samples"])
        if missing:
            original = data / missing
            moved = home / "removed"
            original.rename(moved)
            if name == "corrupt-index":
                import sqlite3
                from contextlib import closing

                shutil.copyfile(moved, original)
                with closing(sqlite3.connect(original)) as con, con:
                    con.execute(
                        "DELETE FROM idx WHERE rowid=(SELECT min(rowid) FROM idx)"
                    )
        try:
            p = subprocess.run(
                cmd,
                capture_output=True,
                cwd=home,
                env=env,
                stdin=subprocess.DEVNULL,
                timeout=480,
            )
        finally:
            if missing:
                moved.replace(original)
        lines = (
            (p.stdout + p.stderr)
            .decode("utf8", errors="replace")
            .replace(str(base), "<unpacked>")
            .replace(str(home), "<profile>")
        )
        (LOG / f"mac-{name}.log").write_text(lines)
        ok = (
            (p.returncode == 1 and Path(missing).name in lines)
            if missing
            else (p.returncode == 0 and "SELF-CHECK OK" in lines)
        )
        import re

        peak = re.search(r"RSS_SELF_BYTES (\d+) RSS_CHILD_MAX_BYTES (\d+)", lines)
        startup = re.search("INDEX_READY_S ([0-9.]+)", lines)
        r = dict(
            test=name,
            removed=missing,
            passed=ok and "NETWORK BLOCKED" not in lines,
            code=p.returncode,
            elapsed_s=round(time.perf_counter() - t, 3),
            peak_rss_bytes=int(peak[1]) if peak else None,
            largest_child_rss_bytes=int(peak[2]) if peak else None,
            start_to_index_s=float(startup[1]) if startup else None,
            audit_denials=lines.count("NETWORK BLOCKED"),
        )
        print(r, flush=True)
        report["tests"].append(r)
        write_json(LOG / "installed-mac.json", report)

    run("first")
    for label, missing in [
        ("llm", "models/llm/qwen3-4b.gguf"),
        ("voice", "models/tts-kk/kk_KZ-issai-high.onnx"),
        ("voice-ru", "models/tts-ru/ru_RU-denis-medium.onnx"),
        ("asr", "models/vosk-ru/am/final.mdl"),
        ("asr-kk", "models/vosk-kk/am/final.mdl"),
        ("asr-giga", "models/giga/model.int8.onnx"),
        ("corrupt-index", "demo.sqlite"),
        ("index", "demo.sqlite"),
    ]:
        run(label, missing)
    run("restart")
    subprocess.run(["codesign", "--verify", app], check=True)
    require(all(r["passed"] for r in report["tests"]), "self-check failed")


def checksums():
    table = OUT / "SHA256SUMS"
    listing = []
    for p in paths(OUT):
        if p == table:
            continue
        require(p.stat().st_size, p)
        listing.append(sha(p) + "  " + p.relative_to(OUT).as_posix())
    table.write_text("\n".join(listing) + "\n", encoding="utf8")
    print(len(listing), "hashes")


def main():
    OUT.mkdir(exist_ok=True, parents=True)
    LOG.mkdir(exist_ok=True)
    commands = {
        f.__name__: f
        for f in (package, unpack, windows_only, run_mac, materials, source, checksums)
    }
    parser = argparse.ArgumentParser()
    parser.add_argument("actions", choices=list(commands), nargs="+")
    for task in parser.parse_args().actions:
        commands[task]()


if __name__ == "__main__":
    main()
