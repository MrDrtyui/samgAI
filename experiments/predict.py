"""Compare the frozen and adapted Qwen action head. Use synthetic questions only."""

import hashlib
import json
import subprocess
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MODEL = ROOT / "models/llm/qwen3-4b.gguf"
ADAPTER = HERE / "output-lora.npz"


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def frame(text):
    buf = text.encode("utf-8")
    return str(len(buf)).encode() + b"\n" + buf


def evaluate(queries):
    meta = json.loads((HERE / "features.json").read_bytes())
    report = json.loads((HERE / "results.json").read_bytes())
    if digest(ADAPTER) != report["adapter"] or digest(MODEL) != meta["model"]:
        raise RuntimeError("Base or adapter hash mismatch")
    if digest(HERE / "features.cpp") != meta["extractor"]:
        raise RuntimeError("Rebuild the extractor and repeat training")
    prompt = meta["prompt"]
    inputs = frame(prompt["prefix"])
    for q in queries:
        inputs += frame(
            json.dumps({"previous": "", "question": q}, ensure_ascii=False)
            + prompt["suffix"]
        )
    result = subprocess.run(
        [str(ROOT / "build/samgai-features"), str(MODEL), "".join(prompt["tools"])],
        input=inputs,
        cwd=ROOT / "models/runner",
        stdout=subprocess.PIPE,
        check=True,
        timeout=120,
    )
    classes = meta["classes"]
    n = len(classes)
    header = np.frombuffer(result.stdout, dtype="i", count=n + 1)
    if header.tolist() != [meta["n_embd"], *meta["token_ids"]]:
        raise RuntimeError("Different tokenizer or hidden state width")
    batch = np.frombuffer(result.stdout, dtype="f", offset=header.nbytes).reshape(
        len(queries), n + meta["n_embd"]
    )
    logits, h = batch[:, :n], batch[:, n:]
    with np.load(ADAPTER, allow_pickle=False) as a:
        if (
            a["base_sha256"].item() != meta["model"]
            or a["token_ids"].tolist() != meta["token_ids"]
        ):
            raise RuntimeError("Adapter target mismatch")
        adjusted = logits + a["scale"] * (h @ a["A"] @ a["B"])
    if not np.isfinite(adjusted).all():
        raise ArithmeticError("Nonfinite logits")
    return [
        {"input": q, "base": classes[z.argmax()], "lora": classes[az.argmax()]}
        for q, z, az in zip(queries, logits, adjusted)
    ]


if __name__ == "__main__":
    items = evaluate(
        [
            "Расскажите мне о пункте про оборудование.",
            "Жабдыққа қатысты тармақты айтып беріңізші.",
        ]
    )
    print(json.dumps(items, indent=2, ensure_ascii=False))
