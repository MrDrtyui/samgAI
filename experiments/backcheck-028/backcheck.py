"""Audit the two stored Whisper transcriptions against the exact same synthetic outputs."""

import argparse
from collections import Counter, defaultdict
import hashlib
import io
import json
from pathlib import Path
import re
import sys
import wave

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
import acceptance as oracle  # Pure normalization, positive anchors and entity checks only.

LANGS = ("ru", "kk")
VOICES = {"ru_RU-denis-medium": "ru", "kk_KZ-issai-high": "kk"}
CODES = ("S001,S010,S019,S021,S028,S035,S036,S043,S050,S051,S058,S065,"
         "S069,S074,S080,S081,S085,S090,S092,S093,S094")
LOCKS = {
    "tests/acceptance-v1.json": "b70878084e3ef2340106541080dbb876bebf63acbb971b9a2fb31996c4f4a825",
    "tests/acceptance_reverse.py": "04b36c0de3f54ea80f42f2003232cd64fd46c11968847717666a13f5fea2530c",
    "acceptance.py": "98ba74f93a897aac6b01bfe617232dbd340b48202829212e6bdd6ea6eaa562cb",
}
NORMALIZATION = "0ba06309aa29c4731014dbf573b4b14274408d9c128643b80b818a090d785659"
TINY = "818710568da3ca15689e31a743197b520007872ff9576237bda97bd1b469c3d7"
SMALL = "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671"
ACTIONS = set(("retry switch select clarify refuse neutral search_law find_precinct read_source "
               "list_candidates next previous repeat slower faster full resume pause finish help welcome").split())


def need(ok, message):
    if not ok:
        raise ValueError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read(root, rel):
    path = root / rel
    need(path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(root.resolve()), rel)
    return path.read_bytes()


def validate_source(root, subset):
    checks = {}
    for name, digest in LOCKS.items():
        need(sha(read(root, name)) == digest == sha(read(ROOT, name)), "changed oracle")
    for tree in (root, ROOT):
        prefix = read(tree, "engine.py").split(b"\nSTOP = set(")[0]
        need(sha(prefix) == NORMALIZATION, "different number normalizer")
    checks["suite"] = LOCKS["tests/acceptance-v1.json"]
    specs = json.loads(read(root, "tests/acceptance-v1.json"))["cases"]

    def load(key, name):
        raw = read(root, "evidence/" + name + ".json")
        checks[key] = sha(raw)
        return json.loads(raw)

    final = load("final", "final")
    archive = load("inventory", "archives")["Samgai-macOS-arm64.zip"]
    installed = load("installed", "installed-mac")
    identity = load("identity", "data-028-identity")
    audited = identity["archives"]["Samgai-macOS-arm64.zip"]
    need(archive["sha256"] == installed["archive_sha256"] == audited["zip_sha256_measured"]
         and identity["archive_protocol_sha256"] == checks["inventory"]
         and identity["version"] == identity["mac_version"] == "0.2.8", "unrelated build")
    files = final["files"]
    need(final["origin"] == "synthetic" and final["generated"] is True and final["level"] == "wav"
         and final["llm"] is True and final["quick"] is True and final["only"] is None
         and final["sha256"] == checks["suite"] and set(final["summary"]) == set(LANGS)
         and set(final["results"]) == set(LANGS), "not the full synthetic suite")
    checks["archive"] = archive["sha256"]
    runtime = dict(engine=archive["runtime_sha256"], manifest=archive["manifest_sha256"],
                   demo=archive["demo_sha256"])
    need(final["dialogue_runtime"] == dict(platform="macos-frozen", protocol=1, files=runtime)
         and files["installed/engine"] == runtime["engine"] and files["installed/manifest"] == runtime["manifest"]
         and files["installed/demo.sqlite"] == runtime["demo"], "dialogue runtime mismatch")
    checks.update(runtime)
    models = {"tiny": load("tiny", "reverse-final"), "selected": load("selected", "reverse-small-028")}
    if not subset:
        models["small"] = load("small", "reverse-small-all-028")
    signature = {k: v for k, v in final.items() if k not in ("summary", "results")}
    for kind, log in models.items():
        meta = log["metadata"]
        need(log["complete"] is True and log["file_hashes_verified"] is True
             and log["protocol_sha256"] == checks["final"] and meta["protocol"] == signature
             and meta["only"] == (CODES if kind == "selected" else None)
             and set(log["results"]) == set(LANGS), "unfinished or mismatched reverse protocol")
        components = meta["reverse_components"]
        same = dict(models["selected"]["metadata"]["reverse_components"])
        if kind == "tiny":
            same.update({"ggml-tiny-q5_1.bin": TINY, "pywhispercpp": "1.5.1"})
        need(("ggml-tiny-q5_1.bin" in components) == (kind == "tiny")
             and ("pywhispercpp" in components) == (kind == "tiny")
             and components == same and components["models/asr/model.bin"] == SMALL
             and components["tests/acceptance_reverse.py"] == LOCKS["tests/acceptance_reverse.py"],
             "decoder footprint mismatch")
        for name in ("engine.py", "acceptance.py", "speech.py", "voice_worker.py", "voice_text.py"):
            need(components[name] == files[name] == sha(read(root, name)), "input code mismatch")
    need(all(re.fullmatch("[0-9a-f]{64}", x) for x in checks.values()), "unexpected digest")
    return specs, final, models, checks


