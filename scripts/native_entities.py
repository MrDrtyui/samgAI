"""Check inline Whisper Small results from a complete native synthetic WAV run.

No inference or decoding. Decisions cover the *recorded* reverse transcripts only.
The original protocol and audio files are never modified.
"""
import argparse
import hashlib
import json
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LANGS = ("ru", "kk")
CODES = {"PASS": 0, "FAIL": 1, "BLOCKED": 2}
SMALL = "faster-whisper-small"


def require(condition, why):
    if not condition:
        raise ValueError(why)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(path):
    def unique(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), "duplicate JSON key")
        return result

    raw = path.read_bytes()
    return json.loads(raw, object_pairs_hook=unique), hashlib.sha256(raw).hexdigest()


def load_rules(root):
    # CPython -I and Windows python312._pth omit the external source directory.
    # The caller has already verified Samgai-source.zip and the application ZIP.
    sys.path[:0] = [str(root / "tests"), str(root)]
    import acceptance_reverse as rules

    for mod, rel in ((rules, "tests/acceptance_reverse.py"),
                     (rules.a, "acceptance.py"), (rules.a.engine, "engine.py"),
                     (rules.speech, "speech.py")):
        require(Path(mod.__file__).resolve() == root / rel, "unexpected module " + rel)
    return rules


def identity(rules, data, root, installed):
    require(data["level"] == "wav" and data["origin"] == "synthetic"
            and data["asr"] == "giga-vosk" and data["llm"] is True
            and data["generated"] is False and data["quick"] is False
            and data["partial"] is False and data["lang"] is None
            and data["only"] is None, "complete native WAV protocol required")
    assets = installed / "Contents/Resources" if installed.suffix == ".app" else installed
    current = rules.a.installed_runtime(assets, "installed")
    require(current == data["dialogue_runtime"], "installed runtime mismatch")
    hashes = data["files"]
    for key, rel in (("demo", "demo.sqlite"), ("engine", "engine"), ("manifest", "manifest")):
        require(hashes["installed/" + rel] == current["files"][key], "runtime " + key)
    for name in ("acceptance.py", "engine.py", "session.py", "materials.py", "ru.py",
                 "speech.py", "voice_models.py"):
        require(sha(root / name) == hashes[name], "module changed " + name)
        if current["platform"] == "windows-embedded" and name != "acceptance.py":
            require(sha(assets / name) == hashes[name], "installed module " + name)
    flags = {flag: data.get(flag, False) for flag in rules.EXTERNAL_SUITES}
    require(data["independent"] is False and all(type(v) is bool for v in flags.values())
            and sum(flags.values()) <= 1, "unexpected suite")
    digest, cases = rules.a.load_cases(**flags)
    require(digest == data["sha256"], "case mismatch")
    return cases


def input_manifest(rules, data, evidence):
    """Anchor every input to the verified source archive, never just to the run."""
    if data["sha256"] == rules.a.HASHES["acceptance-v1"]:
        folder = evidence / "final-in"
        base, digest = read(evidence / "final.json")
        require(base["origin"] == "synthetic" and base["generated"] is True
                and base["sha256"] == data["sha256"]
                and (folder / ".samgai-synthetic").read_text("ascii").strip() == data["sha256"],
                "unexpected primary corpus")
        files = {f"{lang}/{case['id']}-{i}.wav": row["input_sha256"]
                 for lang, cases in base["results"].items() for case in cases
                 for i, row in enumerate(case["steps"], 1)}
    else:
        original, expected = rules.external_spec(data)
        folder = evidence / original.name
        manifest, digest = read(folder / "manifest.json")
        require(digest == expected and manifest["origin"] == "synthetic"
                and manifest["cases_sha256"] == data["sha256"]
                and manifest["synthesizer"] == "eSpeak NG"
                and manifest["neural_piper"] is False, "external corpus changed")
        files = {k: v["sha256"] for k, v in manifest["files"].items()}
    return folder, files, digest


def assess(rules, answer, transcript, step, lang, errors):
    # Reuse the release checker for facts, forbidden content, names, numbers and
    # unanchored text. Also reject insertions when no such entity was expected.
    result = rules.assess_content(answer, transcript, step, lang, errors)
    for entity in ("number", "surname"):
        if not result["expected_entities"][entity] and result["actual_entities"][entity]:
            errors.append("unexpected_" + entity)
            result["status"] = "FAIL"
    return result


