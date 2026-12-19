"""Offline evaluation on locked old synthetic speech and FLEURS dev. No dialogue."""
import argparse
from collections import Counter
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import re
import sys
from time import perf_counter

sys.dont_write_bytecode = True
for key in ("VECLIB_MAXIMUM_THREADS", "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[key] = "1"
os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", TRANSFORMERS_OFFLINE="1")
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(HERE), str(HERE.parent / "fleurs-026")]
import numpy as np
import score
from engine import normalize
from scripts.case_metrics import word_distance
from speech import load_wav
from voice_worker import recognition

BASE = ROOT / "build/giga-026"
OUT = BASE / "compare"
OLD = ROOT / "evidence/baseline-025"
V6 = ROOT / "evidence/external-v6"
CHECKPOINT = OUT / "checkpoint.json"
SETS = {"main": 134, "v6": 25, "fleurs": 48}
LANGS = ("ru", "kk")
ENGINES = ("vosk_pipeline", "giga_raw", "giga_filtered")
LOCKS = {
    OLD / "final.json": "b0649bfed765429b6f2e1437a880af210d53b7d1c1f8769826429dfaffeabfc9",
    OLD / "v6-wav.json": "06f7e8cb8bc6ee292cf66eff7e047d413482fcdc6f25e7dad6799cd05168fa4a",
    ROOT / "tests/acceptance-v1.json": "b70878084e3ef2340106541080dbb876bebf63acbb971b9a2fb31996c4f4a825",
    ROOT / "tests/fresh-v6.json": "174517bb4278976f96200e06e56dcec0aebd630d622277b373a64560cb1e2eff",
    V6 / "manifest.json": "1a59ed50378f7f423a619443580a3dcaaef0107d5247281d51c54a1db25ffd2c",
    score.BASE / "selection.json": "e588ef6fd3f3edef151625ca4ed470966e9d50a3af43955b2219efc78ae6838f",
    score.BASE / "ru/audio.json": "72ae4980a3538208c7e7ed25007dbc9f52eb2a5d3f016f05c456ff956815a113",
    score.BASE / "kk/audio.json": "0a0b37fe917719312ca5c7d96ae2d9dbfe974a42506249172218f6ecbc5e1948",
}
# Whole surface words only. Never reward partial recognition or a proper name
# spelled in another case. The adjective in the street name is not a surname.
PATTERNS = {
    "digits": re.compile(r"\d+"),
    "number": re.compile(r"\d+(?:-\d+)*"),
    "city": re.compile(r"\b(?:лазурск|янтарск)\w*\b"),
    "surname": re.compile(r"\b(?:сказочн\w+|облачн(?:ый|ого|ому|ым|ом)\w*|морск(?:ая|ую|ой)\w*)\b"),
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_bytes())


def atomic(path, content):
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(content, encoding="utf8")
    temp.replace(path)


