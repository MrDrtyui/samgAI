"""Controlled voice and recognition comparison, outside the acceptance set."""

import argparse
import hashlib
import json
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from audio_test import HINTS
from engine import normalize
from speech import ENGINE, Recognition, Voice, check_audio, load_wav
from voice_text import pronounce
from voice_worker import normalized

TASKS = {
    "ru": [
        ("Выбор языка", "Русский."),
        ("Команда", "Самгау."),
        ("Число", "Участок номер сто двадцать три."),
        ("Число", "Где участок номер сорок пять?"),
        ("Фамилия", "Данияр Облачный."),
        ("Фамилия", "Алина Сказочная."),
        ("Город", "В Лазурске."),
        ("Город", "Янтарск."),
        ("Свободная речь", "Подскажите, где я могу взять наушники?"),
        ("Свободная речь", "Можно попить воды?"),
    ],
    "kk": [
        ("Выбор языка", "Қазақша."),
        ("Команда", "Самғау."),
        ("Число", "Жүз жиырма үш нөмірлі учаске."),
        ("Число", "Қырық бесінші учаске қайда?"),
        ("Фамилия", "Данияр Облачный."),
        ("Фамилия", "Алина Сказочная."),
        ("Город", "Лазурск қаласында."),
        ("Город", "Янтарск."),
        ("Свободная речь", "Айтыңызшы, құлаққапты қай жерден алуға болады?"),
        ("Свободная речь", "Су ішуге бола ма?"),
    ],
}


def wer(a, b):
    x, y = normalized(a).split(), normalized(b).split()
    d = list(range(len(y) + 1))
    for i, w in enumerate(x):
        n = [i + 1]
        for j, v in enumerate(y):
            n.append(min(d[j + 1] + 1, n[-1] + 1, d[j] + (w != v)))
        d = n
    return d[-1], len(x)


def run():
    p = argparse.ArgumentParser()
    p.add_argument(
        "--engine",
        choices=["vosk", "vosk-large", ENGINE, "whisper.cpp"],
        default="vosk",
    )
    p.add_argument("--hint", action="store_true")
    p.add_argument(
        "--large-model",
        type=Path,
        default=ROOT / "build/audio/experimental/vosk-large-kk",
    )
    p.add_argument("--voices", nargs="+", type=int, default=list(range(6)))
    args = p.parse_args()
    out = ROOT / "evidence/asr-inputs"
    out.mkdir(exist_ok=True, parents=True)
    report = (
        ROOT
        / "evidence"
        / (args.engine + ("-hint" if args.hint else "-plain") + ".json")
    )
    data = dict(
        engine=args.engine,
        hints=HINTS if args.hint else {},
        origin="synthetic",
        results={},
    )
    voice = Voice(ROOT)
    voice.allowed = True
    voice.engine = args.engine
    scratch = None
    if args.engine == "vosk-large":
        # The large evaluation copy never changes the manifest of the shipped models.
        model = args.large_model.resolve()
        if not (model / "am/final.mdl").is_file():
            raise FileNotFoundError(model / "am/final.mdl")
        data["runtime"] = "vosk-model-kz-0.42"
        with (model / "am/final.mdl").open("rb") as f:
            data["acoustic_sha256"] = hashlib.file_digest(f, "sha256").hexdigest()
        scratch = tempfile.TemporaryDirectory()
        voice._process.root = Path(scratch.name)
        assets = Path(scratch.name) / "models"
        assets.mkdir()
        for part in ["runner", "vosk-ru", "tts-kk"]:
            (assets / part).symlink_to(ROOT / "models" / part, target_is_directory=True)
        (assets / "vosk-large-kk").symlink_to(model, target_is_directory=True)
    if args.engine == "whisper.cpp":
        from pywhispercpp.model import Model

        model = ROOT / "build/audio/experimental/ggml-tiny-q5_1.bin"
        if (
            hashlib.sha256(model.read_bytes()).hexdigest()
            != "818710568da3ca15689e31a743197b520007872ff9576237bda97bd1b469c3d7"
        ):
            raise ValueError("whisper.cpp SHA256")
        data["runtime"] = "pywhispercpp 1.5.1, whisper.cpp 1.8.5 ggml-tiny-q5_1"
        tiny = Model(
            str(model),
            n_threads=4,
            context_params={"use_gpu": False},
            translate=False,
            no_context=True,
            print_progress=False,
            print_realtime=False,
            print_timestamps=False,
            temperature=0.0,
        )
    try:
        for lang in ("ru", "kk"):
            if args.engine == "vosk-large" and lang == "ru":
                continue
            for speaker in [0] if lang == "ru" else args.voices:
                rows = []
                code = lang + "-" + str(speaker)
                for j, (group, text) in enumerate(TASKS[lang]):
                    wav = out / f"{code}-{j}.wav"
                    if not wav.exists():
                        voice.speak(text, 0, threading.Event(), wav, lang, speaker)
                    samples = load_wav(wav)
                    start = time.perf_counter()
                    if args.engine == "whisper.cpp":
                        result = tiny.transcribe(
                            samples,
                            language=lang,
                            initial_prompt=HINTS[lang] if args.hint else "",
                        )
                        hit = Recognition(
                            " ".join(r.text for r in result).strip(), lang, args.engine
                        )
                    else:
                        hit = voice.transcribe(
                            samples, lang, hints=HINTS[lang] if args.hint else ""
                        )
                    spoken = pronounce(text, voice.dictionary, lang)
                    errors, n = wer(spoken, hit.text)
                    row = dict(
                        group=group,
                        prompt=text,
                        **vars(hit),
                        asr_ms=round((time.perf_counter() - start) * 1000, 1),
                        duration=check_audio(wav),
                        word_errors=errors,
                        words=n,
                        exact=normalize(hit.text) == normalize(spoken),
                    )
                    row["normalized_errors"], row["normalized_words"] = wer(
                        normalize(spoken), normalize(hit.text)
                    )
                    row["input_sha256"] = hashlib.sha256(wav.read_bytes()).hexdigest()
                    if group == "Число":
                        row["number_correct"] = re.findall(
                            r"\d+", normalize(hit.text)
                        ) == re.findall(r"\d+", normalize(spoken))
                    rows.append(row)
                count = sum(r["words"] for r in rows)
                errors = sum(r["word_errors"] for r in rows)
                data["results"][code] = dict(
                    word_errors=errors, words=count, wer=errors / count, rows=rows
                )
                print(
                    code,
                    errors,
                    count,
                    errors / count,
                    [r["text"] for r in rows],
                    flush=True,
                )
                report.write_text(
                    json.dumps(data, indent=2, ensure_ascii=False), "utf8"
                )
    finally:
        voice.close()
        if scratch is not None:
            scratch.cleanup()


if __name__ == "__main__":
    run()