def audio(raw, row):
    """Check the PCM *and* its boundaries, without playing it or opening any input device."""
    need(sha(raw) == row["output_sha256"], "WAV SHA-256 mismatch")
    with wave.open(io.BytesIO(raw), "rb") as reader:
        need((reader.getframerate(), reader.getsampwidth(), reader.getnchannels(), reader.getcomptype())
             == (16000, 2, 1, "NONE"), "unknown PCM format")
        frames = reader.getnframes()
        pcm = reader.readframes(frames)
    sizes = row["tts_chunk_frames"]
    gap = row["tts_gap_frames"]
    need(len(pcm) == 2 * frames and len(sizes) == len(row["tts"]) and sizes and min(sizes) > 0
         and gap == 2240 and sum(sizes) + (len(sizes) - 1) * gap == frames, "WAV segment layout")
    at = 0
    for count in sizes:
        end = at + 2 * count
        need(any(pcm[at:end]) and not any(pcm[end:end + gap * 2]), "empty segment or corrupt gap")
        at = end + gap * 2
    langs = [VOICES[tag] for tag in row["tts"]]
    if len(set(langs)) == 1:
        need(row["lang"] == langs[0], "dialogue/voice mismatch")
        voice = langs[0]
    else:
        need(langs == ["kk", "ru"] and row["lang"] is None, "unexpected language sequence")
        voice = "dual"
    return sha(pcm), frames, voice


def missed(facts, text):
    return {n for n, term in enumerate(facts, 1) if not oracle.fact_match(term, text)}


def audit_reverse(row, back, spec, voice, tiny):
    need(back["sha256"] == row["output_sha256"] and back["input_engine"] == row["asr"]
         and back["reverse_engine"] == ("whisper.cpp" if tiny else "faster-whisper-small"),
         "wrong reverse file or recognizer")
    lang = None if voice == "dual" else voice
    transcript, answer = back["reverse_text"], row["answer"]
    baseline = oracle.entities(answer, lang)
    recovered = oracle.entities(transcript, lang)
    need(back["expected_entities"] == baseline and back["actual_entities"] == recovered,
         "entity alignment mismatch")
    gaps = missed(spec["facts"], oracle.engine.normalize(transcript, lang))
    flags = set()
    if lang and spec["voice"] != lang:
        flags.add("voice_language")
    # The bilingual prompt has two segments and thus can have two uncertain
    # flags. Their concatenation is a single space when both transcripts are empty.
    uncertain = back["errors"].count("uncertain")
    need(0 <= uncertain <= (1 if lang else 2) and
         (bool(transcript.strip()) or uncertain == (1 if lang else 2)), "uncertainty count")
    if uncertain:
        flags.add("uncertain")
    if gaps:
        flags.add("fact")
    if any(oracle.fact_match(x, transcript) for x in spec["forbid"]):
        flags.add("forbidden")
    for key in ("number", "surname"):
        if baseline[key] and baseline[key] != recovered[key]:
            flags.add(key)
    state = "FAIL" if flags else "PASS"
    exact = oracle.confirmed_words(answer, transcript, lang)
    if not spec["facts"] and not exact:
        flags.add("unverified_words")
        if state == "PASS":
            state = "BLOCKED"
    expected = sorted([*flags, *(["uncertain"] * max(0, uncertain - 1))])
    need(back["status"] == state and sorted(back["errors"]) == expected, "reverse flags not reproduced")
    return dict(status=state, flags=sorted(flags), absent=sorted(gaps),
                uncertain_parts=uncertain, all_words=exact)


