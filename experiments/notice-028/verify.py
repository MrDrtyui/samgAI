"""Samgai 0.2.8 notice and data audit. Standard library, no extraction, no network."""

import argparse
import hashlib
import json
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
LOCK = {
    "Samgai-macOS-arm64.zip": "182058ec746dc7a1fb92fbda6d659b3cc7b6ed676a5e14414d1e120d018f8f7a",
    "Samgai-Windows-x64.zip": "a53be910abf36d6c8510f2b99a3478d25beb9e8befb73c70143eca58c1699d6a",
}


def require(ok, what):
    if not ok:
        raise ValueError(what)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def load(path):
    return json.loads(path.read_bytes())


def files(folder):
    return {
        p.relative_to(folder).as_posix(): digest(p)
        for p in sorted(folder.rglob("*"))
        if p.is_file()
    }


def data(root, release, pdf, identity):
    kit = release / "data"
    hashes = files(kit)
    protocol = load(root / "evidence/data-028-standalone.json")
    require(len(hashes) == 26 and hashes == protocol["files"], "kit inventory")
    for k, h in hashes.items():
        if k != "demo.sqlite":
            src = (
                root
                / ("data" if k.startswith("review/") or k == "README.md" else "")
                / k
            )
            require(h == digest(src), k)
    registry = load(kit / "review/manifest.json")
    require(
        registry["approved"] is False and registry["verified"] == "structure_only",
        "registry",
    )
    entries = {}
    for r in registry["items"]:
        key = r["id"]
        require(r["approved"] is False and r["status"] == "review", key)
        require(all(r[f] is None for f in ("start", "end", "campaign")), key)
        require(PurePosixPath(r["file"]).name == r["file"], key)
        require(identity["pdf_sha256"][r["file"]] == r["sha256"], key)
        if pdf:
            require(digest(pdf / r["file"]) == r["sha256"], key)
        entries[key] = {
            k: r[k]
            for k in (
                "file",
                "edition",
                "status",
                "approved",
                "start",
                "end",
                "campaign",
                "sha256",
                "station_count",
                "station_number_conflicts",
                "repeated",
            )
            if k in r
        }
    require(
        len(registry["items"]) == 4
        and set(entries)
        == {
            f"{ref}.{lang}"
            for ref in ("G26PA00002B", "Z950002464_")
            for lang in ("ru", "kk")
        },
        "registry ids",
    )
    for lang in ("ru", "kk"):
        city = entries["G26PA00002B." + lang]
        require(
            city["station_number_conflicts"] == ["66"] and city["station_count"] == 140,
            lang,
        )
        require(city["repeated"] == (["582"] if lang == "ru" else []), lang)
    if pdf:
        pending = pdf / "law.pending.json"
        require(digest(pending) == identity["reading"]["draft_sha256"], "draft digest")
        materials = load(pending)["materials"]
        require([m["lang"] for m in materials] == ["ru", "kk"], "draft languages")
        require(
            all(m["approved"] is False and m["enabled"] is False for m in materials),
            "draft enabled",
        )
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize((kit / "demo.sqlite").read_bytes())
        db.execute("pragma query_only=ON")
        require(
            db.execute("select count(*) from versions").fetchone() == (1,),
            "extra snapshots",
        )
        (raw,) = db.execute(
            "select data from versions where id=(select id from current)"
        ).fetchone()
        d = json.loads(raw)
    require(
        d["campaign"] == "training-2026" and d["demo_date"] == "2026-06-01",
        "demo clock",
    )
    require(
        len(d["materials"]) == 8
        and all(m["synthetic"] is True for m in d["materials"]),
        "demo origin",
    )
    for material in d["materials"]:
        if material["type"] == "candidates":
            require(
                all(row["campaign"] == d["campaign"] for row in material["rows"]),
                "demo campaign",
            )
    return {
        "files": hashes,
        "review": entries,
        "demo_date": d["demo_date"],
        "demo_campaign": d["campaign"],
        "pdf_and_pending_checked": bool(pdf),
    }


