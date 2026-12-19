"""Render or verify the frozen fresh-v6 formant speech corpus, without model inference."""

import argparse
from array import array
import ctypes as c
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import sys
import wave
from pathlib import Path

for key in (
    "VECLIB_MAXIMUM_THREADS",
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
):
    os.environ[key] = "1"

ROOT = Path(__file__).resolve().parents[1]

FROZEN = "174517bb4278976f96200e06e56dcec0aebd630d622277b373a64560cb1e2eff"
MANIFEST = "1a59ed50378f7f423a619443580a3dcaaef0107d5247281d51c54a1db25ffd2c"
PROFILES = {"ru": ("f5", 154, 48), "kk": ("m5", 158, 54)}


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


def check_audio(path):
    """Check the original PCM stream without ASR, resampling or the app."""
    with wave.open(str(path), "rb") as f:
        if f.getnchannels() != 1 or f.getsampwidth() != 2 or f.getcomptype() != "NONE":
            raise ValueError(f"Invalid WAV: {path}")
        rate = f.getframerate()
        frames = f.getnframes()
        raw = f.readframes(frames)
    samples = array("h", raw)
    if sys.byteorder != "little":
        samples.byteswap()
    if len(samples) != frames or not 0.25 <= frames / rate <= 30:
        raise ValueError(f"Invalid or truncated PCM: {path}")
    if sum(x * x for x in samples) < len(samples) * 100**2:
        raise ValueError(f"Quiet or silent PCM: {path}")
    return frames / rate


def corpus():
    path = ROOT / "tests/fresh-v6.json"
    lock = path.with_suffix(".sha256").read_text("utf8").split()
    if lock != [FROZEN, "tests/fresh-v6.json"] or digest(path) != FROZEN:
        raise ValueError("fresh-v6 digest mismatch")
    cases = json.loads(path.read_bytes())["cases"]
    if [x["id"] for x in cases] != [f"U{i}" for i in range(501, 517)]:
        raise ValueError("Invalid case list")
    for lang in PROFILES:
        if sum(len(c[lang]) for c in cases) != 25:
            raise ValueError("Invalid turn count")
        for case in cases:
            for i, step in enumerate(case[lang], 1):
                # Each directory uses the initial language of the dialogue.
                # After a switch the next questions use the newly selected language.
                speaker = step.get("input_lang", step["voice"])
                if speaker not in PROFILES or step["locale"] != step["voice"] + "-KZ":
                    raise ValueError("Invalid input or output language")
                yield f"{lang}/{case['id']}-{i}.wav", speaker, step["input"]


class AlternateFormants(Formants):
    """Use the original synchronous callback and alternate eSpeak NG voices."""

    def __init__(self):
        super().__init__()
        self.lib.espeak_ng_SetRandSeed.argtypes = [c.c_long]
        self.lib.espeak_ng_SetRandSeed.restype = None
        self.metadata["seed"] = 38651
        self.lib.espeak_ng_SetRandSeed(self.metadata["seed"])
        self.lib.espeak_SetParameter.argtypes = [c.c_int] * 3
        self.lib.espeak_SetParameter.restype = c.c_int
        self.lib.espeak_GetParameter.argtypes = [c.c_int] * 2
        self.lib.espeak_GetParameter.restype = c.c_int
        for lang, (variant, speed, pitch) in PROFILES.items():
            self.metadata["voices"][lang].update(
                id=lang + "+" + variant,
                variant_sha256=digest(self.data / "voices" / "!v" / variant),
                rate_wpm=speed,
                pitch=pitch,
            )

    def render(self, path, text, lang):
        profile = self.metadata["voices"][lang]
        if self.lib.espeak_SetVoiceByName(profile["id"].encode()):
            raise RuntimeError("eSpeak voice unavailable")
        # Absolute espeakRATE and espeakPITCH. Read back after each voice change.
        for key, value in ((1, profile["rate_wpm"]), (3, profile["pitch"])):
            if (
                self.lib.espeak_SetParameter(key, value, 0)
                or self.lib.espeak_GetParameter(key, 1) != value
            ):
                raise RuntimeError("eSpeak profile not active")
        self.output = bytearray()
        raw = text.encode("utf8")
        if (
            self.lib.espeak_Synth(raw, len(raw) + 1, 0, 1, 0, 0x1001, None, None)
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


def verify(directory, records, expected):
    path = directory / "manifest.json"
    manifest = json.loads(path.read_bytes())
    files = manifest.pop("files")
    names = {rel for rel, _, _ in records}
    present = {
        p.relative_to(directory).as_posix() for p in directory.rglob("*") if p.is_file()
    }
    if (
        manifest != expected
        or set(files) != names
        or present != names | {"manifest.json"}
    ):
        raise ValueError("Profile, corpus or file list mismatch")
    hashes = set()
    for rel, lang, _ in records:
        audio = directory / rel
        with wave.open(str(audio), "rb") as reader:
            if reader.getparams()[:3] != (1, 2, manifest["sample_rate_hz"]):
                raise ValueError("Invalid PCM format: " + rel)
        sha = digest(audio)
        if sha in hashes or files[rel] != {
            "voice": lang,
            "duration_s": check_audio(audio),
            "sha256": sha,
        }:
            raise ValueError("Repeated or mismatched audio: " + rel)
        hashes.add(sha)
    if digest(path) != MANIFEST:
        raise ValueError("Manifest differs from the frozen eSpeak NG macOS arm64 run")
    print(len(hashes), "WAV verified. Manifest SHA-256", digest(path))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "build/external-v6")
    parser.add_argument("--verify", action="store_true", help="Check without rendering")
    args = parser.parse_args()
    records = list(corpus())
    synth = AlternateFormants()
    try:
        profile = dict(synth.metadata, cases_sha256=FROZEN)
        if not args.verify:
            args.output.mkdir(parents=True, exist_ok=False)
            files = {}
            for rel, lang, text in records:
                path = args.output / rel
                duration = synth.render(path, text, lang)
                files[rel] = {
                    "voice": lang,
                    "duration_s": duration,
                    "sha256": digest(path),
                }
            (args.output / "manifest.json").write_text(
                json.dumps(dict(profile, files=files), ensure_ascii=False, indent=2),
                "utf8",
            )
        verify(args.output, records, profile)
    finally:
        synth.lib.espeak_Terminate()


if __name__ == "__main__":
    main()