def compare_entity(tiny, small, key):
    target = tiny["expected_entities"][key]
    a, b = tiny["actual_entities"][key], small["actual_entities"][key]
    if not target:
        return "extra" if a or b else "absent"
    if a == b == target:
        return "both"
    if a == target or b == target:
        return "tiny_only" if a == target else "small_only"
    if a == b:
        return "same_wrong" if a else "both_empty"
    return "different_wrong"


def analyze_turn(row, spec, lang, uid, n, pcm, frames, voice, items):
    answer = row["answer"]
    before = missed(spec["facts"], answer)
    if row["action"] != "retry":
        need(len(before) == sum(e.startswith("missing:") for e in row["errors"]), "missing anchor mismatch")
    audits = {name: audit_reverse(row, back, spec, voice, name == "tiny") for name, back in items.items()}
    tiny = items["tiny"]
    step = dict(id=uid, step=n, lang=lang, voice=voice, action=row["action"],
                source=bool(row["source"]), clean=not row["errors"], facts=len(spec["facts"]),
                missing_before=sorted(before), wav_sha256=row["output_sha256"], pcm_sha256=pcm,
                frames=frames, text_sha256=sha(answer.encode("utf8")), selected="selected" in items,
                tiny=audits["tiny"])
    step["criteria_sha256"] = sha(json.dumps(
        [spec["facts"], spec["forbid"], spec["voice"]], ensure_ascii=False,
        separators=(",", ":")).encode("utf8"))
    for key in ("number", "surname"):
        step["has_" + key] = bool(tiny["expected_entities"][key])
    if "small" in items and "selected" in items:
        x, y = items["small"], items["selected"]
        step["original_small"] = audits["selected"]
        step["small_repeat"] = dict(
            transcript=x["reverse_text"] == y["reverse_text"],
            status=x["status"] == y["status"],
            flags=sorted(x["errors"]) == sorted(y["errors"]),
        )
    second = "small" if "small" in items else "selected"
    if second not in items:
        return step
    small = items[second]
    a, b = (set(audits[k]["absent"]) for k in ("tiny", second))
    issued = set(range(1, step["facts"] + 1)) - before
    step.update(
        small=audits[second],
        both_missed=sorted(a & b & issued),
        tiny_only=sorted((b - a) & issued),
        small_only=sorted((a - b) & issued),
        both_found=sorted(issued - a - b),
        shared_flags=sorted(set(tiny["errors"]) & set(small["errors"])),
        number=compare_entity(tiny, small, "number"),
        surname=compare_entity(tiny, small, "surname"),
    )
    return step