def encode(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def digest(x):
    return hashlib.sha256(encode(x).encode()).hexdigest()


def signed(paths):
    return {p.relative_to(ROOT).as_posix(): score.sha(p) for p in paths}


def synthetic():
    external = read(V6 / "manifest.json")
    for dataset, filename, suite, folder in (
        ("main", "final", "acceptance-v1", OLD / "final-in"),
        ("v6", "v6-wav", "fresh-v6", V6),
    ):
        protocol = read(OLD / (filename + ".json"))
        fixtures = ROOT / "tests" / (suite + ".json")
        require(protocol["origin"] == "synthetic" and protocol["level"] == "wav"
                and protocol["asr"] == "vosk" and protocol["sha256"] == LOCKS[fixtures],
                "unexpected synthetic baseline")
        require(protocol["files"]["speech.py"] == score.sha(ROOT / "speech.py"), "changed WAV loader")
        cases = read(fixtures)["cases"]
        if dataset == "v6":
            require(external["cases_sha256"] == protocol["sha256"], "v6 linkage")
        for start in LANGS:
            count = 0
            for case, trial in zip(cases, protocol["results"][start], strict=True):
                require(case["id"] == trial["id"], "case alignment")
                if case["layer"] != "speech":
                    require(not trial["steps"] and trial["status"] == "NOT_RUN", "unexpected speech")
                    continue
                require(trial["status"] in ("PASS", "FAIL"), "incomplete case")
                for i, (step, row) in enumerate(zip(case[start], trial["steps"], strict=True), 1):
                    rel = f"{start}/{case['id']}-{i}.wav"
                    path = folder / rel
                    lang = step.get("input_lang", step["voice"])
                    sha = score.sha(path)
                    require(step["input"] == row["input"] and sha == row["input_sha256"]
                            and row["asr"] in ("vosk", "MFCC-DTW"), "old trial alignment")
                    if dataset == "v6":
                        meta = external["files"][rel]
                        require(meta["sha256"] == sha and meta["voice"] == lang, "v6 input")
                    count += 1
                    yield dict(dataset=dataset, id=rel, lang=lang, start=start, sha256=sha,
                               path=path, label=step["input"], reference=row)
            require(count == SETS[dataset], "synthetic coverage")


def human(with_baseline=True):
    # select() only reads an existing lock. Never invoke its output or ASR paths.
    require((score.BASE / "selection.json").is_file(), "selection missing")
    data, plan = score.select()
    if with_baseline:
        archive = read(ROOT / "evidence/archives.json")["Samgai-macOS-arm64.zip"]
    for lang in LANGS:
        base = score.BASE / lang
        audio = read(base / "audio.json")["wav"]
        require(len(audio) == len(plan["pairs"]) == 48, "FLEURS input count")
        if with_baseline:
            prior = read(base / "vosk.json")
            b = prior["binding"]
            require(b["selection"] == LOCKS[score.BASE / "selection.json"]
                    and b["recordings"] == LOCKS[base / "audio.json"]
                    and b["lang"] == lang and b["engine"] == "vosk"
                    and b["models"] == archive["manifest_sha256"]
                    and b["worker"] == archive["runtime_sha256"]
                    and b["scorer"] == score.sha(Path(score.__file__))
                    and b["normalization"] == score.sha(ROOT / "engine.py")
                    and b["source"] == score.sha(ROOT / "speech.py"), "Vosk binding")
            require(len(prior["rows"]) == prior["n"] == 48, "Vosk coverage")
            totals = Counter()
            for row in prior["rows"]:
                totals.update({k: v for k, v in row.items() if type(v) is int})
            require(dict(totals) == prior["total"] and totals["digits"] == 18, "Vosk totals")
        for i, pair in enumerate(plan["pairs"]):
            path = base / pair[lang]
            sha = score.sha(path)
            label = data[lang][pair["id"]]
            ref = normalize(label[3], lang)
            require(sha == audio[path.name], "FLEURS SHA")
            row = prior["rows"][i] if with_baseline else None
            if row is not None:
                require(row["id"] == pair["id"] and row["sha256"] == sha
                        and row["digits"] == int(pair["digits"])
                        and row["frames"] == int(label[5])
                        and row["words"] == len(ref.split()), "FLEURS Vosk alignment")
            yield dict(dataset="fleurs", lang=lang, id=f"{lang}/{i+1:02d}",
                       start=lang, path=path, sha256=sha, label=label[3],
                       frames=int(label[5]), digits=pair["digits"], reference=row)


def inventory(with_baseline=True):
    for path, expected in LOCKS.items():
        require(score.sha(path) == expected, "input lock changed")
    items = [*synthetic(), *human(with_baseline)]
    require(len(items) == 414, "corpus incomplete")
    for field in ("start", "lang"):
        counter = Counter((s["dataset"], s[field]) for s in items)
        require(all(counter[k, lang] == count for k, count in SETS.items()
                    for lang in LANGS), "language coverage")
    return items


def pcm(item):
    path = item["path"]
    require(score.sha(path) == item["sha256"], "WAV changed")
    x = score.pcm(path, item["frames"]) if item["dataset"] == "fleurs" else load_wav(path)
    require(x.ndim == 1 and x.dtype == np.float32 and len(x)
            and np.isfinite(x).all() and np.abs(x).max() <= 1, "PCM")
    return x


def metrics(reference, heard, digit_subset=None):
    """FLEURS reports only numeric features. No text, labels or audio cross this boundary."""
    results = dict(words=len(reference.split()),
                   edits=word_distance(reference.split(), heard.split()),
                   exact=int(reference == heard), empty=int(not heard))
    for key, pattern in PATTERNS.items():
        gold, recognized = pattern.findall(reference), pattern.findall(heard)
        if digit_subset is not None and key != "digits":
            continue
        eligible = bool(gold) if digit_subset is None else bool(digit_subset)
        results[key] = int(eligible)
        results[key + "_match"] = int(eligible and gold == recognized)
        results[key + "_wrong_nonempty"] = int(eligible and bool(recognized) and gold != recognized)
        if digit_subset is None:
            results[key + "_inserted"] = int(not eligible and bool(recognized))
    return results


def vosk(item):
    row = item["reference"]
    if item["dataset"] == "fleurs":
        return dict(words=row["words"], edits=row["edits"], exact=row["exact"],
                    empty=row["empty"], uncertain=row["uncertain"], digits=row["digits"],
                    digits_match=row["digit_match"], digits_wrong_nonempty=row["digit_mismatch_nonempty"],
                    seconds=row["asr_s"])
    ref, got = (normalize(t, item["lang"]) for t in (item["label"], row["transcript"]))
    return dict(metrics(ref, got), uncertain=int(row["uncertain_number"]),
                seconds=row["asr_ms"] / 1000, keyword=int(row["asr"] == "MFCC-DTW"),
                language_mismatch=int(row["asr_lang"] != item["lang"]))


def decode(item, model):
    lang = item["lang"]
    x = pcm(item)
    start = perf_counter()
    parts = score.pieces(x)
    raw, filtered, uncertain = [], [], False
    minimum = 1.0
    for part in parts:
        text, words = model.decode(part)
        require(isinstance(text, str), "Giga text type")
        words = [(w, float(p)) for w, p in words]
        require(all(isinstance(w, str) and 0 <= p <= 1 for w, p in words), "Giga confidence")
        result = recognition(lang, text, words, "gigaam")
        raw.append(text)
        filtered.append(result["text"])
        uncertain |= bool(result["uncertain_number"])
        minimum = min(minimum, result["confidence"])
    elapsed = round(perf_counter() - start, 6)
    ref = normalize(item["label"], lang)
    row = dict(dataset=item["dataset"], id=item["id"], lang=lang, start=item["start"],
               sha256=item["sha256"], frames=len(x), splits=len(parts)-1,
               vosk_pipeline=vosk(item), confidence_min=minimum)
    if item["dataset"] == "fleurs":
        require(item["reference"]["splits"] == row["splits"], "FLEURS segment count")
    else:
        row["text"] = dict(expected=item["label"], vosk_pipeline=item["reference"]["transcript"],
                           giga_raw=" ".join(raw), giga_filtered=" ".join(filtered))
    for key, fragments in (("giga_raw", raw), ("giga_filtered", filtered)):
        heard = normalize(" ".join(fragments), lang)
        row[key] = dict(metrics(ref, heard, item.get("digits")),
                        uncertain=int(uncertain), seconds=elapsed)
    return row


def measurements(rows, name):
    total = Counter()
    for row in rows:
        total.update(row[name])
    frames = sum(r["frames"] for r in rows)
    require(total["words"] > 0 and frames > 0 and len(rows) > 0, "empty measurements")
    return dict(total, n=len(rows), wer=total["edits"] / total["words"],
                seconds=round(total["seconds"], 5), rtf=total["seconds"] * 16000 / frames)


def aggregate(rows, groupby):
    table = {}
    for subset, count in SETS.items():
        table[subset] = {}
        for lang in LANGS:
            selected = [r for r in rows if r["dataset"] == subset and r[groupby] == lang]
            require(len(selected) == count, "missing evaluation rows")
            result = {key: measurements(selected, key) for key in ENGINES}
            require(len({m["words"] for m in result.values()}) == 1, "word counts")
            paired = {}
            for key in ENGINES[1:]:
                old, new = "vosk_pipeline", key
                counts = Counter(
                    "same" if row[old]["edits"] == row[new]["edits"]
                    else "fewer" if row[new]["edits"] < row[old]["edits"] else "more"
                    for row in selected
                )
                paired[key] = {
                    **{k: counts[k] for k in ("fewer", "same", "more")},
                    "wer_delta_pp": 100 * (result[key]["wer"] - result[old]["wer"]),
                    "lost_perfect": sum(int(row[old]["exact"] and not row[new]["exact"])
                                        for row in selected),
                    "gained_perfect": sum(int(row[new]["exact"] and not row[old]["exact"])
                                          for row in selected),
                    "entities": {},
                }
                for field in PATTERNS:
                    if field not in result[old]:
                        continue
                    cohort = [r for r in selected if r[old][field]]
                    require(all(r[old][field] == r[new][field] for r in selected), "entity cohort")
                    change = Counter()
                    for r in cohort:
                        k = field + "_match"
                        change["lost" if r[old][k] and not r[new][k] else
                               "gained" if r[new][k] and not r[old][k] else
                               "both" if r[new][k] else "neither"] += 1
                    paired[key]["entities"][field] = dict(
                        n=len(cohort), **{k: change[k] for k in ("lost", "gained", "both", "neither")}
                    )
            table[subset][lang] = dict(
                metrics=result, paired=paired, audio_s=sum(r["frames"] for r in selected) / 16000,
                cuts=sum(r["splits"] for r in selected), switched=sum(
                    int(r["lang"] != r["start"]) for r in selected),
            )
    return table


def legacy(items):
    # Only the reference pipeline uses the historical, decoder-selected language
    # here. New paired tables use the same known recording language for both.
    totals = {}
    for name in ("main", "v6"):
        totals[name] = {}
        for lang in LANGS:
            counts = Counter()
            for item in items:
                if item["dataset"] != name or item["start"] != lang:
                    continue
                old = item["reference"]
                code = old.get("input_lang") or old.get("asr_lang") or lang
                ref, hyp = [normalize(old[k], code).split() for k in ("input", "transcript")]
                counts.update(dict(words=len(ref), edits=word_distance(ref, hyp),
                                   verbatim=int(ref == hyp), utterances=1))
            totals[name][lang] = dict(counts)
    return totals


def environment():
    files = [
        Path(__file__), HERE / "giga.py", Path(score.__file__), ROOT / "scripts/case_metrics.py",
        ROOT / "engine.py", ROOT / "voice_worker.py", ROOT / "speech.py",
        ROOT / "voice_text.py", BASE / "models/model.int8.onnx", BASE / "models/tokens.txt",
        *(score.BASE / lang / "vosk.json" for lang in LANGS), *LOCKS,
    ]
    manifest = read(ROOT / "evidence/archives.json")["Samgai-macOS-arm64.zip"]
    return dict(
        sha256=signed(files), python=sys.version.split()[0], ort_intra_threads=1, ort_inter_threads=1,
        packages={x: importlib.metadata.version(x) for x in ("numpy", "av", "onnxruntime")},
        previous={key: read(OLD / (key + ".json"))["files"]["installed/engine"]
                  for key in ("final", "v6-wav")},
        fleurs=dict(tsv_sha256=score.EXPECTED, previous_archive=manifest["sha256"],
                    worker=manifest["runtime_sha256"], manifest=manifest["manifest_sha256"]),
        source="i2z1/gigaam-multilingual-ctc-onnx-int8",
        revision="ba9011bfb2e52cacad5a12e5d9346392d7825c76",
    )


def validate(rows, items):
    require(len(rows) <= len(items), "extra output")
    for observed, item in zip(rows, items):
        require(all(observed.get(k) == item[k] for k in ("id", "start", "dataset", "lang", "sha256")),
                "row identity")
        require(observed["vosk_pipeline"] == vosk(item), "stale baseline")
        require(0 <= observed["confidence_min"] <= 1 and observed["frames"] > 0, "bad row")
        if item["dataset"] == "fleurs":
            require("text" not in observed and observed["frames"] == item["frames"], "FLEURS privacy")
            require(set(observed) == {"dataset", "id", "lang", "start", "sha256",
                    "frames", "splits", "confidence_min", *ENGINES}, "unexpected FLEURS field")
            require(observed["splits"] == item["reference"]["splits"], "FLEURS partition")
        else:
            require(observed["text"]["expected"] == item["label"]
                    and observed["text"]["vosk_pipeline"] == item["reference"]["transcript"],
                    "transcript provenance")
        for k in ENGINES:
            d = observed[k]
            require(all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in d.values()),
                    "invalid numeric field")
            require(d["words"] == observed["vosk_pipeline"]["words"] > 0
                    and d["exact"] == int(d["edits"] == 0)
                    and d["digits_match"] <= d["digits"], "inconsistent metrics")
            if item["dataset"] != "fleurs":
                expected, hypothesis = (normalize(observed["text"][field], item["lang"])
                                        for field in ("expected", k))
                require(all(d[field] == value for field, value in metrics(expected, hypothesis).items()),
                        "inconsistent re-score")


