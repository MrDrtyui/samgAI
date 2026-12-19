"""Отдельная обратная проверка записей из --quick. Никогда не меняет исходный протокол."""

import argparse
import hashlib
import json
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import acceptance as a
import speech

EXTERNAL_SHA256 = "921e8db3bac33cdb9f99b17bb0f5b4f6dd83332e78b526a4ee5a80f3b774e439"
FRESH_SHA256 = "839ad5f8d0ae611ced3e850c91fddb5cedc402e1567f08a6c67350172afb7d12"
FRESH_V3_SHA256 = "721cefd4973fa4afb3d536237144c5969d15f3931b2c1a4decd214e03e0214a6"
FRESH_V4_SHA256 = "a8008889d40346384a3bc6f9e72aa95a2cdf3b9b0cf119c16f3079e61645e4ee"
FRESH_V5_SHA256 = "bcc8d669853b8db4d55d43eb032ad28c4d49b358e84dde55d4cbad9cf8486b32"
FRESH_V6_SHA256 = "1a59ed50378f7f423a619443580a3dcaaef0107d5247281d51c54a1db25ffd2c"
FRESH_V7_SHA256 = "2f36cd74c21899d9627295fb1931f08234114e939b810cab4a6ad752841ef614"
FRESH_V8_SHA256 = "a8a6d1d20d682c1f2b362a688f3904e02cb5817ced04f84e2dd465a6cbe4b293"
FRESH_V9_SHA256 = "ab804ce3eac3c9bd7db204fa4cc8ee8f495254fbab6362a1c3dba511a93efac3"
EXTERNAL_SUITES = {
    "unseen": ("unseen", "build/external", EXTERNAL_SHA256),
    "fresh": ("fresh-v2", "build/external-v2", FRESH_SHA256),
    "fresh_v3": ("fresh-v3", "build/external-v3", FRESH_V3_SHA256),
    "fresh_v4": ("fresh-v4", "build/external-v4", FRESH_V4_SHA256),
    "fresh_v5": ("fresh-v5", "build/external-v5", FRESH_V5_SHA256),
    "fresh_v6": ("fresh-v6", "build/external-v6", FRESH_V6_SHA256),
    "fresh_v7": ("fresh-v7", "build/external-v7", FRESH_V7_SHA256),
    "fresh_v8": ("fresh-v8", "build/external-v8", FRESH_V8_SHA256),
    "fresh_v9": ("fresh-v9", "build/external-v9", FRESH_V9_SHA256),
}


def external_spec(data):
    """Select a single frozen eSpeak NG corpus from the protocol header."""
    selected = [
        item for flag, item in EXTERNAL_SUITES.items() if data.get(flag) is True
    ]
    if len(selected) != 1 or data.get("independent"):
        raise ValueError("Ожидается один независимый набор eSpeak NG")
    stem, directory, expected = selected[0]
    if not (
        data.get("origin") == "synthetic"
        and data.get("generated") is False
        and data.get("sha256") == a.HASHES[stem]
    ):
        raise ValueError("Ожидаются синтетические записи финального набора")
    return a.ROOT / directory, expected


