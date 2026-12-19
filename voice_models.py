"""Pinned voice assets. Called only by the offline package builder/checker."""

import hashlib
import json
import threading
from pathlib import Path

REVISION = "0ca208afc2a2ee102b1e961e72e0a7e4907be3d0"
VOICES = {"kk": "kk_KZ-issai-high", "ru": "ru_RU-denis-medium"}
SPECS = {}
for lang, voice in VOICES.items():
    prefix = lang + "/" + voice.replace("-", "/")
    SPECS["tts-" + lang] = (
        "rhasspy/piper-voices",
        [
            prefix + "/" + name
            for name in (voice + ".onnx", voice + ".onnx.json", "MODEL_CARD")
        ],
    )
HASHES = {
    "kk_KZ-issai-high.onnx": "4dee767c893e8535da821447d12cb030e3569e11254c14030a1da5d8b2222c16",
    "ru_RU-denis-medium.onnx": "879bc365cb14d1380e3f5ed6044162ccf54c99f6161871569b7f830aec3ce841",
    "kk_KZ-issai-high.onnx.json": "eb145ac8712b87beda9f0266e95b98cad76acce89d4626cd8b1408234e9842f0",
    "ru_RU-denis-medium.onnx.json": "5891b94580ae739a8cdc5d17591db6800333f85164d13599aca893883d99b9eb",
}
FAILURE = {
    "ru": "Ошибка голосового модуля. Пожалуйста, позовите сотрудника.",
    "kk": "Дауыс жүйесінде ақау бар. Қызметкерді шақырыңыз.",
}


def validate(root):
    for lang, name in VOICES.items():
        directory = Path(root) / ("tts-" + lang)
        for ext in (".onnx", ".onnx.json"):
            path = directory / (name + ext)
            with path.open("rb") as stream:
                if (
                    hashlib.file_digest(stream, "sha256").hexdigest()
                    != HASHES[path.name]
                ):
                    raise ValueError("Piper SHA256 " + path.name)
        card = (directory / "MODEL_CARD").read_text(encoding="utf-8")
        if not all(
            word in card
            for word in (
                ("Kazakh", "CC-BY-4.0", "scratch") if lang == "kk" else ("CC0", "rdh")
            )
        ):
            raise ValueError("Piper MODEL_CARD " + name)
        cfg = json.loads(path.read_text("utf-8"))
        if cfg["espeak"]["voice"] != lang or not cfg["phoneme_id_map"]:
            raise ValueError("Piper eSpeak " + name)
    return True


def emergency(root):
    from speech import Voice, check_audio

    voice = Voice(root)
    voice.allowed = True
    cancel = threading.Event()
    try:
        for lang, text in FAILURE.items():
            dest = Path(root) / "models" / ("tts-" + lang) / "emergency.wav"
            if dest.exists():
                check_audio(dest)
                continue
            voice.speak(text, 0, cancel, dest, lang)
            check_audio(dest)
    finally:
        voice.close()
