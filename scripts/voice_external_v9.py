"""Render or verify the frozen fresh-v9 formant speech corpus, without model inference."""

import argparse
from array import array
import ctypes as c
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import re
import unicodedata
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

FROZEN = "2ec5ed9ac4005e7971860da1ca20785f336b1c7239f6d9e8297151f6d945df63"
MANIFEST = "ab804ce3eac3c9bd7db204fa4cc8ee8f495254fbab6362a1c3dba511a93efac3"
PROFILES = {"ru": ("antonio", 157, 51), "kk": ("anika", 160, 48)}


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
    path = ROOT / "tests/fresh-v9.json"
    lock = path.with_suffix(".sha256").read_text("utf8").split()
    if lock != [FROZEN, "tests/fresh-v9.json"] or digest(path) != FROZEN:
        raise ValueError("fresh-v9 digest mismatch")
    cases = json.loads(path.read_bytes())["cases"]
    if [x["id"] for x in cases] != [f"U{i}" for i in range(801, 817)]:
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


class VoiceHeader(c.Structure):
    """Public prefix of espeak_VOICE."""
    _fields_ = [("name", c.c_char_p), ("languages", c.c_char_p), ("identifier", c.c_char_p)]


class AlternateFormants(Formants):
    """Use the original synchronous callback and alternate eSpeak NG voices."""

    def __init__(self):
        super().__init__()
        self.lib.espeak_GetCurrentVoice.argtypes = []
        self.lib.espeak_GetCurrentVoice.restype = c.POINTER(VoiceHeader)
        self.lib.espeak_ng_SetRandSeed.argtypes = [c.c_long]
        self.lib.espeak_ng_SetRandSeed.restype = None
        self.metadata["seed"] = 82891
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
        voice = self.lib.espeak_GetCurrentVoice()
        if not voice or voice.contents.identifier.split(b"/")[-1] != profile["id"].encode():
            raise RuntimeError("Requested eSpeak variant is not active")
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


def key(text):
    clean = unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")
    return " ".join(re.findall(r"[^\W_]+", clean))


def pcm_sha(path):
    with wave.open(str(path), "rb") as wav:
        return hashlib.sha256(wav.readframes(wav.getnframes())).hexdigest()


def audit(root, directory, records, profile):
    """Check for data reuse without printing questions, answers or transcriptions."""
    tests = root / "tests"
    old = set()
    for name in ("acceptance-independent-v1", "acceptance-v1", "unseen",
                 *(f"fresh-v{i}" for i in range(2, 9))):
        doc = json.loads((tests / (name + ".json")).read_bytes())
        old.update(
            key(step["input"])
            for case in doc["cases"]
            for lang in PROFILES
            for step in case[lang]
            if step.get("input")
        )
    queries = {key(text) for _, _, text in records}
    if len(queries) != 50 or "" in queries or old & queries:
        raise ValueError("Repeated query")
    old_cases = json.loads((tests / "fresh-v8.json").read_bytes())
    new_cases = json.loads((ROOT / "tests/fresh-v9.json").read_bytes())
    # Compare the complete schema and rubric, ignoring only IDs and actual prompts.
    for doc in (old_cases, new_cases):
        for case in doc["cases"]:
            del case["id"]
            for lang in PROFILES:
                for step in case[lang]:
                    del step["input"]
    if old_cases != new_cases:
        raise ValueError("Unexpected change in test criteria")

    variants = {voice["variant_sha256"] for voice in profile["voices"].values()}
    if len(variants) != 2:
        raise ValueError("Expected two different variants")
    current = {digest(directory / rel) for rel, _, _ in records}
    samples = {pcm_sha(directory / rel) for rel, _, _ in records}
    if len(samples) != 50:
        raise ValueError("Repeated PCM in new corpus")
    checked = 0
    for index in range(1, 9):
        folder = root / "build" / ("external" if index == 1 else f"external-v{index}")
        manifest = json.loads((folder / "manifest.json").read_bytes())
        source = tests / ("unseen.json" if index == 1 else f"fresh-v{index}.json")
        if manifest["cases_sha256"] != digest(source):
            raise ValueError("Prior manifest references a different test form")
        if len(manifest["files"]) != 50:
            raise ValueError("Unexpected prior corpus size")
        if variants & {v.get("variant_sha256") for v in manifest["voices"].values()}:
            raise ValueError("Voice variant previously used")
        for rel, entry in manifest["files"].items():
            audio = folder / rel
            sha = digest(audio)
            if sha != entry["sha256"] or sha in current or pcm_sha(audio) in samples:
                raise ValueError("Prior WAV changed or repeated")
            checked += 1
    print(f"Rubric matches v8. No overlap with {len(old)} unique queries or {checked} prior WAV and PCM streams.")


def main():
    parser = argparse.ArgumentParser()
    default = ROOT if ROOT.name == "independent-028" else ROOT / "build"
    parser.add_argument("--output", type=Path, default=default / "external-v9")
    parser.add_argument(
        "--prior-root", type=Path, help="Audit against a project with prior tests and WAVs"
    )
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
        if args.prior_root:
            audit(args.prior_root, args.output, records, profile)
    finally:
        synth.lib.espeak_Terminate()


if __name__ == "__main__":
    main()
