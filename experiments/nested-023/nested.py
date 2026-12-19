"""ASR-only multi-number comparison. Fixed speed changes shared with asr_experiment.py."""

import argparse
import ctypes
import hashlib
import importlib.metadata
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(1, str(ROOT / "experiments"))
from number_agreement import Vosk, details, digest, normalized, np, run_whisper, speech

FIRST = "v4/kk/U313-1"
MODES = (("native", 1.0), ("slow", 0.90), ("fast", 1.10))
SOURCES = {
    "v4": ("v4-wav.json", "external-v4", "fresh-v4"),
    "final": ("final.json", "final-in", "acceptance-v1"),
    "v3": ("previous-022/v3-wav.json", "external-v3", "fresh-v3"),
    "v2": ("previous-022/fresh-wav.json", "external-v2", "fresh-v2"),
    "v1": ("previous-022/unseen-wav.json", "external", "unseen"),
    "alternate": ("previous-022/alternate.json", "alternate-voices", "fresh-v2"),
}


def restrict():
    if sys.platform == "darwin":
        lib = ctypes.CDLL(None)
        if lib.pthread_set_qos_class_self_np(0x11, 0) or lib.qos_class_self() != 0x11:
            raise RuntimeError("qos")
        return "QOS_CLASS_UTILITY"
    return os.nice(12)


def transformed(pcm, factor):
    if factor == 1:
        return pcm
    pos = np.arange(round(len(pcm) / factor)) * factor
    return np.interp(pos, np.arange(len(pcm)), pcm).astype("<f4")


def vosk_run(asr, lang, pcm, key, speed):
    signal = transformed(pcm, speed)
    t = time.monotonic()
    row = details(*asr.decode(signal, lang), lang, "vosk")
    row.update(
        speed=speed,
        pcm_sha256=hashlib.sha256(signal.tobytes()).hexdigest(),
        ms=round(1000 * (time.monotonic() - t), 2),
    )
    print(
        key,
        speed,
        row["numbers"],
        row["number_min"],
        row["raw"],
        row["recognition"]["uncertain_number"],
        row["ms"],
        flush=True,
    )
    return row


def save(path, d):
    stage = path.with_suffix(".partial")
    stage.write_text(
        json.dumps(
            d, ensure_ascii=False, indent=2, allow_nan=False, default=lambda x: x.item()
        )
        + "\n",
        "utf8",
    )
    stage.replace(path)


def check_one():
    priority = restrict()
    data = json.loads((ROOT / "build/v4-wav.json").read_bytes())
    source = next(c for c in data["results"]["kk"] if c["id"] == "U313")["steps"][0]
    path = ROOT / "build/external-v4/kk/U313-1.wav"
    sha = digest(path)
    if (
        sha != source["input_sha256"]
        or data["origin"] != "synthetic"
        or data["sha256"] != digest(ROOT / "tests/fresh-v4.json")
    ):
        raise ValueError("unexpected input")
    pcm = speech.load_wav(path)
    asr = Vosk(ROOT / "models")
    out = {"file_sha256": sha, "priority": priority, "rows": {}}
    for mode, speed in (
        *MODES,
        ("repeat1", 1.0),
        ("repeat2", 1.0),
        ("repeat3", 1.0),
        ("repeat4", 1.0),
    ):
        out["rows"][mode] = vosk_run(asr, "kk", pcm, FIRST, speed)
        save(HERE / "probe.json", out)


