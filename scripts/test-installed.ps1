#requires -Version 5.1
# Run from PowerShell x64 on an offline test PC. Never deploys, edits the
# application, switches network interfaces or changes the execution policy.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$App,
    [ValidateSet('Verify','Smoke','Integrity','Text','Wav','Regression','UnseenText','UnseenWav','FreshText','FreshWav','V3Text','V3Wav','V4Text','V4Wav','V5Text','V5Wav','V6Text','V6Wav','V7Text','V7Wav','V8Text','V8Wav','V9Text','V9Wav','All')]
    [string]$Mode = 'Smoke',
    [string]$OutDir,
    [string]$Archive,
    [switch]$Resume
)
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT' -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64' -or -not [Environment]::Is64BitProcess) {
    throw 'Use x64 PowerShell on Windows x64.'
}
if ($Resume -and -not $OutDir) { throw 'Use -Resume with the previous -OutDir.' }
$root = (Get-Item -LiteralPath $App).FullName
$python = Join-Path $root 'runtime\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Incomplete Windows package.' }
if (-not $OutDir) { $OutDir = Join-Path $env:TEMP ('Samgai-' + [guid]::NewGuid().ToString('N')) }
$target = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutDir)
$zip = '-'
if ($Archive) { $zip = (Get-Item -LiteralPath $Archive).FullName }
$again = if ($Resume) { 'yes' } else { 'no' }

# ASCII here-string for both Windows PowerShell 5.1 and PowerShell 7.
# All paths go through argv, including spaces and non-ASCII characters.
$driver = @'
import hashlib
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
import zipfile
from contextlib import closing
from pathlib import Path

EXTERNAL = {
    "UnseenWav": ("external", "921e8db3bac33cdb9f99b17bb0f5b4f6dd83332e78b526a4ee5a80f3b774e439"),
    "FreshWav": ("external-v2", "839ad5f8d0ae611ced3e850c91fddb5cedc402e1567f08a6c67350172afb7d12"),
    "V4Wav": ("external-v4", "a8008889d40346384a3bc6f9e72aa95a2cdf3b9b0cf119c16f3079e61645e4ee"),
    "V5Wav": ("external-v5", "bcc8d669853b8db4d55d43eb032ad28c4d49b358e84dde55d4cbad9cf8486b32"),
    "V6Wav": ("external-v6", "1a59ed50378f7f423a619443580a3dcaaef0107d5247281d51c54a1db25ffd2c"),
    "V8Wav": ("external-v8", "a8a6d1d20d682c1f2b362a688f3904e02cb5817ced04f84e2dd465a6cbe4b293"),
    "V9Wav": ("external-v9", "ab804ce3eac3c9bd7db204fa4cc8ee8f495254fbab6362a1c3dba511a93efac3"),
    "V7Wav": ("external-v7", "2f36cd74c21899d9627295fb1931f08234114e939b810cab4a6ad752841ef614"),
    "V3Wav": ("external-v3", "721cefd4973fa4afb3d536237144c5969d15f3931b2c1a4decd214e03e0214a6"),
}
STAGES = ["Smoke", "Integrity", "Text", "Wav", "Regression", "UnseenText", "UnseenWav",
          "FreshText", "FreshWav", "V3Text", "V3Wav","V4Text", "V4Wav","V5Text","V5Wav","V6Text","V6Wav","V7Text","V7Wav","V8Text","V8Wav","V9Text","V9Wav"]
CONTROL = ["Samgai.exe", "windows_entry.py", "giga.py", "runtime/python.exe", "demo.sqlite",
           "models/runner/route.exe", "models/manifest.json"]


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(file):
    with file.open("rb") as h:
        return hashlib.file_digest(h, "sha256").hexdigest()


