"""Independent offline replay of S079. No production thresholds or weights are modified."""

import argparse
import hashlib
import json
import sys
from collections import deque
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import speech
from voice_activation import Detector

N = speech.SAMPLE_RATE // 20
SEED = 20261216
TOLERANCE = 32
METHODS = ("current", "high", "stable", "subtract")
LABELS = {"Стоп", "Тоқта", "Самгау", "Самғау"}


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def score(mic, reference):
    """Same normalization and 300 ms history as speech.echo, exposing lag and score."""
    if len(reference) < N or float(mic @ mic) < 1e-6:
        return 0.0, None
    x = reference[-N - 4800 :]
    cumulative = np.cumsum(np.r_[0.0, x.astype("float64") ** 2])
    local = cumulative[N:] - cumulative[:-N]
    corr = np.abs(np.correlate(x, mic, mode="valid")) / np.sqrt(
        float(mic @ mic) * np.maximum(local, 1e-7)
    )
    pos = int(np.argmax(corr))
    return float(corr[pos]), len(x) - N - pos


def subtract(frames, reference, cursors, peaks, stable):
    """Estimate gain from earlier high-coherence frames. No use of simulated coefficients."""
    gains = deque(maxlen=8)
    lag = None
    last = -100
    residual = []
    muted = []
    for i, (mic, cursor, (corr, candidate)) in enumerate(
        zip(frames, cursors, peaks, strict=True)
    ):
        if stable[i] and corr > 0.85:
            if lag is None or abs(lag - candidate) > TOLERANCE:
                gains.clear()
            lag = candidate
            ref = reference[cursor - lag - N : cursor - lag]
            gain = float(mic @ ref) / max(1.0e-7, float(ref @ ref))
            gains.append(gain)
            last = i
        if lag is not None and i - last <= 20:
            ref = reference[cursor - lag - N : cursor - lag]
            residual.append(mic - np.float32(np.median(gains)) * ref)
            muted.append(False)
        else:
            residual.append(mic)
            muted.append(corr > 0.60)
    return residual, muted


def evaluate(microphone, reference, cursors, expected, detector):
    frames = microphone.reshape(-1, N)
    peaks = [
        score(frame, reference[:cursor])
        for frame, cursor in zip(frames, cursors, strict=True)
    ]
    masks = {
        "current": [
            speech.echo(frame, reference[:cursor])
            for frame, cursor in zip(frames, cursors, strict=True)
        ],
        "high": [value > 0.60 for value, _ in peaks],
        "stable": [False] * len(peaks),
    }
    for i in range(1, len(peaks)):
        if (
            masks["high"][i - 1]
            and masks["high"][i]
            and abs(peaks[i][1] - peaks[i - 1][1]) <= TOLERANCE
        ):
            masks["stable"][i - 1] = masks["stable"][i] = True
    residual, masks["subtract"] = subtract(
        frames, reference, cursors, peaks, masks["stable"]
    )
    result = {}
    for name, mask in masks.items():
        gate = speech.Gate(7, 80, 120)
        lead = deque(maxlen=5)
        chunks = []
        captured = []
        for frame, blocked in zip(
            residual if name == "subtract" else frames, mask, strict=True
        ):
            sample = np.zeros_like(frame) if blocked else frame
            end = gate.add(float(np.sqrt(np.mean(sample * sample))))
            (chunks if gate.last else lead).append(sample)
            if end:
                if gate.valid():
                    samples = np.concatenate([*lead, *chunks])
                    label, dist = detector.match(samples, LABELS)
                    captured.append(
                        {"voiced": gate.count, "label": label, "distance": float(dist)}
                    )
                gate = speech.Gate(7, 80, 120)
                lead.clear()
                chunks.clear()
        detected = [r["label"] for r in captured if r["label"]]
        result[name] = {
            "gate_captures": len(captured),
            "captures": captured,
            "detected": detected,
            "target_match": detected == ([expected] if expected else []),
            "suppressed_frames": sum(mask),
        }
    return {
        "expected": expected,
        "mic_sha256": hashlib.sha256(microphone.astype("<f4").tobytes()).hexdigest(),
        "frame_peaks": [[round(v, 5), lag] for v, lag in peaks],
        "methods": result,
    }