def inputs():
    selected = {}
    provenance = {}
    for label, (logpath, folder, stem) in SOURCES.items():
        report = ROOT / "build" / logpath
        raw = report.read_bytes()
        p = json.loads(raw)
        fixture = ROOT / "tests" / (stem + ".json")
        corpus = json.loads(fixture.read_bytes())
        if p["sha256"] != digest(fixture) or p["origin"] != "synthetic":
            raise ValueError("wrong source")
        provenance[label] = {
            "protocol": logpath,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "fixture_sha256": p["sha256"],
        }
        for lang in ("kk", "ru"):
            old = {r["id"]: r for r in p["results"][lang]}
            for c in corpus["cases"]:
                if c["layer"] != "speech":
                    continue
                for n, s in enumerate(c[lang], 1):
                    ref = normalized(s["input"], lang)
                    if len(ref["numbers"]) < 2 or not any(
                        x.startswith("law:") for x in s["sources"]
                    ):
                        continue
                    key = f"{label}/{lang}/{c['id']}-{n}"
                    row = old[c["id"]]["steps"][n - 1]
                    audio = (
                        ROOT
                        / "build"
                        / folder
                        / lang
                        / (c["id"] + "-" + str(n) + ".wav")
                    )
                    if (
                        row["input"] != s["input"]
                        or digest(audio) != row["input_sha256"]
                    ):
                        raise ValueError(key)
                    if label == "final":
                        speaker = {
                            "voice": row["input_tts"],
                            "speaker": row["input_speaker"],
                        }
                    else:
                        meta = json.loads(
                            (ROOT / "build" / folder / "manifest.json").read_bytes()
                        )
                        tag = meta["files"][lang + "/" + audio.name]
                        if (
                            tag["sha256"] != row["input_sha256"]
                            or meta["cases_sha256"] != p["sha256"]
                        ):
                            raise ValueError("manifest " + key)
                        speaker = tag if label == "alternate" else meta["voices"][lang]
                    selected[key] = {
                        "file": audio.relative_to(ROOT).as_posix(),
                        "sha256": row["input_sha256"],
                        "lang": lang,
                        "speaker": speaker,
                        "reference": ref,
                        "question": row["input"],
                        "target": s["sources"],
                        "prior": {
                            "transcript": row["transcript"],
                            "action": row["action"],
                            "source": row["source"],
                            "numbers": normalized(row["transcript"], lang)["numbers"],
                            "confidence": row["confidence"],
                            "uncertain": row["uncertain_number"],
                        },
                    }
    return selected, provenance


def cases_order(item):
    name, row = item
    return (
        name != FIRST,
        len(row["prior"]["numbers"]) < 2,
        name.split("/")[0] not in ("v4", "final"),
        len(row["reference"]["numbers"]) != 3,
        row["lang"] != "kk",
    )


def valid_multi(row):
    return bool(row["recognition"]["text"] and len(row["numbers"]) >= 2)


def run(args):
    priority = restrict()
    rows, src = inputs()
    print(len(rows), priority, os.getpid(), flush=True)
    paths = [
        ROOT / p
        for p in (
            "speech.py",
            "engine.py",
            "voice_worker.py",
            "voice_vosk.py",
            "experiments/number_agreement.py",
        )
    ]
    paths.extend(
        f
        for s in ("asr", "vosk-kk", "vosk-ru", "runner/vosk")
        for f in sorted((ROOT / "models" / s).rglob("*"))
        if f.is_file()
    )
    hashes = {p.relative_to(ROOT).as_posix(): digest(p) for p in paths}
    settings = {
        "priority": priority,
        "threads": 2,
        "device": "cpu",
        "compute_type": "int8",
        "worker_count": 1,
        "prompt": None,
        "hotwords": None,
        "faster_whisper": importlib.metadata.version("faster-whisper"),
        "ctranslate2": importlib.metadata.version("ctranslate2"),
    }
    out = {"files": hashes, "sources": src, "settings": settings, "rows": {}}
    dst = HERE / "nested.json"
    if args.resume:
        old = json.loads(dst.read_bytes())
        if old["files"] != hashes or old["settings"] != settings:
            raise ValueError("configuration changed")
        for key, r in old["rows"].items():
            if any(r.get(k) != v for k, v in rows[key].items()):
                raise ValueError("inputs changed")
        out["rows"] = old["rows"]
    probe = json.loads((HERE / "probe.json").read_bytes())
    if probe["file_sha256"] != rows[FIRST]["sha256"] or probe["priority"] != priority:
        raise ValueError("probe identity")
    if FIRST not in out["rows"]:
        out["rows"][FIRST] = dict(rows[FIRST], asr=probe["rows"])
    from faster_whisper import WhisperModel

    asr = Vosk(ROOT / "models")
    whisper = WhisperModel(
        str(ROOT / "models/asr"),
        device="cpu",
        compute_type="int8",
        local_files_only=True,
        cpu_threads=2,
        num_workers=1,
    )
    for key, row in sorted(rows.items(), key=cases_order):
        pcm = speech.load_wav(ROOT / row["file"])
        if not speech.speech_like(pcm):
            raise ValueError("speech")
        if key not in out["rows"]:
            out["rows"][key] = dict(row, asr={})
        asrs = out["rows"][key]["asr"]
        for mode, speed in MODES:
            if mode in asrs:
                continue
            if (
                mode != "native"
                and len(row["prior"]["numbers"]) < 2
                and not valid_multi(asrs["native"])
            ):
                continue
            asrs[mode] = vosk_run(asr, row["lang"], pcm, key, speed)
            save(dst, out)
        if len(row["prior"]["numbers"]) < 2 and not valid_multi(asrs["native"]):
            print(key, "no multi-reference before or after replay", flush=True)
            continue
        if "whisper" not in asrs:
            t = time.monotonic()
            w = run_whisper(whisper, pcm, row["lang"])
            w.update(
                ms=round(1000 * (time.monotonic() - t), 2),
                pcm_sha256=hashlib.sha256(pcm.tobytes()).hexdigest(),
            )
            asrs["whisper"] = w
            save(dst, out)
            print(
                key,
                "whisper",
                w["numbers"],
                w["raw"],
                w["number_min"],
                w["ms"],
                flush=True,
            )
    save(dst, out)