def package(root, release, file, archive, identity, installed, fullhash, kit):
    win = "Windows" in file
    base = "Samgai/" if win else "Samgai.app/Contents/Resources/"
    path = release / file
    require(
        archive["sha256"]
        == identity["archives"][file]["zip_sha256_measured"]
        == LOCK[file],
        file,
    )
    require(path.stat().st_size == archive["bytes"], file)
    if fullhash:
        require(digest(path) == LOCK[file], file)
    report = {
        "zip_sha256_from_two_protocols": LOCK[file],
        "bytes": archive["bytes"],
        "installed_checked": bool(installed),
    }
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        require(
            len(set(names)) == len(names) == archive["files"] == (3101 if win else 933),
            file,
        )
        report["members"] = len(names)
        for n in names:
            p = PurePosixPath(n)
            require(not p.is_absolute() and ".." not in p.parts and "\\" not in n, n)
            require(
                not set(p.parts).intersection(
                    {"work", "incoming", "__pycache__", ".git", "review"}
                ),
                n,
            )
            require(
                p.name
                not in (
                    "access",
                    "cudnn64_9.dll",
                    "law.pending.json",
                    "base.sqlite",
                    "devices.json",
                ),
                n,
            )
            require(
                not n.lower().endswith(
                    (".ed25519", ".key", ".pdf", ".sqlite-wal", ".sqlite-shm")
                ),
                n,
            )
        require(
            [n for n in names if n.endswith((".sqlite", ".db"))]
            == [base + "demo.sqlite"],
            "unexpected database",
        )
        local = {n.removeprefix(base) for n in names if n.startswith(base)}
        measured = {}

        def read(k):
            blob = z.read(base + k)
            h = sha(blob)
            require(len(blob) > 0, k)
            if installed:
                require(digest(installed / k) == h, ("installed", k))
            measured[k] = h
            return blob

        def verify(k, h):
            if k not in measured:
                read(k)
            require(measured[k] == h, ("digest", k))

        for pem in (n for n in names if n.lower().endswith(".pem")):
            expected = "runtime/Lib/site-packages/" if win else "_internal/"
            require(pem == base + expected + "certifi/cacert.pem", pem)
            data = read(pem.removeprefix(base))
            require(b"BEGIN CERTIFICATE" in data and b"PRIVATE KEY" not in data, pem)
        notices = sorted(n for n in local if n.startswith("licenses/"))
        require(len(notices) == (76 if win else 86), "licenses inventory")
        for n in notices:
            read(n)
        report["license_files"] = len(notices)
        for n in (
            "faster_whisper-1.2.1.dist-info/LICENSE",
            "av-17.0.0.dist-info/licenses/LICENSE.txt",
            "piper_tts-1.9.2.dist-info/licenses/COPYING",
            "onnxruntime/LICENSE",
            "go.txt",
            "python@3.12.txt",
        ):
            require("licenses/" + n in notices, n)
        verify("NOTICES.md", digest(root / "docs/NOTICES.md"))
        common = files(root / "docs/runtime-licenses")
        common["CTranslate2-4.7.1-MIT.txt"] = digest(
            root / "docs/windows-licenses/CTranslate2-4.7.1-MIT.txt"
        )
        require(len(common) == 7, "common license count")
        for n, h in common.items():
            verify("licenses/" + n, h)
        for k, h in kit["files"].items():
            if (
                k.startswith(("demo/", "templates/"))
                or k == "demo.sqlite"
                or (win and k in ("engine.py", "ru.py", "materials.py"))
            ):
                verify(k, h)
        require(
            {n for n in local if n.startswith(("demo/", "templates/"))}
            == {n for n in kit["files"] if n.startswith(("demo/", "templates/"))},
            "unlisted samples",
        )
        verify("demo.sqlite", archive["demo_sha256"])
        manifest = json.loads(read("models/manifest.json"))["files"]
        verify("models/manifest.json", archive["manifest_sha256"])
        require(manifest["pronunciation.json"]["revision"] == "0.2.8", "version")
        require(
            set(manifest)
            == {
                n.removeprefix("models/")
                for n in local
                if n.startswith("models/") and n != "models/manifest.json"
            },
            "model inventory",
        )
        for k, item in manifest.items():
            require(
                item["license"]
                and item["source"]
                and item["bytes"] == z.getinfo(base + "models/" + k).file_size,
                k,
            )
            if any(s in k for s in ("LICENSE", "MODEL_CARD", "README")):
                verify("models/" + k, item["sha256"])
                external = k.replace("runner/", "windows-cpu/") if win else k
                require(
                    digest(release / "models" / external) == item["sha256"], external
                )
        verify("licenses/GigaAM-Multilingual.txt", manifest["giga/LICENSE"]["sha256"])
        report["model_manifest_entries"] = len(manifest)
        if win:
            ext = load(release / "model-windows.json")["files"]
            require(
                len(ext) == 40
                and all(
                    manifest[n.replace("windows-cpu/", "runner/")] == x
                    for n, x in ext.items()
                ),
                "windows-cpu table",
            )
            for n, h in files(root / "docs/windows-licenses").items():
                verify("licenses/windows/" + n, h)
            origins = json.loads(read("licenses/windows/ORIGINS.json"))[
                "source_archives"
            ]
            paths = set()
            for source in origins.values():
                for n, r in source["entries"].items():
                    if not r.get("relative_paths"):
                        require(n == "ctranslate2/cudnn64_9.dll", n)
                    for f in r.get("relative_paths", []):
                        verify(f, r["sha256"])
                        paths.add(f)
            report["windows_origin_paths"] = len(paths)
            for n in ("app.py", "session.py", "voice_worker.py"):
                verify(n, digest(root / n))
        else:
            verify("models/manifest.json", digest(release / "models/manifest.json"))
        av = json.loads(read("licenses/PyAV-17.0.0-origin.json"))
        for n, h in av["texts_sha256"].items():
            verify("licenses/" + n, h)
        (wheel,) = [v for n, v in av["wheels"].items() if ("win_amd64" in n) == win]
        native = wheel["native_members_sha256"]
        prefix = "runtime/Lib/site-packages/" if win else "_internal/"
        dirname = prefix + ("av.libs/" if win else "av/.dylibs/")
        require(
            {prefix + n for n in native} == {n for n in local if n.startswith(dirname)},
            "PyAV contents",
        )
        changed = []
        for n, h in sorted(native.items()):
            blob = read(prefix + n)
            if measured[prefix + n] != h:
                changed.append(n)
            if n == wheel["libavcodec"]["path"]:
                require(
                    b"FFmpeg version 8.0.1" in blob
                    and b"LGPL version 3 or later" in blob,
                    n,
                )
                require(
                    all(
                        (flag.encode() in blob) == present
                        for flag, present in wheel["libavcodec"][
                            "flags_present"
                        ].items()
                    ),
                    "libavcodec flags",
                )
        require(
            len(native) == (30 if win else 24) and len(changed) == (0 if win else 24),
            "PyAV differences",
        )
        report["pyav"] = {
            "members": len(native),
            "different_from_original_wheel": changed,
            "libavcodec": wheel["libavcodec"],
        }
        report["selected_sha256"] = measured
    return report


