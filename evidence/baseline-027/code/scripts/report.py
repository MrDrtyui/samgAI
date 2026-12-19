"""Build a conservative acceptance record from immutable controlled observations."""

import argparse
import datetime
import json
import shutil
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from acceptance import FRESH_V7_INPUTS, FRESH_V8_INPUTS, load_cases, stats
from scripts.case_metrics import analyze
from scripts.listening_review import build as listening_review
from scripts.release import BUILD, LOG, MAC, OUT, WIN, require, sha, write_json

LANGS = ("ru", "kk")
STATES = ("PASS", "FAIL", "BLOCKED", "NOT_RUN")


def read(path):
    return json.loads(path.read_bytes())


def numbers(rows):
    c = Counter(r["status"] for r in rows)
    return {k: c[k] for k in STATES}


def corrected_totals(rows):
    # Early retry branches skip inspect_step. Requiring actual evidence avoids
    # crediting a missing source just because it has no "source" error tag.
    result = stats(rows)
    result["source_correct"] = sum(
        bool(s.get("sources"))
        and bool(s.get("source"))
        and "source" not in s["errors"]
        and "spoken_source" not in s["errors"]
        for row in rows
        if row["status"] in ("PASS", "FAIL")
        for s in row["steps"]
    )
    return result


def archive_synthetic(interactive, pairs):
    """Archive only synthetic files bound to measured steps, never a whole input folder."""
    import tempfile
    from uuid import uuid4

    allow = {}

    def include(folder, filename, digest):
        source = BUILD / folder / filename
        require(
            source.is_file()
            and not source.is_symlink()
            and source.resolve().is_relative_to((BUILD / folder).resolve())
            and not (BUILD / folder).is_symlink()
            and sha(source) == digest,
            f"unexpected recording {filename}",
        )
        allow.setdefault(folder, {})[Path(filename)] = digest

    require(interactive["metadata"]["origin"] == "synthetic", "interactive origin")
    for lang, rows in interactive["results"].items():
        require(lang in LANGS, lang)
        for row in rows:
            for sample in row["inputs"] + row["output"]:
                base = sample["file"]
                require(Path(base).name == base and base.endswith(".wav"), base)
                include("interactive.audio", Path(lang) / base, sample["sha256"])
    for name, inputs, protocol in pairs:
        require(protocol["origin"] == "synthetic", name)
        if inputs == "final-in":
            marker = BUILD / inputs / ".samgai-synthetic"
            require(marker.read_text().strip() == protocol["sha256"], inputs)
            include(inputs, marker.name, sha(marker))
        else:
            manifest = BUILD / inputs / "manifest.json"
            data = read(manifest)
            require(data["origin"] == "synthetic", inputs)
            include(inputs, manifest.name, sha(manifest))
        for lang, rows in protocol["results"].items():
            require(lang in LANGS, lang)
            for row in rows:
                for n, turn in enumerate(row["steps"], 1):
                    rel = Path(lang) / f"{row['id']}-{n}.wav"
                    for attr, directory in (
                        ("input_sha256", inputs),
                        ("output_sha256", name + ".audio"),
                    ):
                        if attr in turn:
                            if directory == inputs and inputs != "final-in":
                                require(
                                    turn[attr]
                                    == data["files"][rel.as_posix()]["sha256"],
                                    rel,
                                )
                            include(directory, rel, turn[attr])
    with tempfile.TemporaryDirectory(dir=BUILD) as temp:
        for folder, entries in allow.items():
            for file, digest in entries.items():
                dest = Path(temp) / folder / file
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(BUILD / folder / file, dest)
                require(sha(dest) == digest, dest)
        for folder in allow:
            previous = LOG / folder
            if previous.exists():
                require(previous.is_dir() and not previous.is_symlink(), previous)
                parked = BUILD / "previous-evidence" / uuid4().hex / folder
                parked.parent.mkdir(parents=True)
                previous.rename(parked)
            (Path(temp) / folder).rename(previous)


def validate_recordings(interactive):
    for lang, rows in interactive["results"].items():
        for row in rows:
            for m in row["inputs"] + row["output"]:
                wav = BUILD / "interactive.audio" / lang / m["file"]
                require(sha(wav) == m["sha256"], wav)
        base = OUT / "samples" / lang
        samples = read(base / "protocol.json")
        require(len(samples) == 3 and samples[0]["model_calls"] > 0, lang)
        for nth, sample in enumerate(samples, 1):
            require(
                sample["lang"] == lang and sample["synthetic"] and sample["source"],
                lang,
            )
            require(
                [
                    sha(base / (str(nth) + suffix))
                    for suffix in ("-question.wav", "-answer.wav")
                ]
                == sample["sha256"],
                lang,
            )