def replay(entry, source, lang, detector):
    def load(item):
        file = source / item["file"]
        if sha(file) != item["sha256"]:
            raise ValueError(file)
        return speech.load_wav(file)

    stimulus = next(t for t in entry["inputs"] if t["file"] == "S079-in-2.wav")
    stop = load(stimulus)
    command = stimulus["input"]
    if command != ("Стоп" if lang == "ru" else "Тоқта"):
        raise ValueError(command)
    clips = [
        r
        for r in entry["output"]
        if r.get("status") == "Читаю" and len(r["text"].split()) >= 4
    ]
    if not clips:
        raise ValueError("No S079 playback to replay")
    interrupted = next(
        (r for r in clips if r.get("planned_frames", r["frames"]) > 9 * N), clips[0]
    )
    reference = load(interrupted)[: 9 * N]
    longest = max(clips, key=lambda item: item["frames"])
    running = load(longest)
    cases = {}
    count = 80
    silence = np.zeros(N * count, dtype="float32")
    voice = silence.copy()
    voice[16 * N : 16 * N + len(stop)] = stop
    # In S079 the virtual speaker held a fixed cursor until the user finished.
    # Reconstruct that waveform from the saved PCM16 output (rounding ±1 LSB).
    frozen = silence.copy()
    frozen[: 12 * N] = np.tile(reference[-4 * N :] * 0.45, 3)

    def add(name, echo, ref, cursors):
        for name_suffix, query in [("echo_only", silence), ("with_command", voice)]:
            mic = np.clip(echo + query, -1.0, 1.0)
            cases[name + "/" + name_suffix] = evaluate(
                mic, ref, cursors, command if query is voice else "", detector
            )

    add("frozen", frozen, reference, [len(reference)] * count)
    # Continuous playback with measured 50 ms microphone frames. Give all filters
    # only samples that could already have reached the microphone.
    signal = np.pad(running, (0, max(0, count * N - len(running))))[: count * N]
    cursors = [(i + 1) * N for i in range(count)]
    add("no_echo", silence, signal, cursors)
    for ms in (50, 100, 200):
        lag = ms * speech.SAMPLE_RATE // 1000
        echo = np.pad(0.45 * signal, (lag, 0))[: len(signal)]
        add("delay_" + str(ms) + "ms", echo, signal, cursors)
    # Second reflection plus deterministic broadband noise, separate from clean tests.
    random = np.random.default_rng(SEED)
    noise = random.normal(0, 0.001, len(signal)).astype("float32")
    multipath = (
        np.pad(0.35 * signal, (1600, 0))[: len(signal)]
        + np.pad(0.15 * signal, (2080, 0))[: len(signal)]
        + noise
    )
    add("multipath_noisy", multipath, signal, cursors)
    summary = {}
    for method in METHODS:
        echo_cases = [
            v["methods"][method] for k, v in cases.items() if k.endswith("/echo_only")
        ]
        command_cases = [
            v["methods"][method]
            for k, v in cases.items()
            if k.endswith("/with_command")
        ]
        summary[method] = {
            "commands": len(command_cases),
            "recognized": sum(r["target_match"] for r in command_cases),
            "background_trials": len(echo_cases),
            "background_triggered": sum(not r["target_match"] for r in echo_cases),
            "background_gate_opened": sum(r["gate_captures"] > 0 for r in echo_cases),
        }
    return {
        "actual_command_delivered_in_controller": entry.get("barge_sent", False),
        "files": {f["file"]: f["sha256"] for f in (stimulus, interrupted, longest)},
        "summary": summary,
        "cases": cases,
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("protocol", type=Path)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    src = json.loads(args.protocol.read_bytes())
    if (
        src["metadata"]["origin"] != "synthetic"
        or src["metadata"]["level"] != "virtual callback PCM"
    ):
        raise ValueError("controlled synthetic S079 required")
    templates = ROOT / "models/activation/templates.npz"
    detector = Detector(templates)
    report = {
        "experiment": "S079 synthetic PCM replay",
        "physical": "NOT_RUN",
        "runtime_changed": False,
        "seed": SEED,
        "sample_rate": speech.SAMPLE_RATE,
        "frame_ms": 50,
        "methods": {
            "current": "speech.echo, absolute peak >0.32",
            "high": "absolute peak >0.60",
            "stable": "adjacent peak >0.60, |lag delta| <=32 samples, one frame look-ahead",
            "subtract": "Use stable alignment with peak >0.85, subtract the aligned reference scaled by median observed gain of last 8 stable frames for up to 1 s. Otherwise use high.",
        },
        "notes": [
            "No Vosk fallback. A gate opening without a label still carries a false-trigger risk.",
            "Synthetic recordings and deterministic simulated echo. No user recordings.",
            "The frozen playback cursor has a changing apparent lag. Evaluate continuous playback separately.",
            "One frame look-ahead requires a 50 ms buffer.",
        ],
        "sha256": {
            p.name: sha(p)
            for p in [
                args.protocol,
                templates,
                ROOT / "speech.py",
                ROOT / "voice_activation.py",
                Path(__file__),
            ]
        },
        "languages": {},
    }
    for lang in ("ru", "kk"):
        entry = next(c for c in src["results"][lang] if c["id"] == "S079")
        out = replay(entry, args.protocol.with_suffix(".audio") / lang, lang, detector)
        report["languages"][lang] = out
        print(lang, out["summary"])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )


if __name__ == "__main__":
    main()