def compare(asrs):
    # No text, numbers or labels from the user fixture. No replacement of numbers.
    n = asrs["native"]
    base = valid_multi(n)
    speed_match = base and all(
        n["numbers"] == asrs[m]["numbers"] for m in ("slow", "fast")
    )
    speed_ok = speed_match and all(valid_multi(asrs[m]) for m in ("slow", "fast"))
    high = base and (n["number_min"] or 0) >= 0.90
    whisper_match = base and n["numbers"] == asrs["whisper"]["numbers"]
    whisper_ok = (
        whisper_match
        and asrs["whisper"]["segments_ok"]
        and valid_multi(asrs["whisper"])
    )
    return {
        "original": base,
        "number_90": high,
        "slow_only_raw": base and n["numbers"] == asrs["slow"]["numbers"],
        "fast_only_raw": base and n["numbers"] == asrs["fast"]["numbers"],
        "speed_raw": speed_match,
        "speed": speed_ok,
        "speed_number_90": speed_ok and high,
        "whisper_raw": whisper_match,
        "whisper": whisper_ok,
        "whisper_number_90": whisper_ok
        and (asrs["whisper"]["number_min"] or 0) >= 0.90,
        "speed_whisper": speed_ok and whisper_ok,
    }


def counts(records):
    # True/false = numeric transcription only. Prior source accuracy reported separately.
    return (
        {
            gate: {
                "correct_allowed": sum(
                    bool(r["accepted"][gate] and r["correct"]) for r in records
                ),
                "wrong_allowed": sum(
                    bool(r["accepted"][gate] and not r["correct"]) for r in records
                ),
                "correct_new_rejected": sum(
                    bool(
                        r["accepted"]["original"]
                        and r["correct"]
                        and not r["accepted"][gate]
                    )
                    for r in records
                ),
                "wrong_new_rejected": sum(
                    bool(
                        r["accepted"]["original"]
                        and not r["correct"]
                        and not r["accepted"][gate]
                    )
                    for r in records
                ),
            }
            for gate in records[0]["accepted"]
        }
        if records
        else {}
    )


