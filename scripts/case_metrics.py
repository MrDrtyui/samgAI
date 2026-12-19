"""Pair an audio run with the same text run, without replacing any outcome."""

import re
from collections import Counter

from engine import normalize


def word_distance(reference, hypothesis):
    # One deletion, insertion or substitution costs one.
    prev = list(range(len(hypothesis) + 1))
    for i, left in enumerate(reference, 1):
        row = [i]
        for j, right in enumerate(hypothesis, 1):
            row.append(min(row[-1] + 1, prev[j] + 1, prev[j - 1] + int(left != right)))
        prev = row
    return prev[-1]


def analyze(speech, text, reverse):
    if speech["sha256"] != text["sha256"]:
        raise ValueError("Text and WAV suites differ")
    answer = {}
    for lang, cases in speech["results"].items():
        tags = Counter()
        metrics = Counter(
            dict(
                cases=0,
                words=0,
                edits=0,
                utterances=0,
                verbatim=0,
                uncertain_number=0,
                text_pass_voice_fail=0,
                text_and_voice_fail=0,
                text_fail_voice_pass=0,
                wrong_sourced_turns=0,
                spurious_names=0,
                spurious_numbers=0,
                reverse_numbers=0,
                reverse_number_diff=0,
                reverse_names=0,
                reverse_name_diff=0,
            )
        )
        unsafe = []
        for case, baseline in zip(cases, text["results"][lang], strict=True):
            if case["id"] != baseline["id"]:
                raise ValueError("Case identifiers differ")
            if case["status"] not in ("PASS", "FAIL"):
                continue
            metrics["cases"] += 1
            if case["status"] == "FAIL":
                if baseline["status"] == "PASS":
                    metrics["text_pass_voice_fail"] += 1
                elif baseline["status"] == "FAIL":
                    metrics["text_and_voice_fail"] += 1
            elif baseline["status"] == "FAIL":
                metrics["text_fail_voice_pass"] += 1
            for i, step in enumerate(case["steps"], 1):
                if step.get("input_sha256"):
                    lang_in = step.get("input_lang") or step.get("asr_lang") or lang
                    expected = normalize(step["input"], lang_in).split()
                    actual = normalize(step.get("transcript") or "", lang_in).split()
                    metrics["words"] += len(expected)
                    metrics["edits"] += word_distance(expected, actual)
                    metrics["utterances"] += 1
                    metrics["verbatim"] += int(expected == actual)
                    metrics["uncertain_number"] += int(
                        bool(step.get("uncertain_number"))
                    )
                    for name, key in (("number", "numbers"), ("surname", "names")):
                        if not step.get("expected_entities", {}).get(name) and step.get(
                            "actual_entities", {}
                        ).get(name):
                            metrics["spurious_" + key] += 1
                tags.update(
                    {re.split(r"[: ]", e, maxsplit=1)[0] for e in step["errors"]}
                )
                if step.get("source") and step["errors"]:
                    metrics["wrong_sourced_turns"] += 1
                    unsafe.append(
                        dict(
                            id=case["id"],
                            turn=i,
                            errors=step["errors"],
                            action=step.get("action"),
                        )
                    )
                proof = reverse["results"][lang].get(f"{case['id']}-{i}", {})
                if proof.get("status") in {"PASS", "FAIL", "BLOCKED"}:
                    for label, field in (("number", "number"), ("surname", "name")):
                        ref = proof.get("expected_entities", {}).get(label)
                        if ref:
                            metrics["reverse_" + field + "s"] += 1
                            if proof.get("actual_entities", {}).get(label) != ref:
                                metrics["reverse_" + field + "_diff"] += 1
        answer[lang] = dict(**metrics, tags=dict(tags), sourced_alerts=unsafe)
    return answer
