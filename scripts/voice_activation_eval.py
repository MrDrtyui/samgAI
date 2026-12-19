"""Synthetic holdout. Kazakh voices 1 and 5 are not used to enroll the detector."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from speech import Voice, load_wav
from voice_activation import LABELS, Detector


def measure_flow(voice, pcm, lang):
    """Use the actual decision paths with a single clip in place of a physical stream."""
    from unittest.mock import patch

    voice.wake_enabled = True
    cancel = threading.Event()
    with patch.object(voice, "_capture", return_value=pcm):
        wake = voice.wake(cancel)
    stopped, interrupted = threading.Event(), threading.Event()
    clips = iter([pcm])

    def capture(*args):
        sample = next(clips, None)
        if sample is None:
            stopped.set()
        return sample

    voice.on_interrupt = interrupted.set
    with patch.object(voice, "_capture", side_effect=capture):
        voice._interrupt(stopped, cancel, None, None, lang, "")
    return wake, interrupted.is_set()


def run():
    p = argparse.ArgumentParser()
    p.add_argument("--bundle", type=Path)
    p.add_argument("--flow", action="store_true")
    p.add_argument(
        "--inputs", type=Path, help="Replay an existing directory without synthesis"
    )
    p.add_argument(
        "--output", type=Path, default=ROOT / "evidence/activation-after.json"
    )
    args = p.parse_args()
    root = args.bundle.resolve() / "Contents/Resources" if args.bundle else ROOT
    detector = Detector(root / "models/activation/templates.npz")
    voice = Voice(root)
    voice.allowed = True
    out = []
    try:
        with tempfile.TemporaryDirectory() as work:
            if args.bundle:
                binary = root / "Samgai"
                checksum = hashlib.sha256(binary.read_bytes()).hexdigest()

                def spawn():
                    return subprocess.Popen(
                        [binary, "--voice-worker"],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        cwd=work,
                        env=dict(
                            os.environ,
                            HF_HUB_OFFLINE="1",
                            SAMGAI_HOME=work,
                            SAMGAI_AUDIT="1",
                        ),
                    )

                voice._process._spawn = spawn
            wav_dir = args.inputs or (
                args.output.with_suffix("") if args.flow else Path(work)
            )
            if not args.inputs:
                wav_dir.mkdir(exist_ok=True, parents=True)
            for lang, speaker in [("kk", 1), ("kk", 5), ("ru", 0)]:
                negative = (
                    [
                        "Самал",
                        "Самғат",
                        "Сәлем",
                        "Қайда?",
                        "Су",
                        "Дауыс",
                        "Бірінші",
                        "Үш",
                        "Қазақ",
                        "Көмек",
                        "Тізім",
                    ]
                    if lang == "kk"
                    else [
                        "Сама",
                        "Смогу",
                        "Здравствуйте",
                        "Вода",
                        "Два",
                        "Да",
                        "Сказка",
                        "В Лазурске",
                        "Список",
                        "Право",
                        "Помощь",
                    ]
                )
                for i, text in enumerate(list(LABELS[lang]) + negative):
                    rate = 1
                    wav = wav_dir / f"{lang}-{speaker}-{i:02d}.wav"
                    if not wav.exists():
                        if args.inputs:
                            raise FileNotFoundError(wav)
                        voice.speak(text, rate, threading.Event(), wav, lang, speaker)
                    pcm = load_wav(wav)
                    allowed = LABELS["kk"] + LABELS["ru"]
                    label, score = detector.match(pcm, allowed, 1.0)
                    accepted, _ = detector.match(pcm, allowed)
                    out.append(
                        dict(
                            lang=lang,
                            speaker=speaker,
                            rate=rate,
                            text=text,
                            expected=text if i < 3 else "",
                            label=label,
                            distance=score,
                            accepted=accepted,
                        )
                    )
                    if args.flow:
                        wake, barge = measure_flow(voice, pcm, lang)
                        out[-1].update(
                            wake=wake,
                            expected_wake=i == 0,
                            barge=barge,
                            expected_barge=i in (0, 1),
                            input_sha256=hashlib.sha256(wav.read_bytes()).hexdigest(),
                            input_wav=wav.name,
                            packaged_worker_sha256=checksum if args.bundle else None,
                            physical_audio=False,
                            origin="synthetic",
                        )
                    print(lang, speaker, text, label, round(score, 3), flush=True)
            if (
                args.bundle
                and checksum != hashlib.sha256(binary.read_bytes()).hexdigest()
            ):
                raise RuntimeError("bundle changed during test")
        args.output.write_text(json.dumps(out, ensure_ascii=False, indent=2), "utf8")
    finally:
        voice.close()


if __name__ == "__main__":
    run()
