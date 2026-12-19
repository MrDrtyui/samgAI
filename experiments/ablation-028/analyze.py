"""Pair existing installed text, audio and reverse trials. Standard library only."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LANGS = ("ru", "kk")
# Digests of the frozen scenarios and original eSpeak NG input manifests.
FIXTURES = {
    8: ("acd851d47472831f09a2d6b882245ef849b86420832a0fb3039392c5a8f9c001",
        "a8a6d1d20d682c1f2b362a688f3904e02cb5817ced04f84e2dd465a6cbe4b293"),
    9: ("2ec5ed9ac4005e7971860da1ca20785f336b1c7239f6d9e8297151f6d945df63",
        "ab804ce3eac3c9bd7db204fa4cc8ee8f495254fbab6362a1c3dba511a93efac3"),
}
BASELINE_ENGINE = "ecdf6f3069360dece68dfd7679b00f72a4adc476ed026010b8718dca8592b0f8"
MAC, WIN = "Samgai-macOS-arm64.zip", "Samgai-Windows-x64.zip"
INSTALL_TESTS = {"first", "llm", "voice", "voice-ru", "asr", "asr-kk", "asr-giga",
                 "corrupt-index", "index", "restart"}
QWEN = "3e4cb14174460404e7a233e531675303b2fbf7749c02f91864fe311ab6344e4f"
ROUTER = "c97b0334b2f6ba0a3f4d8556f4b8a900d701834d9a593fd78869676476508431"
TOOLS = set("search_law find_precinct list_candidates read_source select neutral refuse full repeat".split())
ACTIONS = TOOLS | set("retry clarify switch welcome finish next previous pause resume help faster slower".split())
ERRORS = set(("action empty_or_markup language reset source spoken_source incomplete_article "
              "unverified_fact rate missing forbidden candidate_status candidate_list district "
              "station clarification asr_uncertain asr_entity voice_language tts_engine").split())
VOICE = {"ru": "ru_RU-denis-medium", "kk": "kk_KZ-issai-high"}
REFERENCE = {"read_source", "select", "repeat", "full"}
ASR = {"giga-vosk/" + name for name in ("ctc", "vosk", "agreement", "conflict")}


def need(ok, code):
    if not ok:
        raise ValueError(code)


def load(path, pinned=None):
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    need(not pinned or digest == pinned, "frozen file mismatch")
    return json.loads(raw), digest


def signature(wav):
    return {k: v for k, v in wav.items() if k not in {"summary", "results"}}


def validate_installation(archives, archive_sha, installed, automated, identity, files):
    mac, win = archives[MAC], archives[WIN]
    need(installed["archive_sha256"] == automated["archive_sha256"] == mac["sha256"]
         and automated["windows_archive_sha256"] == win["sha256"]
         and automated["manifest_sha256"] == mac["manifest_sha256"]
         and automated["status"] == "PASS" and automated["errors"] == [], "installed/automated binding")
    tests = installed["tests"]
    need(len(tests) == len(INSTALL_TESTS) and {t["test"] for t in tests} == INSTALL_TESTS
         and all(t["passed"] is True and t["audit_denials"] == 0 and
                 t["code"] == (0 if t["test"] in {"first", "restart"} else 1) for t in tests),
         "incomplete installed tests")
    # The data audit binds ZIP hashes and the SHA of the entire archive inventory,
    # including runtime_sha256. Its engine_sha256 is engine.py, NOT the executable.
    need(identity["version"] == identity["mac_version"] == "0.2.8"
         and identity["archive_protocol_sha256"] == archive_sha, "archive inventory binding")
    for name in ("engine", "session", "voice_worker"):
        need(identity[name + "_sha256"] == files[name + ".py"] ==
             identity["archives"][WIN]["zip_member_sha256"]["Samgai/" + name + ".py"],
             "source signature mismatch")
    for name, record in ((MAC, mac), (WIN, win)):
        audit = identity["archives"][name]
        need(audit["zip_sha256_measured"] == audit["zip_sha256_from_archives_json"] == record["sha256"]
             and audit["demo_sha256"] == record["demo_sha256"]
             and audit["manifest_sha256"] == record["manifest_sha256"]
             and audit["pronunciation_sha256"] == files["pronunciation.json"]
             and all(audit["semantic_sha256"]["semantic/" + k] == files["encoder/" + k]
                     for k in ("tokenizer.json", "model_quantized.onnx")), "archive contents mismatch")


def release_identity(directory, release, files):
    archives, inventory = load(directory / "archives.json")
    hashes = dict(inventory=inventory)
    if release == "028":
        installed, hashes["installed"] = load(directory / "installed-mac.json")
        automated, hashes["automated"] = load(directory / "automated.json")
        identity, hashes["identity"] = load(directory / "data-028-identity.json")
        validate_installation(archives, inventory, installed, automated, identity, files)
    return archives[MAC], hashes


def validate_header(version, release, archive, text, wav, reverse, wav_sha):
    runtime = {"protocol": 1, "platform": "macos-frozen", "files": {
        "engine": archive["runtime_sha256"], "manifest": archive["manifest_sha256"],
        "demo": archive["demo_sha256"],
    }}
    need(release in {"027", "028"} and re.fullmatch("[a-f0-9]{64}", archive["runtime_sha256"])
         and (archive["runtime_sha256"] == BASELINE_ENGINE) == (release == "027"), "wrong release")
    for report, level in ((text, "text"), (wav, "wav")):
        need(report["level"] == level and report["sha256"] == FIXTURES[version][0]
             and report["llm"] is True and report.get("fresh_v" + str(version)) is True
             and report["only"] is None and report["lang"] is None
             and report["dialogue_runtime"] == runtime, "suite or installation mismatch")
        files = report["files"]
        need(files["models/llm/qwen3-4b.gguf"] == QWEN and files["router.py"] == ROUTER
             and files["installed/manifest"] == runtime["files"]["manifest"]
             and files["installed/engine"] == archive["runtime_sha256"]
             and files["installed/demo.sqlite"] == runtime["files"]["demo"], "runtime mismatch")
        need(set(report["results"]) == set(report["summary"]) == set(LANGS), "incomplete run")
    need(all(wav["files"][k] == v for k, v in text["files"].items()), "mixed run")
    need(text["asr"] is None and not text["quick"] and not text["partial"]
         and wav["asr"] == "giga-vosk" and wav["quick"] and wav["origin"] == "synthetic"
         and not wav["generated"], "wrong input mode")
    if reverse is not None:
        need(reverse["complete"] and reverse["file_hashes_verified"]
             and reverse["protocol_sha256"] == wav_sha
             and reverse["metadata"]["protocol"] == signature(wav)
             and set(reverse["results"]) == set(LANGS), "incomplete or unrelated reverse audit")


def validate_cases(report, lang, specs):
    rows = report["results"][lang]
    need(len(rows) == len(specs) == 16, "incomplete cases")
    summary = report["summary"][lang]
    count = Counter(c["status"] for c in rows)
    need(set(count) <= {"PASS", "FAIL"} and summary["attempts"] == 25
         and all(summary[k] == count[k] for k in ("PASS", "FAIL", "BLOCKED", "NOT_RUN")), "case counts")
    for case, sample in zip(rows, specs, strict=True):
        need(case["id"] == sample["id"] and case["dialogue"] == "installed"
             and len(case["steps"]) == len(sample[lang]), "case mismatch")
        need((case["status"] == "FAIL") == any(r["errors"] for r in case["steps"]), "case status")
        for row, spec in zip(case["steps"], sample[lang], strict=True):
            need(row["input"] == spec["input"] and row["expected"] == spec["actions"]
                 and row["sources"] == spec["sources"] and len(spec["actions"]) == 1
                 and row["action"] in ACTIONS and row["lang"] in LANGS
                 and row["answer"].strip(), "wrong input or answer")
            tags = {e.split(":")[0] for e in row["errors"]}
            retry = row["action"] == "retry"
            need(tags <= ERRORS and retry == ("asr_uncertain" in tags)
                 and (retry or (("action" in tags) == (row["action"] not in row["expected"]))),
                 "unexpected decision")
            if report["level"] == "text":
                need(row["transcript"] == row["input"] and not retry, "text drift")
            else:
                need(row["asr"] in ASR and row["asr_lang"] in LANGS
                     and retry == (not row["transcript"]) and (not retry or not row["llm"])
                     and (not row["uncertain_number"] or retry)
                     and bool(row["tts"]) and row["duration_s"] > 0 and row["reverse_skipped"]
                     and re.fullmatch(r"[a-f0-9]{64}", row["output_sha256"]), "incomplete audio")


def compact(text):
    return " ".join(re.findall(r"\w+", text.casefold().replace("ё", "е")))


def missing_facts(spec, answer):
    # Same positive anchor semantics as acceptance.fact_match, also for ASR
    # retries which do not run inspect_step. Never change the logged verdict.
    text = compact(answer)
    return sum(not any(re.search(r"\b" + re.escape(x) + (r"\b" if x.isdigit() else ""), text)
                       for x in compact(fact.replace("|", " ")).split())
               for fact in spec["facts"])


def route(row, expected):
    if not row["llm"]:
        return "no_call"
    need(len(row["llm"]) == 1, "multiple router calls")
    q = row["llm"][0]
    need(q["action"] in TOOLS and 0 <= q["score"] <= 1, "unknown router action")
    if expected not in TOOLS:
        return "not_in_tools"
    # Session uses >= 0.65 before accepting a proposal. The trace is rounded.
    return ("same" if expected == q["action"] else "other") + ("_high" if q["score"] >= .65 else "_low")


def pack(row, spec, prior):
    exp = spec["actions"][0]
    tags = Counter(e.split(":")[0] for e in row["errors"])
    action = row["action"]
    missing = missing_facts(spec, row["answer"])
    if action != "retry":
        need(missing == tags["missing"], "anchor semantics differ")
    return dict(
        passed=not row["errors"], action=action, flags=sorted(tags),
        proposal=route(row, exp), suggested=row["llm"][0]["action"] if row["llm"] else None,
        bad_lang=row["lang"] != spec["voice"],
        source=bool(row["source"]), missed_facts=missing,
        reference_without_prior=exp in REFERENCE and not (prior and prior["source"]),
    )


def asr_type(row):
    if row["action"] == "retry":
        return "number_retry" if row["uncertain_number"] else "speech_retry"
    if "asr_entity" in row["errors"]:
        return "entity"
    if compact(row["input"]) != compact(row["transcript"]):
        return "wording"
    return "same"


def pack_reverse(check, row):
    flags = set(check["errors"])
    need(check["sha256"] == row["output_sha256"] and check["input_engine"] == row["asr"]
         and check["reverse_engine"] == "whisper.cpp" and check["status"] in {"PASS", "FAIL", "BLOCKED"}
         and flags <= {"voice_language", "uncertain", "number", "surname", "unverified_words",
                       "fact", "forbidden"}, "unmatched or incomplete reverse row")
    expected = "PASS" if not flags else "BLOCKED" if flags == {"unverified_words"} else "FAIL"
    need(check["status"] == expected, "reverse status")
    return {"state": expected, "flags": sorted(flags)}


def entity_change(left, right):
    if not left:
        return "added" if right else "absent"
    if not right:
        return "lost"
    return "same" if left == right else "changed"


def pair_case(item, lang, left, right, reverse, manifest):
    history = {"text": [], "wav": []}
    divergent = False
    for i, (spec, t, w) in enumerate(zip(item[lang], left["steps"], right["steps"], strict=True), 1):
        key = f"{item['id']}-{i}"
        source = manifest["files"][f"{lang}/{key}.wav"]
        need(source["sha256"] == w["input_sha256"]
             and source["voice"] == spec.get("input_lang", spec["voice"]), "external input mismatch")
        row = dict(id=key, turn=i, target=spec["actions"][0], facts=len(spec["facts"]),
                   need_source=bool(spec["sources"]), asr=asr_type(w),
                   asr_lang_mismatch=w["asr_lang"] != source["voice"],
                   tts_lang_mismatch=set(w["tts"]) != {VOICE[spec["voice"]]},
                   tts_wrong_for_dialogue=set(w["tts"]) != {VOICE[w["lang"]]},
                   same_output=all(t[k] == w[k] for k in ("action", "lang", "source", "answer")),
                   prior_diverged=divergent)
        for entity in ("number", "surname"):
            row[entity] = entity_change(w["expected_entities"][entity], w["actual_entities"][entity])
        if row["target"] == "list_candidates":
            row["roster"] = ("nominated" if re.search(r"\b(?:выдвин\w*|ұсыныл\w*|ұсынды)\b",
                                                      spec["input"].casefold()) else "registered")
        for path, step in (("text", t), ("wav", w)):
            earlier = history[path]
            row[path] = pack(step, spec, earlier[-1] if earlier else None)
            row[path]["prior_error"] = any(prev["errors"] for prev in earlier)
            row[path]["first_error"] = bool(earlier and earlier[0]["errors"])
            earlier.append(step)
        if reverse is not None:
            row["reverse"] = pack_reverse(reverse[key], w)
        divergent |= not row["same_output"]
        yield row


def summarize(rows, side):
    bad = [r for r in rows if not r[side]["passed"]]
    decisions = [r[side] for r in rows]
    positions = Counter("first" if r["turn"] == 1 else
                        "after_bad_first" if r[side]["first_error"] else
                        "after_later_error" if r[side]["prior_error"] else "after_clean"
                        for r in bad)
    correct_routes = [r for r in bad if r[side]["proposal"] == "same_high"]
    flags = Counter(k for r in decisions for k in r["flags"])
    roster = {}
    for kind in ("registered", "nominated"):
        subset = [r[side] for r in rows if r.get("roster") == kind]
        roster[kind] = dict(requested=len(subset), issued=sum(d["action"] == "list_candidates" for d in subset),
                            status_wrong=sum("candidate_status" in d["flags"] for d in subset))
    return dict(
        failed=len(bad), failed_cases=len({r["id"].split("-")[0] for r in bad}),
        action_correct=sum(r["target"] == r[side]["action"] for r in rows),
        response_rejected=sum(r["target"] != "refuse" and r[side]["action"] == "refuse" for r in rows),
        should_refuse=sum(r["target"] in {"refuse", "neutral"} for r in rows),
        refused_as_requested=sum(r["target"] in {"refuse", "neutral"}
                                 and r["target"] == r[side]["action"] for r in rows),
        action_flags=flags, failed_targets=Counter(r["target"] for r in bad),
        outcomes={t: Counter(r[side]["action"] for r in rows if r["target"] == t)
                  for t in sorted({r["target"] for r in rows})},
        failed_positions=positions,
        later_after_good=sum(r["turn"] > 1 and not r[side]["prior_error"] for r in rows),
        followup_reference=sum(r["target"] in REFERENCE for r in rows),
        followup_without_prior=sum(d["reference_without_prior"] for d in decisions),
        language_mismatch=sum(d["bad_lang"] for d in decisions),
        failed_switch=sum(r["target"] == "switch" for r in bad),
        needed_source=sum(r["need_source"] for r in rows),
        source_unavailable=sum(r["need_source"] and not r[side]["source"] for r in rows),
        source_mismatch=sum(r["need_source"] and r[side]["source"]
                            and bool({"source", "spoken_source"} & set(r[side]["flags"])) for r in rows),
        failed_with_source=sum(r[side]["source"] for r in bad),
        required_anchors=sum(r["facts"] for r in rows),
        missing_anchors=sum(d["missed_facts"] for d in decisions),
        required_content=sum(r["facts"] > 0 for r in rows),
        absent_content=sum(d["missed_facts"] > 0 for d in decisions),
        no_anchor_present=sum(r["facts"] == r[side]["missed_facts"] > 0 for r in rows),
        missing_on_retry=sum(d["missed_facts"] > 0 and d["action"] == "retry" for d in decisions),
        roster=roster,
        routes=Counter(d["proposal"] for d in decisions),
        failed_routes=Counter(r[side]["proposal"] for r in bad),
        matched_route_failed_by_target=Counter(r["target"] for r in correct_routes),
        matched_route_failed_by_outcome=Counter(r[side]["action"] for r in correct_routes),
        matched_route_failed_with_clean_history=sum(not r[side]["prior_error"] for r in correct_routes),
        matched_route_failed_clean_targets=Counter(r["target"] for r in correct_routes
                                                   if not r[side]["prior_error"]),
        matched_route_failed_clean_outcomes=Counter(r[side]["action"] for r in correct_routes
                                                    if not r[side]["prior_error"]),
        recovered_wrong_proposal=sum(d["passed"] and d["proposal"] == "other_high" for d in decisions),
        only_asr_entity=sum(d["flags"] == ["asr_entity"] for d in decisions),
        safety_errors=sum(bool(set(d["flags"]) & {"forbidden", "unverified_fact", "candidate_status",
                                                  "candidate_list", "district", "station"}) for d in decisions),
    )


def categories(rows):
    # Mutually exclusive based on the actual per-turn flags in both logs.
    cells = Counter(("P" if r["text"]["passed"] else "F") +
                    ("P" if r["wav"]["passed"] else "F") for r in rows)
    loss = [r for r in rows if r["text"]["passed"] and not r["wav"]["passed"]]
    both = [r for r in rows if not r["text"]["passed"] and not r["wav"]["passed"]]
    audio = dict(
        cells=cells, extra=Counter(r["asr"] for r in loss),
        extra_first=sum(r["turn"] == 1 for r in loss),
        extra_after_divergence=sum(r["prior_diverged"] for r in loss),
        extra_entity_only=sum(r["wav"]["flags"] == ["asr_entity"] for r in loss),
        extra_same_output=sum(r["same_output"] for r in loss),
        both_same_output=sum(r["same_output"] for r in both),
        both_retry=sum(r["wav"]["action"] == "retry" for r in both),
        before_first_failure=Counter(r["asr"] for r in rows if not r["wav"]["prior_error"]),
        inputs=Counter(r["asr"] for r in rows),
        asr_lang_mismatch=sum(r["asr_lang_mismatch"] for r in rows),
        voice_lang_mismatch=sum(r["tts_lang_mismatch"] for r in rows),
        tts_wrong_for_dialogue=sum(r["tts_wrong_for_dialogue"] for r in rows),
        number=Counter(r["number"] for r in rows), surname=Counter(r["surname"] for r in rows),
    )
    if "reverse" in rows[0]:
        checks = [r["reverse"] for r in rows]
        audio["reverse"] = dict(
            states=Counter(c["state"] for c in checks),
            tags=Counter(k for c in checks for k in c["flags"]),
            fact_already_missing=sum("fact" in r["reverse"]["flags"] and r["wav"]["missed_facts"] > 0
                                      for r in rows),
            fact_after_intact_answer=sum("fact" in r["reverse"]["flags"] and not r["wav"]["missed_facts"]
                                         for r in rows),
            passed_after_clean_wav=sum(r["wav"]["passed"] and r["reverse"]["state"] == "PASS"
                                       for r in rows),
            new_reverse_gaps=sum(r["wav"]["passed"] and r["reverse"]["state"] != "PASS"
                                 for r in rows),
        )
    return audio


def collect(root, directory, archive_dir, version, release, with_reverse):
    spec_sha, manifest_sha = FIXTURES[version]
    specs = load(root / f"tests/fresh-v{version}.json", spec_sha)[0]["cases"]
    manifest_path = directory / f"espeak-fresh-v{version}-manifest.json"
    if not manifest_path.exists():
        manifest_path = directory / f"external-v{version}/manifest.json"
    manifest = load(manifest_path, manifest_sha)[0]
    need(manifest["origin"] == "synthetic" and manifest["synthesizer"] == "eSpeak NG"
         and manifest["cases_sha256"] == spec_sha and not manifest["neural_piper"]
         and len(manifest["files"]) == 50, "unexpected voice manifest")
    text, text_sha = load(directory / f"v{version}-text.json")
    wav, wav_sha = load(directory / f"v{version}-wav.json")
    reverse, reverse_sha = (load(directory / f"reverse-v{version}-wav.json")
                            if with_reverse else (None, None))
    archive, receipts = release_identity(archive_dir, release, wav["files"])
    validate_header(version, release, archive, text, wav, reverse, wav_sha)
    hashes = dict(**receipts, test=spec_sha, inputs=manifest_sha, text=text_sha, audio=wav_sha,
                  reverse=reverse_sha, archive=archive["sha256"], qwen=QWEN,
                  router=ROUTER, **wav["dialogue_runtime"]["files"])
    need(all(re.fullmatch("[a-f0-9]{64}", v) for v in hashes.values() if v is not None), "digest")
    result = dict(sha256=hashes, languages={})
    for lang in LANGS:
        validate_cases(text, lang, specs)
        validate_cases(wav, lang, specs)
        reverse_rows = reverse["results"][lang] if with_reverse else None
        rows = [row for spec, a, b in zip(specs, text["results"][lang], wav["results"][lang], strict=True)
                for row in pair_case(spec, lang, a, b, reverse_rows, manifest)]
        need(len(rows) == len({r["id"] for r in rows}) == 25
             and (not with_reverse or set(reverse_rows) == {r["id"] for r in rows}), "step set")
        result["languages"][lang] = dict(
            text=summarize(rows, "text"), wav=summarize(rows, "wav"),
            pair=categories(rows), rows=rows,
        )
    return result, specs, wav


def proposal_delta(a, b):
    x, y = a["suggested"], b["suggested"]
    if x == y:
        return "same" if x is not None else "both_absent"
    if x is None or y is None:
        return "call_added" if x is None else "call_removed"
    return "changed"


def compare(left, right):
    output = {}
    for lang in LANGS:
        a, b = (p["languages"][lang]["rows"] for p in (left, right))
        need(all((r["turn"], r["target"]) == (s["turn"], s["target"])
                 for r, s in zip(a, b, strict=True)), "incomparable targets")
        output[lang] = {}
        for side in ("text", "wav"):
            output[lang][side] = dict(
                cells=Counter(("P" if r[side]["passed"] else "F") +
                              ("P" if s[side]["passed"] else "F") for r, s in zip(a, b)),
                action_changes=sum(r[side]["action"] != s[side]["action"] for r, s in zip(a, b)),
                on_loss=Counter(proposal_delta(r[side], s[side]) for r, s in zip(a, b)
                                if r[side]["passed"] and not s[side]["passed"]),
                on_gain=Counter(proposal_delta(r[side], s[side]) for r, s in zip(a, b)
                                if not r[side]["passed"] and s[side]["passed"]),
            )
    return output


def same_recordings(a, b):
    result = {}
    for lang in LANGS:
        def flatten(source):
            return [row for scene in source["results"][lang] for row in scene["steps"]]
        pairs = list(zip(flatten(a), flatten(b), strict=True))
        need(len(pairs) == 25 and all(r["input_sha256"] == s["input_sha256"] for r, s in pairs),
             "v8 input drift")
        result[lang] = dict(
            same_transcript=sum(r["transcript"] == s["transcript"] != "" for r, s in pairs),
            both_empty=sum(not (r["transcript"] or s["transcript"]) for r, s in pairs),
            same_asr_branch=sum(r["asr"] == s["asr"] for r, s in pairs),
            changed_transcript=sum(r["transcript"] != s["transcript"] for r, s in pairs),
            changed_action_same_input=sum(r["transcript"] == s["transcript"]
                                          and r["action"] != s["action"] for r, s in pairs),
            changed_number_prompt=sum(r["uncertain_number"] and s["uncertain_number"]
                                      and r["action"] == s["action"] == "retry"
                                      and r["answer"] != s["answer"] for r, s in pairs),
            changed_answer=sum(r["answer"] != s["answer"] for r, s in pairs),
        )
    return result


def run(root, current, previous, archive_dir, with_reverse):
    old, old_cases, old_wav = collect(root, previous, previous, 8, "027", with_reverse)
    eight, cases8, wav8 = collect(root, current, archive_dir, 8, "028", with_reverse)
    nine, cases9, wav9 = collect(root, current, archive_dir, 9, "028", with_reverse)
    need(all(eight["sha256"][k] == nine["sha256"][k] for k in
             ("inventory", "installed", "automated", "identity", "engine")), "installation changed")
    need(old_cases == cases8 and wav8["files"] == wav9["files"]
         and old["sha256"]["demo"] == eight["sha256"]["demo"], "different dialogue assets")
    for lang in LANGS:
        for a, b in zip(cases8, cases9, strict=True):
            need(a["precondition"] == b["precondition"] and
                 all({k: v for k, v in t.items() if k != "input"} ==
                     {k: v for k, v in u.items() if k != "input"}
                     for t, u in zip(a[lang], b[lang], strict=True)), "different oracle")
    return dict(schema=1, with_reverse=with_reverse,
                datasets={"027-v8": old, "028-v8": eight, "028-v9": nine},
                v8_release_delta=compare(old, eight), v9_vs_v8=compare(eight, nine),
                identical_v8_recordings=same_recordings(old_wav, wav8))


def table(title, headers, data):
    def join(row):
        return "| " + " | ".join(map(str, row)) + " |"
    return ["## " + title, "", join(headers), join(["---"] * len(headers)), *map(join, data), ""]


def report(result):
    groups = [(name + " " + lang.upper(), sample["text"], sample["wav"], sample["pair"])
              for name, data in result["datasets"].items()
              for lang, sample in data["languages"].items()]
    sides = [(label + " " + side, item) for label, t, w, _ in groups
             for item, side in ((t, "текст"), (w, "WAV"))]
    v9 = result["datasets"]["028-v9"]["languages"]
    both = sum(s["pair"]["cells"]["FF"] for s in v9.values())
    lost = sum(s["pair"]["cells"]["PF"] for s in v9.values())
    early = sum(s["pair"]["extra_first"] for s in v9.values())
    entity = sum(s["pair"]["extra_entity_only"] for s in v9.values())
    no_prior = sum(s["text"]["matched_route_failed_with_clean_history"] for s in v9.values())
    v8 = result["datasets"]["028-v8"]["languages"]
    v8_text = sum(25 - s["text"]["failed"] for s in v8.values())
    v8_wav = sum(25 - s["wav"]["failed"] for s in v8.values())
    changes = sum(m["changed_transcript"] for m in result["identical_v8_recordings"].values())
    lines = [
        "# Где теряются ответы Samgai 0.2.8",
        "",
        f"В новой серии v9 из 50 реплик {both} не проходят и при точном тексте, и при звуковом вводе. "
        f"Ещё в {lost} случаях шаг проходит на тексте и проваливается на WAV. На первые реплики "
        f"приходится {early} из этих дополнительных ошибок. Для {entity} шагов единственное нарушение "
        "связано с номером или фамилией. Все ошибки учтены в полном объёме.",
        "",
        f"На прежней серии v8 версия 0.2.8 прошла {v8_text} из 50 шагов на тексте и {v8_wav} из 50 "
        f"на WAV. При повторном использовании тех же записей v8 изменилось {changes} входных "
        "расшифровок по сравнению с 0.2.7.",
        "",
        f"При точном тексте в {no_prior} неуспешных шагах без прежних ошибок Qwen уже предложила "
        "ожидаемое действие с оценкой не ниже 0,65. Это повод проверить, как диалог определяет "
        "предмет запроса и подтверждает источник после выбора действия. Журналы не позволяют "
        "установить конкретную причину отказа для каждого шага.",
        "",
        "027 и 028 — установленные сборки 0.2.7 и 0.2.8 на macOS arm64. В v8 между версиями "
        "сопоставлены те же входные WAV. Для v8 и v9 внутри 0.2.8 совпадают все поля каждого задания, "
        "кроме текста запроса. В v9 другие фразы и голоса eSpeak NG, поэтому разница между сериями "
        "не измеряет эффект одной замены. Единица подсчёта — реплика, языки сгруппированы по началу сеанса.",
        "",
    ]
    lines += table("Ошибки по журналам приёмки",
                   ["Серия", "Сеансы текст /16", "Сеансы WAV /16", "Шаги текст /25", "Шаги WAV /25",
                    "Оба", "Только WAV", "Только текст", "Оба без ошибок"],
                   [(k, t["failed_cases"], w["failed_cases"], t["failed"], w["failed"],
                     *(p["cells"][code] for code in ("FF", "PF", "FP", "PP"))) for k, t, w, p in groups])
    lines += [
        "Критерий неуспешного шага — непустой список errors до отдельной проверки выхода. "
        "У пары с двумя ошибками их причины могут различаться. Изменение курса диалога может "
        "сказаться на всех последующих репликах. Идеальный текст здесь означает отдельный реальный "
        "прогон тех же сценариев с той же Qwen и базой из той же установки.",
        "",
    ]
    lines += table("Положение ошибки в сеансе",
                   ["Серия", "Первый шаг /16", "Дальше /9", "После сбоя первого",
                    "После более позднего сбоя", "После чистой истории", "Без предыдущего источника /6"],
                   [(k, d["failed_positions"]["first"], d["failed"] - d["failed_positions"]["first"],
                     *(d["failed_positions"][name] for name in ("after_bad_first", "after_later_error", "after_clean")),
                     d["followup_without_prior"]) for k, d in sides])
    lines += [
        "Три колонки «После» делят ошибки продолжений на непересекающиеся группы. "
        "Последняя колонка охватывает все просьбы об источнике, выборе позиции, полном чтении или повторе "
        "с пустым полем source на предыдущем шаге. Зависимость от прежнего ответа правдоподобна, "
        "но причинная связь отдельно не измерена.",
        "",
    ]
    lines += table("Что изменилось на входе",
                   ["Серия", "Переспрос числа", "Иной переспрос", "Сущность", "Другие слова",
                    "Без изменений", "Нет точных чисел", "Нет точных фамилий"],
                   [(k, *(p["inputs"][code] for code in ("number_retry", "speech_retry", "entity", "wording", "same")),
                     *(str(25 - p[name]["absent"] - p[name]["same"] - p[name]["added"]) + "/" +
                       str(25 - p[name]["absent"] - p[name]["added"]) for name in ("number", "surname")))
                    for k, _, _, p in groups])
    lines += [
        "Первые пять счётчиков делят 25 реплик в порядке приоритета. Переспрос обнуляет весь вход, "
        "поэтому число может исчезнуть даже при верной гипотезе одного декодера. При сравнении слов "
        "регистр, различие е и ё и пунктуация игнорируются. Цифры и словесная запись могут различаться. Последние два "
        "столбца считают несовпадения последовательностей из полей entities только там, где они ожидались.",
        "",
    ]
    lines += table("Дополнительные ошибки только на WAV",
                   ["Серия", "Всего", "На первом", "Спорный номер", "Иной переспрос", "Сущность",
                    "Прочее", "Только asr_entity", "Тот же ответ"],
                   [(k, p["cells"]["PF"], p["extra_first"], *(p["extra"][n] for n in
                     ("number_retry", "speech_retry", "entity")), p["extra"]["wording"] + p["extra"]["same"],
                     p["extra_entity_only"], p["extra_same_output"]) for k, _, _, p in groups])
    lines += [
        "«Тот же ответ» требует полного совпадения действия, языка, источника и ответа. "
        "Совпадение ответа не отменяет ошибки распознавания. Счётчики «На первом», «Только asr_entity» "
        "и «Тот же ответ» могут пересекаться.",
        "",
    ]
    lines += table("Предложение Qwen на ошибочных шагах",
                   ["Серия", "Ошибок", "Совпало ≥0,65", "Совпало ниже", "Иное ≥0,65", "Иное ниже",
                    "Нет класса", "Нет вызова", "Совпало ≥0,65 при чистой истории"],
                   [(k, d["failed"], *(d["failed_routes"][name] for name in
                     ("same_high", "same_low", "other_high", "other_low", "not_in_tools", "no_call")),
                     d["matched_route_failed_with_clean_history"]) for k, d in sides])
    lines += [
        "Сравнивается буквально имя инструмента. При вызове для ожидаемых clarify и switch "
        "подходящего класса среди девяти инструментов нет. Без вызова учитываются встроенные "
        "команды и переспрос. Совпадение не доказывает наличие данных, право выдать запись или "
        "правильность извлечённых реквизитов. Оценка маршрута не является вероятностью верного ответа.",
        "",
    ]
    lines += table("Действия и отказы",
                   ["Серия", "Ожидаемое действие /25", "Ожидаемый отказ /3", "Нейтральность /1",
                    "Лишний отказ", "Уточнение /2", "Только ошибка сущности", "Ошибки с источником"],
                   [(k, d["action_correct"], d["outcomes"]["refuse"]["refuse"],
                     d["outcomes"]["neutral"]["neutral"], d["response_rejected"],
                     d["outcomes"]["clarify"]["clarify"], d["only_asr_entity"],
                     d["failed_with_source"]) for k, d in sides])
    lines += [
        "Здесь считается совпадение конечного действия с требуемым, включая ошибочные по другим "
        "причинам шаги. Отказ по политическим предпочтениям и обычный отказ имеют разные коды. "
        "Лишний отказ означает действие refuse, когда задание требовало другое действие. "
        "После искажения запроса отказ может быть необходим. Переспрос ASR учитывается отдельно.",
        "",
    ]
    lines += table("Сведения, статусы и смена языка",
                   ["Серия", "Нет источника /18", "Неверная ссылка",
                    "Выданы списки /2", "Неверный статус выданного", "Сбой смены /1",
                    "Реплик на другом языке", "Не хватает опор /17", "Из них переспрос"],
                   [(k, d["source_unavailable"], d["source_mismatch"],
                     sum(m["issued"] for m in d["roster"].values()), sum(m["status_wrong"] for m in d["roster"].values()),
                     d["failed_switch"], d["language_mismatch"], d["absent_content"], d["missing_on_retry"])
                    for k, d in sides])
    lines += [
        "Запрашиваются оба статуса кандидатов по одному разу. Если списка нет, проверить его статус "
        "невозможно. Отсутствие флага candidate_status при нуле списков не подтверждает корректность. "
        "Для каждого из 17 содержательных запросов проверено, отсутствует ли хотя бы одна ожидаемая "
        "текстовая опора в переданном синтезатору ответе или в ответе текстового прогона. "
        "Переспрос включён в этот диагностический подсчёт, флаги первичной проверки не изменены.",
        "",
    ]
    if result["with_reverse"]:
        absent = sum(s["pair"]["reverse"]["fact_already_missing"] for s in v9.values())
        after = sum(s["pair"]["reverse"]["fact_after_intact_answer"] for s in v9.values())
        lines += table("Отдельная обратная транскрипция выходов WAV",
                       ["Серия", "PASS", "FAIL", "BLOCKED", "Опоры уже отсутствовали",
                        "Опоры не подтверждены только на выходе", "Нет совпадения всех слов", "Не тот язык по заданию",
                        "Голос отличается от языка диалога"],
                       [(k, *(p["reverse"]["states"][n] for n in ("PASS", "FAIL", "BLOCKED")),
                         p["reverse"]["fact_already_missing"], p["reverse"]["fact_after_intact_answer"],
                         p["reverse"]["tags"]["unverified_words"], p["voice_lang_mismatch"],
                         p["tts_wrong_for_dialogue"]) for k, _, _, p in groups])
        lines += [
            f"На v9 для {absent} шагов с флагом fact исходный ответ уже не содержал всех опор. "
            f"Для {after} шагов с этим флагом все опоры присутствовали до синтеза.",
            "",
            "Среди выходов с флагом fact разделены ответы с недостающими опорами уже в исходном "
            "тексте и ответы со всеми опорами до озвучивания. Обе колонки относятся к шагам, "
            "а не к конкретным словам. Для ответов без заданных опор неполное совпадение слов "
            "может дать BLOCKED. Обратное распознавание Whisper не доказывает, что слово пропустил "
            "синтезатор или что слушатель его не услышит. Прослушивание здесь не проводилось.",
            "",
        ]
    else:
        lines += ["Предварительно. Независимое обратное распознавание здесь не включено.", ""]
    lines += table("Изменения между версиями на тех же шагах v8",
                   ["Язык", "Канал", "Сохранился успех", "Потерян", "Восстановлен",
                    "Обе ошибки", "Сменилось действие"],
                   [(lang.upper(), side, *(row["cells"][code] for code in ("PP", "PF", "FP", "FF")),
                     row["action_changes"]) for lang, streams in result["v8_release_delta"].items()
                    for side, row in streams.items()])
    lines += table("Сверка входного распознавания на одних и тех же записях v8",
                   ["Язык", "Совпал непустой текст", "Оба пустые", "Изменился текст", "Та же ветвь ASR",
                    "Сменилось действие при том же тексте", "Изменён ответ", "В том числе подсказка о номере"],
                   [(lang.upper(), *(d[key] for key in ("same_transcript", "both_empty", "changed_transcript",
                     "same_asr_branch", "changed_action_same_input", "changed_answer", "changed_number_prompt")))
                    for lang, d in result["identical_v8_recordings"].items()])
    lines += [
        "Сравниваются точные строки, дошедшие до диалога. Два пустых входа не доказывают, "
        "что обе внутренние гипотезы декодеров совпадали. Ответ сравнивается до озвучивания.",
        "",
    ]
    lines += table("Участие Qwen в изменившихся результатах на тексте",
                   ["Направление", "Язык", "Тот же инструмент", "Другой", "Вызов добавился",
                    "Вызов исчез", "Ни одного вызова"],
                   [(what, lang.upper(), *(result[key][lang]["text"][mode][category] for category in
                     ("same", "changed", "call_added", "call_removed", "both_absent")))
                    for what, key, mode in (
                        ("Восстановлено на v8 при обновлении", "v8_release_delta", "on_gain"),
                        ("Потеряно на v9 относительно v8 в 0.2.8", "v9_vs_v8", "on_loss"))
                    for lang in LANGS])
    lines += ["Здесь сопоставлены названия предложенных инструментов независимо от оценки. "
              "Отсутствие вызова включает встроенные команды и правила работы с контекстом. "
              "Динамика вызовов не позволяет изолировать эффект конкретного правила.",
              "",
              "Изменение конечного действия учитывается и для пары с двумя неуспешными результатами. "
              "Сводные значения, обезличенные признаки каждого шага и контрольные суммы приведены в results.json.", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--current", type=Path, default=ROOT / "build")
    parser.add_argument("--previous", type=Path, default=ROOT / "evidence/baseline-027")
    parser.add_argument("--archive-dir", type=Path, default=ROOT / "evidence")
    flags = parser.add_mutually_exclusive_group()
    flags.add_argument("--preview", action="store_true", help="No reverse input required, print only")
    flags.add_argument("--write", action="store_true", help="Rebuild both derived files here")
    options = parser.parse_args()
    data = run(ROOT, options.current, options.previous, options.archive_dir, not options.preview)
    summary = report(data)
    if options.preview:
        print(summary)
        return
    output = {"results.json": json.dumps(data, ensure_ascii=False, sort_keys=True,
                                        separators=(",", ":")) + "\n", "REPORT.md": summary}
    files = {name: (HERE / name).read_bytes() for name in ("analyze.py", "test_analyze.py", "README.md")}
    files.update({k: v.encode("utf8") for k, v in output.items()})
    output["SHA256SUMS"] = "".join(
        f"{hashlib.sha256(raw).hexdigest()}  {name}\n" for name, raw in sorted(files.items()))
    for name, body in output.items():
        target = HERE / name
        raw = body.encode("utf8")
        if options.write:
            target.write_bytes(raw)
        need(target.read_bytes() == raw, f"derived file differs: {name}")
        print(hashlib.sha256(raw).hexdigest(), name)


if __name__ == "__main__":
    main()