def check_protocol(
    name,
    archives,
    unseen=False,
    regression=False,
    inputs=None,
    fresh=False,
    fresh_v3=False,
    fresh_v4=False,
    fresh_v5=False,
    fresh_v6=False,
    fresh_v7=False,
    fresh_v8=False,
):
    protocol = BUILD / (name + ".json")
    item = read(protocol)
    digest, cases = load_cases(
        regression,
        unseen,
        fresh,
        fresh_v3=fresh_v3,
        fresh_v4=fresh_v4,
        fresh_v5=fresh_v5,
        fresh_v6=fresh_v6,
        fresh_v7=fresh_v7,
        fresh_v8=fresh_v8,
    )
    require(item["sha256"] == digest and item["llm"], name)
    if inputs:
        require(item.get("asr") == "giga-vosk" and item.get("level") == "wav",
                f"{name} expected the delivered giga-vosk configuration")
    else:
        require(item.get("asr") is None and item.get("level") == "text", f"{name} expected text")
    require(item.get("fresh_v7", False) is fresh_v7, f"{name} v7 series identity")
    require(item.get("fresh_v8", False) is fresh_v8, f"{name} v8 series identity")
    if fresh_v7 or fresh_v8:
        require(
            item.get("level") == ("wav" if inputs else "text")
            and not any(
                item.get(flag)
                for flag in ("independent", "unseen", "fresh", "fresh_v3", "fresh_v4", "fresh_v5", "fresh_v6")
            ),
            f"{name} mixed series or test modes",
        )
    require(
        item["files"]["installed/manifest"] == archives[MAC]["manifest_sha256"],
        "model mismatch",
    )
    require(
        item["files"]["installed/demo.sqlite"] == archives[MAC]["demo_sha256"],
        "demo mismatch",
    )
    require(
        item["files"]["installed/engine"] == archives[MAC]["runtime_sha256"],
        "different worker",
    )
    expected_runtime = {
        "platform": "macos-frozen", "protocol": 1,
        "files": {
            "demo": archives[MAC]["demo_sha256"],
            "manifest": archives[MAC]["manifest_sha256"],
            "engine": archives[MAC]["runtime_sha256"],
        },
    }
    require(item.get("dialogue_runtime") == expected_runtime, f"{name} installed dialogue")
    for file, h in item["files"].items():
        if file.endswith(".py"):
            require(sha(ROOT / file) == h, file)
    for lang in LANGS:
        rows = item["results"][lang]
        require(
            [c["id"] for c in cases] == [r["id"] for r in rows],
            f"{name} {lang} incomplete",
        )
        require(
            all(r.get("dialogue") == "installed" for r, c in zip(rows, cases)
                if c["layer"] == "speech" and r["status"] in ("PASS", "FAIL")),
            f"{name} {lang} installed dialogue missing",
        )
        require(stats(rows) == item["summary"][lang], f"{name} {lang} summary")
        item["summary"][lang] = corrected_totals(rows)
        if inputs:
            for r in rows:
                for n, t in enumerate(r["steps"], 1):
                    filename = Path(lang) / (r["id"] + "-" + str(n) + ".wav")
                    if "input_sha256" in t:
                        require(
                            sha(BUILD / inputs / filename) == t["input_sha256"],
                            filename,
                        )
                    if "output_sha256" in t:
                        require(
                            sha(protocol.with_suffix(".audio") / filename)
                            == t["output_sha256"],
                            filename,
                        )
    shutil.copyfile(protocol, LOG / protocol.name)
    return item


def md_table(row):
    return (
        "| "
        + " | ".join(str(x).replace("|", "/").replace("\n", " ") for x in row)
        + " |"
    )


