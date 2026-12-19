"""Offline candidate test command, with resumable checkpoints and strict release gate."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.release import (
    BUILD,
    OUT,
    MAC,
    WIN,
    SOURCE,
    DOCS,
    sha,
    require,
    unpack,
    run_mac,
    write_json,
)
from acceptance import FRESH_V7_INPUTS, FRESH_V8_INPUTS, FRESH_V9_INPUTS, load_cases

APP = BUILD / "Проверка 0.2.8 macOS/Новый пользователь/Samgai.app"
PROOFS = ROOT / "evidence"


def run(*args, log, env=None):
    p = subprocess.run(
        [sys.executable, *map(str, args)], cwd=ROOT, capture_output=True, env=env
    )
    (PROOFS / log).write_bytes(p.stdout + p.stderr)
    print(log, p.returncode, flush=True)
    if p.returncode:
        print((p.stdout + p.stderr).decode("utf8", "replace")[-630:], flush=True)
    return p.returncode


def contrast(resume):
    """Measure separately from ordinary suites and never overwrite the legacy raw file."""
    import runpy
    from scripts.report import CONTRAST, contrast_files, contrast_observation, contrast_result

    pending = PROOFS / ".contrast-028.pending"
    destination = PROOFS / CONTRAST
    archive = json.loads((PROOFS / "archives.json").read_bytes())[MAC]
    installed = json.loads((PROOFS / "installed-mac.json").read_bytes())
    require(sha(OUT / MAC) == archive["sha256"] == installed["archive_sha256"],
            "contrast needs the current installed archive")
    if resume and destination.is_file():
        previous, _ = contrast_observation(archive)
        if previous["status"] == "PASS":
            print("contrast PASS (verified checkpoint)", flush=True)
            return 0
    # Interrupted or failed launches leave this marker. Never fall back to a
    # previous record until a new complete measurement has been committed.
    pending.write_text(archive["sha256"] + "\n", "ascii")
    driver = contrast_files()
    payload = runpy.run_path(str(driver))["evaluate"]()
    raw = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    verdict = contrast_result(raw, archive)
    require(not destination.is_symlink(), CONTRAST)
    if destination.exists() and sha(destination) != verdict["sha256"]:
        previous = BUILD / "previous-contrast" / (sha(destination) + ".json")
        previous.parent.mkdir(parents=True, exist_ok=True)
        if not previous.exists():
            shutil.copyfile(destination, previous)
        require(sha(previous) == sha(destination), "contrast archive mismatch")
    with tempfile.TemporaryDirectory(dir=PROOFS) as space:
        staging = Path(space) / CONTRAST
        staging.write_bytes(raw)
        require(sha(staging) == verdict["sha256"], "contrast staging mismatch")
        staging.replace(destination)
    pending.unlink()
    for lang, measured in verdict["summary"].items():
        print("contrast", lang, measured["PASS"], "/ 18", measured["violations"], flush=True)
    print("contrast", verdict["status"], verdict["sha256"], flush=True)
    return 0 if verdict["status"] == "PASS" else 1


def ensure_inputs(directory, suite, *, generator=None, pinned=None):
    """Publish complete input corpora only. Preserve any damaged local copy."""
    cases_sha, cases = suite
    expected = {
        f"{lang}/{case['id']}-{index}.wav"
        for case in cases
        for lang in ("ru", "kk")
        for index in range(1, len(case[lang]) + 1)
    }
    shipped = PROOFS / directory.name
    if pinned is None and (shipped / "manifest.json").is_file():
        pinned = sha(shipped / "manifest.json")

    def verify(base):
        file = base / "manifest.json"
        require(not file.is_symlink() and file.is_file(), file)
        if pinned is not None:
            require(sha(file) == pinned, f"manifest identity: {base}")
        manifest = json.loads(file.read_bytes())
        require(manifest["cases_sha256"] == cases_sha, f"test identity: {base}")
        require(set(manifest["files"]) == expected, f"input coverage: {base}")
        for rel in expected:
            wav = base / rel
            require(not wav.parent.is_symlink() and not wav.is_symlink(), wav)
            require(wav.is_file() and sha(wav) == manifest["files"][rel]["sha256"], wav)

    require(not directory.is_symlink(), directory)
    if directory.exists():
        require(directory.is_dir(), directory)
        try:
            verify(directory)
            return
        except (ValueError, OSError, KeyError, TypeError) as exc:
            print("INVALID INPUTS", directory, str(exc), flush=True)

    directory.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        dir=directory.parent, prefix=f".{directory.name}-"
    ) as workspace:
        candidate = Path(workspace) / directory.name
        if shipped.exists():
            require(not shipped.is_symlink() and shipped.is_dir(), shipped)
            shutil.copytree(shipped, candidate, symlinks=True)
        else:
            require(generator is not None, f"missing source: {shipped}")
            require(
                run(generator, "--output", candidate, log="external.log") == 0,
                "formant synthesis",
            )
        verify(candidate)
        if directory.exists():
            archive = directory.parent / "previous-inputs"
            archive.mkdir(exist_ok=True)
            saved = Path(tempfile.mkdtemp(dir=archive)) / directory.name
            directory.rename(saved)
            print("PRESERVED INPUTS", saved, flush=True)
        candidate.rename(directory)


def logged_summaries(log, report):
    # Both summaries are printed even on a fully cached resume. A usage error
    # may leave a valid old JSON in place, but cannot print fresh summaries.
    lines = (PROOFS / log).read_text(errors="replace").splitlines()
    summary = report.get("summary", {})
    return set(summary) == {"ru", "kk"} and all(
        f"{lang} " + json.dumps(row, ensure_ascii=False) in lines
        for lang, row in summary.items()
    )


def trial(name, args):
    """A usage error and a finished subset both return 2 from acceptance.py."""
    out = BUILD / (name + ".json")
    rc = run(*args, "--output", out, log=name + ".log")
    if rc == 2:
        report = json.loads(out.read_bytes()) if out.is_file() else {}
        quick = "--quick" in args
        require(
            (quick or name == "text")
            and report.get("llm") is True
            and report.get("quick") is quick
            and report.get("partial") is quick
            and logged_summaries(name + ".log", report),
            f"{name} exit 2 without completed subset",
        )
        for lang, summary in report["summary"].items():
            expected = (84, 16) if name in ("text", "final") else (16, 0)
            require(
                (summary["PASS"], summary["NOT_RUN"]) == expected
                and summary["FAIL"] == summary["BLOCKED"] == 0
                and summary["llm_calls"] > 0,
                f"{name} exit 2 without completed {lang} subset",
            )
    if out.is_file():
        shutil.copyfile(out, PROOFS / (name + ".json"))
    return rc


def units():
    errors = []
    logs = []
    for args, log in [
        (["-m", "unittest", "discover", "-s", "tests", "-v"], "unit-final.log"),
        (
            [
                "-m",
                "unittest",
                "discover",
                "-s",
                "tests",
                "-p",
                "acceptance_checks.py",
                "-v",
            ],
            "runner-tests.log",
        ),
        (["evaluate.py", "--semantic"], "search-final.log"),
        (
            [
                "acceptance.py",
                "--encoder",
                "models/semantic",
                "--output",
                "evidence/semantic-final.json",
            ],
            "semantic-final.log",
        ),
    ]:
        logs.append(log)
        rc = run(*args, log=log)
        if args[0] == "acceptance.py":
            partial = json.loads((PROOFS / "semantic-final.json").read_bytes())
            if (
                partial.get("sha256") != load_cases()[0]
                or not logged_summaries(log, partial)
                or any(
                    r["PASS"] != 84 or r["FAIL"] or r["BLOCKED"] or r["NOT_RUN"] != 16
                    for r in partial["summary"].values()
                )
            ):
                errors.append("semantic coverage")
        if rc and not (rc == 2 and args[0] == "acceptance.py"):
            errors.append(log)
    for cmd, log in [
        (["node", "tests/keyboard.js"], "keyboard.log"),
        (["node", "tests/guide_keys.js"], "guide-keys.log"),
        ([sys.executable, "tests/acceptance_echo_checks.py"], "echo-tests.log"),
    ]:
        logs.append(log)
        try:
            probe = subprocess.run(cmd, capture_output=True, cwd=ROOT)
            (PROOFS / log).write_bytes(probe.stdout + probe.stderr)
            if probe.returncode:
                errors.append(log)
        except OSError:
            errors.append(log)
    if sys.platform == "darwin":
        logs += ["model-cpu.log", "model-command.log"]
        if run(OUT / "models/check.py", log="model-cpu.log"):
            errors.append("model-cpu")
        with tempfile.TemporaryDirectory(dir=BUILD) as sandbox:
            try:
                probe = subprocess.run(
                    [OUT / "Check-model.command"],
                    cwd=sandbox,
                    env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": sandbox},
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=180,
                )
                (PROOFS / "model-command.log").write_bytes(probe.stdout + probe.stderr)
                if probe.returncode or b"2/2 OK" not in probe.stdout:
                    errors.append("model-command")
            except (OSError, subprocess.TimeoutExpired) as exc:
                (PROOFS / "model-command.log").write_text(type(exc).__name__ + "\n")
                errors.append("model-command")
        write_json(
            PROOFS / "automated.json",
            dict(
                status="FAIL" if errors else "PASS",
                errors=errors,
                archive_sha256=sha(OUT / MAC),
                windows_archive_sha256=sha(OUT / WIN),
                manifest_sha256=sha(OUT / "models/manifest.json"),
                logs={
                    name: sha(PROOFS / name)
                    for name in logs
                    if (PROOFS / name).is_file()
                },
            ),
        )
    return errors


def session(name, resume):
    args = ["acceptance.py", "--installed", APP, "--dialogue", "installed"]
    if resume:
        # A first run can stop between marking final-in and writing case one.
        # The runner validates both that marker and any existing report.
        args += ["--resume"]
    if name.startswith("v7-"):
        args += ["--fresh-v7"]
    if name.startswith("v9-"):
        args += ["--fresh-v9"]
    if name.startswith("v8-"):
        args += ["--fresh-v8"]
    if name.startswith("v6-"):
        args += ["--fresh-v6"]
    if name.startswith("v5-"):
        args += ["--fresh-v5"]
    if name.startswith("v4-"):
        args += ["--fresh-v4"]
    if name.startswith("v3-"):
        args += ["--fresh-v3"]
    if name.startswith("fresh") or name == "alternate":
        args += ["--fresh"]
    if name.startswith("unseen"):
        args += ["--unseen"]
    if name == "regression":
        args += ["--independent"]
    if name in (
        "unseen-wav", "fresh-wav", "v3-wav", "v4-wav", "v5-wav", "v6-wav", "v7-wav", "v8-wav", "v9-wav", "final", "alternate"
    ):
        args += ["--quick", "--origin", "synthetic", "--asr", "giga-vosk"]
        if name == "final":
            args += ["--synthesize", "--wav", BUILD / "final-in"]
            if (BUILD / "seed.json").exists():
                source = BUILD / "previous-02/final-in"
                args += [
                    "--reuse-inputs",
                    BUILD / "seed.json",
                    source if source.exists() else BUILD / "fast",
                ]
            elif (PROOFS / "baseline-02/final-in/.samgai-synthetic").is_file():
                args += [
                    "--reuse-inputs",
                    PROOFS / "baseline-02/final.json",
                    PROOFS / "baseline-02/final-in",
                ]
        elif name == "alternate":
            directory = BUILD / "alternate-voices"
            ensure_inputs(
                directory,
                load_cases(fresh=True),
                pinned="db2d06898429224fa3f6c15a15a1de21fcebb89fb05954c32fea0b540e52fd83",
            )
            args += ["--wav", directory]
        else:
            fresh = name.startswith("fresh")
            external = BUILD / (
                "external-v9"
                if name.startswith("v9-")
                else "external-v8"
                if name.startswith("v8-")
                else "external-v7"
                if name.startswith("v7-")
                else "external-v6"
                if name.startswith("v6-")
                else "external-v5"
                if name.startswith("v5-")
                else "external-v4"
                if name.startswith("v4-")
                else "external-v3"
                if name.startswith("v3-")
                else "external-v2"
                if fresh
                else "external"
            )
            flags = {
                arg[2:].replace("-", "_"): True
                for arg in args
                if isinstance(arg, str) and arg.startswith(("--fresh", "--unseen"))
            }
            ensure_inputs(
                external,
                load_cases(**flags),
                generator="scripts/voice_" + external.name.replace("-", "_") + ".py",
                pinned={
                    "external-v7": FRESH_V7_INPUTS,
                    "external-v8": FRESH_V8_INPUTS,
                    "external-v9": FRESH_V9_INPUTS,
                }.get(external.name),
            )
            args += ["--wav", external]
    return trial(name, args)


def eligible_reverse_checkpoint(name, tiny):
    """Only resume a compatible reverse pass. Retain superseded evidence."""
    path = BUILD / f"reverse-{name}.json"
    if not path.is_file():
        return False
    prior = json.loads(path.read_bytes())
    current = json.loads((BUILD / f"{name}.json").read_bytes())
    meta = prior["metadata"]
    compatible = (
        not meta["only"]
        and ("pywhispercpp" in meta["reverse_components"]) == tiny
        and meta["protocol"]
        == {k: v for k, v in current.items() if k not in ("results", "summary")}
    )
    for rel, digest in meta["reverse_components"].items():
        if rel == "pywhispercpp":
            from importlib.metadata import PackageNotFoundError, version

            try:
                compatible &= version(rel) == digest
            except PackageNotFoundError:
                compatible = False
            continue
        component = (BUILD / "audio/experimental" if rel == "ggml-tiny-q5_1.bin" else ROOT) / rel
        if not component.resolve().is_relative_to(ROOT) or not component.is_file() or sha(component) != digest:
            compatible = False
            break
    for lang, rows in prior["results"].items():
        hashes = {
            f"{case['id']}-{idx}": step.get("output_sha256")
            for case in current["results"].get(lang, [])
            for idx, step in enumerate(case["steps"], 1)
        }
        if any(hashes.get(k) != v["sha256"] for k, v in rows.items()):
            compatible = False
    if compatible:
        return True
    older = BUILD / "previous-reverse"
    older.mkdir(exist_ok=True)
    path.replace(older / (path.stem + "-" + sha(path) + ".json"))
    return False


def gate():
    missing = []
    for f in [
        MAC,
        WIN,
        SOURCE,
        "SHA256SUMS",
        "models/manifest.json",
        "models/giga/model.int8.onnx",
        "models/giga/tokens.txt",
        "models/giga/LICENSE",
        "Check-model.command",
        "Check-model.ps1",
        "model-windows.json",
        "model-windows.sha256",
        "models/windows-cpu/route.exe",
        "model-files.sha256",
        "samples/index.html",
        "samples/review/index.html",
        "reports/text.json",
        "reports/regression.json",
        "reports/unseen-text.json",
        "reports/unseen-wav.json",
        "reports/reverse-unseen-wav.json",
        "reports/final.json",
        "reports/fresh-wav.json",
        "reports/fresh-text.json",
        "reports/reverse-final.json",
        "reports/reverse-fresh-wav.json",
        "reports/v4-text.json",
        "reports/v5-text.json",
        "reports/v6-text.json",
        "reports/v7-text.json",
        "reports/v8-text.json",
        "reports/v9-text.json",
        "reports/v4-wav.json",
        "reports/v5-wav.json",
        "reports/v6-wav.json",
        "reports/v7-wav.json",
        "reports/v8-wav.json",
        "reports/v9-wav.json",
        "reports/reverse-v4-wav.json",
        "reports/reverse-v5-wav.json",
        "reports/reverse-v6-wav.json",
        "reports/reverse-v7-wav.json",
        "reports/reverse-v8-wav.json",
        "reports/reverse-v9-wav.json",
        "reports/espeak-fresh-v7-manifest.json",
        "reports/espeak-fresh-v8-manifest.json",
        "reports/espeak-fresh-v9-manifest.json",
        "reports/v3-text.json",
        "reports/v3-wav.json",
        "reports/reverse-v3-wav.json",
        "reports/interactive.json",
        "reports/installed-mac.json",
        "reports/gui.json",
        "reports/automated.json",
        "reports/model-cpu.log",
        "reports/model-command.log",
        "reports/sockets.json",
        "data/demo.sqlite",
        "VERIFICATION.md",
        "results.json",
        *DOCS,
    ]:
        if not (OUT / f).is_file() or not (OUT / f).stat().st_size:
            missing.append(f)
    for lang in ("ru", "kk"):
        for f in (
            "1-question.wav",
            "1-answer.wav",
            "2-question.wav",
            "2-answer.wav",
            "3-question.wav",
            "3-answer.wav",
            "protocol.json",
            "dialogue.wav",
            "S091-input.wav",
            "S091-output.wav",
            "S091.json",
        ):
            if not (OUT / "samples" / lang / f).is_file():
                missing.append(lang + "/" + f)
    table = OUT / "SHA256SUMS"
    if table.exists():
        hashed = set()
        for row in table.read_text().splitlines():
            sig, path = row.split("  ", 1)
            file = OUT / path
            if (
                not file.resolve().is_relative_to(OUT.resolve())
                or not file.is_file()
                or sha(file) != sig
            ):
                missing.append(path + " SHA")
            hashed.add(path)
        for file in OUT.rglob("*"):
            if (
                file.is_file()
                and file != table
                and file.name != ".DS_Store"
                and file.relative_to(OUT).as_posix() not in hashed
            ):
                missing.append(str(file) + " not hashed")
    report = OUT / "results.json"
    if report.is_file():
        evidence = json.loads(report.read_bytes())
        for file in [MAC, WIN]:
            if not (OUT / file).is_file() or evidence.get("archives", {}).get(
                file, {}
            ).get("sha256") != sha(OUT / file):
                missing.append("delivery " + file)
            for lang in ("ru", "kk"):
                confirmed = evidence.get("acceptance", {}).get(file, {}).get(lang, {})
                if confirmed.get("PASS") != 100 or any(
                    confirmed.get(k) != 0 for k in ("NOT_RUN", "BLOCKED", "FAIL")
                ):
                    missing.append(file + " " + lang + " 100/100")
        mac = evidence.get("archives", {}).get(MAC, {})
        expected = {
            "protocol": 1,
            "platform": "macos-frozen",
            "files": {
                "engine": mac.get("runtime_sha256"),
                "manifest": mac.get("manifest_sha256"),
                "demo": mac.get("demo_sha256"),
            },
        }
        if not all(expected["files"].values()) or evidence.get("dialogue_runtime") != expected:
            missing.append("installed dialogue runtime")
        if evidence.get("suite_sha256") != load_cases(False)[0]:
            missing.append("suite_sha256")
        if evidence.get("version") != "0.2.8" or evidence.get("unseen_series") != "v9":
            missing.append("candidate or holdout version")
        if evidence.get("unseen_sha256") != load_cases(fresh_v9=True)[0]:
            missing.append("fresh-v9 SHA256")
        if evidence.get("reports", {}).get("espeak-fresh-v9-manifest.json") != FRESH_V9_INPUTS:
            missing.append("fresh-v9 WAV manifest SHA256")
        if evidence.get("v8_sha256") != load_cases(fresh_v8=True)[0]:
            missing.append("fresh-v8 SHA256")
        if evidence.get("reports", {}).get("espeak-fresh-v8-manifest.json") != FRESH_V8_INPUTS:
            missing.append("fresh-v8 WAV manifest SHA256")
        if evidence.get("v7_sha256") != load_cases(fresh_v7=True)[0]:
            missing.append("fresh-v7 SHA256")
        if evidence.get("reports", {}).get("espeak-fresh-v7-manifest.json") != FRESH_V7_INPUTS:
            missing.append("fresh-v7 WAV manifest SHA256")
        if evidence.get("v6_sha256") != load_cases(fresh_v6=True)[0]:
            missing.append("fresh-v6 SHA256")
        if evidence.get("v5_sha256") != load_cases(fresh_v5=True)[0]:
            missing.append("fresh-v5 SHA256")
        if evidence.get("v4_sha256") != load_cases(fresh_v4=True)[0]:
            missing.append("fresh-v4 SHA256")
        installed = evidence.get("mac_checks", {}).get("tests", [])
        if len(installed) != 10 or not all(t.get("passed") is True for t in installed) or not any(
            t.get("test") == "asr-giga" and t.get("removed") == "models/giga/model.int8.onnx"
            for t in installed
        ):
            missing.append("installed GigaAM integrity")
        gui_file = OUT / "reports/gui.json"
        gui = evidence.get("gui", {})
        if (gui.get("status") != "PASS" or gui.get("archive_sha256") != mac.get("sha256")
                or not gui_file.is_file() or json.loads(gui_file.read_bytes()) != gui):
            missing.append("current Mac GUI evidence")
        if evidence.get("eligible") is not True:
            missing.append("release not approved")
        automated = evidence.get("automated", {})
        bound = {
            "archive_sha256": MAC,
            "windows_archive_sha256": WIN,
            "manifest_sha256": "models/manifest.json",
        }
        if automated.get("status") != "PASS" or automated.get("errors") != []:
            missing.append("unit or model check")
        for key, name in bound.items():
            if not (OUT / name).is_file() or automated.get(key) != sha(OUT / name):
                missing.append("automated " + key)
        for name in [
            "unit-final.log",
            "runner-tests.log",
            "keyboard.log",
            "guide-keys.log",
            "echo-tests.log",
            "search-final.log",
            "semantic-final.log",
            "model-cpu.log",
            "model-command.log",
        ]:
            path = OUT / "reports" / name
            if not path.is_file() or automated.get("logs", {}).get(name) != sha(path):
                missing.append(name)
        for path in (OUT / "reports").glob("*.json"):
            if evidence.get("reports", {}).get(path.name) != sha(path):
                missing.append("unbound report " + path.name)
        from scripts.report import check_release_totals, contrast_passed
        if not contrast_passed(OUT / "reports", evidence):
            missing.append("contrast-028")
        try:
            check_release_totals(OUT / "reports", evidence)
        except (KeyError, TypeError, ValueError, OSError, IndexError) as exc:
            missing.append("release evidence " + str(exc))
        for lang in ("ru", "kk"):
            cases = evidence.get("mac_cases", {}).get(lang, [])
            if [c["id"] for c in cases] != [c["id"] for c in load_cases()[1]] or any(
                c.get("status") != "PASS" for c in cases
            ):
                missing.append(lang + " failed cases")
            for name, expected in [
                ("wav", 84),
                ("text", 84),
                ("interactive", 13),
                ("unseen_text", 16),
                ("unseen_wav", 16),
                ("v8_text", 16),
                ("v8_wav", 16),
                ("v7_text", 16),
                ("v7_wav", 16),
                ("v6_text", 16),
                ("v6_wav", 16),
                ("v5_text", 16),
                ("v5_wav", 16),
                ("v4_text", 16),
                ("v4_wav", 16),
                ("v3_text", 16),
                ("v3_wav", 16),
                ("v2_text", 16),
                ("v2_wav", 16),
                ("previous_holdout_wav", 16),
                ("previous_holdout_text", 16),
                ("regression", 16),
            ]:
                result = evidence.get(name, {}).get(lang, {})
                if (
                    result.get("PASS") != expected
                    or result.get("FAIL") != 0
                    or result.get("BLOCKED") != 0
                ):
                    missing.append(lang + " " + name)
        for key in (
            "fresh_phrases",
            "physical_audio",
            "mac_gui",
            "installed_mac",
            "local_checks",
            "native_windows",
            "network_isolation",
            "nvda",
            "native_speakers",
            "blind_users",
            "approved_data",
            "distribution_rights",
        ):
            if evidence.get("requirements", {}).get(key) != "PASS":
                missing.append(key)
    else:
        missing.append("mandatory test evidence missing")
    print("RELEASE BLOCKED" if missing else "ACCEPTED", ", ".join(missing), flush=True)
    return int(bool(missing))


def main():
    import os

    os.chdir(ROOT)
    p = argparse.ArgumentParser()
    p.add_argument(
        "stages",
        nargs="*",
        default=[
            "units",
            "extract",
            "observe",
            "contrast",
            "text",
            "regression",
            "final",
            "unseen-text",
            "unseen-wav",
            "fresh-text",
            "fresh-wav",
            "alternate",
            "v4-text",
            "v5-text",
            "v6-text",
            "v7-text",
            "v8-text",
            "v9-text",
            "v4-wav",
            "v5-wav",
            "v6-wav",
            "v7-wav",
            "v8-wav",
            "v9-wav",
            "v3-text",
            "v3-wav",
            "interactive",
            "reverse",
            "report",
            "gate",
        ],
    )
    p.add_argument("--resume", action="store_true")
    p.add_argument("--tiny", action="store_true")
    args = p.parse_args()
    PROOFS.mkdir(exist_ok=True)
    fail = []
    partial = []
    for stage in args.stages:
        print("STAGE", stage, flush=True)
        try:
            if stage == "extract":
                unpack()
            elif stage == "installed":
                run_mac()
            elif stage == "observe":
                if run(
                    "scripts/observe.py",
                    "--",
                    sys.executable,
                    "scripts/full.py",
                    "installed",
                    log="observe.log",
                ):
                    fail.append(stage)
            elif stage == "contrast":
                if contrast(args.resume):
                    fail.append(stage)
            elif stage == "units":
                fail.extend(units())
            elif stage == "interactive":
                if run(
                    "tests/interactive.py",
                    "--output",
                    "build/interactive.json",
                    *(
                        ["--reuse-inputs", str(PROOFS / "baseline-02/interactive.json")]
                        if (PROOFS / "baseline-02/interactive.json").is_file()
                        else []
                    ),
                    *(["--resume"] if args.resume else []),
                    log="interactive.log",
                ):
                    fail.append(stage)
            elif stage == "reverse":
                for name in (
                    "final",
                    "unseen-wav",
                    "fresh-wav",
                    "v3-wav",
                    "v4-wav",
                    "v5-wav",
                    "v6-wav",
                    "v7-wav",
                    "v8-wav",
                    "v9-wav",
                ):
                    resume = args.resume and eligible_reverse_checkpoint(
                        name, args.tiny
                    )
                    if run(
                        "tests/acceptance_reverse.py",
                        f"build/{name}.json",
                        "--output",
                        f"build/reverse-{name}.json",
                        *(["--tiny"] if args.tiny else []),
                        *(["--resume"] if resume else []),
                        log=f"reverse-{name}.log",
                    ):
                        fail.append(stage)
            elif stage == "report":
                if run("scripts/report.py", log="report.log"):
                    fail.append(stage)
                else:
                    from scripts.release import materials, source, checksums

                    materials()
                    source()
                    checksums()
            elif stage == "gate":
                if gate():
                    fail.append(stage)
            elif stage in (
                "alternate",
                "final",
                "text",
                "unseen-text",
                "unseen-wav",
                "regression",
                "fresh-text",
                "fresh-wav",
                "v4-text",
                "v5-text",
                "v6-text",
                "v7-text",
                "v8-text",
                "v9-text",
                "v4-wav",
                "v5-wav",
                "v6-wav",
                "v7-wav",
                "v8-wav",
                "v9-wav",
                "v3-text",
                "v3-wav",
            ):
                rc = session(stage, args.resume)
                if rc == 2:
                    partial.append(stage)
                elif rc:
                    fail.append(stage)
            else:
                raise ValueError(stage)
        except Exception as e:
            print(stage, "FAILED", type(e).__name__, str(e), flush=True)
            fail.append(stage)
    if partial:
        print("PARTIAL (completed subset, exit 2)", partial, flush=True)
    if fail:
        print("INCOMPLETE (failed or blocked)", fail, flush=True)
    return int(bool(fail or partial))


if __name__ == "__main__":
    sys.exit(main())