def validate_external(data, folder):
    _, expected = external_spec(data)
    raw = (folder / "manifest.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("Изменился манифест eSpeak NG")
    manifest = json.loads(raw)
    if not (
        manifest["origin"] == "synthetic"
        and manifest["synthesizer"] == "eSpeak NG"
        and manifest["cases_sha256"] == data["sha256"]
        and manifest["neural_piper"] is False
    ):
        raise ValueError("Неверное происхождение eSpeak NG")
    for lang, cases in data["results"].items():
        for case in cases:
            for i, row in enumerate(case["steps"], 1):
                name = f"{lang}/{case['id']}-{i}.wav"
                entry = manifest["files"].get(name)
                if (
                    not entry
                    or row.get("input_sha256") != entry["sha256"]
                    or a.hash_file(folder / name) != entry["sha256"]
                ):
                    raise ValueError("Неверный вход eSpeak NG " + name)


def segments(path, languages, row):
    """В синтетических ответах строки разделены 140 мс точного цифрового нуля."""
    import numpy as np

    speech.check_audio(path)
    samples = speech.load_wav(path)
    sizes = row.get("tts_chunk_frames")
    if sizes:
        gap = row["tts_gap_frames"]
        if len(sizes) != len(languages) or min(sizes) <= 0 or gap < 0:
            raise ValueError("Количество фрагментов")
        if sum(sizes) + gap * (len(sizes) - 1) != len(samples):
            raise ValueError("Длина WAV")
        start = 0
        for code, size in zip(languages, sizes):
            end = start + size
            if np.any(samples[end : end + gap]):
                raise ValueError("Нарушена граница фрагментов")
            if len(set(languages)) > 1:
                yield code, samples[start:end]
            start = end + gap
        if len(set(languages)) > 1:
            return
    if len(set(languages)) == 1:
        yield languages[0], samples
        return
    if languages != ["kk", "ru"]:
        raise ValueError("Непредвиденный порядок голосов")
    pause = round(speech.SAMPLE_RATE * 0.14)
    used = np.flatnonzero(samples)
    boundaries = [int(i) for i in np.flatnonzero(np.diff(used) > pause)]
    if len(boundaries) != 1:
        raise ValueError("Не найдена однозначная граница языков")
    pos = boundaries[0]
    yield "kk", samples[: used[pos] + 1]
    yield "ru", samples[used[pos + 1] :]


def whisper_cpp():
    from pywhispercpp.model import Model

    model = a.ROOT / "build/audio/experimental/ggml-tiny-q5_1.bin"
    if (
        a.hash_file(model)
        != "818710568da3ca15689e31a743197b520007872ff9576237bda97bd1b469c3d7"
    ):
        raise ValueError("SHA256 Whisper tiny")
    return Model(
        str(model),
        n_threads=4,
        context_params={"use_gpu": False},
        translate=False,
        no_context=True,
        print_progress=False,
        print_realtime=False,
        print_timestamps=False,
        temperature=0.0,
    )


def assess_content(answer, text, step, lang, errors):
    """A nonempty transcript alone does not establish the spoken response."""
    normalized = a.engine.normalize(text, lang=lang)
    if any(not a.fact_match(fact, normalized) for fact in step["facts"]):
        errors.append("fact")
    if any(a.fact_match(fact, text) for fact in step["forbid"]):
        errors.append("forbidden")
    expected = a.entities(answer, lang)
    actual = a.entities(text, lang)
    for key in ("surname", "number"):
        if expected[key] and expected[key] != actual[key]:
            errors.append(key)
    status = "FAIL" if errors else "PASS"
    if not step["facts"] and not a.confirmed_words(answer, text, lang):
        errors.append("unverified_words")
        if status == "PASS":
            status = "BLOCKED"
    return {
        "status": status,
        "errors": errors,
        "expected_entities": expected,
        "actual_entities": actual,
    }


def reverse(row, step, path, voice, tiny):
    if a.hash_file(path) != row["output_sha256"]:
        raise ValueError("Изменён WAV " + path.name)
    codes = {voice.tts_engine(k): k for k in ("ru", "kk")}
    langs = [codes[name] for name in row["tts"]]
    errors = []
    if langs != ["kk", "ru"] and set(langs) != {step["voice"]}:
        errors.append("voice_language")
    engine = "faster-whisper-small" if row["asr"] != "faster-whisper-small" else "vosk"
    if tiny:
        engine = "whisper.cpp"
    t = time.perf_counter()
    parts = []
    for lang, pcm in segments(path, langs, row):
        if tiny:
            records = tiny.transcribe(pcm, language=lang, initial_prompt="")
            result = speech.Recognition(
                " ".join(r.text for r in records).strip(), lang, engine
            )
        else:
            result = voice.transcribe(pcm, lang=lang, engine=engine, hints="")
        if result.engine != engine or result.engine == row["asr"]:
            raise ValueError("Повтор исходного ASR")
        if result.lang != lang or not result.text:
            errors.append("uncertain")
        parts.append(result.text)
    text = " ".join(parts)
    output_lang = langs[0] if len(set(langs)) == 1 else None
    return {
        **assess_content(row["answer"], text, step, output_lang, errors),
        "reverse_engine": engine,
        "reverse_ms": a.elapsed(t),
        "reverse_text": text,
    }


def summarize(current):
    summary = {}
    for lang, results in current["results"].items():
        values = list(results.values())
        states = Counter(r["status"] for r in values)
        summary[lang] = {s: states[s] for s in a.STATES}
        summary[lang]["independent_transcriptions"] = sum(
            "reverse_text" in r for r in values
        )
        summary[lang]["errors"] = dict(Counter(e for r in values for e in r["errors"]))
    return summary


def save(file, report):
    report["summary"] = summarize(report)
    tmp = file.with_suffix(".reverse.tmp")
    tmp.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )
    tmp.replace(file)


