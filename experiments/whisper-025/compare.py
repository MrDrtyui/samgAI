"""Compare the two installed ASR options on matched, synthetic 0.2.5 inputs."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from acceptance import load_cases, stats
from engine import normalize
from scripts.case_metrics import word_distance


def require(ok, label):
    if not ok:
        raise ValueError(label)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inspect(path, asr, audio=None):
    doc = json.loads(path.read_bytes())
    suite, cases = load_cases(fresh_v6=True)
    require(doc["sha256"] == suite and doc["fresh_v6"], "suite")
    require(doc["level"] == "wav" and doc["origin"] == "synthetic", "input")
    require(doc["llm"] and doc["quick"] and doc["asr"] == asr, "engines")
    report = {}
    for lang in ("ru", "kk"):
        rows = doc["results"][lang]
        require(stats(rows) == doc["summary"][lang], "incomplete results")
        metrics = report[lang] = dict(doc["summary"][lang])
        metrics.update(words=0, edits=0, exact=0, retry=0, unexpected_numbers=0)
        for case, row in zip(cases, rows, strict=True):
            require(case["id"] == row["id"] and not row.get("reason"), case["id"])
            require(row["status"] in ("PASS", "FAIL"), case["id"])
            turns = zip(case[lang], row["steps"], strict=True)
            for i, (ref, turn) in enumerate(turns, 1):
                rel = Path(lang, f"{case['id']}-{i}.wav")
                require(turn["input"] == ref["input"], rel)
                require(turn["expected"] == ref["actions"], rel)
                require(turn["sources"] == ref["sources"], rel)
                wav = ROOT / "evidence/external-v6" / rel
                require(digest(wav) == turn["input_sha256"], rel)
                require(turn["output_sha256"] and turn["tts_chunk_frames"], rel)
                if audio is not None:
                    require(digest(audio / rel) == turn["output_sha256"], rel)
                language = ref.get("input_lang", ref["voice"])
                words = normalize(ref["input"], language).split()
                prediction = normalize(turn["transcript"], language).split()
                metrics["words"] += len(words)
                metrics["edits"] += word_distance(words, prediction)
                metrics["exact"] += words == prediction
                metrics["retry"] += turn["action"] == "retry"
                metrics["unexpected_numbers"] += bool(
                    not turn["expected_entities"]["number"]
                    and turn["actual_entities"]["number"]
                )
        require(metrics["attempts"] == 25 and metrics["llm_calls"] > 0, lang)
    binding = {k: v for k, v in doc.items() if k not in ("results", "summary", "asr")}
    return binding, {"protocol_sha256": digest(path), "languages": report}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--trial", type=Path, default=HERE / "whisper.json")
    parser.add_argument("--trial-audio", type=Path)
    parser.add_argument("--baseline-audio", type=Path)
    args = parser.parse_args()
    folder = ROOT / "evidence/baseline-025"
    if not folder.is_dir():
        folder = ROOT / "evidence"
    base = folder / "v6-wav.json"
    a, vosk = inspect(base, "vosk", args.baseline_audio)
    b, whisper = inspect(args.trial, "faster-whisper-small", args.trial_audio)
    require(a == b, "mismatched inputs, code or assets")
    archive = json.loads((folder / "archives.json").read_bytes())[
        "Samgai-macOS-arm64.zip"
    ]
    for name, key in (
        ("demo.sqlite", "demo_sha256"),
        ("engine", "runtime_sha256"),
        ("manifest", "manifest_sha256"),
    ):
        require(archive[key] == a["files"][f"installed/{name}"], name)
    comparison = {
        "suite_sha256": a["sha256"],
        "archive_sha256": archive["sha256"],
        "origin": a["origin"],
        "output_audio_sha256_verified": {
            "vosk": args.baseline_audio is not None,
            "faster-whisper-small": args.trial_audio is not None,
        },
        "reverse": False,
        "vosk": vosk,
        "faster-whisper-small": whisper,
    }
    print(json.dumps(comparison, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
