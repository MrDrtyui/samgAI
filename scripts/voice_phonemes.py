"""Check the VITS input tokens and actual PCM on synthetic spelling and numeral probes."""

import argparse
import hashlib
import json
import sys
import wave
from pathlib import Path

import onnxruntime as ort
from piper_tts import PiperVoice, SynthesisConfig

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from speech import pronounce, check_audio
from voice_models import VOICES, validate

CASES = {
    "kk": [
        "Әсем",
        "Ғалым",
        "Құнанбайқызы",
        "Іңкәр",
        "Өмірұлы",
        "Үміт",
        "Һәмза",
        "Мырзағалиев",
        "Ә. І. Мырзағалиев",
        "№ 007",
        "№ 346",
        "№ 364",
        "2-1-бап",
        "10.01.2026",
        "ҚР ОСК",
    ],
    "ru": [
        "Алёна",
        "Романов",
        "Морская",
        "Тихонов",
        "Облачный",
        "Соловьёв",
        "Свиридова",
        "Волкова",
        "А. И. Соловьёв",
        "№ 007",
        "№ 346",
        "№ 364",
        "статья 2-1",
        "10.01.2026",
        "ЦИК РК",
    ],
}


def contrasts(output, dictionary):
    from piper_tts.phonemize_espeak import EspeakPhonemizer, ESPEAK_DATA_DIR
    from piper_tts.phoneme_ids import phonemes_to_ids

    model_file = ROOT / "models/tts-kk" / (VOICES["kk"] + ".onnx.json")
    table = json.loads(model_file.read_text("utf8"))["phoneme_id_map"]
    ph = EspeakPhonemizer(ESPEAK_DATA_DIR)
    rows = []
    for pair in [
        ("сан", "сән"),
        ("аға", "ага"),
        ("қала", "кала"),
        ("он", "оң"),
        ("өр", "ор"),
        ("үш", "ұш"),
        ("үн", "ұн"),
        ("һәм", "хәм"),
        ("тіл", "тил"),
    ]:
        for texts in [pair, tuple(s.upper() for s in pair)]:
            spoken = [pronounce(t, dictionary, "kk") for t in texts]
            symbols = [ph.phonemize("kk", t) for t in spoken]
            tokens = [
                [phonemes_to_ids(group, table) for group in item] for item in symbols
            ]
            rows.append(
                dict(
                    text=texts,
                    spoken=spoken,
                    phonemes=symbols,
                    tokens=tokens,
                    passed=tuple(spoken) == texts and tokens[0] != tokens[1],
                )
            )
    (output / "kk-contrasts.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=2), "utf8"
    )
    print("contrasts", sum(r["passed"] for r in rows), len(rows))
    return int(not all(r["passed"] for r in rows))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, default=ROOT / "evidence/tts-coverage")
    p.add_argument("--contrast-only", action="store_true")
    args = p.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    dictionary = json.loads((ROOT / "pronunciation.json").read_text("utf8"))
    validate(ROOT / "models")
    ort.disable_telemetry_events()
    if args.contrast_only:
        return contrasts(args.output, dictionary)
    ort.set_seed(20261216)
    report = dict(origin="synthetic", physical_audio=False, seed=20261216, results={})
    for lang, inputs in CASES.items():
        voice = PiperVoice.load(
            ROOT / "models" / ("tts-" + lang) / (VOICES[lang] + ".onnx")
        )
        speaker = 3 if lang == "kk" else 0
        rows = report["results"][lang] = []
        seen = set()
        for i, text in enumerate(inputs):
            spoken = pronounce(text, dictionary, lang)
            symbols = voice.phonemize(spoken)
            ids = [voice.phonemes_to_ids(symbols_i) for symbols_i in symbols]
            missing = sorted(
                set(
                    p
                    for sent in symbols
                    for p in sent
                    if p not in voice.config.phoneme_id_map
                )
            )
            value = json.dumps(ids)
            unique = value not in seen
            seen.add(value)
            path = args.output / f"{lang}-{i:02d}.wav"
            audio = list(
                voice.synthesize(
                    spoken,
                    syn_config=SynthesisConfig(speaker_id=speaker, length_scale=1),
                )
            )
            with wave.open(str(path), "wb") as writer:
                writer.setsampwidth(2)
                writer.setnchannels(1)
                writer.setframerate(voice.config.sample_rate)
                writer.writeframes(b"".join(chunk.audio_int16_bytes for chunk in audio))
            duration = check_audio(path)
            rows.append(
                dict(
                    text=text,
                    spoken=spoken,
                    voice=VOICES[lang],
                    speaker=speaker,
                    phonemes=["".join(s) for s in symbols],
                    ids=ids,
                    missing=missing,
                    distinct=unique,
                    wav=path.name,
                    sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                    duration=duration,
                    passed=bool(
                        not missing and unique and ids and all(len(s) > 4 for s in ids)
                    ),
                )
            )
        del voice
        print(
            lang,
            sum(r["passed"] for r in rows),
            len(rows),
            [(r["text"], r["missing"]) for r in rows if not r["passed"]],
            flush=True,
        )
        (args.output / "results.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), "utf8"
        )
    return int(
        any(not r["passed"] for group in report["results"].values() for r in group)
    )


if __name__ == "__main__":
    raise SystemExit(main())