def save(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", "utf8")
    temp.replace(path)


def verify(app, archive, source, suite):
    info = json.loads((app / "windows-build.json").read_bytes())
    require(info["static"] == "pass" and info["architecture"] == "amd64", "incomplete build")
    require(not info["missing"] and not info["missing_packages"], "missing files")
    for name in CONTROL:
        require(digest(app / name) == info["sha256"][name], name)
    identity = {"build_sha256": digest(app / "windows-build.json"),
                "checksums": info["sha256"], "archive": "NOT_RUN"}
    sources = {}
    for file in sorted(app.glob("*.py")):
        sources[file.name] = digest(file)
        if suite:
            src = source / ("native" if file.name == "windows_entry.py" else "") / file.name
            require(digest(src) == sources[file.name], "source mismatch " + file.name)
    identity["modules"] = sources
    if archive:
        print("Comparing every extracted file with ZIP ...", flush=True)
        archive_hash = digest(archive)
        table = archive.parent / "SHA256SUMS"
        if table.is_file():
            entries = [line.split("  ", 1) for line in table.read_text("utf8").splitlines()]
            require([h for h, name in entries if name == archive.name] == [archive_hash],
                    "archive checksum")
        expected = set()
        with zipfile.ZipFile(archive) as bundle:
            for entry in bundle.infolist():
                if entry.is_dir():
                    continue
                head, _, rel = entry.filename.partition("/")
                file = app / rel
                require(head == "Samgai" and rel not in expected and file.resolve().is_relative_to(app),
                        "unexpected ZIP entry")
                expected.add(rel)
                require(file.stat().st_size == entry.file_size, rel)
                with bundle.open(entry) as stream:
                    require(hashlib.file_digest(stream, "sha256").hexdigest() == digest(file), rel)
        actual = {p.relative_to(app).as_posix() for p in app.rglob("*") if p.is_file()}
        require(actual == expected, "extra or missing files")
        identity["archive"] = dict(sha256=archive_hash, files=len(expected),
                                   matched_table=table.is_file())
    return identity


def inputs(source, stage, corpus):
    evidence = source / "evidence"
    if stage in EXTERNAL:
        name, expected = EXTERNAL[stage]
        folder = evidence / name
        manifest = folder / "manifest.json"
        require(digest(manifest) == expected, "external manifest")
        data = json.loads(manifest.read_bytes())
        require(data["cases_sha256"] == digest(corpus) and data["origin"] == "synthetic"
                and data["synthesizer"] == "eSpeak NG" and data["neural_piper"] is False,
                "manifest provenance")
        records = data["files"]
        hashes = {key: value["sha256"] for key, value in records.items()}
    else:
        folder = evidence / "final-in"
        data = json.loads((evidence / "final.json").read_bytes())
        require(data["origin"] == "synthetic" and data["sha256"] == digest(corpus), "final corpus")
        hashes = {f"{lang}/{case['id']}-{i}.wav": row["input_sha256"]
                  for lang, cases in data["results"].items() for case in cases
                  for i, row in enumerate(case["steps"], 1)}
    required = {f"{lang}/{case['id']}-{i}.wav"
                for case in json.loads(corpus.read_bytes())["cases"] if case["layer"] == "speech"
                for lang in ("ru", "kk") for i in range(1, len(case[lang]) + 1)}
    require(required == set(hashes), "WAV list mismatch")
    for name, value in hashes.items():
        require(digest(folder / name) == value, "input " + name)
    return folder, hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


def run(cmd, app, log):
    start = time.perf_counter()
    with log.open("xb") as stream:
        result = subprocess.run(cmd, cwd=app, stdout=stream, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL)
    return {"exit": result.returncode, "log": log.name, "log_sha256": digest(log),
            "audit_denials": log.read_bytes().count(b"NETWORK BLOCKED"),
            "elapsed_s": round(time.perf_counter() - start, 3)}


def smoke(app, directory):
    results = []
    for attempt in (1, 2):
        target = directory / str(attempt)
        log = directory / f"launch-{attempt}.log"
        cmd = [app / "Samgai.exe", "--demo", "--self-check", "--samples", target]
        launch = run(cmd, app, log)
        results.append(launch)
        launch["status"] = "FAIL"
        if launch["exit"] or launch["audit_denials"] or b"SELF-CHECK OK" not in log.read_bytes():
            continue
        for lang in ("ru", "kk"):
            folder = target / lang
            data = json.loads((folder / "protocol.json").read_bytes())
            require(len(data) == 3, "incomplete WAV self-check")
            for row in data:
                require(row["synthetic"] and row["lang"] == lang and row["duration_s"] > 0,
                        "invalid WAV protocol")
                require([digest(folder / row[k]) for k in ("input", "output")] == row["sha256"],
                        "WAV hash mismatch")
            extra = json.loads((folder / "S091.json").read_bytes())
            launch[lang] = {"protocol_sha256": digest(folder / "protocol.json"),
                            "S091_content": "PASS" if extra["content_ok"] is True else "FAIL",
                            "S091_network": "NOT_RUN"}
        launch["status"] = "PASS"
    success = all(r["status"] == "PASS" and
                  all(r[lang]["S091_content"] == "PASS" for lang in ("ru","kk")) for r in results)
    return {"launches": results, "status": "PASS" if success else "FAIL"}


def integrity(app, directory):
    # Modifications stay inside a new disposable copy. Do not use hard links.
    records = []
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        clone = Path(temp) / "Samgai"
        shutil.copytree(app, clone)
        cmd = [clone / "Samgai.exe", "--demo", "--self-check"]
        held = Path(temp) / "held"
        for name, file in [
            ("llm", "models/llm/qwen3-4b.gguf"),
            ("voice-ru", "models/tts-ru/ru_RU-denis-medium.onnx"),
            ("voice-kk", "models/tts-kk/kk_KZ-issai-high.onnx"),
            ("asr-ru", "models/vosk-ru/am/final.mdl"),
            ("asr-kk", "models/vosk-kk/am/final.mdl"),
            ("asr-giga", "models/giga/model.int8.onnx"),
            ("index", "demo.sqlite"),
            ("corrupt-index", "demo.sqlite"),
        ]:
            target = clone / file
            log = directory / (name + ".log")
            target.rename(held)
            try:
                if name == "corrupt-index":
                    shutil.copyfile(held, target)
                    with closing(sqlite3.connect(target)) as db, db:
                        db.execute("DELETE FROM idx WHERE rowid=(SELECT min(rowid) FROM idx)")
                result = run(cmd, clone, log)
                stdout = log.read_bytes().replace(b"\\", b"/")
                expected = (result["exit"] == 1 and file.encode() in stdout
                            and b"SELF-CHECK OK" not in stdout)
            finally:
                held.replace(target)
            records.append(dict(result, test=name, file=file,
                                passed=expected and not result["audit_denials"]))
        log = directory / "restored.log"
        result = run(cmd, clone, log)
        restored = not result["exit"] and b"SELF-CHECK OK" in log.read_bytes()
        records.append(dict(result, test="restored", passed=restored and not result["audit_denials"]))
    return {"tests": records, "status": "PASS" if all(r["passed"] for r in records) else "FAIL"}


def check_inline(app, source, report, directory, result):
    # Keep the raw test result, including failures, and bind a separate review
    # of every turn to this attempt's exact protocol and native runtime.
    stage = report.stem
    raw_status = result["status"]
    result["inline_status"] = raw_status
    proof = directory / (stage + ".entities.json")
    args = [sys.executable, "-IB", "-X", "utf8", source / "scripts/native_entities.py",
            "--installed", app, "--output-dir", directory,
            "--expected-sha256", result["sha256"], report]
    review = {"status": "BLOCKED"}
    try:
        review.update(run(args, app, directory / (stage + ".entities.log")))
        data = json.loads(proof.read_bytes())
        state = data["status"]
        require(data["protocol_sha256"] == result["sha256"] == digest(report)
                and data["checker_sha256"] == digest(source / "scripts/native_entities.py")
                and data["scope"] == "synthetic-inline-reverse"
                and review["exit"] == {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[state]
                and not review["audit_denials"], "invalid supplemental proof")
        if state != "BLOCKED":
            require(data["rules_sha256"] == digest(source / "tests/acceptance_reverse.py")
                    and data["input_set_sha256"] == result["input_set_sha256"]
                    and data["platform"] == "windows-embedded"
                    and data["reverse_engine"] == "faster-whisper-small", "invalid checker")
            for lang in ("ru", "kk"):
                counts = data["summary"][lang]
                expected = 134 if stage == "Wav" else 25
                require(sum(counts.values()) == expected
                        and len(data["results"][lang]) == expected, "incomplete review")
                if state == "PASS":
                    require(counts["PASS"] == expected, "false pass")
        review.update(status=state, file=proof.name, sha256=digest(proof),
                      summary=data.get("summary", {}), reason=data.get("reason"))
    except Exception as exc:
        review.update(status="BLOCKED", reason=str(exc))
    result["supplement"] = review
    if raw_status == "PASS":
        result["status"] = review["status"]


def acceptance(app, source, stage, target, directory, resume):
    switches, corpus = [], "acceptance-v1"
    if stage.startswith("V9"):
        switches, corpus = ["--fresh-v9"], "fresh-v9"
    elif stage.startswith("V8"):
        switches, corpus = ["--fresh-v8"], "fresh-v8"
    elif stage.startswith("V7"):
        switches, corpus = ["--fresh-v7"], "fresh-v7"
    elif stage.startswith("V6"):
        switches, corpus = ["--fresh-v6"], "fresh-v6"
    elif stage.startswith("V5"):
        switches, corpus = ["--fresh-v5"], "fresh-v5"
    elif stage.startswith("V4"):
        switches, corpus = ["--fresh-v4"], "fresh-v4"
    elif stage.startswith("V3"):
        switches, corpus = ["--fresh-v3"], "fresh-v3"
    elif stage.startswith("Fresh"):
        switches, corpus = ["--fresh"], "fresh-v2"
    elif stage.startswith("Unseen"):
        switches, corpus = ["--unseen"], "unseen"
    elif stage == "Regression":
        switches, corpus = ["--independent"], "acceptance-independent-v1"
    fixture = source / "tests" / (corpus + ".json")
    report = target / (stage + ".json")
    require(not report.exists() or resume, "use -Resume or a new output directory")
    input_hash = None
    if stage.endswith("Wav"):
        folder, input_hash = inputs(source, stage, fixture)
        switches.extend(["--wav", folder, "--origin", "synthetic", "--asr", "giga-vosk"])
    if resume:
        switches.append("--resume")
    cmd = [sys.executable, "-IB", "-X", "utf8", source / "acceptance.py",
           "--installed", app, "--dialogue", "installed", "--output", report, *switches]
    result = run(cmd, app, directory / (stage + ".log"))
    result.update(status="FAIL", input_set_sha256=input_hash)
    if report.is_file():
        data = json.loads(report.read_bytes())
        result.update(sha256=digest(report), summary=data.get("summary", {}))
        require(data["sha256"] == digest(fixture), "invalid test suite")
        runtime = data.get("dialogue_runtime", {})
        require(runtime.get("platform") == "windows-embedded" and runtime.get("protocol") == 1,
                "dialogue runtime missing")
        expected = dict(demo="demo.sqlite", manifest="models/manifest.json",
                        engine="Samgai.exe", python="runtime/python.exe")
        expected.update({n + ".py": n + ".py" for n in (
            "app", "checks", "session", "engine", "router", "materials", "ru")})
        require(runtime.get("files") == {k: digest(app / v) for k, v in expected.items()},
                "dialogue runtime mismatch")
        require(all(row.get("dialogue") == "installed"
                    for cases in data["results"].values() for row in cases
                    if row["status"] == "PASS"), "non-native dialogue result")
        suite_flags = {"independent": "acceptance-independent-v1", "unseen": "unseen",
                       "fresh": "fresh-v2", "fresh_v3": "fresh-v3", "fresh_v4": "fresh-v4",
                       "fresh_v5": "fresh-v5", "fresh_v6": "fresh-v6", "fresh_v7": "fresh-v7",
                       "fresh_v8": "fresh-v8", "fresh_v9": "fresh-v9"}
        require(all(data.get(flag, False) is (corpus == stem)
                    for flag, stem in suite_flags.items()), "invalid series header")
        require(data.get("level") == ("wav" if stage.endswith("Wav") else "text")
                and data.get("asr") == ("giga-vosk" if stage.endswith("Wav") else None)
                and data.get("llm") is True and data.get("partial") is False,
                "invalid test mode")
        n = 84 if corpus == "acceptance-v1" else 16
        skipped = 16 if corpus == "acceptance-v1" else 0
        if not result["audit_denials"] and result["exit"] == (2 if skipped else 0) and all(
            result["summary"].get(lang, {}).get("PASS") == n and
            result["summary"][lang]["NOT_RUN"] == skipped and
            not (result["summary"][lang]["FAIL"] or result["summary"][lang]["BLOCKED"])
            for lang in ("ru", "kk")
        ):
            result["status"] = "PASS"
        if stage.endswith("Wav"):
            check_inline(app, source, report, directory, result)
    return result


def main():
    _, app, out, mode, archive, again, script = sys.argv
    app, target, script = (Path(p).resolve() for p in (app, out, script))
    source = script.parent.parent
    archive = None if archive == "-" else Path(archive).resolve()
    resume = again == "yes"
    require(not target.is_relative_to(app), "choose a folder outside the app")
    require(os.name == "nt" and sys.maxsize > 2**32 and sys.version_info[:2] == (3,12),
            "requires bundled Windows x64 Python")
    require(Path(sys.executable).resolve() == app / "runtime/python.exe", "wrong runtime")
    mode = next(s for s in ["All", "Verify", *STAGES] if s.lower() == mode.lower())
    suite = mode not in ("Verify", "Smoke", "Integrity")
    stages = STAGES if mode == "All" else [mode]
    print("Output:", target, flush=True)
    if not resume:
        target.mkdir(parents=True, exist_ok=False)
    marker = target / "identity.json"
    if resume:
        require(marker.is_file(), "missing checkpoint")
    identity = verify(app, archive, source, suite)
    identity["script_sha256"] = digest(script)
    identity["mode"] = mode
    if suite:
        identity["acceptance_sha256"] = digest(source / "acceptance.py")
        if any(stage.endswith("Wav") for stage in stages):
            identity["supplement_sha256"] = digest(source / "scripts/native_entities.py")
            identity["reverse_rules_sha256"] = digest(source / "tests/acceptance_reverse.py")
    if resume:
        require(json.loads(marker.read_bytes()) == identity, "changed files: start a new directory")
    else:
        save(marker, identity)
    attempt = target / ("attempt-" + str(time.time_ns()))
    attempt.mkdir()
    os.environ.update(SAMGAI_HOME=str(attempt / "profile"), HF_HOME=str(attempt / "hf"),
                      HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", SAMGAI_AUDIT="1",
                      HF_HUB_DISABLE_TELEMETRY="1")
    import windows_entry
    missing = windows_entry.gui_requirement()
    report = {"cpu": platform.processor(), "os": platform.platform(), "mode": mode,
              "identity_sha256": digest(marker), "gui_missing": missing,
              "status": "INCOMPLETE", "stages": {key: {"status":"NOT_RUN"} for key in stages},
              "manual": {k:"NOT_RUN" for k in ("GUI", "physical_audio", "network_isolation",
                                                "NVDA", "native_speakers", "blind_users")},
              "release": "NOT_EVALUATED"}
    path = attempt / "report.json"
    save(path, report)
    print("Report:", path, flush=True)
    if missing:
        print("Missing GUI prerequisite:", missing, flush=True)
    for stage in stages:
        print("Running", stage, flush=True)
        try:
            if stage == "Verify":
                result = {"status":"PASS"}
            elif stage == "Smoke":
                result = smoke(app, attempt)
            elif stage == "Integrity":
                result = integrity(app, attempt)
            else:
                result = acceptance(app, source, stage, target, attempt, resume)
        except Exception as exc:
            traceback.print_exc()
            result = {"status":"BLOCKED", "reason":str(exc)}
        report["stages"][stage] = result
        print(stage, result["status"], flush=True)
        save(path, report)
    statuses = [r["status"] for r in report["stages"].values()]
    report["status"] = "FAIL" if "FAIL" in statuses else (
        "BLOCKED" if missing or "BLOCKED" in statuses else "PASS")
    save(path, report)
    print("Requested checks:", report["status"], "(not release acceptance)")
    return {"PASS":0, "FAIL":1, "BLOCKED":2}[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
'@
$driver | & $python '-IB' '-X' 'utf8' '-' $root $target $Mode $zip $again $PSCommandPath
exit $LASTEXITCODE
