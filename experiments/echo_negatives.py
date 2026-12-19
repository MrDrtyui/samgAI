"""Generate controlled non-command speech near the acoustic shape of stop commands."""

import hashlib
import json
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from speech import Voice, check_audio

WORDS = {
    "ru": ["Сток", "Стол", "Слог", "Штопор", "Срок", "Сотка", "Топ"],
    "kk": ["Тоқсан", "Тоғыз", "Тоқты", "Тоқаш", "Тоғай", "Топ", "Торт"],
}


def generate():
    directory = ROOT / "evidence/echo-negative"
    directory.mkdir(parents=True, exist_ok=True)
    voice = Voice(ROOT)
    voice.allowed = True
    rows = []
    try:
        for lang, terms in WORDS.items():
            for i, word in enumerate(terms):
                f = directory / f"{lang}-{i}.wav"
                if not f.exists():
                    voice.speak(word, 0, threading.Event(), f, lang, speaker=0)
                rows.append(
                    {
                        "input_wav": f.name,
                        "input_sha256": hashlib.sha256(f.read_bytes()).hexdigest(),
                        "lang": lang,
                        "text": word,
                        "origin": "synthetic",
                        "speaker": 0,
                        "tts": voice.tts_engine(lang),
                        "rate": 0,
                        "seconds": check_audio(f),
                    }
                )
    finally:
        voice.close()
    directory.with_suffix(".json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )


if __name__ == "__main__":
    generate()