def assess(out, keys):
    items = {}
    for key, r in out["rows"].items():
        asrs = r["asr"]
        base = asrs["native"]
        if (
            valid_multi(base) or len(r["prior"]["numbers"]) >= 2
        ) and "whisper" not in asrs:
            continue
        accepted = compare(asrs)
        items[key] = {
            "lang": r["lang"],
            "accepted": accepted,
            "correct": base["numbers"] == r["reference"]["numbers"],
            "target_numbers": r["reference"]["numbers"],
            "recognized": {k: v["numbers"] for k, v in asrs.items()},
            "prior_emitted": r["prior"]["action"] == "search_law",
            "prior_same_numbers": r["prior"]["numbers"] == base["numbers"],
            "prior_correct_numbers": r["prior"]["numbers"] == r["reference"]["numbers"],
            "components": [
                round(t["probability"], 6) for t in base["tokens"] if t["numbers"]
            ],
        }
    categories = {
        "all": list(items.values()),
        "kk": [row for row in items.values() if row["lang"] == "kk"],
        "ru": [row for row in items.values() if row["lang"] == "ru"],
        "subpoints": [r for r in items.values() if len(r["target_numbers"]) == 3],
        "two_levels": [r for r in items.values() if len(r["target_numbers"]) == 2],
        "reported_search_law_same_numbers": [
            r for r in items.values() if r["prior_emitted"] and r["prior_same_numbers"]
        ],
        "candidate_023": [
            r for k, r in items.items() if k.split("/")[0] in ("v4", "final")
        ],
    }
    return {
        "selected": len(keys),
        "processed": len(items),
        "complete": set(items) == set(keys),
        "items": items,
        "counts": {k: counts(v) for k, v in categories.items()},
    }


def score(require_complete):
    path = HERE / "nested.json"
    raw = path.read_bytes()
    out = json.loads(raw)
    inputs_now, provenance = inputs()
    probe = json.loads((HERE / "probe.json").read_bytes())
    if probe["file_sha256"] != inputs_now[FIRST]["sha256"] or any(
        out["rows"][FIRST]["asr"].get(k) != row for k, row in probe["rows"].items()
    ):
        raise ValueError("probe or initial recording changed")
    for key, row in out["rows"].items():
        if any(row[k] != v for k, v in inputs_now[key].items()):
            raise ValueError("changed input " + key)
        pcm = speech.load_wav(ROOT / row["file"])
        for name, rec in row["asr"].items():
            if rec.get("speed", 1.0) != dict(MODES).get(name, 1.0):
                raise ValueError("changed speed")
            words = [(w["token"], w["probability"]) for w in rec["tokens"]]
            decoded = details(
                rec["raw"], words, row["lang"], rec["recognition"]["engine"]
            )
            if any(rec[k] != v for k, v in decoded.items()):
                raise ValueError("changed confidence or filtering")
            if (
                hashlib.sha256(
                    transformed(pcm, rec.get("speed", 1)).tobytes()
                ).hexdigest()
                != rec["pcm_sha256"]
            ):
                raise ValueError("changed PCM")
    for file, sha in out["files"].items():
        if digest(ROOT / file) != sha:
            raise ValueError("changed runtime " + file)
    s = assess(out, inputs_now)
    if require_complete and not s["complete"]:
        raise ValueError("incomplete")
    s.update(
        log_sha256=hashlib.sha256(raw).hexdigest(),
        probe_sha256=digest(HERE / "probe.json"),
        script_sha256=digest(Path(__file__)),
        source_protocols=provenance,
    )
    save(HERE / "summary.json", s)
    print("complete", s["complete"], "scored", s["processed"], s["counts"]["all"])
    return s


def main():
    parser = argparse.ArgumentParser()
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument(
        "--probe",
        action="store_true",
        help="Repeat the incident at native speed and two fixed rate changes",
    )
    actions.add_argument(
        "--resume",
        action="store_true",
        help="Continue the same files and configuration",
    )
    actions.add_argument(
        "--score",
        action="store_true",
        help="Verify the complete saved log, no model calls",
    )
    actions.add_argument(
        "--partial", action="store_true", help="Summarize completed rows only"
    )
    args = parser.parse_args()
    if args.probe:
        check_one()
        return
    if not args.score and not args.partial:
        run(args)
    score(not args.partial)


if __name__ == "__main__":
    main()