def read_turns(root, specs, source, models):
    rows = []
    for lang in LANGS:
        keys, chosen = set(), set()
        for case, actual in zip(specs, source["results"][lang], strict=True):
            uid = case["id"]
            need(actual["id"] == uid and re.fullmatch("S[0-9]{3}", uid), "case order")
            if case["layer"] != "speech":
                need(not actual["steps"] and actual["status"] == "NOT_RUN", "unexpected case")
                continue
            need(actual["dialogue"] == "installed" and actual["status"] in ("PASS", "FAIL")
                 and (actual["status"] == "FAIL") == any(step["errors"] for step in actual["steps"]),
                 "invalid session")
            for n, (row, spec) in enumerate(zip(actual["steps"], case[lang], strict=True), 1):
                key = f"{uid}-{n}"
                keys.add(key)
                if uid in CODES.split(","):
                    chosen.add(key)
                need(row["input"] == spec["input"] and row["expected"] == spec["actions"]
                     and row["sources"] == spec["sources"] and row["action"] in ACTIONS,
                     "changed check")
                # Only the synthesized response path is ever opened.
                raw = read(root, f"evidence/final.audio/{lang}/{key}.wav")
                signature = audio(raw, row)
                items = {k: v["results"][lang][key] for k, v in models.items()
                         if k != "selected" or key in chosen}
                rows.append(analyze_turn(row, spec, lang, uid, n, *signature, items))
        need(len(keys) == 134 and len(chosen) == 35, "unexpected speaker count")
        for name, log in models.items():
            need(set(log["results"][lang]) == (chosen if name == "selected" else keys),
                 "spurious or missing reverse entry")
    return rows


def coverage(rows):
    good = [r for r in rows if r["clean"] and r["source"]]
    return dict(n=len(rows), pcm=len({r["pcm_sha256"] for r in rows}),
                texts=len({r["text_sha256"] for r in rows}),
                changed_language=sum(r["voice"] != "dual" and r["lang"] != r["voice"] for r in rows),
                clean=sum(r["clean"] for r in rows), clean_source=len(good),
                clean_source_actions=Counter(r["action"] for r in good),
                frames=sum(r["frames"] for r in rows))


def overlap(rows):
    # Only compare two recognizers when they both ran on these exact samples.
    need(all("small" in row for row in rows), "unpaired comparisons")
    good = [r for r in rows if r["clean"]]
    pairs = Counter(r["tiny"]["status"] + "/" + r["small"]["status"] for r in rows)
    same_issues = Counter(e for r in rows for e in r["shared_flags"])
    facts = [r for r in good if r["facts"]]
    matched = [r for r in rows if r["tiny"]["status"] == r["small"]["status"] == "PASS"]
    need(all(not r["missing_before"] for r in good), "clean answer lacks anchor")
    state = dict(
        n=len(rows), statuses=pairs, shared_flags=same_issues,
        unverified_whole_answer=sum(not r["facts"] and "unverified_words" in r["shared_flags"]
                                    for r in rows),
        paired_pass=len(matched), paired_pass_on_failed_turn=sum(not r["clean"] for r in matched),
        paired_pass_words_differ=sum(not (r["tiny"]["all_words"] and r["small"]["all_words"])
                                     for r in matched),
        prior_missing=sum(len(r["missing_before"]) for r in rows),
        both_fact_no_common_issued_gap=sum("fact" in r["shared_flags"] and not r["both_missed"]
                                          for r in rows),
        clean_content_steps=len(facts),
        clean_same_gap=sum(bool(r["both_missed"]) for r in facts),
        clean_anchors=sum(r["facts"] for r in facts),
        clean_anchors_by_support={k: sum(len(r[k]) for r in facts)
                                  for k in ("both_missed", "tiny_only", "small_only", "both_found")},
        clean_entities={k: Counter(r[k] for r in good) for k in ("number", "surname")},
        all_entities={k: Counter(r[k] for r in rows) for k in ("number", "surname")},
        clean_sourced_without_confirmation=sum(r["source"] and r["small"]["status"] != "PASS"
                                              and r["tiny"]["status"] != "PASS" for r in good),
        repeated_small={k: sum(not r["small_repeat"][k] for r in rows if "small_repeat" in r)
                        for k in ("transcript", "flags", "status")},
    )
    need(sum(state["clean_anchors_by_support"].values()) == state["clean_anchors"],
         "anchor decomposition")
    return state


