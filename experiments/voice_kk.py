"""Paired ASR experiment on fixed KK-side WAV. One process, no LLM and no synthesis."""

import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import acceptance as a
from engine import Encoder, normalize
from session import Dialogue, QUIET
from speech import load_wav, speech_like
from voice_worker import LocalModels

LARGE = ROOT / "build/audio/experimental/vosk-large-kk"
LANG = "kk"


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def error_count(reference, hypothesis):
    gold, got = normalize(reference).split(), normalize(hypothesis).split()
    prev = list(range(len(got) + 1))
    for i, s in enumerate(gold, 1):
        cur = [i]
        for j, t in enumerate(got, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + int(s != t)))
        prev = cur
    return prev[-1], len(gold)


def recognition(models, pcm, lang):
    if not speech_like(pcm):
        return dict(
            text="", lang=lang, engine="vosk", confidence=0, uncertain_number=False
        )
    return models.transcribe(pcm, lang, "vosk", "")


def score(case, models, inputs, encoder, snapshots, work):
    env = case["precondition"]
    rows = []
    with tempfile.TemporaryDirectory(dir=work) as td:
        index = a.fixture(env, Path(td), encoder, snapshots)
        dialog = Dialogue(index, demo=not env.startswith("work-"), router=None)
        for i, step in enumerate(case[LANG]):
            index.now = a.clock(env, i)
            if not dialog.lang:
                dialog.lang = LANG
            stem = f"{case['id']}-{i + 1}"
            wav = inputs / (stem + ".wav")
            expected = step["input"]
            if models is None:
                hypothesis = expected
                start_lang = dialog.lang
                asr_ms = 0
                hit = {}
            else:
                start_lang = dialog.lang
                pcm = load_wav(wav)
                start = time.perf_counter()
                hit = recognition(models, pcm, dialog.lang)
                asr_ms = round((time.perf_counter() - start) * 1000, 2)
                hypothesis = hit["text"] if not hit["uncertain_number"] else ""
            edits, words = error_count(expected, hypothesis)
            fields = a.entities(expected)
            actual = a.entities(hypothesis)
            errors = []
            if fields != actual:
                errors.append("asr_entity")
            if not hypothesis:
                action = "retry"
                errors.append("asr_uncertain")
                answer = (
                    dialog.say(
                        "Повторите номер по словам.", "Нөмірді сөзбен қайталаңыз."
                    )
                    if hit.get("uncertain_number")
                    else dialog.say(
                        QUIET,
                        "Сөз түсініксіз. Бос орын пернесін басып, белгіден кейін қайталаңыз.",
                    )
                )
                source = ""
            else:
                rate = dialog.rate
                answer = dialog.respond(hypothesis)
                action = dialog.action
                source = dialog.last.source
                errors.extend(a.inspect_step(step, dialog, answer, rate))
            expected_names = [f for f in step["facts"] if a.entities(f)["surname"]]
            rows.append(
                dict(
                    id=stem,
                    reference=expected,
                    text=hypothesis,
                    asr_ms=asr_ms,
                    recognition=hit,
                    selected=start_lang,
                    spoken_language=step.get("input_lang", step["voice"]),
                    lang=dialog.lang,
                    edits=edits,
                    words=words,
                    expected_entities=fields,
                    actual_entities=actual,
                    expected_actions=step["actions"],
                    action=action,
                    answer=answer,
                    source=source,
                    sources=step["sources"],
                    source_ok=bool(source)
                    and not any(e in errors for e in ("source", "spoken_source")),
                    expected_surnames=expected_names,
                    surnames_in_answer=a.entities(answer)["surname"],
                    surname_facts_ok=all(
                        a.fact_match(f, answer) for f in expected_names
                    ),
                    errors=errors,
                    passed=not errors,
                )
            )
    return dict(
        id=case["id"],
        group=case["group"],
        steps=rows,
        passed=all(r["passed"] for r in rows),
    )


def summary(cases):
    rows = [r for x in cases for r in x["steps"]]

    def counts(group):
        errors = sum(r["edits"] for r in group)
        words = sum(r["words"] for r in group)
        return dict(
            clips=len(group),
            edits=errors,
            words=words,
            wer=errors / words if words else None,
            exact=sum(r["edits"] == 0 for r in group),
        )

    def entities(key):
        required = [r for r in rows if r["expected_entities"][key]]
        return dict(
            required=len(required),
            correct=sum(
                r["expected_entities"][key] == r["actual_entities"][key]
                for r in required
            ),
            inserted=sum(
                not r["expected_entities"][key] and bool(r["actual_entities"][key])
                for r in rows
            ),
        )

    hearing = [r for r in rows if r["asr_ms"]]
    uncertain = [r["id"] for r in rows if r["action"] == "retry"]

    def classification(r):
        return r["action"] in r["expected_actions"]

    return dict(
        cases=len(cases),
        cases_ok=sum(c["passed"] for c in cases),
        asr=counts(rows),
        kk_spoken=counts([r for r in rows if r["spoken_language"] == "kk"]),
        ru_spoken=counts([r for r in rows if r["spoken_language"] == "ru"]),
        input_numbers=entities("number"),
        input_surnames=entities("surname"),
        surname_answers_required=sum(bool(r["expected_surnames"]) for r in rows),
        surname_answers_complete=sum(
            bool(r["expected_surnames"]) and r["surname_facts_ok"] for r in rows
        ),
        sources_required=sum(bool(r["sources"]) for r in rows),
        sources_ok=sum(bool(r["sources"]) and r["source_ok"] for r in rows),
        action_ok=sum(classification(r) for r in rows),
        steps_ok=sum(r["passed"] for r in rows),
        retries=uncertain,
        wrong_sourced=[
            r["id"]
            for r in rows
            if r["source"] and any(e != "asr_entity" for e in r["errors"])
        ],
        unexpected_refusal=[
            r["id"] for r in rows if r["action"] == "refuse" and not classification(r)
        ],
        first_ms=hearing[0]["asr_ms"] if hearing else None,
        median_warm_ms=statistics.median([r["asr_ms"] for r in hearing[1:]])
        if len(hearing) > 1
        else None,
    )