def summarise(items, rows, binding):
    validate(rows, items)
    require(len(rows) == len(items) == 414, "incomplete measurement")
    return dict(
        complete=True, n=len(rows), binding=binding, checkpoint_sha256=score.sha(CHECKPOINT),
        by_recording_language=aggregate(rows, "lang"), by_start_language=aggregate(rows, "start"),
        legacy_vosk_by_start=legacy(items),
        labels="Google FLEURS dev, Conneau et al. 2022, CC BY 4.0, https://huggingface.co/datasets/google/fleurs",
        limits=["Archived production Vosk pipeline versus raw multilingual GigaAM CTC and a "
                "diagnostic application of voice_worker.recognition without alternative passes.",
                "GigaAM word confidence is an uncalibrated minimum over nonblank letter frames.",
                "FLEURS covers 48 paired dev prompts, enriched with 18 pairs containing digits. "
                "No references, decoded words, or recordings are included for FLEURS.",
                "Times are descriptive only. Historical Vosk includes worker communication. "
                "New timings share a single GigaAM decode and exclude model initialization."],
    )


def matrix(lines, data):
    lines.extend([
        "| Вход | Язык | Декодер | N | Правки / слова | WER | Точно | Цифры | Номера | Города | Фамилии | Сомнение в числе | Пусто |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ])
    for name, groups in data.items():
        for lang, result in groups.items():
            for key, label in zip(ENGINES, ("Vosk¹", "GigaAM", "GigaAM²")):
                d = result["metrics"][key]
                def rate(f):
                    return f"{d[f+'_match']}/{d[f]}" if d.get(f) else "—"
                lines.append(f"| {name} | {lang.upper()} | {label} | {d['n']} | "
                             f"{d['edits']}/{d['words']} | {d['wer']:.2%} | {d['exact']} | "
                             f"{rate('digits')} | {rate('number')} | {rate('city')} | "
                             f"{rate('surname')} | {d['uncertain']} | {d['empty']} |")
    lines.append("")


def markdown(summary):
    lines = [
        "# GigaAM Multilingual CTC int8 и Vosk на одних записях",
        "",
        "Сравнение распознавания без диалога, микрофона и синтеза ответа. "
        "Основной набор main содержит 268 синтетических реплик, v6 ещё 50. "
        "В обоих наборах используется прежний протокол Samgai 0.2.5. "
        "Отдельно оценены 96 записей человеческой речи из [Google FLEURS dev]"
        "(https://huggingface.co/datasets/google/fleurs), Conneau и соавторы, 2022, "
        "[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). "
        "Из 48 пар 18 специально отобраны с арабскими цифрами. Доля таких примеров завышена.",
        "",
        "## По фактическому языку входа",
        "",
    ]
    matrix(lines, summary["by_recording_language"])
    lines.extend([
        "¹ Для синтетических реплик приведён сохранённый выход приложения с Vosk, "
        "включая переключение языка, проверку номеров и шесть команд, обработанных MFCC-DTW. "
        "Для FLEURS использованы журналы Vosk из отдельного эксперимента с распакованным приложением. "
        "Данных до отказа Vosk в этих журналах нет.",
        "",
        "² Для GigaAM без подсказок приведены исходная расшифровка и результат применения "
        "текущего фильтра `voice_worker.recognition` к каждому фрагменту. "
        "Метка сомнения вычислена на исходном потоке и учитывается в обеих строках. "
        "Для неё проверяется уверенность в числительном ниже 0,63 или в соседнем слове ниже 0,35. "
        "Минимум ниже 0,14 блокирует весь фрагмент. Минимум вероятностей букв CTC не калиброван "
        "как оценка Vosk. Повторное декодирование с другой скоростью и правила команд к GigaAM "
        "не применялись. Фильтр показан как диагностическая оценка.",
        "",
        "WER равен отношению суммы вставок, удалений и замен к числу нормализованных слов. "
        "Доля может превышать 100 %. Язык нормализации один и тот же для обоих движков и задан "
        "по эталонному входу. Длинные записи FLEURS разделены через `score.pieces`, без потери "
        "отсчётов. Цифры сравниваются всеми группами в исходном порядке, номера дополнительно "
        "сохраняют дефисы. Города и фамилии из учебного словаря должны совпасть полными словами, "
        "включая окончание, с сохранением порядка. В дробях знаменатель равен числу реплик "
        "с соответствующей сущностью. Для FLEURS учитываются только 18 заданных цифровых реплик "
        "на язык. Прочерк означает отсутствие примеров или разметки. "
        "В основном наборе нет запросов с фамилиями. В v6 на каждом языке их всего два. "
        "Оценить по ним общую надёжность распознавания имён нельзя.",
        "",
        "## Ошибки в числах",
        "",
        "В столбце «Другие» есть хотя бы одна группа цифр, но набор или порядок нарушен. "
        "В «Пропусках» нет распознанных цифр. «Вставки» считаются отдельно среди примеров "
        "без ожидаемых номеров. Для FLEURS нет сопоставимой оценки вставок.",
        "",
        "| Вход | Язык | Декодер | С цифрами | Верно | Другие | Пропуски | Вставки |",
        "|---|---|---|---:|---:|---:|---:|---:|",
    ])
    for name, groups in summary["by_recording_language"].items():
        for lang, result in groups.items():
            for key, label in zip(ENGINES, ("Vosk¹", "GigaAM", "GigaAM²")):
                d = result["metrics"][key]
                wrong = d["digits_wrong_nonempty"]
                missing = d["digits"] - d["digits_match"] - wrong
                inserted = d.get("digits_inserted", "—")
                lines.append(f"| {name} | {lang.upper()} | {label} | {d['digits']} | "
                             f"{d['digits_match']} | {wrong} | {missing} | {inserted} |")
    lines.extend([
        "",
        "## По начальному языку сценария",
        "",
        "Обе системы по-прежнему оцениваются по языку произнесённой реплики. "
        "В JSON отдельно сохранено воспроизведение исторического расчёта Vosk с выбором "
        "языка нормализации по выходу ASR. На репликах со сменой языка результаты могут различаться.",
        "",
    ])
    matrix(lines, {k:v for k,v in summary["by_start_language"].items() if k != "fleurs"})
    lines += [
        "## Воспроизводимость",
        "",
        "В `checkpoint.json` есть расшифровки синтетических примеров. Для FLEURS оставлены "
        "только номера строк, хеши и измерения. Подробные числители, ложные вставки и изменения "
        "числа правок по репликам находятся в `summary.json`. Его раздел `binding` связывает "
        "сравнение с исходниками, весами, манифестами WAV и первичными журналами. "
        "Использован один вычислительный поток ONNX Runtime. Для повторения нужны "
        "исходные файлы, перечисленные в `binding`, и локальные аудиозаписи из манифестов. "
        "Команда `--resume` проверяет и продолжает ранее сохранённые измерения. "
        "Для совершенно нового измерения используйте копию дерева без каталога "
        "`build/giga-026/compare`. Команда `--verify` сверяет результаты без запуска моделей.",
        "",
        "```sh",
        ".venv/bin/python -B experiments/giga-026/compare.py --resume",
        ".venv/bin/python -B experiments/giga-026/compare.py --verify",
        "```",
        "",
        "Время распознавания получено под разной нагрузкой. В цифры Vosk входит обмен "
        "с процессом. В обеих строках GigaAM отражён один и тот же локальный запуск без "
        "загрузки весов. Сравнение скорости требует отдельного опыта. "
        "Эти данные не подтверждают качество диалога или готовность к эксплуатации.",
    ]
    return "\n".join(lines) + "\n"


def persist(rows, binding):
    obj = dict(n=len(rows), complete=len(rows) == 414, binding=binding, rows=rows,
               rows_sha256=digest(rows))
    atomic(CHECKPOINT, encode(obj) + "\n")


def load_checked(items, binding):
    data = read(CHECKPOINT)
    require(binding == data["binding"], "inputs, code, versions or model changed")
    rows = data["rows"]
    require(data["n"] == len(rows) and data["complete"] == (len(rows) == len(items))
            and data["rows_sha256"] == digest(rows), "bad checkpoint")
    validate(rows, items)
    return rows


def interleave(items):
    groups = [[r for r in items if r["dataset"] == name and r["lang"] == lang]
              for name in SETS for lang in LANGS]
    return [group[i] for i in range(max(SETS.values())) for group in groups if i < len(group)]


def outputs(items, binding, verify):
    rows = load_checked(items, binding)
    summary = summarise(items, rows, binding)
    files = {
        OUT / "summary.json": json.dumps(summary, ensure_ascii=False, allow_nan=False,
                                         indent=2, sort_keys=True) + "\n",
        OUT / "summary.md": markdown(summary),
    }
    for path, text in files.items():
        if verify:
            require(path.read_bytes() == text.encode(), "summary mismatch")
        else:
            atomic(path, text)
    hashes = "".join(f"{score.sha(p)}  {p.name}\n" for p in (CHECKPOINT, *files))
    checksum = OUT / "SHA256SUMS"
    if verify:
        require(checksum.read_bytes() == hashes.encode(), "checksum mismatch")
    else:
        atomic(checksum, hashes)
    print(f"Complete {len(rows)}/{len(items)}\n{hashes}", end="", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--resume", action="store_true", help="continue a hash-bound checkpoint")
    mode.add_argument("--verify", action="store_true", help="verify complete saved results, no inference")
    mode.add_argument("--check-inputs", action="store_true", help="verify inputs without ASR or Vosk FLEURS reports")
    mode.add_argument("--preflight", action="store_true", help="verify all bindings without inference")
    parser.add_argument("--max-new", type=int, help="stop after N new records, exit 2 if incomplete")
    args = parser.parse_args()
    if args.max_new is not None and (args.max_new < 1 or args.verify or args.preflight or args.check_inputs):
        parser.error("--max-new needs a positive count and a decoding run")
    items = interleave(inventory(not args.check_inputs))
    if args.check_inputs or args.preflight:
        print("checked", len(items), "frames", sum(len(pcm(item)) for item in items))
        print(encode(legacy(items)))
        if args.preflight:
            print("binding", digest(environment()))
            for item in items:
                vosk(item)
        return 0
    binding = environment()
    if args.verify:
        outputs(items, binding, True)
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    if CHECKPOINT.exists():
        require(args.resume, "existing checkpoint, use --resume")
        rows = load_checked(items, binding)
    if len(rows) < len(items):
        require(not any((OUT / p).exists() for p in ("summary.md", "summary.json", "SHA256SUMS")),
                "final outputs already exist, partial checkpoint")
        from giga import Giga
        model = Giga(BASE / "models", threads=1)
        start = len(rows)
        for item in items[start:]:
            try:
                row = decode(item, model)
                validate([row], [item])
            except Exception as exc:
                raise RuntimeError(
                    f"decode error {item['dataset']} {item['id']} {type(exc).__name__}"
                ) from None
            rows.append(row)
            persist(rows, binding)
            if len(rows) % 24 == 0 or len(rows) == 6:
                print(f"measured {len(rows)}/{len(items)}", flush=True)
            if args.max_new and len(rows) - start == args.max_new and len(rows) != len(items):
                print(f"partial {len(rows)}/{len(items)}", flush=True)
                return 2
        require(binding == environment(), "binding changed during run")
    outputs(items, binding, False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
