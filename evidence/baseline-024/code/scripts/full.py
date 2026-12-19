"""Offline candidate test command, with resumable checkpoints and strict release gate."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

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
from acceptance import load_cases

APP = BUILD / "Проверка 0.2.4 macOS/Новый пользователь/Samgai.app"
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
                or set(partial["summary"]) != {"ru", "kk"}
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
        import tempfile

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
    args = ["acceptance.py", "--installed", APP]
    out = BUILD / (name + ".json")
    if resume:
        # A first run can stop between marking final-in and writing case one.
        # The runner validates both that marker and any existing report.
        args += ["--resume"]
    if name.startswith("v5-"):
        args += ["--fresh-v5"]
    if name.startswith("v4-"):
        args += ["--fresh-v4"]
    if name.startswith("v3-"):
        args += ["--fresh-v3"]
    if name.startswith("fresh"):
        args += ["--fresh"]
    if name.startswith("unseen"):
        args += ["--unseen"]
    if name == "regression":
        args += ["--independent"]
    if name in ("unseen-wav", "fresh-wav", "v3-wav", "v4-wav", "v5-wav", "final"):
        args += ["--quick", "--origin", "synthetic", "--asr", "vosk"]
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
        else:
            fresh = name.startswith("fresh")
            external = BUILD / (
                "external-v5"
                if name.startswith("v5-")
                else "external-v4"
                if name.startswith("v4-")
                else "external-v3"
                if name.startswith("v3-")
                else "external-v2"
                if fresh
                else "external"
            )
            shipped = PROOFS / external.name
            if not external.exists() and (shipped / "manifest.json").is_file():
                shutil.copytree(shipped, external)
            if not (external / "manifest.json").is_file():
                require(
                    run(
                        "scripts/voice_external_v5.py"
                        if name.startswith("v5-")
                        else "scripts/voice_external_v4.py"
                        if name.startswith("v4-")
                        else "scripts/voice_external_v3.py"
                        if name.startswith("v3-")
                        else "scripts/voice_external_v2.py"
                        if fresh
                        else "scripts/voice_external.py",
                        "--output",
                        external,
                        log="external.log",
                    )
                    == 0,
                    "formant synthesis",
                )
            for path, record in json.loads((external / "manifest.json").read_bytes())[
                "files"
            ].items():
                require(sha(external / path) == record["sha256"], path)
            args += ["--wav", external]
    args += ["--output", out]
    rc = run(*args, log=name + ".log")
    if out.exists():
        shutil.copyfile(out, PROOFS / (name + ".json"))
    return rc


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
        "Check-model.command",
        "Check-model.ps1",
        "model-windows.json",
        "model-windows.sha256",
        "models/windows-cpu/route.exe",
        "model-files.sha256",
        "samples/index.html",
        "samples/review/index.html",
        "reports/final.json",
        "reports/fresh-wav.json",
        "reports/fresh-text.json",
        "reports/reverse-final.json",
        "reports/reverse-fresh-wav.json",
        "reports/v4-text.json",
        "reports/v5-text.json",
        "reports/v4-wav.json",
        "reports/v5-wav.json",
        "reports/reverse-v4-wav.json",
        "reports/reverse-v5-wav.json",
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
        if evidence.get("suite_sha256") != load_cases(False)[0]:
            missing.append("suite_sha256")
        if evidence.get("unseen_sha256") != load_cases(fresh_v5=True)[0]:
            missing.append("fresh-v5 SHA256")
        if evidence.get("v4_sha256") != load_cases(fresh_v4=True)[0]:
            missing.append("fresh-v4 SHA256")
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
            "v4-wav",
            "v5-wav",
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
            elif stage == "alternate":
                directory = BUILD / "alternate-voices"
                if (
                    not directory.exists()
                    and (PROOFS / "alternate-voices/manifest.json").is_file()
                ):
                    shutil.copytree(PROOFS / "alternate-voices", directory)
                file = directory / "manifest.json"
                require(
                    sha(file)
                    == "db2d06898429224fa3f6c15a15a1de21fcebb89fb05954c32fea0b540e52fd83",
                    "neural control manifest",
                )
                manifest = json.loads(file.read_bytes())
                require(
                    manifest["cases_sha256"] == load_cases(fresh=True)[0],
                    "v2 test identity",
                )
                for rel, row in manifest["files"].items():
                    require(sha(directory / rel) == row["sha256"], rel)
                if run(
                    "acceptance.py",
                    "--installed",
                    APP,
                    "--fresh",
                    "--quick",
                    "--origin",
                    "synthetic",
                    "--asr",
                    "vosk",
                    "--wav",
                    directory,
                    "--output",
                    BUILD / "alternate.json",
                    *(
                        ["--resume"]
                        if args.resume and (BUILD / "alternate.json").exists()
                        else []
                    ),
                    log="alternate.log",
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
                "final",
                "text",
                "unseen-text",
                "unseen-wav",
                "regression",
                "fresh-text",
                "fresh-wav",
                "v4-text",
                "v5-text",
                "v4-wav",
                "v5-wav",
                "v3-text",
                "v3-wav",
            ):
                if session(stage, args.resume):
                    fail.append(stage)
            else:
                raise ValueError(stage)
        except Exception as e:
            print(stage, "FAILED", type(e).__name__, str(e), flush=True)
            fail.append(stage)
    if fail:
        print("INCOMPLETE", fail, flush=True)
    return int(bool(fail))


if __name__ == "__main__":
    sys.exit(main())
