"""Paired acoustics on known v8 prompts. External eSpeak results remain unchanged."""
import argparse
import json
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from scripts.voice_neural_control import sha, save, local_voice, speech, VOICES
from scripts.voice_ort import SEED, load
import onnxruntime as ort

ort.disable_telemetry_events()
SUITE = ROOT / "tests/fresh-v8.json"
AUDIO_SHA = "bbdc1903ad3775146bdeb092da9741ff4cee2a2b82cb6911cd125923d02b0b2d"
PROMPTS = "acd851d47472831f09a2d6b882245ef849b86420832a0fb3039392c5a8f9c001"
WAV = ROOT / "build/paired-v8-audio"
MANIFEST = WAV / "manifest.json"
MODES = {"ru": (1, 0), "kk": (-1, 2)}


def inputs():
    assert sha(SUITE) == PROMPTS
    cases = json.loads(SUITE.read_bytes())["cases"]
    assert len(cases) == 16
    for language in ("ru", "kk"):
        for case in cases:
            for n, step in enumerate(case[language], 1):
                yield f'{language}/{case["id"]}-{n}.wav', step


def verify(info):
    assert sha(MANIFEST) == AUDIO_SHA, "Use the frozen Piper recordings"
    assert sha(SUITE) == info["cases_sha256"] == PROMPTS
    assert len(info["files"]) == 50
    for name, step in inputs():
        item = info["files"][name]
        lang = step.get("input_lang", step["voice"])
        assert MODES[lang] == (item["rate"], item["speaker"])
        assert item["language"] == lang and item["model"] == VOICES[lang]
        assert item["sha256"] == sha(WAV / name) != sha(ROOT / "evidence/external-v8" / name)
        assert speech.check_audio(WAV / name) > 0
    print("paired inputs", len(info["files"]), sha(MANIFEST), flush=True)


def render():
    WAV.mkdir(exist_ok=True)
    if MANIFEST.exists():
        verify(json.loads(MANIFEST.read_bytes()))
        return
    info = dict(cases_sha256=PROMPTS, origin="synthetic", synthesizer="Piper",
                seed=SEED, threads=1, processor="CPU", files={})
    voice = local_voice()
    try:
        for name, step in inputs():
            lang = step.get("input_lang", step["voice"])
            rate, speaker = MODES[lang]
            model = VOICES[lang]
            folder = ROOT / "models" / ("tts-" + lang)
            if lang not in voice._process.models.piper:
                voice._process.models.piper[lang] = load(folder / (model + ".onnx"), 1)
            out = WAV / name
            out.parent.mkdir(exist_ok=True)
            voice.speak(step["input"], rate, threading.Event(), out, lang, speaker)
            info["files"][name] = dict(
                language=lang, rate=rate, speaker=speaker, model=model,
                duration_s=speech.check_audio(out), sha256=sha(out),
            )
    finally:
        voice.close()
    save(MANIFEST, info)
    verify(info)


def compare(v):
    from acceptance import stats

    version = "0.2." + v[-1]
    verify(json.loads(MANIFEST.read_bytes()))
    info = json.loads((ROOT / "evidence/archives.json").read_bytes())["Samgai-macOS-arm64.zip"]
    assert info["sha256"] == sha(ROOT / "dist/release/Samgai-macOS-arm64.zip")
    report = dict(version=version, archive_sha256=info["sha256"], suite=PROMPTS,
                  neural_inputs_sha256=sha(MANIFEST), metrics={}, hashes={})
    for kind, log, incoming in (
        ("piper", f"paired-v8-{v}", WAV),
        ("espeak", "v8-wav", ROOT / "evidence/external-v8"),
    ):
        path = ROOT / "build" / (log + ".json")
        assert path.exists()
        data = json.loads(path.read_bytes())
        assert data["llm"] and data["asr"] == "giga-vosk" and data["quick"]
        assert data["fresh_v8"] and data["sha256"] == PROMPTS and data["origin"] == "synthetic"
        for expected, actual in (("runtime_sha256", "engine"), ("demo_sha256", "demo.sqlite"),
                                 ("manifest_sha256", "manifest")):
            assert info[expected] == data["files"]["installed/" + actual]
        report["hashes"][kind] = sha(path)
        group = report["metrics"][kind] = {}
        for lang in ("ru", "kk"):
            rows = data["results"][lang]
            assert len(rows) == 16 and all(c["status"] in ("PASS", "FAIL") for c in rows)
            assert all(c["dialogue"] == "installed" for c in rows)
            by_name = {f'{lang}/{c["id"]}-{i}.wav': s for c in rows
                       for i, s in enumerate(c["steps"], 1)}
            assert len(by_name) == 25
            for name, step in inputs():
                if name.startswith(lang + "/"):
                    row = by_name[name]
                    assert row["input"] == step["input"] and row["expected"] == step["actions"]
                    assert row["input_sha256"] == sha(incoming / name)
                    assert row["output_sha256"] == sha(path.with_suffix(".audio") / name)
            summary = stats(rows)
            assert summary == data["summary"][lang]
            summary.pop("timing_ms", None)
            group[lang] = summary
            print(kind, lang, summary)
    save(ROOT / f"evidence/paired-v8-{v}.json", report)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("stage", choices=["render", "027", "028"])
    args = p.parse_args()
    render() if args.stage == "render" else compare(args.stage)