def variability(rows):
    # Answer text, voice and criteria must all be identical to compare flags
    # across different PCM. Multiple hearings of one script are not new prompts.
    groups = defaultdict(list)
    for row in rows:
        groups[(row["voice"], row["text_sha256"], row["criteria_sha256"])].append(row)
    repeated = [v for v in groups.values() if len(set(x["pcm_sha256"] for x in v)) > 1]
    report = dict(comparable_repeated_groups=len(repeated), entries=sum(map(len, repeated)))
    for model in ("tiny", "small"):
        comparable = [r for r in repeated if all(model in x for x in r)]
        report[model] = dict(
            n=len(comparable),
            status_changed=sum(len({x[model]["status"] for x in group}) > 1 for group in comparable),
            support_changed=sum(len({tuple(x[model]["absent"]) for x in group}) > 1 for group in comparable),
        )
    return report


def priorities(items, voice):
    """Diverse blind first pass. Select by evidence, never by case number."""
    proposals = [
        ("station", lambda r: r["clean"] and r["action"] == "find_precinct"),
        ("law", lambda r: r["clean"] and r["action"] in {"search_law", "full"}),
        ("citation", lambda r: r["clean"] and r["action"] == "read_source"),
        ("roster", lambda r: r["clean"] and r["action"] == "list_candidates"),
        ("member", lambda r: r["clean"] and r["action"] in {"next", "previous", "select"}),
        ("switch", lambda r: r["clean"] and r["lang"] != r["voice"]),
        ("disagreement", lambda r: r["clean"] and "small" in r and
         (r["tiny"]["status"] != r["small"]["status"] or r["tiny_only"] or r["small_only"])),
        ("control", lambda r: r["clean"] and "small" in r and
         r["tiny"]["status"] == r["small"]["status"] == "PASS"),
        ("instruction", lambda r: r["action"] in {"help", "retry"} and r["has_number"]),
        ("gap", lambda r: r["clean"] and bool(r.get("both_missed", []))),
    ] if voice != "dual" else [("bilingual", lambda r: True)]

    def rank(r):
        shared = set(r.get("shared_flags", ()))
        return (
            -int(bool(shared & {"number", "surname"})), -len(r.get("both_missed", [])),
            -int(bool(shared)), -int(r["source"]), -r["frames"], r["id"], r["lang"], r["step"],
        )

    playlist = []
    pcm, scripts = set(), set()
    for reason, predicate in proposals:
        options = [r for r in items if r["voice"] == voice and predicate(r)
                   and r["pcm_sha256"] not in pcm and r["text_sha256"] not in scripts]
        if not options:
            continue
        chosen = min(options, key=rank)
        pcm.add(chosen["pcm_sha256"])
        scripts.add(chosen["text_sha256"])
        playlist.append(dict(id=chosen["id"], lang=chosen["lang"], step=chosen["step"],
                             reason=reason, wav_sha256=chosen["wav_sha256"]))
    return playlist


def calculate(root, subset):
    specs, final, models, checks = validate_source(root, subset)
    turns = read_turns(root, specs, final, models)
    report = dict(schema=1, scope="subset" if subset else "full", sha256=checks,
                  coverage=coverage(turns), languages={}, priorities={}, rows=turns)
    for voice in (*LANGS, "dual"):
        active = [r for r in turns if r["voice"] == voice]
        selected = [r for r in active if r["selected"]]
        paired = [r for r in active if "small" in r]
        report["languages"][voice] = dict(all=coverage(active), selected=coverage(selected),
                                          paired=overlap(paired), repeat=variability(active))
        report["priorities"][voice] = priorities(active, voice)
    need(sum(d["paired"]["n"] for d in report["languages"].values()) == (70 if subset else 268),
         "paired count")
    return report


def table(title, headers, rows):
    def join(cells):
        return "| " + " | ".join(map(str, cells)) + " |"
    return ["## " + title, "", join(headers), join(["---"] * len(headers)), *map(join, rows), ""]