def start():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--final-reverse", type=Path, default=BUILD / "reverse-final.json"
    )
    parser.add_argument(
        "--unseen-reverse", type=Path, default=BUILD / "reverse-v8-wav.json"
    )
    args = parser.parse_args()
    archives = read(LOG / "archives.json")
    for name in (MAC, WIN):
        require(archives[name]["sha256"] == sha(OUT / name), name)
    # A separate speech corpus can inform component choice. It never
    # contributes a pass to the scenario counts or to human acceptance.
    corpus = LOG / "fleurs-027.json"
    human_read_speech = read(corpus) if corpus.is_file() else None
    if human_read_speech and human_read_speech["archive_sha256"] != archives[MAC]["sha256"]:
        human_read_speech = None
    if human_read_speech:
        report = human_read_speech
        trials = ROOT / "experiments/fleurs-027"
        require(
            report.get("version") == "0.2.7"
            and report.get("installed") == ["giga-vosk"]
            and report.get("runtime_sha256") == archives[MAC]["runtime_sha256"]
            and report.get("manifest_sha256") == archives[MAC]["manifest_sha256"]
            and report.get("selection") == "e588ef6fd3f3edef151625ca4ed470966e9d50a3af43955b2219efc78ae6838f"
            and report.get("origin") == "human_read_speech"
            and report.get("baseline_sha256") == sha(trials / "baseline-026.json")
            and report["historical"] == read(trials / "baseline-026.json")
            and report["historical"]["version"] == "0.2.6",
            "FLEURS release or reference identity",
        )
        for lang in LANGS:
            rows = report["results"][lang]
            expected = {"giga-vosk", "vosk"} | ({"vosk-large"} if lang == "kk" else set())
            require(set(rows) == expected, "incomplete FLEURS comparison")
            for decoder, values in rows.items():
                current = decoder == "giga-vosk"
                rel = f"{lang}/{decoder}.json"
                expected_hash = sha(trials / rel) if current else report["historical"]["trials"][rel]
                require(
                    values["n"] == 48 and values["digits"] == 18
                    and values["version"] == ("0.2.7" if current else "0.2.6")
                    and values["metrics_sha256"] == expected_hash,
                    f"FLEURS {lang} {decoder} identity",
                )
    digest, cases = load_cases()
    installed = read(LOG / "installed-mac.json")
    require(
        installed["archive_sha256"] == archives[MAC]["sha256"],
        "Recheck current Mac archive",
    )
    gui_file = LOG / "gui.json"
    gui = read(gui_file) if gui_file.is_file() else {}
    if gui.get("archive_sha256") != archives[MAC]["sha256"]:
        if gui:
            archived = LOG / "older-gui"
            archived.mkdir(exist_ok=True)
            gui_file.replace(archived / (sha(gui_file) + ".json"))
        gui = {
            "status": "NOT_RUN",
            "archive_sha256": archives[MAC]["sha256"],
            "reason": "Нет протокола окна для этого архива",
        }
        write_json(gui_file, gui)
    automated = read(LOG / "automated.json")
    require(automated["archive_sha256"] == archives[MAC]["sha256"], "re-run units")
    for filename, h in automated["logs"].items():
        require(sha(LOG / filename) == h, filename)
    expected = {
        "first", "llm", "voice", "voice-ru", "asr", "asr-kk", "asr-giga",
        "corrupt-index", "index", "restart",
    }
    require(len(installed["tests"]) == len(expected), "Mac self-check not complete")
    require({t["test"] for t in installed["tests"]} == expected, "Mac self-check identity")
    require(any(
        t["test"] == "asr-giga" and t.get("removed") == "models/giga/model.int8.onnx"
        for t in installed["tests"]
    ), "Missing GigaAM integrity check")
    system = {t["test"]: t["passed"] for t in installed["tests"]}
    interactive = read(BUILD / "interactive.json")
    require(interactive["metadata"]["sha256"] == digest, "interactive suite")
    shutil.copyfile(BUILD / "interactive.json", LOG / "interactive.json")
    validate_recordings(interactive)
    for file, file_digest in interactive["metadata"]["files"].items():
        if file.endswith(".py"):
            require(sha(ROOT / file) == file_digest, file)
    brief = read(LOG / "packaged-voice/results.json")
    voice = check_protocol("final", archives, inputs="final-in")
    text = check_protocol("text", archives)
    former = check_protocol("unseen-wav", archives, unseen=True, inputs="external")
    former_text = check_protocol("unseen-text", archives, unseen=True)
    v2 = check_protocol("fresh-wav", archives, fresh=True, inputs="external-v2")
    v2_text = check_protocol("fresh-text", archives, fresh=True)
    v3 = check_protocol("v3-wav", archives, fresh_v3=True, inputs="external-v3")
    v3_text = check_protocol("v3-text", archives, fresh_v3=True)
    v4 = check_protocol("v4-wav", archives, fresh_v4=True, inputs="external-v4")
    v5 = check_protocol("v5-wav", archives, fresh_v5=True, inputs="external-v5")
    v6 = check_protocol("v6-wav", archives, fresh_v6=True, inputs="external-v6")
    v7 = check_protocol("v7-wav", archives, fresh_v7=True, inputs="external-v7")
    extra = check_protocol("v8-wav", archives, fresh_v8=True, inputs="external-v8")
    v4_text = check_protocol("v4-text", archives, fresh_v4=True)
    v5_text = check_protocol("v5-text", archives, fresh_v5=True)
    v6_text = check_protocol("v6-text", archives, fresh_v6=True)
    v7_text = check_protocol("v7-text", archives, fresh_v7=True)
    extra_text = check_protocol("v8-text", archives, fresh_v8=True)
    regression = check_protocol("regression", archives, regression=True)
    recorded_pairs = [
        ("final", "final-in", voice),
        ("unseen-wav", "external", former),
        ("fresh-wav", "external-v2", v2),
        ("v3-wav", "external-v3", v3),
        ("v4-wav", "external-v4", v4),
        ("v5-wav", "external-v5", v5),
        ("v6-wav", "external-v6", v6),
        ("v7-wav", "external-v7", v7),
        ("v8-wav", "external-v8", extra),
    ]
    alternate = None
    if (BUILD / "alternate.json").exists():
        alternate = check_protocol(
            "alternate", archives, fresh=True, inputs="alternate-voices"
        )
        recorded_pairs.append(("alternate", "alternate-voices", alternate))
    archive_synthetic(interactive, recorded_pairs)
    for version, pinned in (("v7", FRESH_V7_INPUTS), ("v8", FRESH_V8_INPUTS)):
        manifest = LOG / f"external-{version}/manifest.json"
        require(sha(manifest) == pinned, f"external-{version} manifest")
        shutil.copyfile(manifest, LOG / f"espeak-fresh-{version}-manifest.json")
    reverse = {}
    for source, path in (
        ("final", args.final_reverse),
        ("v8-wav", args.unseen_reverse),
        ("v7-wav", BUILD / "reverse-v7-wav.json"),
        ("v6-wav", BUILD / "reverse-v6-wav.json"),
        ("v5-wav", BUILD / "reverse-v5-wav.json"),
        ("v4-wav", BUILD / "reverse-v4-wav.json"),
        ("v3-wav", BUILD / "reverse-v3-wav.json"),
        ("fresh-wav", BUILD / "reverse-fresh-wav.json"),
        ("unseen-wav", BUILD / "reverse-unseen-wav.json"),
    ):
        r = read(path)
        require(r["protocol_sha256"] == sha(BUILD / (source + ".json")), path)
        require(
            r["complete"]
            and r.get("file_hashes_verified")
            and not r["metadata"]["only"],
            path,
        )
        r["engine"] = (
            "whisper.cpp tiny Q5_1"
            if "pywhispercpp" in r["metadata"]["reverse_components"]
            else "faster-whisper-small"
        )
        reverse[source] = r
        if path.resolve() != (LOG / ("reverse-" + source + ".json")).resolve():
            shutil.copyfile(path, LOG / ("reverse-" + source + ".json"))
    clips = listening_review(LOG, OUT / "samples" / "review", voice, extra, reverse)
    findings = {}
    kiosk = {MAC: {}, WIN: {}}
    for lang in LANGS:
        speech = {r["id"]: r for r in voice["results"][lang]}
        inter = {r["id"]: r for r in interactive["results"][lang]}
        require(len(inter) == 13, lang)
        s091 = read(OUT / "samples" / lang / "S091.json")
        rows = []
        for c in cases:
            key = c["id"]
            layer = c["layer"]
            row = {"id": key, "group": c["group"], "layer": layer}
            if layer == "speech":
                row["environment"] = "installed dialogue, search, Qwen and speech worker with external test driver"
                entry = speech[key]
                symptoms = [e for s in entry["steps"] for e in s["errors"]]
                marks = [
                    reverse["final"]["results"][lang]
                    .get(f"{key}-{idx}", {})
                    .get("status", "NOT_RUN")
                    for idx in range(1, len(entry["steps"]) + 1)
                ]
                status = entry["status"]
                row.update(pipeline=status, reverse=marks, errors=symptoms)
                if status == "PASS" and (
                    len(marks) != len(c[lang]) or any(m != "PASS" for m in marks)
                ):
                    status = "BLOCKED"
                    row["reason"] = (
                        "Требуется контрольное прослушивание, независимая транскрипция не подтвердила все фрагменты"
                    )
            elif layer == "interactive":
                row["environment"] = "source controller, virtual devices"
                record = inter[key]
                status = record["status"]
                row.update(virtual_device=True, errors=record["errors"])
            elif key == "S091":
                status = "BLOCKED" if s091["content_ok"] else "FAIL"
                row.update(
                    content=s091["content_ok"],
                    reason="Внешний контроль всех попыток подключения не подтверждён",
                )
            elif key == "S097":
                status = (
                    "PASS"
                    if system["voice" if lang == "kk" else "voice-ru"]
                    and system["restart"]
                    else "FAIL"
                )
                row["evidence"] = "installed-mac.json"
            elif key == "S098":
                status = (
                    "PASS" if system["corrupt-index"] and system["restart"] else "FAIL"
                )
                row.update(evidence="installed-mac.json", shared_bilingual_index=True)
            else:
                raise ValueError(key)
            row.setdefault("environment", "installed macOS self-check")
            row["status"] = status
            rows.append(row)
        findings[lang] = rows
        kiosk[MAC][lang] = numbers(rows)
        kiosk[WIN][lang] = {"PASS": 0, "FAIL": 0, "BLOCKED": 100, "NOT_RUN": 0}
    req = {
        k: "BLOCKED"
        for k in (
            "physical_audio",
            "native_windows",
            "network_isolation",
            "nvda",
            "native_speakers",
            "blind_users",
            "approved_data",
            "distribution_rights",
        )
    }
    req["mac_gui"] = gui.get("status", "NOT_RUN")
    req["local_checks"] = automated["status"]
    req["installed_mac"] = (
        "PASS" if len(system) == len(expected) and all(system.values()) else "FAIL"
    )
    req["fresh_phrases"] = (
        "FAIL" if any(p["summary"][l]["FAIL"] for p in (extra, extra_text) for l in LANGS) else "BLOCKED"
    )
    requirements = [
        [
            "1",
            "План, контрольные точки и повторные прогоны",
            "PASS",
            "PLAN.md, STATUS.md, evidence",
        ],
        [
            "2",
            "Два языка во всех испытаниях",
            "FAIL",
            "Ошибки речи и переключения, см. протоколы RU и KK",
        ],
        [
            "3",
            "Архитектура в приложении",
            "PARTIAL",
            "Локальные процессы и типизированный выбор действия, ограничения голоса",
        ],
        [
            "4",
            "Веса и лицензии",
            "PARTIAL",
            "Веса сверены, права на внешнюю передачу всего комплекта не подтверждены",
        ],
        [
            "5",
            "Локальная модель и эксперимент",
            "PASS",
            "Исходный Qwen3, опыт с rank 4 отклонён, experiments/results.json",
        ],
        [
            "6",
            "Реальные данные",
            "PARTIAL",
            "Подлинники проверены по SHA, редакции и кампания требуют утверждения",
        ],
        [
            "7",
            "Доступность без экрана",
            "BLOCKED",
            "Часть контроллера проверена на виртуальном PCM, нужны реальные устройства и участники",
        ],
        [
            "8",
            "100/100 для каждого языка",
            "FAIL",
            "Нет подтверждения по каждому сценарию",
        ],
        [
            "9",
            "Поставка",
            "PARTIAL",
            "Два архива распакованы, нативная проверка Windows заблокирована",
        ],
        [
            "10",
            "Эксплуатация",
            "BLOCKED",
            "Открыты внутренние дефекты и внешние подтверждения",
        ],
    ]
    quiet = None
    benchmark = LOG / "quiet-027.json"
    if benchmark.is_file():
        candidate = read(benchmark)
        identity = candidate["identity"]["sha256"]
        if identity.get("macos/zip") == archives[MAC]["sha256"]:
            require(
                identity["measure.py"] == sha(ROOT / "experiments/quiet-027/measure.py")
                and candidate["fixture"]["cases_sha256"] == digest
                and candidate["scope"]["audio_playback"] is False
                and all(len(candidate["rows"][lang]) == 9
                        and candidate["summary"][lang]["warm_n"] == 8 for lang in LANGS),
                "quiet benchmark integrity",
            )
            quiet = dict(summary=candidate["summary"], memory=candidate["memory"], sha256=sha(benchmark))
    out = {
        "version": "0.2.7",
        "quiet_benchmark": quiet,
        "human_read_speech": human_read_speech,
        "date": datetime.date.today().isoformat(),
        "eligible": False,
        "archives": archives,
        "suite_sha256": digest,
        "unseen_sha256": extra["sha256"],
        "requirements": req,
        "sections": requirements,
        "acceptance": kiosk,
        "acceptance_scope": "Packaged dialogue with external driver, source controller and installed self-check. GUI tested separately.",
        "dialogue_runtime": voice["dialogue_runtime"],
        "listening_review": {
            "clips": clips,
            "path": "samples/review/index.html",
            "synthetic": True,
        },
        "installed_only": {
            MAC: {
                lang: numbers(
                    [
                        item
                        if item["environment"] == "installed macOS self-check"
                        else {"status": "NOT_RUN"}
                        for item in findings[lang]
                    ]
                )
                for lang in LANGS
            },
            WIN: kiosk[WIN],
        },
        "mac_cases": findings,
        "windows_cases": "All 100 IDs blocked for both languages. No Windows session.",
        "physical_tests": "BLOCKED",
        "text": text["summary"],
        "wav": voice["summary"],
        "interactive": interactive["summary"],
        "previous_holdout_text": former_text["summary"],
        "previous_holdout_wav": former["summary"],
        "v7_text": v7_text["summary"],
        "v7_wav": v7["summary"],
        "v7_sha256": v7["sha256"],
        "v6_text": v6_text["summary"],
        "v6_wav": v6["summary"],
        "v6_sha256": v6["sha256"],
        "v5_text": v5_text["summary"],
        "v5_wav": v5["summary"],
        "v5_sha256": v5["sha256"],
        "v4_text": v4_text["summary"],
        "v4_wav": v4["summary"],
        "v4_sha256": v4["sha256"],
        "v3_text": v3_text["summary"],
        "v3_wav": v3["summary"],
        "v3_sha256": v3["sha256"],
        "v2_text": v2_text["summary"],
        "v2_wav": v2["summary"],
        "v2_sha256": v2["sha256"],
        "alternate": alternate["summary"] if alternate else {},
        "paired": {
            "main": analyze(voice, text, reverse["final"]),
            "prior": analyze(former, former_text, reverse["unseen-wav"]),
            "v2": analyze(v2, v2_text, reverse["fresh-wav"]),
            "v3": analyze(v3, v3_text, reverse["v3-wav"]),
            "v4": analyze(v4, v4_text, reverse["v4-wav"]),
            "v5": analyze(v5, v5_text, reverse["v5-wav"]),
            "v6": analyze(v6, v6_text, reverse["v6-wav"]),
            "v7": analyze(v7, v7_text, reverse["v7-wav"]),
            "v8": analyze(extra, extra_text, reverse["v8-wav"]),
        },
        "unseen_text": extra_text["summary"],
        "unseen_wav": extra["summary"],
        "regression": regression["summary"],
        "reverse_engine": {k: v["engine"] for k, v in reverse.items()},
        "reverse": {k: v["summary"] for k, v in reverse.items()},
        "previous_packaged_voice": brief["summary"],
        "mac_checks": installed,
        "socket_sampling": read(LOG / "sockets.json"),
        "gui": gui,
        "automated": automated,
        "environment": installed["environment"],
        "reports": {f.name: sha(f) for f in sorted(LOG.glob("*.json"))},
    }
    write_json(OUT / "results.json", out)
    for name in (
        "text",
        "regression",
        "final",
        "unseen-text",
        "unseen-wav",
        "interactive",
        "reverse-final",
        "reverse-unseen-wav",
        "fresh-text",
        "fresh-wav",
        "reverse-fresh-wav",
        "espeak-fresh-manifest",
        "v3-text",
        "v3-wav",
        "reverse-v3-wav",
        "espeak-fresh-v3-manifest",
        "v4-text",
        "v5-text",
        "v6-text",
        "v7-text",
        "v8-text",
        "v4-wav",
        "v5-wav",
        "v6-wav",
        "v7-wav",
        "v8-wav",
        "reverse-v4-wav",
        "reverse-v5-wav",
        "reverse-v6-wav",
        "reverse-v7-wav",
        "reverse-v8-wav",
        "espeak-fresh-v4-manifest",
        "espeak-fresh-v5-manifest",
        "espeak-fresh-v6-manifest",
        "espeak-fresh-v7-manifest",
        "espeak-fresh-v8-manifest",
        "direct-app",
        "automated",
        "legal-subpoints",
        "legal-replay-027",
        "NEURAL-CONTROL",
        "alternate",
        "city-probe",
        "installed-mac",
        "archives",
        "gui",
        "sockets",
        "network-deny-027",
        "network-control-027",
        "negative-027",
        "data-027-semantic",
        "data-027-standalone",
        "data-027-identity",
        "control-keywords-final",
        "asr-comparison",
        "asr-paired-025",
        "fleurs-027",
        "quiet-027",
        "espeak-unseen-manifest",
    ):
        if name == "quiet-027" and not quiet:
            continue
        if name == "fleurs-027" and not human_read_speech:
            continue
        if name == "alternate" and not alternate:
            continue
        path = LOG / (name + ".json")
        if path.exists():
            dest = OUT / "reports" / path.name
            dest.parent.mkdir(exist_ok=True)
            shutil.copyfile(path, dest)
    for name in automated["logs"]:
        shutil.copyfile(LOG / name, OUT / "reports" / name)
    for name in ("INTERACTIVE.md", "final-extract-025.log", "DATA-REHEARSAL-027.md", "final-extract-027.log"):
        if (LOG / name).is_file():
            shutil.copyfile(LOG / name, OUT / "reports" / name)
    document(out, voice, extra, interactive)
    print(kiosk)


