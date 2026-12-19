"""Archive only synthetic inputs for the Vosk KK paired experiment, without outputs or traces."""

import argparse
import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--protocol", type=Path, default=ROOT / "build/fast.json")
    parser.add_argument("--inputs", type=Path, default=ROOT / "build/fast/kk")
    parser.add_argument("--output", type=Path, default=ROOT / "evidence/kk-vosk-inputs")
    args = parser.parse_args()
    data = json.loads(args.protocol.read_bytes())
    fingerprint = json.loads((ROOT / "evidence/kk-vosk-dialogue.json").read_bytes())[
        "fingerprint"
    ]
    if (
        data["origin"] != "synthetic"
        or data["sha256"] != fingerprint["test"]
        or data.get("unseen")
        or data.get("independent")
    ):
        raise ValueError("Only fixed synthetic acceptance-v1 inputs allowed")
    subset = {"origin": "synthetic", "sha256": data["sha256"], "results": {"kk": []}}
    args.output.mkdir(exist_ok=True, parents=True)
    count = 0
    for case in data["results"]["kk"]:
        steps = []
        for i, step in enumerate(case["steps"], 1):
            name = f"{case['id']}-{i}.wav"
            if (
                name not in fingerprint["inputs"]
                or step["input_sha256"] != fingerprint["inputs"][name]
            ):
                raise ValueError("Unexpected WAV entry")
            src = args.inputs / name
            dst = args.output / name
            if not dst.is_file():
                shutil.copyfile(src, dst)
            if hashlib.sha256(dst.read_bytes()).hexdigest() != step["input_sha256"]:
                raise ValueError("Corrupt input")
            steps.append(
                {
                    k: step[k]
                    for k in ("input", "input_sha256", "input_tts", "input_speaker")
                }
            )
            count += 1
        if steps:
            subset["results"]["kk"].append({"id": case["id"], "steps": steps})
    if len(subset["results"]["kk"]) != 84 or count != 134:
        raise ValueError("Incomplete set")
    dst = args.output.with_suffix(".json")
    dst.write_text(json.dumps(subset, ensure_ascii=False, indent=2), "utf8")
    print(count, hashlib.sha256(dst.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
