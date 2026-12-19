"""Compare the existing echo gate to experimental cancellation. Synthetic inputs only."""

import argparse
import hashlib
import json
import math
import statistics
import sys
import time
from collections import deque
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import speech
from experiments.echo import EchoCanceller
from voice_activation import Detector

EVIDENCE = ROOT / "evidence"
BASELINE = EVIDENCE / "baseline-02"
RATE = speech.SAMPLE_RATE
N = RATE // 20
SEED = 20261216
COMMANDS = {"Стоп", "Тоқта", "Самгау", "Самғау"}
INTERRUPT = {
    "стоп",
    "остановись",
    "пауза",
    "самгау",
    "самғау",
    "тоқта",
    "тоқтаңыз",
    "кідіріс",
}
MAX_FRAMES = 80


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def load(directory, row):
    p = directory / row.get("file", row.get("input_wav"))
    if sha(p) != row.get("sha256", row.get("input_sha256")):
        raise ValueError(p)
    return speech.load_wav(p)


def rms(x):
    return float(np.sqrt(np.mean(x * x)))


def delayed(ref, lag):
    return np.pad(ref, (round(lag * RATE / 1000), 0))[: len(ref)]


def propagation(ref, mode):
    if mode == "dry":
        return np.zeros_like(ref)
    if mode == "room":
        return (
            0.46 * delayed(ref, 85)
            + 0.17 * delayed(ref, 137)
            - 0.11 * delayed(ref, 193)
        )
    if mode == "drift":
        ids = np.arange(len(ref))
        return (
            0.4 * np.interp(ids - 0.083 * RATE - ids * 0.00016, ids, ref, left=0)
        ).astype("float32")
    if mode == "moved":
        first = 0.43 * delayed(ref, 38)
        second = 0.35 * delayed(ref, 125)
        first[22 * N :] = second[22 * N :]
        return first
    return 0.45 * delayed(ref, float(mode))


def mix(ref, clip, mode, ratio, rng, start=16):
    echo = propagation(ref, mode)
    near = np.zeros_like(ref)
    if clip is not None:
        segment = slice(start * N, start * N + len(clip))
        near[segment] = clip
        if mode != "dry":
            target = rms(clip) * 10 ** (-ratio / 20)
            echo *= target / max(0.001, rms(echo[segment]))
    noise = (
        rng.normal(0, 0.001, len(ref)).astype("float32")
        if mode in ("drift", "room", "moved")
        else np.zeros_like(ref)
    )
    # A single common attenuation prevents clipping and preserves near/echo ratio.
    mixture = echo + near + noise
    scale = min(1.0, 0.97 / max(0.001, float(np.max(abs(mixture)))))
    return mixture * scale, near * scale


def captures(data, detector, voice, lang):
    gate = speech.Gate(7, 80, 120)
    lead = deque(maxlen=5)
    chunks = []
    decisions = []
    for frame in data.reshape(-1, N):
        end = gate.add(rms(frame))
        (chunks if gate.last else lead).append(frame)
        if end:
            if gate.valid():
                utterance = np.concatenate([*lead, *chunks])
                label, score = detector.match(utterance, COMMANDS)
                item = {"label": label, "distance": float(score)}
                if not label and voice:
                    heard = voice.transcribe(utterance, lang)
                    item["asr"] = heard.engine
                    item["recognized"] = heard.text
                decisions.append(item)
            gate = speech.Gate(7, 80, 120)
            chunks.clear()
            lead.clear()
    return decisions


def assess(mic, target, ref, method, detector, voice, lang):
    cancel = EchoCanceller()
    result = []
    runtimes = []
    for t in range(0, len(ref), N):
        frame = mic[t : t + N]
        played = ref[: t + N]
        start = time.perf_counter_ns()
        if method == "subtract":
            clean = cancel.process(frame, played)
        elif method == "current":
            clean = np.zeros_like(frame) if speech.echo(frame, played) else frame
        else:
            raise ValueError(method)
        runtimes.append((time.perf_counter_ns() - start) / 1.0e6)
        result.append(clean)
    clean = np.concatenate(result)
    triggers = captures(clean, detector, voice, lang)
    match = any(
        speech.normalized(x["label"] or x.get("recognized", "")) in INTERRUPT
        for x in triggers
    )
    return {
        "triggered": match,
        "captures": triggers,
        "target_rmse": rms(clean - target),
        "detector_hit": any(x["label"] for x in triggers),
    }, runtimes


