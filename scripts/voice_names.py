"""Probe ASR vocabulary coverage and alternative readings in memory on synthetic names."""

import argparse
import csv
import ctypes
import hashlib
import json
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from speech import Voice, load_wav, pronounce
from voice_vosk import Vosk
from voice_worker import normalized, recognition

TEST_CASES = {
    "ru": [
        "Данияр Облачный",
        "Алина Сказочная",
        "Ирина Морская",
        "Соловьёв и Тихонов",
        "Лазурск",
        "Янтарск",
    ],
    "kk": [
        "Данияр Облачный",
        "Алина Сказочная",
        "Ирина Морская",
        "Мырзағалиев пен Тұңғыш",
        "Лазурск",
        "Янтарск",
    ],
}
ACCENTS = {
    "Данияр": "Дания́р",
    "Облачный": "О́блачный",
    "Алина": "Али́на",
    "Сказочная": "Ска́зочная",
    "Ирина": "Ири́на",
    "Морская": "Морска́я",
    "Тихонов": "Ти́хонов",
    "Лазурск": "Лазу́рск",
    "Янтарск": "Янта́рск",
}


def closed_names(out):
    """Investigate a constrained list separately. Never use it to establish identity."""
    with (ROOT / "demo/candidates.csv").open(encoding="utf8") as stream:
        names = [
            normalized(row["name"]) for row in csv.DictReader(stream, delimiter=";")
        ]
    prior = json.loads((out / "results.json").read_text("utf8"))
    summary = dict(
        origin="synthetic", recognition_language="ru", vocabulary=names, results={}
    )
    model = Vosk(ROOT / "models")
    voice = Voice(ROOT)
    voice.allowed = True
    try:
        for lang in ("ru", "kk"):
            rows = summary["results"][lang] = []
            cases = [(r["prompt"], out / r["wav"]) for r in prior["results"][lang]]
            for j, text in enumerate(
                (
                    "Ирина Облачная",
                    "Алина Морская",
                    "Данияр Сказочный",
                    "Марина Морская",
                    "Наталья Сказочная",
                    "Алина Сказкина",
                )
            ):
                wav = out / f"{lang}-negative-{j}.wav"
                if not wav.is_file():
                    voice.speak(text + ".", 0, threading.Event(), wav, lang)
                cases.append((text, wav))
            for prompt, wav in cases:
                pcm = load_wav(wav)
                hit, words = model.decode(pcm, "ru", grammar=names)
                conf = min((p for _, p in words), default=0)
                expected = normalized(prompt) if normalized(prompt) in names else ""
                accepted = hit if hit in names and conf >= 0.9 else ""
                rows.append(
                    dict(
                        prompt=prompt,
                        wav=wav.name,
                        expected=expected,
                        raw=hit,
                        confidence=conf,
                        accepted=accepted,
                        correct=expected == accepted,
                    )
                )
                if expected or accepted:
                    print(lang, prompt, hit, conf, accepted, flush=True)
            (out / "constrained.json").write_text(
                json.dumps(summary, indent=2, ensure_ascii=False), "utf8"
            )
    finally:
        voice.close()


def evaluate():
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, default=ROOT / "evidence/name-readings")
    p.add_argument("--large", action="store_true")
    p.add_argument("--grammar", action="store_true")
    args = p.parse_args()
    if args.grammar:
        return closed_names(args.output)
    args.output.mkdir(exist_ok=True, parents=True)
    report = dict(origin="synthetic", coverage={}, results={}, large=args.large)
    out = args.output / ("large.json" if args.large else "results.json")
    voice = Voice(ROOT)
    voice.allowed = True
    decoder = Vosk(ROOT / "models")
    if args.large:
        decoder.root = ROOT / "build/audio/experimental"
    find = decoder.lib.vosk_model_find_word
    find.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    find.restype = ctypes.c_int
    try:
        for lang, phrases in TEST_CASES.items():
            if args.large and lang != "kk":
                continue
            rows = report["results"][lang] = []
            probe = load_wav(ROOT / f"evidence/asr-inputs/{lang}-0-4.wav")
            decoder.decode(probe, lang, args.large)
            key = "large-kk" if args.large else lang
            model = decoder.models[key]
            words = normalized(
                " ".join(
                    [
                        *phrases,
                        "Құнанбай Мырзағалиев Тұңғыш Самгау Самғау Лазурске Янтарске Соловьев Соловьёв Тихонов",
                    ]
                )
            ).split()
            report["coverage"][lang] = {
                w: find(model, w.encode()) for w in sorted(set(words))
            }
            print(lang, report["coverage"][lang], flush=True)
            for variant, rate in [("neutral", 0), ("stress", 0), ("slower", -2)]:
                voice.dictionary = {lang: ACCENTS if variant == "stress" else {}}
                for i, prompt in enumerate(phrases):
                    wav = args.output / f"{lang}-{variant}-{i}.wav"
                    spoken = pronounce(prompt, voice.dictionary, lang)
                    if not wav.exists():
                        if args.large:
                            raise FileNotFoundError(wav)
                        voice.speak(prompt + ".", rate, threading.Event(), wav, lang)
                    pcm = load_wav(wav)
                    raw, conf = decoder.decode(pcm, lang, args.large)
                    hit = recognition(
                        lang, raw, conf, "vosk-large" if args.large else "vosk"
                    )
                    exact = normalized(prompt) == normalized(hit["text"])
                    rows.append(
                        dict(
                            variant=variant,
                            rate=rate,
                            prompt=prompt,
                            spoken=spoken,
                            wav=wav.name,
                            sha256=hashlib.sha256(wav.read_bytes()).hexdigest(),
                            raw=raw,
                            recognition=hit,
                            exact=exact,
                        )
                    )
                    print(lang, variant, prompt, raw, exact, flush=True)
                    out.write_text(
                        json.dumps(report, indent=2, ensure_ascii=False), "utf8"
                    )
    finally:
        voice.close()


if __name__ == "__main__":
    evaluate()
