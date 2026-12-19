"""Collect final-token hidden states, restricted action logits and labels once."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

here = Path(__file__).resolve().parent
root = here.parent
sys.path.insert(0, str(root / "datasets"))
from measure import digest, tool

runner = root / "build/samgai-features"
model = root / "models/llm/qwen3-4b.gguf"
out = root / "build/lora"
out.mkdir(exist_ok=True, parents=True)
reference = json.loads((root / "datasets/router-json.json").read_bytes())
cfg = reference["config"]
classes = list(cfg["tools"].values())
if digest(model) != reference["model_sha256"]:
    raise RuntimeError("wrong base")
cache_key = hashlib.sha256(
    json.dumps(cfg).encode() + digest(here / "features.cpp").encode()
).hexdigest()
rows = []


def send(proc, s):
    b = s.encode()
    proc.stdin.write(str(len(b)).encode() + b"\n" + b)
    proc.stdin.flush()


with subprocess.Popen(
    [str(runner), str(model), "".join(cfg["tools"])],
    cwd=root / "models/runner",
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
) as p:

    def receive(count, dtype="f"):
        buf = p.stdout.read(count * 4)
        if len(buf) != count * 4:
            raise RuntimeError(f"extractor stopped {p.poll()}")
        return np.frombuffer(buf, dtype=dtype)

    width = int(receive(1, "i")[0])
    token_ids = receive(len(classes), "i")
    send(p, cfg["prefix"])
    for split in ("train", "dev", "test"):
        dataset = root / "datasets" / f"{split}.jsonl"
        src = digest(dataset)
        for line in dataset.read_text(encoding="utf-8").splitlines():
            sample = json.loads(line)
            topic = ""
            for i, t in enumerate(sample["turns"]):
                target = tool(t)
                if target is None:
                    continue
                query = (
                    json.dumps(
                        {"previous": topic, "question": t["input"]}, ensure_ascii=False
                    )
                    + cfg["suffix"]
                )
                key = hashlib.sha256((src + cache_key + query).encode()).hexdigest()
                cache = out / (key + ".npy")
                if cache.is_file():
                    z = np.load(cache, allow_pickle=False)
                else:
                    send(p, query)
                    z = receive(len(classes) + width)
                    tmp = cache.with_suffix(".tmp.npy")
                    np.save(tmp, z)
                    tmp.replace(cache)
                if len(z) != width + len(classes) or not np.isfinite(z).all():
                    raise ValueError("invalid features")
                topic = classes[z[: len(classes)].argmax()]
                rows.append(
                    (
                        z,
                        classes.index(target),
                        t["lang"],
                        split,
                        sample["id"] + "-" + str(i),
                    )
                )
                print(split, sample["id"], i, target, topic, flush=True)
    p.stdin.close()
    if p.wait():
        raise RuntimeError(p.returncode)
z, y, lang, split, ids = map(np.array, zip(*rows))
np.savez_compressed(
    here / "features.npz",
    h=z[:, len(classes) :],
    base=z[:, : len(classes)],
    y=y,
    lang=lang,
    split=split,
    ids=ids,
    token_ids=token_ids,
)
manifest = {
    "model": reference["model_sha256"],
    "prompt": cfg,
    "n_embd": width,
    "classes": classes,
    "token_ids": token_ids.tolist(),
    "datasets": {
        s: digest(root / "datasets" / f"{s}.jsonl") for s in ["train", "dev", "test"]
    },
    "features": digest(here / "features.npz"),
    "extractor": digest(here / "features.cpp"),
    "llama": digest(root / "models/runner/libllama.1.dylib"),
}
(here / "features.json").write_text(
    json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
)