def document(out, voice, extra, interactive):
    archives = out["archives"]
    voices = read(BUILD / "external-v8/manifest.json")["voices"]
    speaker_names = " и ".join(voices[lang]["id"] for lang in LANGS)
    lines = [
        f"# Samgai 0.2.7 · протокол проверки от {out['date']}",
        "",
        "**Эксплуатация заблокирована.** Есть подтверждённые дефекты распознавания, неподтверждённые условия автономности и открытые испытания с людьми. Рабочая база не публиковалась. ZIP предназначены для внутренних испытаний.",
        "",
        "[Результаты по каждому сценарию](results.json) · [сценарии WAV](reports/final.json) · [интерактивный протокол](reports/interactive.json) · [регрессия v7](reports/v7-wav.json) · [независимые входы v8](reports/v8-wav.json) · [проверка установки](reports/installed-mac.json).",
        "",
        "[Послушать входные записи и ответы](samples/review/index.html). Доступны все 318 речевых шагов основной и восьмой серий, в том числе неудачные. Для каждого шага показаны обе расшифровки, действие и найденный источник. Оценки людей не собирались.",
        "",
        "## Состав испытанной поставки",
        "",
    ]
    for f, a in archives.items():
        lines.extend(
            [
                f"- {f} — {a['bytes']} байт, {a['files']} файлов. SHA-256 `{a['sha256']}`."
            ]
        )
    if out.get("human_read_speech"):
        lines += [
            "",
            "## Распознавание записей людей отдельно от приёмки",
            "",
            "[Google FLEURS](https://huggingface.co/datasets/google/fleurs), Conneau и соавторы, 2022. [Измерения](reports/fleurs-027.json) на 48 парах из dev. В каждой паре один и тот же текст на двух языках. Сравниваются записи чтения, без диалога и аудиоустройств. Отбор увеличивает долю чисел. Материал не характеризует качество ответов на участке.",
            "",
            "| Язык | Движок | Правки / слова | WER | Целые фразы | Все цифры | Пустые | Медиана / p95, с |",
            "|---|---|---:|---:|---:|---:|---:|---:|",
        ]
        for lang in LANGS:
            for name, m in out["human_read_speech"]["results"][lang].items():
                lines.append(md_table([
                    lang.upper(), f"{name} ({m['version']})", f"{m['edits']}/{m['words']}", f"{m['wer']:.2%}",
                    f"{m['exact']}/{m['n']}", f"{m['digit_match']}/{m['digits']}",
                    m["empty"], f"{m['median_s']:.3f} / {m['p95_s']:.3f}",
                ]))
        lines += [
            "",
            "В 0.2.7 через голосовой процесс установленной macOS-сборки запускался только giga-vosk. Его оценки относятся к совместному выбору движков. Счётчики фактических веток для каждого фрагмента находятся в поле routes. Для сравнения взяты сохранённые измерения малых Vosk из поставки 0.2.6 и внешнего большого Vosk для казахского из исходного процесса 0.2.6. В отчёте указаны контрольные суммы обоих выпусков и весов. Для цифр требуется совпадение всей последовательности после нормализации. Время ASR рассчитано по последним 47 записям. Нагрузка различалась. Порядок повторения приведён в `experiments/fleurs-027` исходного архива.",
            "",
            "## Контрольные наборы и прослеживаемость",
        ]
    lines += [
        "",
        f"Хеш 100 пар `{out['suite_sha256']}`. Хеш независимых 16 пар `{out['unseen_sha256']}`. [Манифесты и идентичность](reports/archives.json) проверены после полного извлечения. Совпадают рабочие веса и конфигурации обеих ОС, {archives[MAC]['shared_files']} общих файлов. Нативные исполняемые модули различаются. Хеш исходного архива и документов находится в SHA256SUMS.",
        "",
        "## Сводка разных уровней автоматических испытаний",
        "",
        "Это раздельные испытания компонентов версии 0.2.7. На Mac в 84 случаях диалог, поиск, Qwen и речевой процесс запущены из распакованного приложения. Внешний сценарий подавал входы, управлял звуковыми файлами и проверял ответы. Условия границ дат, конфликта редакций и отсутствия рабочих данных воспроизводились на изолированных учебных базах. Ещё 13 случаев проверены на контроллере из исходников с виртуальными устройствами. Только три системных случая выполнены целиком самопроверкой установленного пакета. Сценарии не проходились целиком через окно.",
        "",
        "| Платформа и язык | PASS | FAIL | BLOCKED | NOT_RUN |",
        "|---|---:|---:|---:|---:|",
    ]
    for platform, loops in out["acceptance"].items():
        for lang, s in loops.items():
            lines.append(
                md_table(
                    [
                        ("macOS, все уровни" if platform == MAC else "Windows")
                        + " "
                        + lang.upper(),
                        *[s[k] for k in STATES],
                    ]
                )
            )
    for lang, s in out["installed_only"][MAC].items():
        lines.append(
            md_table(
                ["Только самопроверка macOS " + lang.upper(), *[s[k] for k in STATES]]
            )
        )
    lines += [
        "",
        "Счёт относится к автоматической части. Для 84 речевых случаев результат с правильным ответом, но без подтверждения всех фрагментов обратным ASR отнесён к BLOCKED до прослушивания. Несовпадение может быть вызвано любым из двух движков. В 13 интерактивных случаях проверялся виртуальный поток sounddevice с реальной обработкой PCM. В S091 учитывалось отсутствие независимого наблюдения всех сетевых попыток. Удаление голосов S097 проверялось отдельно для RU и KK. S098 относится к одному общему двуязычному индексу. Прохождение автоматической части никогда не заменяет проверку людей. Внешние уровни для обеих ОС остаются BLOCKED.",
        "",
        "### Раздельные уровни до требования контрольного прослушивания",
        "",
        "| Набор | Язык | PASS | FAIL | BLOCKED | NOT_RUN |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for key, name in (
        ("text", "Текст с Qwen и поиском, 100"),
        ("wav", "Входной PCM → ответ WAV, 100"),
        ("interactive", "Виртуальные потоки, 13"),
        ("regression", "Повторная проверка, 16"),
        (
            "previous_holdout_text",
            "Регрессия на прежней независимой выборке, текст, 16",
        ),
        ("previous_holdout_wav", "Регрессия на прежней независимой выборке, WAV, 16"),
        ("v7_text", "Регрессия v7, текст, 16"),
        ("v7_wav", "Регрессия v7, WAV, 16"),
        ("v6_text", "Шестая серия, текст, 16"),
        ("v6_wav", "Шестая серия, WAV, 16"),
        ("v5_text", "Пятая серия, текст, 16"),
        ("v5_wav", "Пятая серия, WAV, 16"),
        ("v4_text", "Четвёртая серия, текст, 16"),
        ("v4_wav", "Четвёртая серия, WAV, 16"),
        ("v3_text", "Третья серия, текст, 16"),
        ("v3_wav", "Третья серия, WAV, 16"),
        ("v2_text", "Повтор после разбора ошибок второй серии, текст, 16"),
        ("v2_wav", "Вторая серия, WAV, 16"),
        ("unseen_text", "Новые формулировки, текст, 16"),
        ("unseen_wav", "Новые формулировки и голоса, 16"),
    ):
        for lang in LANGS:
            s = out[key][lang]
            lines.append(md_table([name, lang.upper(), *[s[k] for k in STATES]]))
    lines += [
        "",
        f"В текстовом и WAV-прогонах 16 случаев со специальными условиями проверяются отдельно. «Новые формулировки» — замороженный до окончательного испытания набор. В этой серии голоса eSpeak NG {speaker_names} с заданными скоростью и высотой впервые поданы на вход. В прежней серии были другие варианты eSpeak NG. Они отличаются от нейронных голосов Piper, но делят с ними фонемизатор. Все входы синтетические. В основной серии использованы Denis и ISSAI. Живых записей и оценок носителей нет.",
        "",
        "| Набор | Язык | Действие | Источник | Неверные с источником | Лишние отказы | Ошибки номеров | Ошибки фамилий |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    if out["alternate"]:
        lines[-2:-2] = [
            "Для независимой оценки влияния синтеза на тех же 16 вопросах v2 произведён [вспомогательный прогон](reports/alternate.json) через ASR, диалог, поиск и синтез без обратной проверки. У Denis изменён темп (−1), у ISSAI выбран диктор 5. Модели синтеза те же, что в основном тесте. Результаты не заменяют испытания с независимыми голосами.",
            "",
            *[
                f"- {lang.upper()} — пройдено {out['alternate'][lang]['PASS']}/16 против {out['v2_wav'][lang]['PASS']}/16 на eSpeak NG."
                for lang in LANGS
            ],
            "",
        ]
    for key, name in (("wav", "Основной"), ("v7_wav", "Регрессия v7"), ("unseen_wav", "Новый v8")):
        for lang in LANGS:
            m = out[key][lang]

            def ratio(a, b):
                return f"{a}/{b}" if b else "нет примеров"

            lines.append(
                md_table(
                    [
                        name,
                        lang.upper(),
                        ratio(m["understood"], m["attempts"]),
                        ratio(m["source_correct"], m["source_required"]),
                        ratio(m["confident_text_wrong"], m["sourced_responses"]),
                        ratio(m["unjustified_refusal"], m["attempts"]),
                        *[
                            ratio(m["asr_" + k]["errors"], m["asr_" + k]["n"])
                            for k in ("number", "surname")
                        ],
                    ]
                )
            )
    lines += [
        "",
        "Счётчики по репликам включают уточнения. Действие оценивается по ожидаемой ветке. Ошибка с источником учитывается консервативно при любом несоответствии в реплике со ссылкой, включая ошибки ASR. Доля отказов рассчитана от числа попыток. Здесь и в results.json для правильного источника требуется фактическое наличие ссылки. Начиная с версии 0.2.2 переспросы без источника исключены из числа правильных ссылок также в исходном журнале. Дополнительно в предварительных пробах версии 0.2 фамилии целиком совпали у RU в 3/7 и у KK в 1/7 фраз. Номера распознаны 2/2 и 2/2, города 0/2 и 0/2. Ошибка во входном имени не доказывает ошибку диктора в ответе. Проверка исходных фонем 15/15 на язык не заменяет прослушивания.",
        "",
        "### Ошибки распознавания и текста",
        "",
        "| Серия | Язык | Правки / слова | Точные реплики | Переспрос номера | Текст верен, голос нет | Оба ошибочны |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for k, name in (
        ("main", "Основная"),
        ("prior", "Повтор v1"),
        ("v2", "Повтор v2"),
        ("v3", "Повтор v3"),
        ("v4", "Повтор v4"),
        ("v5", "Повтор v5"),
        ("v6", "Повтор v6"),
        ("v7", "Повтор v7"),
        ("v8", "Новые формулировки v8"),
    ):
        for lang in LANGS:
            r = out["paired"][k][lang]
            lines.append(
                md_table(
                    [
                        name,
                        lang.upper(),
                        ratio(r["edits"], r["words"]),
                        ratio(r["verbatim"], r["utterances"]),
                        r["uncertain_number"],
                        r["text_pass_voice_fail"],
                        r["text_and_voice_fail"],
                    ]
                )
            )
    lines += [
        "",
        "Расстояние Левенштейна считается по словам после нормализации числительных и знаков препинания. Пустая расшифровка при переспросе считается пропуском всех слов. Последние два столбца считают сценарии. Ошибка в голосовом тракте при верном тексте может возникнуть на входе, в продолжении диалога или в синтезе. Список ответов с источником, требующих проверки, приведён в results.json → paired → sourced_alerts.",
        "",
        "### Обратное распознавание",
        "",
    ]
    for key, name in (
        ("final", "Основной"),
        ("unseen-wav", "Регрессия"),
        ("fresh-wav", "Регрессия v2"),
        ("v3-wav", "Регрессия v3"),
        ("v4-wav", "Регрессия v4"),
        ("v5-wav", "Регрессия v5"),
        ("v6-wav", "Регрессия v6"),
        ("v7-wav", "Регрессия v7"),
        ("v8-wav", "Новый v8"),
    ):
        for lang, r in out["reverse"][key].items():
            lines.append(
                f"- {name}, {lang.upper()} ({out['reverse_engine'][key]}) — подтверждено {r['PASS']}, расхождений {r['FAIL']}, заблокировано {r['BLOCKED']}."
            )
    lines += [
        "",
        "Для обратного распознавания язык задаётся явно по выбранному голосу. Этот режим не определяет язык самостоятельно. Когда положительные контрольные факты не заданы, несовпадение нормализованных слов требует ручной проверки. Транскрипция получена из выходных WAV. На этом контроле возможны пропуски и ложные тревоги, особенно в казахской речи. Проверка не даёт гарантии правильного произношения.",
        "",
        "## Ошибки, которые можно воспроизвести",
        "",
    ]
    for label, record in (
        ("Основной", voice),
        ("Новые формулировки", extra),
        ("Новые формулировки текстом", read(BUILD / "v8-text.json")),
        ("Регрессия v7", read(BUILD / "v7-wav.json")),
        ("Регрессия v6", read(BUILD / "v6-wav.json")),
        ("Регрессия v5", read(BUILD / "v5-wav.json")),
        ("Сложные ссылки и уточнения v4", read(BUILD / "v4-wav.json")),
    ):
        for lang in LANGS:
            rows = record["results"][lang]
            failed = [r["id"] for r in rows if r["status"] == "FAIL"]
            lines += [
                "",
                f"**{label} · {lang.upper()}** — {', '.join(failed) or 'ошибок в протоколе нет'}.",
                "",
            ]
            examples = [(r, s) for r in rows for s in r["steps"] if s["errors"]]
            examples.sort(key=lambda t: not t[1].get("source"))
            for r, s in examples[:4]:
                lines.append(
                    f"- {r['id']} «{s['input']}» → «{s.get('transcript') or 'неуверенно'}», действие {s.get('action', '—')}, отклонения {', '.join(s['errors'])}."
                )
    for lang in LANGS:
        for r in interactive["results"][lang]:
            if r["status"] != "PASS":
                lines.append(f"- {r['id']} {lang.upper()} — {', '.join(r['errors'])}.")
    if quiet := out.get("quiet_benchmark"):
        lines += [
            "",
            "## Прогретый сеанс без других тестовых очередей Samgai",
            "",
            "[Измерения](reports/quiet-027.json) с установленным процессом и синтетическими входами. Одна разминка на языке, затем по восемь вопросов. Отсчёт от наличия входного PCM до первого непустого блока ответа перед воспроизведением. Учтены повторы и отказы. Поиск и LLM входят во время диалога. Ожидание конца фразы, устройства и время до слышимого звука не измерены.",
            "",
            "| Язык | Этап | N | Медиана, мс | p95, мс |",
            "|---|---|---:|---:|---:|",
        ]
        for lang in LANGS:
            for name, label in (("asr_ms", "ASR"), ("llm_ms", "LLM"), ("search_ms", "Поиск"),
                                ("dialogue_ms", "Диалог"), ("tts_first_pcm_ms", "Первый блок TTS"),
                                ("pcm_to_first_pcm_ms", "Весь путь до первого блока")):
                m = quiet["summary"][lang][name]
                lines.append(md_table([lang.upper(),label,m["warm_n"],m["p50"],m["p95"]]))
        lines.append("")
        for lang in LANGS:
            entry = quiet["summary"][lang]
            lines.append(f"- {lang.upper()} — из 8 ответов содержательные проверки прошли {entry['checks_passed_n']}, переспросов {entry['retry_n']}.")
        peak = quiet["memory"].get("peak_summed_rss_bytes")
        if peak:
            lines.append(f"- Пик суммы RSS при наблюдении за процессами — {peak / 2**20:.1f} МиБ. Общие страницы могут быть посчитаны несколько раз.")
    lines += [
        "",
        "## Профиль производительности",
        "",
        f"{out['environment']['cpu']}, {out['environment']['memory_gib']} ГиБ, {out['environment']['os']}, CPU. Одновременная нагрузка от других тестов менялась. Прогрев исключает первое положительное измерение на язык. Время поиска включено в диалог. p95 приведён по наблюдаемым значениям без сглаживания.",
        "",
        "| Язык | Этап | N | Медиана, мс | p95, мс |",
        "|---|---|---:|---:|---:|",
    ]
    for lang in LANGS:
        for key, label in (
            ("asr_ms", "ASR"),
            ("search_ms", "Поиск"),
            ("llm_ms", "Qwen"),
            ("dialogue_ms", "Весь диалог"),
            ("tts_file_ms", "Синтез в WAV"),
        ):
            m = out["wav"][lang]["timing_ms"][key]
            lines.append(
                md_table([lang.upper(), label, m["warm_n"], m["p50"], m["p95"]])
            )
    lines += [""]
    for t in out["mac_checks"]["tests"]:
        if t["test"] in ("first", "restart"):
            lines.append(
                f"- {t['test']} — индекс за {t['start_to_index_s']} с после входа в самопроверку, полная проверка {t['elapsed_s']} с. Пик RSS родителя {t['peak_rss_bytes']} байт, наибольший дочерний процесс {t['largest_child_rss_bytes']} байт. Пики не суммируются."
            )
    lines += [
        "",
        "До первого содержательного звука в физических наушниках время не измерено. Время подготовки файла и отметка готовности индекса не измеряют задержку воспроизведения или холодное открытие окна. На Windows измерений нет.",
        "",
        "## Проверка поставки и продолжение",
        "",
        *(ROOT / "docs/TESTING.md")
        .read_text()
        .replace("(../evidence/", "(reports/")
        .replace("(../data/", "(data/")
        .splitlines(),
        "",
        "## Требования задания",
        "",
        "| Раздел | Что проверяется | Итог | Основание |",
        "|---|---|---|---|",
    ]
    lines.extend(md_table(r) for r in out["sections"])
    lines += [
        "",
        "[Точные статусы, хеши и русские и казахские результаты](results.json). Архивы разрешены только для внутренней проверки. Выдача на участок заблокирована.",
    ]
    (OUT / "VERIFICATION.md").write_text("\n".join(lines) + "\n", encoding="utf8")


if __name__ == "__main__":
    start()
