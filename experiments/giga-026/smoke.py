"""Run from project root with the pinned graph and six synthetic demo WAVs."""
import hashlib
import json
import platform
import re
import sys
import time
import wave
from pathlib import Path

import numpy as np

from giga import Giga, MODEL_SHA256, TOKENS_SHA256, features
from test_giga import comparison


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def pcm(path):
    with wave.open(str(path), "rb") as src:
        if src.getsampwidth() != 2 or src.getnchannels() != 1:
            raise ValueError("PCM16 mono only")
        rate = src.getframerate()
        count = src.getnframes()
        x = np.frombuffer(src.readframes(count), dtype="<i2").astype(np.float32) / 32768
        if x.size != count:
            raise ValueError("incomplete WAV")
        n = round(count * 16000 / rate)
        return np.interp(np.arange(n) * rate / 16000, np.arange(count), x).astype(np.float32)


def examples():
    for lang in ("kk", "ru"):
        meta = Path(f"evidence/first-{lang}/measurements.json")
        doc = json.loads(meta.read_text(encoding="utf-8"))
        if doc["origin"] != "synthetic":
            raise ValueError("unexpected audio origin")
        voice = doc["results"][lang]
        for n in range(5, 8):
            path = Path(f"demo/audio/{lang}/input-{n:02d}.wav")
            match, = [p for p in voice["probes"] if p["input"] == path.name]
            if digest(path) != match["sha256"]:
                raise ValueError(f"changed input {path}")
            yield dict(path=path.as_posix(), voice=voice["voice"], sha256=match["sha256"],
                       expected=match["spoken"]), pcm(path)


def normalize(s):
    return " ".join(re.findall("[^\\W_]+", s.casefold().replace("ё", "е")))


def main():
    start = time.perf_counter()
    model = Giga(Path("build/giga-026/models"))
    load_seconds = time.perf_counter() - start
    ort = sys.modules["onnxruntime"]
    session = model.session
    info = {
        "graph": MODEL_SHA256, "tokens": TOKENS_SHA256,
        "decoder": digest(Path(__file__).with_name("giga.py")),
        "python": platform.python_version(), "cpu": platform.machine(),
        "numpy": np.__version__, "onnxruntime": ort.__version__,
        "providers": session.get_providers(), "threads": session.get_session_options().intra_op_num_threads,
        "inputs": [(s.name, s.type, s.shape) for s in session.get_inputs()],
        "outputs": [(s.name, s.type, s.shape) for s in session.get_outputs()],
        "metadata": session.get_modelmeta().custom_metadata_map,
        "load_including_hash_s": round(load_seconds, 3), "feature_dft": comparison(),
        "examples": [], "lengths": [],
    }
    print(json.dumps(info, ensure_ascii=False), flush=True)
    if info["providers"] != ["CPUExecutionProvider"] or info["feature_dft"]["mse"] >= 1e-10:
        raise ValueError("environment or feature mismatch")
    worst = 0.0
    for row, x in examples():
        t = time.perf_counter()
        text, words = model.decode(x)
        ms = 1000 * (time.perf_counter() - t)
        if not text or text.split() != [word for word, _ in words] or not all(
            isinstance(p, float) and 0 < p <= 1 for _, p in words
        ):
            raise ValueError("invalid result")
        mel = features(x)
        scores = model._forward(mel)
        worst = max(worst, float(np.abs(np.exp(scores.astype(np.float64)).sum(axis=1) - 1).max()))
        row.update(samples=x.size, feature_frames=mel.shape[1], output_frames=scores.shape[0],
                   text=text, normalized_match=normalize(text) == normalize(row["expected"]),
                   words=words, ms=round(ms, 3))
        info["examples"].append(row)
        print(row["path"], "=>", text, row["normalized_match"], flush=True)
    info["max_error_exp_sum"] = worst
    for samples in (319, 320, 479, 480, 640, 800, 960, 16000, 16001):
        x = np.random.default_rng(samples).uniform(-.01, .01, samples).astype(np.float32)
        mel = features(x)
        frames = mel.shape[1]
        expected = max(0, samples // 160 - 1)
        scores = model._forward(mel) if frames else np.empty((0, 71))
        if frames != expected or scores.shape != ((expected + 3) // 4, 71) or not np.isfinite(scores).all():
            raise ValueError("output frames")
        info["lengths"].append([samples, frames, scores.shape[0]])
    for row in reversed(info["examples"]):
        x = pcm(Path(row["path"]))
        repeat = model.decode(x)
        if model.decode(np.zeros(16000, np.float32)) != ("", []):
            raise ValueError("speech from silence")
        model.reset()
        if repeat != (row["text"], row["words"]) or repeat != model.decode(x):
            raise ValueError("unstable repeat")
    info["repeat_exact"] = len(info["examples"])
    info["normalized_matches"] = sum(r["normalized_match"] for r in info["examples"])
    out = Path("build/giga-026/smoke.json")
    out.write_text(json.dumps(info, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    print("exact repeats", info["repeat_exact"], "normalized matches", info["normalized_matches"],
          "max |sum(exp)-1|", worst)


if __name__ == "__main__":
    main()
