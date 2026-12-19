"""Replay the threshold experiment without changing the measured main Vosk decisions."""

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from experiments.echo_eval import (
    BASELINE,
    EVIDENCE,
    MAX_FRAMES,
    SEED,
    Detector,
    N,
    load,
    mix,
    sha,
    trials,
)
from experiments.echo_guard import LIMIT, MIN_LOST_FRAMES, StopRecovery


def recover(detector, mic, reference, fixed=False):
    guard = StopRecovery(detector)
    found = []
    for i, frame in enumerate(mic.reshape(-1, N)):
        item = guard.feed(frame, reference if fixed else reference[: (i + 1) * N])
        if item:
            found.append({**item, "frame": i})
    guard.reset()
    return found


def repeated_controller(lang, detector):
    directory = BASELINE / "interactive-barge.audio" / lang
    data = json.loads((BASELINE / "interactive-barge.json").read_bytes())
    step = data["results"][lang][0]
    assert step["id"] == "S079" and step["barge_sent"]
    cue = next(
        r
        for r in step["output"]
        if r.get("status") == "Читаю"
        and len(r.get("text", "").split()) >= 4
        and r["planned_frames"] > 9 * N
    )
    question = next(r for r in step["inputs"] if r["file"] == "S079-in-2.wav")
    stop = load(directory, question)
    ref = load(directory, cue)[: 9 * N]
    background = np.zeros(MAX_FRAMES * N, dtype="float32")
    background[: 12 * N] = np.tile(ref[-4 * N :] * 0.45, 3)
    combined = background.copy()
    combined[16 * N : 16 * N + len(stop)] = stop
    original = bool(step["detections"] or len(step["heard"]) > 1)
    candidates = recover(detector, combined, ref, True)
    return {
        "input": question["file"],
        "output_reference": cue["file"],
        "actual_status": step["status"],
        "actual_primary_captured": original,
        "actual_barge_sent": step["barge_sent"],
        "command": question["input"],
        "offline_candidates": candidates,
        "gate_rejected_only": not original and bool(candidates),
        "no_recognized_command": bool(candidates),
        "background_only": recover(detector, background, ref, True),
    }


def established(lang, detector, prior):
    rows = []
    for (item, mic, _, ref), measured in zip(trials(lang), prior["rows"], strict=True):
        if (
            item["mic_sha256"] != measured["mic_sha256"]
            or item["reference_sha256"] != measured["reference_sha256"]
        ):
            raise ValueError("not the original input")
        main = measured["current"]
        candidates = recover(detector, mic, ref)
        picked = main["triggered"]
        rows.append(
            {
                **item,
                "primary": picked,
                "primary_captured": bool(main["captures"]),
                "proposals": candidates,
                "gate_rejected_only": picked
                or (not main["captures"] and bool(candidates)),
                "no_recognized_command": picked or bool(candidates),
            }
        )
    summary = {}
    for group in ("stop", "early", "other_positive", "echo_only", "negative"):
        subset = [r for r in rows if r["group"] == group]
        summary[group] = {
            "n": len(subset),
            **{
                k: sum(r[k] for r in subset)
                for k in ["primary", "gate_rejected_only", "no_recognized_command"]
            },
        }
    return {"summary": summary, "rows": rows}, ref


def additional(lang, detector, reference, controls):
    rows = []
    rng = np.random.default_rng(SEED + 1)
    for q in controls["inputs"]:
        if q["lang"] != lang:
            continue
        clip = load(EVIDENCE / "echo-controls", q)
        for mode, ratio in [("dry", None), ("103", 0), ("room", 6)]:
            mic, _ = mix(reference, clip, mode, ratio, rng)
            found = recover(detector, mic, reference)
            rows.append(
                {
                    "text": q["text"],
                    "source": q["input_wav"],
                    "profile": mode,
                    "ratio": ratio,
                    "positive": q["expected_stop"],
                    "proposals": found,
                }
            )
    summary = {}
    for key, positive in [("stop", True), ("negative", False)]:
        cases = [r for r in rows if r["positive"] == positive]
        summary[key] = {
            "n": len(cases),
            "proposed": sum(bool(r["proposals"]) for r in cases),
        }
    return {"summary": summary, "rows": rows}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    controls = json.loads((EVIDENCE / "echo-controls.json").read_bytes())
    baseline = json.loads((EVIDENCE / "echo-vosk.json").read_bytes())
    if controls["guard_sha256"] != sha(ROOT / "experiments/echo_guard.py"):
        raise ValueError("thresholds changed after recording")
    assert baseline["metadata"]["fallback"]
    detector = Detector(ROOT / "models/activation/templates.npz")
    report = {
        "metadata": {
            "physical": "NOT_RUN",
            "controller": "offline comparison only",
            "threshold": LIMIT,
            "minimum_rejected_voiced_frames": MIN_LOST_FRAMES,
            "extra_vosk_calls": 0,
            "sha256": {
                p.relative_to(ROOT).as_posix(): sha(p)
                for p in [
                    Path(__file__).resolve(),
                    ROOT / "experiments/echo_guard.py",
                    ROOT / "experiments/echo.py",
                    ROOT / "experiments/echo_eval.py",
                    EVIDENCE / "echo-vosk.json",
                    EVIDENCE / "echo-controls.json",
                    BASELINE / "interactive-barge.json",
                ]
            },
        },
        "languages": {},
    }
    for lang in ("ru", "kk"):
        old, reference = established(lang, detector, baseline["languages"][lang])
        barge = repeated_controller(lang, detector)
        extra = additional(lang, detector, reference, controls)
        report["languages"][lang] = {
            "development": old,
            "S079": barge,
            "additional": extra,
        }
        print(lang, old["summary"], barge, extra["summary"], flush=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )


if __name__ == "__main__":
    main()
