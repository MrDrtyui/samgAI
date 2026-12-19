"""Synthesize the locked unseen set with eSpeak NG's CPU formant voices, never with Piper."""

import argparse
import ctypes as c
import hashlib
import importlib.metadata
import importlib.util
import json
import re
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from acceptance import load_cases
from speech import check_audio


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class Formants:
    def __init__(self):
        directory = Path(importlib.util.find_spec("piper_tts").origin).resolve().parent
        bridge = directory / "espeakbridge.so"
        self.data = directory / "espeak-ng-data"
        self.lib = c.CDLL(str(bridge))
        callback_type = c.CFUNCTYPE(c.c_int, c.c_void_p, c.c_int, c.c_void_p)
        for name, args, result in [
            ("Initialize", [c.c_int, c.c_int, c.c_char_p, c.c_int], c.c_int),
            ("SetVoiceByName", [c.c_char_p], c.c_int),
            ("SetSynthCallback", [callback_type], None),
            (
                "Synth",
                [
                    c.c_char_p,
                    c.c_size_t,
                    c.c_uint,
                    c.c_int,
                    c.c_uint,
                    c.c_uint,
                    c.c_void_p,
                    c.c_void_p,
                ],
                c.c_int,
            ),
            ("Info", [c.POINTER(c.c_char_p)], c.c_char_p),
            ("Terminate", [], c.c_int),
        ]:
            fn = getattr(self.lib, "espeak_" + name)
            fn.argtypes = args
            fn.restype = result
        # AUDIO_OUTPUT_SYNCHRONOUS emits signed PCM16 through a callback only.
        self.rate = self.lib.espeak_Initialize(2, 0, bytes(self.data), 0x8000)
        if self.rate <= 0:
            raise RuntimeError("eSpeak NG initialization failed")
        actual = c.c_char_p()
        version = self.lib.espeak_Info(c.byref(actual))
        if Path(actual.value.decode()).resolve() != self.data:
            raise ValueError("unexpected voice data")
        self.callback = callback_type(self.emit)
        self.lib.espeak_SetSynthCallback(self.callback)
        self.metadata = dict(
            origin="synthetic",
            synthesizer="eSpeak NG",
            version=version.decode(),
            type="formant",
            shared_phonemizer="eSpeak NG",
            neural_piper=False,
            container="piper-tts " + importlib.metadata.version("piper-tts"),
            library_sha256=digest(bridge),
            sample_rate_hz=self.rate,
            voices={
                lang: dict(
                    id=lang,
                    language_file_sha256=digest(self.data / "lang" / group / lang),
                    dictionary_sha256=digest(self.data / (lang + "_dict")),
                )
                for lang, group in (("ru", "zle"), ("kk", "trk"))
            },
        )

    def emit(self, buf, n, events):
        if buf and n > 0:
            self.output.extend(c.string_at(buf, n * 2))
        return 0

    def render(self, path, text, lang):
        if (
            lang not in self.metadata["voices"]
            or self.lib.espeak_SetVoiceByName(lang.encode()) != 0
        ):
            raise ValueError("voice unavailable")
        self.output = bytearray()
        raw = text.encode("utf8")
        # UTF-8, sentence-final pause. SSML and embedded phoneme input are disabled.
        if (
            self.lib.espeak_Synth(raw, len(raw) + 1, 0, 1, 0, 0x1001, None, None) != 0
            or not self.output
        ):
            raise RuntimeError("eSpeak failed")
        path.parent.mkdir(exist_ok=True, parents=True)
        with wave.open(str(path), "wb") as writer:
            writer.setnchannels(1)
            writer.setsampwidth(2)
            writer.setframerate(self.rate)
            writer.writeframes(self.output)
        return check_audio(path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "build/external")
    args = parser.parse_args()
    test_sha, cases = load_cases(unseen=True)
    voice = Formants()
    manifest = voice.metadata
    manifest.update(cases_sha256=test_sha, files={})
    try:
        for lang in ("ru", "kk"):
            n = 0
            for case in cases:
                if case["layer"] != "speech":
                    continue
                if not re.fullmatch(r"[A-Za-z0-9_-]+", case["id"]):
                    raise ValueError("unsafe id")
                for i, step in enumerate(case[lang], 1):
                    source = step.get("input_lang", step["voice"])
                    rel = Path(lang) / f"{case['id']}-{i}.wav"
                    path = args.output / rel
                    if path.exists():
                        raise FileExistsError("Choose another output folder")
                    n += 1
                    duration = voice.render(path, step["input"], source)
                    manifest["files"][rel.as_posix()] = dict(
                        voice=source, duration_s=duration, sha256=digest(path)
                    )
            print(lang, n, flush=True)
        out = args.output / "manifest.json"
        out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), "utf8")
        print(digest(out))
    finally:
        voice.lib.espeak_Terminate()


if __name__ == "__main__":
    main()