def trials(lang):
    data = json.loads((BASELINE / "interactive.json").read_bytes())
    trial = next(c for c in data["results"][lang] if c["id"] == "S079")
    folder = BASELINE / "interactive.audio" / lang
    stimulus = next(t for t in trial["inputs"] if t["file"] == "S079-in-2.wav")
    stop = load(folder, stimulus)
    outputs = [
        r
        for r in trial["output"]
        if r.get("status") == "Читаю" and r["outcome"] == "complete"
    ]
    ref = np.concatenate(
        [load(folder, r) for r in sorted(outputs, key=lambda r: -r["frames"])]
    )[: MAX_FRAMES * N]
    assert len(ref) == MAX_FRAMES * N
    rng = np.random.default_rng(SEED)

    def row(group, clip, text, mode, ratio, source, *, start=16):
        mic, target = mix(ref, clip, mode, ratio, rng, start)
        spec = {
            "group": group,
            "source": source,
            "text": text,
            "profile": mode,
            "signal_to_echo_db": ratio,
            "mic_sha256": hashlib.sha256(mic.tobytes()).hexdigest(),
            "start_frame": start,
            "reference_sha256": hashlib.sha256(ref.tobytes()).hexdigest(),
            "target_rms": rms(target),
        }
        return spec, mic, target, ref

    for mode in ("17", "50", "103", "175", "275", "room", "drift", "moved"):
        yield row("echo_only", None, "", mode, None, "")
        for ratio in (-12, -6, 0, 6, 12):
            yield row("stop", stop, stimulus["input"], mode, ratio, stimulus["file"])
    yield row("stop", stop, stimulus["input"], "dry", None, stimulus["file"])
    yield row("early", stop, stimulus["input"], "103", 0, stimulus["file"], start=1)
    for stem in ("activation-flow", "echo-negative"):
        examples = json.loads((EVIDENCE / (stem + ".json")).read_bytes())
        for item in examples:
            if item["lang"] != lang:
                continue
            assert item["origin"] == "synthetic"
            if item["text"] in ("Русский", "Қазақша"):
                continue
            group = "other_positive" if item["text"] in COMMANDS else "negative"
            clip = load(EVIDENCE / stem, item)
            for mode, ratio in (("dry", None), ("103", 0), ("room", 6)):
                yield row(group, clip, item["text"], mode, ratio, item["input_wav"])


def summarize(rows, timings):
    out = {}
    for method, t in timings.items():
        groups = {}
        for group in ("stop", "early", "other_positive", "echo_only", "negative"):
            subset = [r for r in rows if r["group"] == group]
            groups[group] = {
                "n": len(subset),
                "triggers": sum(r[method]["triggered"] for r in subset),
                "mfcc": sum(r[method]["detector_hit"] for r in subset),
                "opened": sum(bool(r[method]["captures"]) for r in subset),
                "median_error_rms": statistics.median(
                    r[method]["target_rmse"] for r in subset
                ),
            }
        out[method] = {
            "groups": groups,
            "timing_ms": {
                "n": len(t),
                "p50": statistics.median(t),
                "p95": sorted(t)[math.ceil(0.95 * len(t)) - 1],
            },
        }
    return out


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument(
        "--fallback",
        action="store_true",
        help="Also use the actual local Vosk fallback",
    )
    args = cli.parse_args()
    detector = Detector(ROOT / "models/activation/templates.npz")
    voice = speech.Voice(ROOT) if args.fallback else None
    if voice:
        voice.allowed = True
    meta = {
        "seed": SEED,
        "origin": "synthetic",
        "physical": "NOT_RUN",
        "changed_runtime": False,
        "fallback": args.fallback,
        "source_sha256": {
            p.relative_to(ROOT).as_posix(): sha(p)
            for p in [
                Path(__file__).resolve(),
                ROOT / "experiments/echo.py",
                ROOT / "speech.py",
                ROOT / "voice_activation.py",
                ROOT / "models/activation/templates.npz",
                BASELINE / "interactive.json",
                EVIDENCE / "activation-flow.json",
                EVIDENCE / "echo-negative.json",
            ]
        },
    }
    report = {"metadata": meta, "languages": {}}
    args.output.parent.mkdir(exist_ok=True, parents=True)
    try:
        for lang in ("ru", "kk"):
            timings = {"current": [], "subtract": []}
            rows = []
            for spec, mic, target, ref in trials(lang):
                for method in timings:
                    spec[method], cost = assess(
                        mic, target, ref, method, detector, voice, lang
                    )
                    timings[method] += cost
                rows.append(spec)
            summary = summarize(rows, timings)
            report["languages"][lang] = {"summary": summary, "rows": rows}
            print(lang, summary, flush=True)
            args.output.write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
            )
    finally:
        if voice:
            voice.close()


if __name__ == "__main__":
    main()