def signature(data):
    return {k: v for k, v in data.items() if k not in {"results", "summary"}}


def audit(report, current, subset, audio_dir):
    """Bind every reverse check to the final protocol and actual file, including long replies."""
    for lang, tests in current["results"].items():
        files = {
            f"{case['id']}-{i}": row["output_sha256"]
            for case in tests
            if case["id"] in subset
            for i, row in enumerate(case["steps"], 1)
            if "output_sha256" in row
        }
        if set(report["results"][lang]) != set(files):
            raise ValueError("Изменился состав проверяемых записей")
        for name, digest in files.items():
            if (
                report["results"][lang][name]["sha256"] != digest
                or a.hash_file(audio_dir / lang / (name + ".wav")) != digest
            ):
                raise ValueError("Изменился WAV " + name)
    report["file_hashes_verified"] = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("protocol", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--watch-seconds",
        type=int,
        default=0,
        help="Максимальное ожидание новых записей на диске",
    )
    parser.add_argument("--resume", action="store_true")
    parser.add_argument(
        "--tiny", action="store_true", help="Whisper.cpp ggml-tiny-q5_1"
    )
    parser.add_argument("--only", help="Выборочная проверка сценариев через запятую")
    args = parser.parse_args()
    if args.watch_seconds < 0 or args.protocol.resolve() == args.output.resolve():
        parser.error("Проверьте пути и время ожидания")
    if args.output.exists() and not args.resume:
        parser.error("Для продолжения нужен --resume")
    args.output.parent.mkdir(exist_ok=True, parents=True)
    source = json.loads(args.protocol.read_bytes())
    if source.get("level") != "wav" or source.get("origin") != "synthetic":
        parser.error("Допустимы только синтетические тестовые записи")
    external = source.get("generated") is not True
    if external:
        folder, manifest_hash = external_spec(source)
        validate_external(source, folder)
    digest, cases = a.load_cases(
        source.get("independent"),
        source.get("unseen"),
        source.get("fresh"),
        fresh_v3=source.get("fresh_v3", False),
        fresh_v4=source.get("fresh_v4", False),
        fresh_v5=source.get("fresh_v5", False),
        fresh_v6=source.get("fresh_v6", False),
        fresh_v7=source.get("fresh_v7", False),
        fresh_v8=source.get("fresh_v8", False),
        fresh_v9=source.get("fresh_v9", False),
    )
    if source["sha256"] != digest:
        parser.error("Контрольная сумма набора")
    selected = {c["id"]: c for c in cases}
    subset = set(args.only.split(",")) if args.only else set(selected)
    if subset - set(selected):
        parser.error("Неизвестные коды сценариев")
    versions = {}
    if external:
        versions[(folder / "manifest.json").relative_to(a.ROOT).as_posix()] = (
            manifest_hash
        )
    for pat in [
        "models/asr/*",
        "models/giga/*",
        "giga.py",
        "models/runner/vosk/*",
        "models/vosk-*/**/*",
        "speech.py",
        "voice_worker.py",
        "voice_vosk.py",
        "voice_text.py",
        "voice_models.py",
        "tests/acceptance_reverse.py",
        "acceptance.py",
        "engine.py",
    ]:
        for path in a.ROOT.glob(pat):
            if path.is_file():
                versions[str(path.relative_to(a.ROOT))] = a.hash_file(path)
    if args.tiny:
        versions["ggml-tiny-q5_1.bin"] = a.hash_file(
            a.ROOT / "build/audio/experimental/ggml-tiny-q5_1.bin"
        )
        from importlib.metadata import version

        versions["pywhispercpp"] = version("pywhispercpp")
        if versions["pywhispercpp"] != "1.5.1":
            raise ValueError("Нужна pywhispercpp 1.5.1")
    meta = {
        "protocol": signature(source),
        "reverse_components": versions,
        "only": args.only,
    }
    report = {
        "metadata": meta,
        "results": {k: {} for k in source["results"]},
        "complete": False,
    }
    if args.output.exists():
        report = json.loads(args.output.read_bytes())
        if report["metadata"] != meta:
            parser.error("Изменилась версия протокола или обратного распознавания")
    audio_dir = args.protocol.with_suffix(".audio")
    deadline = time.monotonic() + args.watch_seconds
    voice = speech.Voice(a.ROOT)
    voice.allowed = True
    tiny = whisper_cpp() if args.tiny else None
    try:
        seen = set()
        while True:
            data = args.protocol.read_bytes()
            current = json.loads(data)
            if external:
                validate_external(current, folder)
            report["file_hashes_verified"] = False
            if signature(current) != meta["protocol"]:
                raise ValueError("Протокол заменён во время проверки")
            report["protocol_sha256"] = hashlib.sha256(data).hexdigest()
            for lang, scenarios in current["results"].items():
                for case in scenarios:
                    if case["id"] not in subset:
                        continue
                    for i, row in enumerate(case["steps"]):
                        if "output_sha256" not in row:
                            continue
                        key = case["id"] + "-" + str(i + 1)
                        if (lang, key) in seen:
                            continue
                        step = selected[case["id"]][lang][i]
                        if row["input"] != step["input"]:
                            raise ValueError("Изменился вход")
                        path = audio_dir / lang / (key + ".wav")
                        prior = report["results"][lang].get(key)
                        if prior and prior["status"] == "PASS":
                            if (
                                prior["sha256"] != row["output_sha256"]
                                or a.hash_file(path) != prior["sha256"]
                            ):
                                raise ValueError("Изменилась запись " + key)
                            seen.add((lang, key))
                            continue
                        result = {
                            "sha256": row["output_sha256"],
                            "input_engine": row["asr"],
                        }
                        try:
                            result.update(reverse(row, step, path, voice, tiny))
                        except (FileNotFoundError, ModuleNotFoundError) as exc:
                            result.update(status="BLOCKED", errors=[str(exc)])
                        except Exception as exc:  # noqa: BLE001 - continue with other recordings
                            result.update(
                                status="FAIL",
                                errors=[type(exc).__name__ + ": " + str(exc)],
                            )
                        seen.add((lang, key))
                        report["results"][lang][key] = result
                        save(args.output, report)
            report["complete"] = set(current["summary"]) == set(current["results"])
            finished = report["complete"] or time.monotonic() >= deadline
            if finished:
                audit(report, current, subset, audio_dir)
                if report["protocol_sha256"] != a.hash_file(args.protocol):
                    continue
            save(args.output, report)
            if finished:
                break
            time.sleep(2)
    finally:
        voice.close()
    print(json.dumps(report["summary"], ensure_ascii=False))
    if any(s["FAIL"] or s["BLOCKED"] for s in report["summary"].values()):
        return 1
    if args.only or not report["complete"] or not all(report["results"].values()):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
