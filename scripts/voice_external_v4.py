"""Render or verify the frozen fresh-v4 formant speech corpus, without model inference."""

import argparse
import ctypes as c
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
sys.path.insert(0, str(ROOT))
from scripts.voice_external import Formants, digest
from speech import check_audio

FROZEN = "b42614061f11a213527e5cac073faaeabef57ef111ded325695aba556a45a0b5"
MANIFEST = "a8008889d40346384a3bc6f9e72aa95a2cdf3b9b0cf119c16f3079e61645e4ee"
PROFILES = {"ru": ("f1", 160, 49), "kk": ("m3", 159, 51)}


def corpus():
    path = ROOT / "tests/fresh-v4.json"
    lock = path.with_suffix(".sha256").read_text("utf8").split()
    if lock != [FROZEN, "tests/fresh-v4.json"] or digest(path) != FROZEN:
        raise ValueError("fresh-v4 digest mismatch")
    cases = json.loads(path.read_bytes())["cases"]
    if [x["id"] for x in cases] != [f"U{i}" for i in range(301, 317)]:
        raise ValueError("Invalid case list")
    for lang in PROFILES:
        for case in cases:
            for i, step in enumerate(case[lang], 1):
                yield f"{lang}/{case['id']}-{i}.wav", lang, step["input"]


class AlternateFormants(Formants):
    """Use the original synchronous callback and alternate eSpeak NG voices."""

    def __init__(self):
        super().__init__()
        self.lib.espeak_ng_SetRandSeed.argtypes = [c.c_long]
        self.lib.espeak_ng_SetRandSeed.restype = None
        self.metadata["seed"] = 14879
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
    print(len(hashes), "WAV verified. Manifest SHA-256", MANIFEST)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "build/external-v4")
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