def describe(result):
    sets = result["languages"]
    names = {"ru": "RU", "kk": "KK", "dual": "KK + RU"}
    selected = [x for x in result["rows"] if x["selected"]]
    scope = "все 268 записей" if result["scope"] == "full" else "70 из 268 записей"
    total = result["coverage"]
    pairs = [(names[k], v["paired"]) for k, v in sets.items()]
    repeated = [(names[k], v["repeat"]) for k, v in sets.items()]
    slots = sum(v["clean_anchors"] for _, v in pairs)
    missing = sum(v["clean_anchors_by_support"]["both_missed"] for _, v in pairs)
    messages = sum(v["clean_content_steps"] for _, v in pairs)
    affected = sum(v["clean_same_gap"] for _, v in pairs)
    lines = [
        "# Samgai 0.2.8 · Какие ответы проверить на слух",
        "",
        f"Оба распознавателя проверили {scope}. Шагов без ошибок диалога с заданными опорными "
        f"словами в этом сравнении — {messages}. На {affected} из них обе расшифровки пропустили "
        f"одну и ту же опору или несколько. Всего без подтверждения осталось {missing} из {slots} "
        "позиций, присутствовавших в тексте до синтеза.",
        "",
        "**Это основание для прослушивания.** Оба распознавателя относятся к семейству Whisper. "
        "Совпадающие ошибки не доказывают, что голос пропустил слово или что человек не поймёт ответ. "
        "Записей участников и оценок слушателей в этом опыте нет.",
        "",
        f"Число проверенных WAV — {total['n']}. Уникальных сигналов PCM — {total['pcm']}, "
        f"различных текстов ответа — {total['texts']}. У {total['changed_language']} одноязычных "
        "ответов язык отличается от начального языка сеанса. Ниже язык определён по модели синтеза "
        "конкретного ответа. Двуязычные файлы образуют отдельную группу.",
        "",
    ]
    lines += table("Охват исходной выборки",
                   ["Выход", "WAV", "PCM", "Разных текстов", "Записей в 70", "Текстов в 70",
                    "Успешных шагов с источником", "Из них в 70"],
                   [(names[k], v["all"]["n"], v["all"]["pcm"], v["all"]["texts"],
                     v["selected"]["n"], v["selected"]["texts"], v["all"]["clean_source"],
                     v["selected"]["clean_source"]) for k, v in sets.items()])
    lines += table("Какие успешные ответы с источником попадали в выборку",
                   ["Язык", "Адрес", "Поиск по документам", "Полное чтение", "Источник", "Перечень"],
                   [(names[k], *(str(v["selected"]["clean_source_actions"][action]) + "/" +
                                 str(v["all"]["clean_source_actions"][action]) for action in
                                 ("find_precinct", "search_law", "full", "read_source", "list_candidates")))
                    for k, v in sets.items() if k != "dual"])
    lines += [
        "В ячейках — записи в исходных 70 / записи в 268. Разделение по фактическому действию. "
        "Запись 0/0 означает отсутствие такого ответа. Успешным считается шаг без флагов "
        "приёмки до обратного чтения. Весь сеанс при этом мог не пройти.",
        "",
    ]
    lines += table("Согласие на одном и том же PCM",
                   ["Язык", "Всего пар", "Оба PASS", "Только Tiny", "Только Small", "Ни один",
                    "Оба PASS при ошибке шага", "Оба PASS без полного совпадения слов"],
                   [(k, v["n"], v["paired_pass"],
                     sum(n for j, n in v["statuses"].items() if j.startswith("PASS/")) - v["paired_pass"],
                     sum(n for j, n in v["statuses"].items() if j.endswith("/PASS")) - v["paired_pass"],
                     sum(n for j, n in v["statuses"].items() if "PASS" not in j),
                     v["paired_pass_on_failed_turn"], v["paired_pass_words_differ"]) for k, v in pairs])
    lines += [
        "PASS относится к автоматической проверке выхода. При наличии заданных фактов она "
        "проверяет опоры и отдельные сущности. При их отсутствии требуется совпадение нормализованных "
        "слов по порядку. BLOCKED и FAIL не дают подтверждения. Их раздельные сочетания сохранены в JSON.",
        "",
    ]
    lines += table("Какие флаги совпали на том же файле",
                   ["Язык", "Факты", "Числа", "Фамилии", "Неполный текст", "Неуверенность",
                    "Общий флаг факта без общей потери выданной опоры"],
                   [(k, *(v["shared_flags"][key] for key in
                          ("fact", "number", "surname", "unverified_words", "uncertain")),
                     v["both_fact_no_common_issued_gap"]) for k, v in pairs])
    lines += [
        "Флаги пересекаются. Один и тот же флаг факта может возникнуть из-за разных слов "
        "или из-за отсутствия ожидаемого ответа ещё до синтеза. В следующей таблице сопоставлены "
        "конкретные позиции положительных проверок только на успешных шагах.",
        "",
    ]
    lines += table("Поддержка одних и тех же опор",
                   ["Язык", "Шагов с опорами", "С общим пропуском", "Опор", "Оба нашли",
                    "Только Tiny", "Только Small", "Ни один"],
                   [(k, v["clean_content_steps"], v["clean_same_gap"], v["clean_anchors"],
                     *(v["clean_anchors_by_support"][key] for key in
                       ("both_found", "tiny_only", "small_only", "both_missed"))) for k, v in pairs])
    lines += [
        "Одна позиция — одно условие facts в исходном сценарии. Применяется тот же поиск "
        "допустимой формы слова, что и в приёмке. Повтор позиции в другом шаге учитывается "
        "повторно. Это не число независимых фактов.",
        "",
    ]
    lines += table("Последовательности чисел и фамилий на успешных шагах",
                   ["Язык", "Что", "Оба совпали", "Только Tiny", "Только Small",
                    "Оба пусты", "Одинаково неверно", "По-разному неверно", "Лишнее в расшифровке"],
                   [(k, label, *(v["clean_entities"][key][name] for name in (
                       "both", "tiny_only", "small_only", "both_empty", "same_wrong", "different_wrong", "extra")))
                    for k, v in pairs for key, label in (("number", "Числа"), ("surname", "Фамилии"))])
    lines += [
        "Эталон — последовательность в переданном синтезатору ответе. Числа включают также номера "
        "клавиш. «Лишнее» означает, что при пустом эталоне хотя бы один распознаватель внёс сущность. "
        "Такие вставки не доказывают, что ассистент назвал её. В строках с фамилиями учитываются "
        "только предусмотренные учебные фамилии. Точное соответствие не подтверждает ударение.",
        "",
    ]
    lines += table("Где подтверждение отсутствует",
                   ["Язык", "Шагов с источником без PASS обеих моделей", "Оба не подтвердили порядок слов",
                    "Ожидаемых опор не было в исходном тексте"],
                   [(k, v["clean_sourced_without_confirmation"], v["unverified_whole_answer"],
                     v["prior_missing"]) for k, v in pairs])
    lines += [
        "В первом столбце учтены только шаги без ошибок диалога с источником, где ни одна "
        "модель не дала PASS. Во втором — все шаги без заданных фактов, где обе расшифровки "
        "отличаются от полного ответа. В третьем — количество отсутствующих позиций, включая "
        "отказы и просьбы повторить вопрос. Распознавание выхода не может исправить такую потерю.",
        "",
    ]
    lines += table("Повторные озвучивания одинакового текста",
                   ["Язык", "Групп", "WAV в них", "Tiny изменил статус", "Tiny изменил опоры",
                    "Групп у Small", "Small изменил статус", "Small изменил опоры"],
                   [(k, v["comparable_repeated_groups"], v["entries"], v["tiny"]["status_changed"],
                     v["tiny"]["support_changed"], v["small"]["n"], v["small"]["status_changed"],
                     v["small"]["support_changed"]) for k, v in repeated])
    lines += [
        "Группа требует одинакового текста ответа, голоса и критериев, но разных сигналов. "
        "Учитывается разброс статуса и состава неподтверждённых опор. Могли отличаться темп "
        "и конкретная реализация синтеза. Это не повторы одного и того же PCM.",
        "",
    ]
    if result["scope"] == "full":
        lines += table("Повтор Small на тех же исходных 70 файлах",
                       ["Язык", "Пар", "Изменён текст", "Изменены флаги", "Изменён статус"],
                       [(k, sum(x["voice"] == code for x in selected),
                         *(v["repeated_small"][name] for name in ("transcript", "flags", "status")))
                        for code, (k, v) in zip(sets, pairs, strict=True)])
        lines += [
            "Сравнены старый выборочный и новый сплошной прогоны Small. Выше для сопоставления "
            "с Tiny использован сплошной прогон. Первичная выборка и исходные итоги сохранены.",
            "",
        ]
    labels = {
        "station": "Адрес", "law": "Документ", "citation": "Источник", "roster": "Список",
        "member": "Выбор из списка", "switch": "Смена языка", "disagreement": "Расхождение",
        "control": "Контроль", "instruction": "Инструкция", "gap": "Ещё одна общая потеря",
        "bilingual": "Оба языка",
    }
    lines += table("Первая очередь на прослушивание",
                   ["Голос", "Порядок", "Начальный язык", "Сценарий", "Шаг", "Причина"],
                   [(names[code], i, x["lang"].upper(), x["id"], x["step"], labels[x["reason"]])
                    for code, items in result["priorities"].items() for i, x in enumerate(items, 1)])
    lines += [
        "Сначала прослушайте ответ без подсказки. Запишите услышанное, особенно числовые значения, "
        "названия и имена. Отметьте паузы, ударения и смену языка. Затем сверьте с полем answer "
        "в журнале. Если слова неразличимы, отметьте неопределённость. Пример пути к записи "
        "строится по схеме `evidence/final.audio/<начальный язык>/<сценарий>-<шаг>.wav`.",
        "",
        "Алдымен жауапты мәтінге қарамай тыңдаңыз. Естіген сандарды, атауларды және есімдерді "
        "жазыңыз. Кідірістерді, екпінді, тілдің ауысуын белгілеңіз. Содан кейін журналдағы "
        "answer өрісімен салыстырыңыз. Түсініксіз сөздерді бөлек белгілеңіз.",
        "",
        "Первая очередь убирает повторы текста и PCM внутри языка, чтобы охватить больше видов "
        "ответов. Она формируется из всех 268 записей, включая пропущенные выборочным контролем. "
        "Результаты полного режима по всем файлам остаются в results.json. Этот отбор не заменяет проверку всех "
        "реплик, работу с микрофоном, физическими устройствами и пользователями.",
        "",
    ]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tree", type=Path, default=ROOT, help="Unpacked source tree")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--subset", action="store_true", help="Archive preview with initial 70 only")
    mode.add_argument("--write", action="store_true", help="Generate full audit in the script directory")
    mode.add_argument("--preview", action="store_true", help="Show full audit without writing")
    args = parser.parse_args()
    result = calculate(args.tree.resolve(), args.subset)
    report = describe(result)
    if args.subset or args.preview:
        print(report)
        return
    files = {
        "results.json": (json.dumps(result, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")) + "\n").encode("utf8"),
        "REPORT.md": report.encode("utf8"),
    }
    complete = dict(files)
    for name in ("backcheck.py", "test_backcheck.py", "README.md"):
        complete[name] = read(HERE, name)
    files["SHA256SUMS"] = "".join(f"{sha(raw)}  {name}\n" for name, raw in sorted(complete.items())).encode()
    for name, raw in files.items():
        path = HERE / name
        need(not path.is_symlink(), "invalid output path")
        if args.write:
            path.write_bytes(raw)
        need(path.read_bytes() == raw, "changed result " + name)
        print(sha(raw), name)


if __name__ == "__main__":
    main()