def changes(cases):
    small, large = cases["small"], cases["large"]
    pairs = [
        (x, y)
        for s, l in zip(small, large, strict=True)
        for x, y in zip(s["steps"], l["steps"], strict=True)
    ]
    assert all(x["id"] == y["id"] for x, y in pairs)
    return dict(
        cases_gained=[
            s["id"] for s, l in zip(small, large) if not s["passed"] and l["passed"]
        ],
        cases_lost=[
            s["id"] for s, l in zip(small, large) if s["passed"] and not l["passed"]
        ],
        steps_gained=[x["id"] for x, y in pairs if not x["passed"] and y["passed"]],
        steps_lost=[x["id"] for x, y in pairs if x["passed"] and not y["passed"]],
        changed_actions=[x["id"] for x, y in pairs if x["action"] != y["action"]],
        changed_answers=[x["id"] for x, y in pairs if x["answer"] != y["answer"]],
        changed_sources=[x["id"] for x, y in pairs if x["source"] != y["source"]],
        improved_transcripts=[x["id"] for x, y in pairs if x["edits"] > y["edits"]],
        worsened_transcripts=[x["id"] for x, y in pairs if x["edits"] < y["edits"]],
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--inputs", type=Path, default=ROOT / "build/fast/kk")
    parser.add_argument("--protocol", type=Path, default=ROOT / "build/fast.json")
    parser.add_argument(
        "--output", type=Path, default=ROOT / "evidence/kk-vosk-dialogue.json"
    )
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()

    def offline(event, args):
        if event in {
            "socket.connect",
            "socket.bind",
            "socket.sendto",
            "socket.getaddrinfo",
            "subprocess.Popen",
            "os.system",
        }:
            raise PermissionError(event)

    sys.addaudithook(offline)
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    digest, suite = a.load_cases()
    cases = [x for x in suite if x["layer"] == "speech"]
    manifest = json.loads(args.protocol.read_bytes())
    if manifest["sha256"] != digest or manifest["origin"] != "synthetic":
        raise ValueError("Mismatched reference protocol")
    source = {x["id"]: x for x in manifest["results"][LANG]}
    inputs = {}
    for case in cases:
        for i, step in enumerate(case[LANG]):
            field = source[case["id"]]["steps"][i]
            name = f"{case['id']}-{i + 1}.wav"
            value = sha(args.inputs / name)
            if field["input"] != step["input"] or field["input_sha256"] != value:
                raise ValueError("Input changed: " + name)
            inputs[name] = value
    if (
        len(cases) != 84
        or len(inputs) != 134
        or set(inputs) != {p.name for p in args.inputs.glob("*.wav")}
    ):
        raise ValueError("Incomplete set")
    check = dict(
        test=digest,
        manifest=sha(ROOT / "models/manifest.json"),
        inputs=inputs,
        source={
            name: sha(ROOT / name)
            for name in (
                "session.py",
                "engine.py",
                "materials.py",
                "voice_worker.py",
                "voice_vosk.py",
                "speech.py",
                "acceptance.py",
                "experiments/voice_kk.py",
            )
        },
        large_model={
            str(f.relative_to(LARGE)): sha(f)
            for f in sorted(LARGE.rglob("*"))
            if f.is_file()
        },
    )
    if (
        check["large_model"].get("am/final.mdl")
        != "81ea4f614a0d50fa6720188ac3f0d7ab7b73eb703d689f7c01d150833710c19a"
    ):
        raise ValueError("Incorrect Vosk model")
    report = dict(
        fingerprint=check,
        synthetic=True,
        physical_audio=False,
        qwen=False,
        tts=False,
        semantic=True,
        summary={},
        results={},
        status="RUNNING",
    )
    if args.resume and args.output.is_file():
        report = json.loads(args.output.read_bytes())
        if report["fingerprint"] != check:
            raise ValueError("Changed experiment inputs")
    args.output.parent.mkdir(exist_ok=True, parents=True)

    def save():
        temp = args.output.with_suffix(".tmp")
        temp.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf8")
        temp.replace(args.output)

    enc = Encoder(ROOT / "models/semantic")
    snapshots = {}
    for mode, model in [
        ("reference", None),
        ("small", ROOT / "models/vosk-kk"),
        ("large", LARGE),
    ]:
        scored = report["results"].setdefault(mode, [])
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            assets = root / "models"
            assets.mkdir()
            if model:
                for item in ["runner", "vosk-ru"]:
                    (assets / item).symlink_to(
                        ROOT / "models" / item, target_is_directory=True
                    )
                (assets / "vosk-kk").symlink_to(model, target_is_directory=True)
                models = LocalModels(root)
            else:
                models = None
            for case in cases[len(scored) :]:
                scored.append(score(case, models, args.inputs, enc, snapshots, root))
                if len(scored) % 5 == 0:
                    save()
                    print(mode, len(scored), flush=True)
            report["summary"][mode] = summary(scored)
            save()
            print(mode, report["summary"][mode], flush=True)
            if models and models.vosk:
                free = models.vosk.lib.vosk_model_free
                free.argtypes = [ctypes.c_void_p]
                free.restype = None
                for ptr in models.vosk.models.values():
                    free(ptr)
                models.vosk.models.clear()
    report["changes"] = changes(report["results"])
    report["status"] = "COMPLETE"
    save()


if __name__ == "__main__":
    main()
