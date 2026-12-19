"""CPU Piper microbenchmark with identical voices, seeds and scripts, no hardware output."""

import argparse
import gc
import hashlib
import json
import math
import statistics
import sys
import time
from pathlib import Path

import numpy as np
import onnxruntime as ort
from piper_tts import PiperConfig, PiperVoice, SynthesisConfig

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from voice_models import VOICES

SEED = 20261216
TEST = {
    "ru": [
        "Назови источник.",
        "Участок номер сто двадцать три.",
        "Соловьёв и Тихонов.",
        "Наушники выдаёт сотрудник учебного зала.",
        "Подскажите, где я могу взять наушники?",
        "Как узнать, кто зарегистрирован в моём округе?",
    ],
    "kk": [
        "Дереккөзді атаңыз.",
        "Жүз жиырма үш нөмірлі учаске.",
        "Мырзағалиев пен Тұңғыш.",
        "Құлаққапты оқу залының қызметкері береді.",
        "Айтыңызшы, құлаққапты қай жерден алуға болады?",
        "Менің округімде кімнің тіркелгенін қайдан білуге болады?",
    ],
}


def load(path, threads):
    ort.set_seed(SEED)
    if not threads:
        return PiperVoice.load(path)
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    for pool in ("intra_op", "inter_op"):
        options.add_session_config_entry(f"session.{pool}.allow_spinning", "0")
    config = PiperConfig.from_dict(
        json.loads(Path(str(path) + ".json").read_text("utf8"))
    )
    session = ort.InferenceSession(
        str(path), sess_options=options, providers=["CPUExecutionProvider"]
    )
    return PiperVoice(session, config)


def trial(lang, threads, save=None):
    file = ROOT / "models" / ("tts-" + lang) / (VOICES[lang] + ".onnx")
    t0 = time.perf_counter()
    voice = load(file, threads)
    total = time.perf_counter() - t0
    cfg = SynthesisConfig(speaker_id=3 if lang == "kk" else 0, length_scale=1.0)
    rows = []
    for i, text in enumerate(TEST[lang][:1] + TEST[lang]):
        t0, c0 = time.perf_counter(), time.process_time()
        pcm = b"".join(
            frame.audio_int16_bytes for frame in voice.synthesize(text, syn_config=cfg)
        )
        ms = 1000 * (time.perf_counter() - t0)
        cpu = 1000 * (time.process_time() - c0)
        x = np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768
        if not len(x) or np.max(np.abs(x)) < 0.002:
            raise ValueError("Silent")
        if save is not None and i:
            save.append(x)
        rows.append(
            dict(
                warm=bool(i),
                text=text,
                ms=round(ms, 2),
                cpu_ms=round(cpu, 2),
                samples=len(x),
                rms=float(np.sqrt(np.mean(x * x))),
                sha256=hashlib.sha256(pcm).hexdigest(),
            )
        )
    return dict(lang=lang, threads=threads, load_ms=round(1000 * total, 2), rows=rows)


def summary(xs):
    return dict(
        n=len(xs),
        median=statistics.median(xs),
        p95=sorted(xs)[math.ceil(0.95 * len(xs)) - 1],
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--extended", action="store_true")
    parser.add_argument(
        "--output", type=Path, default=ROOT / "evidence/piper-threads.json"
    )
    args = parser.parse_args()
    ort.disable_telemetry_events()
    result = dict(
        onnxruntime=ort.__version__,
        seed=SEED,
        physical_audio=False,
        tests=[],
        summary={},
    )
    for lang in ("ru", "kk"):
        sequence = (0, 2, 4) if args.extended else (0, 2)
        data = {n: [] for n in sequence}
        for threads in sequence + sequence[::-1]:
            gc.collect()
            row = trial(lang, threads, data[threads])
            result["tests"].append(row)
            print(
                lang,
                threads,
                row["load_ms"],
                [x["ms"] for x in row["rows"]],
                flush=True,
            )
        runs = {
            n: [
                x
                for test in result["tests"]
                if test["lang"] == lang and test["threads"] == n
                for x in test["rows"]
                if x["warm"]
            ]
            for n in sequence
        }
        totals = result["summary"][lang] = {}
        for n, rows in runs.items():
            totals[str(n)] = {
                k: summary([r[k] for r in rows]) for k in ["ms", "cpu_ms"]
            }
        totals["pcm_equal"] = sum(
            a["sha256"] == b["sha256"] for a, b in zip(runs[0], runs[2])
        )
        totals["duration_equal"] = sum(
            a["samples"] == b["samples"] for a, b in zip(runs[0], runs[2])
        )
        if args.extended:
            for n in sequence[1:]:
                deltas = [a - b for a, b in zip(data[0], data[n]) if len(a) == len(b)]
                totals[str(n)].update(
                    duration_equal=len(deltas),
                    pcm_equal=sum(not np.any(d) for d in deltas),
                    worst_peak_delta_lsb=max(
                        [float(np.max(np.abs(d))) * 32768 for d in deltas], default=None
                    ),
                    max_rms_delta_lsb=max(
                        [float(np.sqrt(np.mean(d * d))) * 32768 for d in deltas],
                        default=None,
                    ),
                )
        print(totals, flush=True)
        args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False), "utf8")


if __name__ == "__main__":
    main()
