"""LoRA of the nine allowed Qwen output rows, with the quantized base frozen."""

import argparse
import hashlib
import json
import platform
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
PARAMS = {
    "seed": 20261216,
    "steps": 160,
    "rank": 4,
    "alpha": 4,
    "lr": 0.003,
    "adam_beta1": 0.9,
    "adam_beta2": 0.999,
    "eps": 1e-8,
    "objective": "mean cross entropy over allowed tokens",
    "batch": "all train rows",
    "monitor_every": 5,
    "selection": "max worst-language dev accuracy, tie-break on minimum dev cross entropy (both languages)",
    "target": "output.weight rows matching the nine constrained action tokens",
    "precision": "float64 train, float32 export",
    "python": platform.python_version(),
    "numpy": np.__version__,
    "machine": platform.machine(),
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, **fields):
    stage = path.with_suffix(".tmp.npz")
    np.savez_compressed(stage, **fields)
    stage.replace(path)


def probabilities(z):
    probs = np.exp(z - z.max(axis=1, keepdims=True))
    return probs / probs.sum(axis=1, keepdims=True)


def score(z, y, lang):
    p = probabilities(z)
    losses = -np.log(p[np.arange(len(y)), y])
    correct = np.argmax(p, axis=1) == y
    return {
        l: {
            "n": int((lang == l).sum()),
            "correct": int(correct[lang == l].sum()),
            "cross_entropy": float(losses[lang == l].mean()),
        }
        for l in ["ru", "kk"]
    }


def selection(dev):
    parts = dev.values()
    return (
        min(s["correct"] / s["n"] for s in parts),
        -sum(s["cross_entropy"] for s in parts),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    meta = json.loads((ROOT / "features.json").read_bytes())
    if digest(ROOT / "features.npz") != meta["features"]:
        raise RuntimeError("Feature hash mismatch")
    for s, expected in meta["datasets"].items():
        if digest(ROOT.parent / "datasets" / f"{s}.jsonl") != expected:
            raise RuntimeError("Changed corpus. Extract features again.")
    with np.load(ROOT / "features.npz", allow_pickle=False) as raw:
        h = raw["h"].astype(np.float64)
        base = raw["base"].astype(np.float64)
        y, lang, split, ids, tokens = (
            raw[k] for k in ["y", "lang", "split", "ids", "token_ids"]
        )
    for a, b in [("train", "dev"), ("dev", "test"), ("train", "test")]:
        fa = {s.split(".")[0] for s in ids[split == a]}
        fb = {s.split(".")[0] for s in ids[split == b]}
        if fa & fb:
            raise ValueError("family leakage")
    train = split == "train"
    rank = PARAMS["rank"]
    scale = PARAMS["alpha"] / rank
    rng = np.random.default_rng(PARAMS["seed"])
    w = [
        rng.normal(0, h.shape[1] ** -0.5, (h.shape[1], rank)),
        np.zeros((rank, base.shape[1])),
    ]
    m = [np.zeros_like(a) for a in w]
    v = [np.zeros_like(a) for a in w]
    key = hashlib.sha256(
        json.dumps([PARAMS, meta], sort_keys=True).encode()
    ).hexdigest()
    path = ROOT / "checkpoint.npz"
    adapter = ROOT / "output-lora.npz"
    logs = []
    first = 1
    if args.resume and path.exists():
        with np.load(path, allow_pickle=False) as ckpt:
            if ckpt["key"].item() != key or ckpt["adapter"].item() != digest(adapter):
                raise RuntimeError("Inconsistent checkpoint")
            for name, group in [("w", w), ("m", m), ("v", v)]:
                for i in range(len(group)):
                    group[i] = ckpt[name + str(i)].copy()
            first = int(ckpt["step"]) + 1
            logs = json.loads(ckpt["logs"].item())
    x = h[train]
    target = np.eye(base.shape[1])[y[train]]
    b1, b2 = PARAMS["adam_beta1"], PARAMS["adam_beta2"]
    for step in range(first, PARAMS["steps"] + 1):
        latent = x @ w[0]
        d = (
            (probabilities(base[train] + scale * (latent @ w[1])) - target)
            * scale
            / len(x)
        )
        grad = [x.T @ (d @ w[1].T), latent.T @ d]
        for i, g in enumerate(grad):
            m[i] = b1 * m[i] + (1 - b1) * g
            v[i] = b2 * v[i] + (1 - b2) * g * g
            w[i] -= (
                PARAMS["lr"]
                * (m[i] / (1 - b1**step))
                / (np.sqrt(v[i] / (1 - b2**step)) + PARAMS["eps"])
            )
        if step % PARAMS["monitor_every"]:
            continue
        record = {"step": step}
        for part in ("train", "dev"):
            k = split == part
            record[part] = score(base[k] + scale * (h[k] @ w[0] @ w[1]), y[k], lang[k])
        if not logs or selection(record["dev"]) > max(
            selection(r["dev"]) for r in logs
        ):
            save(
                adapter,
                A=w[0].astype("f"),
                B=w[1].astype("f"),
                scale=np.float32(scale),
                token_ids=tokens,
                base_sha256=meta["model"],
                step=step,
                key=key,
            )
        logs.append(record)
        save(
            path,
            step=step,
            logs=json.dumps(logs),
            adapter=digest(adapter),
            key=key,
            w0=w[0],
            w1=w[1],
            m0=m[0],
            m1=m[1],
            v0=v[0],
            v1=v[1],
        )
    # Evaluate only after checkpoint selection. Reopen the actual export.
    with np.load(adapter, allow_pickle=False) as a:
        chosen = int(a["step"])
        after = base.astype("f") + a["scale"] * (h.astype("f") @ a["A"] @ a["B"])
    summary = {}
    for part in ["train", "dev", "test"]:
        k = split == part
        summary[part] = {
            name: score(z[k], y[k], lang[k])
            for name, z in [("base", base), ("lora", after)]
        }
    outputs = [
        {
            "id": i,
            "split": s,
            "expected": meta["classes"][t],
            "base": meta["classes"][z.argmax()],
            "lora": meta["classes"][a.argmax()],
        }
        for i, s, t, z, a in zip(ids, split, y, base, after)
    ]
    report = {
        "parameters": PARAMS,
        "features": meta["features"],
        "adapter": digest(adapter),
        "checkpoint": digest(path),
        "selected_step": chosen,
        "summary": summary,
        "history": logs,
        "outputs": outputs,
        "deployment": "research only",
    }
    (ROOT / "results.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("Selected", chosen, "of", PARAMS["steps"])
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