def check_turn(rules, row, step, rel, inputs, outputs, input_sha):
    require(row["input"] == step["input"] and row["expected"] == step["actions"]
            and row["sources"] == step["sources"], "fixture mismatch " + rel)
    for folder, key in ((inputs, "input_sha256"), (outputs, "output_sha256")):
        path = folder / rel
        require(not folder.is_symlink() and not path.is_symlink() and path.is_file()
                and path.resolve().is_relative_to(folder.resolve())
                and sha(path) == row[key], "WAV mismatch " + rel)
    require(row["input_sha256"] == input_sha, "unrecognized stimulus " + rel)
    voices = {voice: lang for lang, voice in rules.speech.VOICES.items()}
    langs = [voices[k] for k in row["tts"]]
    require(langs and row["reverse_engine"] == [SMALL] * len(langs)
            and row["independent_asr"] is True and row["asr"] != SMALL
            and not row.get("reverse_skipped") and isinstance(row["answer"], str)
            and row["answer"].strip() and isinstance(row["reverse_text"], str)
            and type(row["errors"]) is list, "no full inline reverse ASR " + rel)
    errors = []
    if langs != ["kk", "ru"] and set(langs) != {step["voice"]}:
        errors.append("voice_language")
    if not row["reverse_text"].strip() or "reverse_transcription" in row["errors"]:
        errors.append("inline_reverse")
    lang = langs[0] if len(set(langs)) == 1 else None
    result = assess(rules, row["answer"], row["reverse_text"], step, lang, errors)
    return dict(result, input_sha256=input_sha, output_sha256=row["output_sha256"])


def check_cases(rules, cases, data, inputs, outputs, input_hashes):
    require(set(data["results"]) == set(data["summary"]) == set(LANGS), "missing language")
    required = {f"{lang}/{case['id']}-{i}.wav" for case in cases if case["layer"] == "speech"
                for lang in LANGS for i in range(1, len(case[lang]) + 1)}
    require(required == set(input_hashes), "unexpected input list")
    results, counts = {}, {}
    for lang in LANGS:
        rows = data["results"][lang]
        require([r["id"] for r in rows] == [c["id"] for c in cases], "incomplete cases " + lang)
        require(rules.a.stats(rows) == data["summary"][lang], "incorrect raw totals " + lang)
        results[lang] = {}
        for case, record in zip(cases, rows):
            if case["layer"] != "speech":
                require(record["status"] == "NOT_RUN" and record["steps"] == [], "non-speech row")
                continue
            require(record["dialogue"] == "installed" and record["status"] in ("PASS", "FAIL")
                    and len(record["steps"]) == len(case[lang]), "incomplete case " + case["id"])
            require((record["status"] == "PASS") == (not any(s["errors"] for s in record["steps"])),
                    "inconsistent case status " + case["id"])
            for i, (row, step) in enumerate(zip(record["steps"], case[lang]), 1):
                rel = f"{lang}/{case['id']}-{i}.wav"
                results[lang][rel] = check_turn(
                    rules, row, step, rel, inputs, outputs, input_hashes[rel]
                )
        counter = Counter(r["status"] for r in results[lang].values())
        counts[lang] = {s: counter[s] for s in CODES}
    require(sum(map(len, results.values())) == len(required) > 0, "turn count")
    status = next((s for s in ("FAIL", "BLOCKED") if any(c[s] for c in counts.values())), "PASS")
    return dict(status=status, summary=counts, results=results)


def audit(protocol, root, installed, expected_sha=None):
    info = {"status": "BLOCKED", "scope": "synthetic-inline-reverse", "version": 1,
            "checker_sha256": sha(Path(__file__))}
    try:
        data, digest = read(protocol)
        info["protocol_sha256"] = digest
        require(expected_sha is None or expected_sha == digest, "protocol SHA mismatch")
        rules = load_rules(root)
        info["rules_sha256"] = sha(Path(rules.__file__))
        cases = identity(rules, data, root, installed)
        inputs, hashes, input_sha = input_manifest(rules, data, root / "evidence")
        ordered = json.dumps(hashes, sort_keys=True).encode()
        info.update(cases_sha256=data["sha256"], input_manifest_sha256=input_sha,
                    input_set_sha256=hashlib.sha256(ordered).hexdigest(),
                    platform=data["dialogue_runtime"]["platform"], reverse_engine=SMALL)
        checked = check_cases(rules, cases, data, inputs, protocol.with_suffix(".audio"), hashes)
        require(sha(protocol) == digest, "protocol changed during review")
        info.update(checked)
    except (OSError, ImportError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        info["reason"] = f"{type(exc).__name__}: {exc}"
    return info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installed", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--expected-sha256", help="SHA-256 from the native test driver")
    parser.add_argument("protocols", type=Path, nargs="+")
    args = parser.parse_args()
    installed, out = args.installed.resolve(), args.output_dir.resolve()
    if args.expected_sha256 and len(args.protocols) != 1:
        parser.error("single protocol required with --expected-sha256")
    if out.is_relative_to(installed) or out.is_relative_to(ROOT / "evidence"):
        parser.error("use a separate test directory outside the application and its evidence")
    out.mkdir(parents=True, exist_ok=True)
    names = [out / (p.stem + ".entities.json") for p in args.protocols]
    if len(set(names)) != len(names) or any(p.exists() or p.is_symlink() for p in names):
        parser.error("choose a new output directory")
    exit_codes = []
    for path, dest in zip(args.protocols, names):
        result = audit(path, ROOT, installed, args.expected_sha256)
        with tempfile.NamedTemporaryFile(dir=out, delete=False, mode="w", encoding="utf8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(f.name, dest)
        print(dest, result["status"], result.get("summary", result.get("reason")))
        exit_codes.append(CODES[result["status"]])
    return 2 if 2 in exit_codes else max(exit_codes)


if __name__ == "__main__":
    sys.exit(main())
