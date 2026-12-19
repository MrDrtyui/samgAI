"""Additional acoustic controls, generated only after the recovery thresholds were fixed."""

import hashlib
import json
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from speech import Voice, check_audio

PROMPTS = {
    "ru": [
        "Стоп",
        "Ступа",
        "Стопка",
        "Стопа",
        "Сноп",
        "Ступень",
        "Стул",
        "Скоба",
        "Штопать",
        "Сто",
        "Торт",
        "Сбоку",
        "Доступ",
        "Строго",
        "Не останавливайтесь",
    ],
    "kk": [
        "Тоқта",
        "Тақта",
        "Қақпа",
        "Тостаған",
        "Топта",
        "Тұтқа",
        "Тоң",
        "Тұрақ",
        "Құтты",
        "Отыз",
        "Ахмет",
        "Сақтық",
        "Сөйлейік",
        "Сағат",
        "Асықпаңыз",
    ],
}
SPEAKERS = {"ru": [(0, -1), (0, 2)], "kk": [(1, 0), (5, 1)]}


def run():
    out = ROOT / "evidence/echo-controls"
    out.mkdir(parents=True, exist_ok=True)
    voice = Voice(ROOT)
    voice.allowed = True
    data = {
        "guard_sha256": hashlib.sha256(
            (ROOT / "experiments/echo_guard.py").read_bytes()
        ).hexdigest(),
        "inputs": [],
    }
    try:
        for lang, texts in PROMPTS.items():
            for sid, rate in SPEAKERS[lang]:
                for i, text in enumerate(texts):
                    f = out / f"{lang}-{sid}-{rate}-{i}.wav"
                    if not f.exists():
                        voice.speak(text, rate, threading.Event(), f, lang, speaker=sid)
                    data["inputs"].append(
                        {
                            "input_wav": f.name,
                            "input_sha256": hashlib.sha256(f.read_bytes()).hexdigest(),
                            "lang": lang,
                            "text": text,
                            "expected_stop": i == 0,
                            "origin": "synthetic",
                            "speaker": sid,
                            "tts": voice.tts_engine(lang),
                            "rate": rate,
                            "seconds": check_audio(f),
                        }
                    )
    finally:
        voice.close()
    out.with_suffix(".json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )


if __name__ == "__main__":
    run()