def run(args):
    root = args.root.resolve()
    release = args.release or root / "dist/release"
    protocols = root / "evidence"
    archives = load(protocols / "archives.json")
    identity = load(protocols / "data-028-identity.json")
    require(
        identity["version"] == "0.2.8"
        and digest(protocols / "archives.json") == identity["archive_protocol_sha256"],
        "protocols",
    )
    for n, h in identity["protocol_sha256"].items():
        require(digest(protocols / n) == h, n)
    docs = {}
    for n in ("NOTICES.md", "DATA.md", "OPERATOR-ru.md", "OPERATOR-kk.md"):
        docs[n] = digest(release / n)
        require(docs[n] == digest(root / "docs" / n), n)
    kit = data(
        root,
        release,
        None if args.archive_only else args.pdf_dir or root / "incoming/review",
        identity,
    )
    third = release / "third-party-src"
    sources = load(third / "sources.json")
    require(
        set(sources)
        == {
            "espeak-ng-724808c5a83f9ef95fdd0db886ba7ba537ff224a.tar.gz",
            "piper_tts-1.9.2.tar.gz",
        },
        "sources",
    )
    for n, r in sources.items():
        require(
            digest(third / n) == r["sha256"]
            and (third / n).stat().st_size == r["bytes"],
            n,
        )
    results = {}
    for name in LOCK:
        if "Windows" in name:
            installed = (
                args.windows
                or root
                / "build/Чистая проверка Windows 0.2.8/Новый пользователь/Samgai"
            )
        else:
            installed = (
                args.mac
                or root
                / "build/Проверка 0.2.8 macOS/Новый пользователь/Samgai.app/Contents/Resources"
            )
        results[name] = package(
            root,
            release,
            name,
            archives[name],
            identity,
            None if args.archive_only else installed,
            args.hash_zips,
            kit,
        )
    return {
        "version": "0.2.8",
        "verification_script_sha256": digest(Path(__file__)),
        "external_distribution_confirmed": False,
        "production_approved": False,
        "zip_sha256_recomputed": args.hash_zips,
        "protocol_sha256": {
            n: digest(protocols / n)
            for n in ("archives.json", "data-028-identity.json")
        },
        "docs_sha256": docs,
        "data": kit,
        "upstream_sources": sources,
        "applications": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=HERE.parents[1])
    parser.add_argument("--release", type=Path)
    parser.add_argument("--pdf-dir", type=Path)
    parser.add_argument("--windows", type=Path)
    parser.add_argument("--mac", type=Path)
    parser.add_argument(
        "--hash-zips",
        action="store_true",
        help="Also stream the two full archive digests",
    )
    parser.add_argument(
        "--archive-only",
        action="store_true",
        help="Skip unpacked copies and local, unpublished PDF inputs",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Compare with report.json in this directory",
    )
    opts = parser.parse_args()
    result = run(opts)
    if opts.check:
        expected = load(HERE / "report.json")
        if opts.archive_only:
            # Ignore only the two kinds of observations unavailable to
            # a reviewer with the delivered archives and source tree.
            expected["data"]["pdf_and_pending_checked"] = False
            for entry in expected["applications"].values():
                entry["installed_checked"] = False
        if opts.hash_zips:
            # run() already compared both observed SHA-256 values to LOCK.
            expected["zip_sha256_recomputed"] = True
        require(result == expected, "report mismatch")
        print(
            "PASS",
            "archive-only" if opts.archive_only else "installed and local inputs",
        )
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
