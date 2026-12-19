"""Aggregate identical synthetic inputs without averaging languages or mixing speaker IDs."""

import hashlib
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from voice_compare import wer

from engine import normalize


def main():
    matrix = {}
    evidence = ROOT / "evidence"
    for path in sorted([*evidence.glob("*-plain.json"), *evidence.glob("*-hint.json")]):
        report = json.loads(path.read_text("utf8"))
        summary = {}
        for code, sample in report["results"].items():
            rows = sample["rows"]
            metrics = []
            for i, row in enumerate(rows):
                wav = ROOT / "evidence/asr-inputs" / f"{code}-{i}.wav"
                if wav.is_file():
                    digest = hashlib.sha256(wav.read_bytes()).hexdigest()
                    if "input_sha256" in row and row["input_sha256"] != digest:
                        raise ValueError("input changed")
                    row["input_sha256"] = digest
                metrics.append(wer(normalize(row["prompt"]), normalize(row["text"])))
            summary[code] = dict(
                clips=len(rows),
                normalized_edits=sum(x[0] for x in metrics),
                normalized_tokens=sum(x[1] for x in metrics),
                exact=sum(int(r["exact"]) for r in rows),
                numbers=sum(int(r.get("number_correct", False)) for r in rows),
                names=sum(int(r["exact"]) for r in rows if r["group"] == "Фамилия"),
                cities=sum(int(r["exact"]) for r in rows if r["group"] == "Город"),
                free=sum(
                    int(r["exact"]) for r in rows if r["group"] == "Свободная речь"
                ),
                median_warm_ms=statistics.median([r["asr_ms"] for r in rows[1:]]),
                inputs=[r.get("input_sha256", "") for r in rows],
            )
        matrix[path.stem] = summary
    for entry in matrix.values():
        for key, values in entry.items():
            if values["inputs"] != matrix["vosk-plain"][key]["inputs"]:
                raise ValueError("different sources")
    (evidence / "asr-comparison.json").write_text(
        json.dumps(matrix, indent=2, ensure_ascii=False), "utf8"
    )
    for engine, entry in matrix.items():
        for speaker, data in entry.items():
            print(engine, speaker, *[str(v) for k, v in data.items() if k != "inputs"])


if __name__ == "__main__":
    main()
