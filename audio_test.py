"""Контрольный тест на вымышленных фразах. Никогда не записывает посетителей."""

import argparse
import hashlib
import json
import platform
import statistics
import tempfile
import threading
import time
from pathlib import Path

from engine import Encoder, Index, normalize
from materials import Store, demo
from models import verify
from router import Router
from session import Dialogue
from speech import ENGINE, Voice, check_audio, load_wav
from voice_models import HASHES, VOICES
from voice_text import pronounce

ROOT = Path(__file__).resolve().parent
EXAMPLES = {
    "kk": [
        ("Құлаққапты кім береді?", "search_law", "қызметкер", "2-1"),
        ("Дереккөзді атаңыз.", "read_source", "2-1", "2-1"),
        ("Қайдан су ішуге болады?", "search_law", "ауызсу", "4"),
        ("Жүз жиырма үш нөмірлі учаске қайда?", "clarify", "қала", ""),
        ("Лазурск қаласында.", "find_precinct", "облачная", ""),
    ],
    "ru": [
        ("Кто выдаёт наушники?", "search_law", "сотрудник", "2-1"),
        ("Назови источник.", "read_source", "2-1", "2-1"),
        ("Где можно попить воды?", "search_law", "вода", "4"),
        ("Участок номер сто двадцать три где находится?", "clarify", "город", ""),
        ("В Лазурске.", "find_precinct", "облачная", ""),
    ],
}
NAMES = {
    "kk": [
        "Ә. І. Мырзағалиев. Құнанбай Тұңғыш, № 123.",
        "Данияр Облачный.",
        "Самғау.",
        "Қазақша.",
        "Қазақша жауап беріңіз.",
    ],
    "ru": [
        "А. М. Соловьёв. Тихонов, № 123.",
        "Данияр Облачный.",
        "Самгау.",
        "Русский.",
        "Ответь по-русски.",
    ],
}
HINTS = {
    "kk": "Самғау, Қазақша, сайлау, учаске, Лазурск, Янтарск, Облачный.",
    "ru": "Самгау, русский, выборы, участок, Лазурск, Янтарск, Облачный.",
}


def milliseconds(start):
    return round(1000 * (time.perf_counter() - start), 2)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class MeasuredRouter(Router):
    def route(self, *args, **kwargs):
        start = time.perf_counter()
        try:
            return super().route(*args, **kwargs)
        finally:
            self.ms = milliseconds(start)


def run(args):
    model_root = ROOT / "models"
    if not args.early:
        verify(model_root)
    output = args.output
    output.mkdir(exist_ok=True, parents=True)
    report = dict(
        origin="synthetic",
        os=platform.platform(),
        python=platform.python_version(),
        engine=args.engine,
        early=args.early,
        playback=args.play,
        llm=sha(model_root / "llm/qwen3-4b.gguf"),
        results={},
    )
    voice = Voice(ROOT)
    voice.engine = args.engine
    voice.allowed = True
    cancel = threading.Event()
    router = MeasuredRouter(model_root, timeout=90)
    encoder = (
        Encoder(model_root / "semantic")
        if (model_root / "semantic/model_quantized.onnx").is_file()
        else None
    )
    report["semantic"] = bool(encoder)

    def save():
        tmp = output / "measurements.tmp"
        tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf8")
        tmp.replace(output / "measurements.json")

    with tempfile.TemporaryDirectory() as td:
        ix = Index(Store(Path(td) / "base.sqlite"), encoder, demo(ROOT))
        try:
            for lang in args.languages:
                voice_path = model_root / ("tts-" + lang) / (VOICES[lang] + ".onnx")
                if sha(voice_path) != HASHES[voice_path.name]:
                    raise ValueError("Piper hash")
                results = report["results"][lang] = dict(
                    voice=voice.tts_engine(lang),
                    voice_sha256=sha(voice_path),
                    probes=[],
                    dialogs=[],
                )
                dest = output / lang
                dest.mkdir(exist_ok=True)
                probes = NAMES[lang] + [q[0] for q in EXAMPLES[lang]]
                clips = []
                for i, prompt in enumerate(probes):
                    wav = dest / f"input-{i:02d}.wav"
                    t = time.perf_counter()
                    voice.speak(
                        prompt,
                        0,
                        cancel,
                        wav,
                        lang,
                        args.speaker if lang == "kk" else 0,
                    )
                    probe = dict(
                        input=wav.name,
                        original=prompt,
                        spoken=pronounce(prompt, voice.dictionary, lang),
                        tts_ms=milliseconds(t),
                        duration_s=check_audio(wav),
                        sha256=sha(wav),
                    )
                    pcm = load_wav(wav)
                    clips.append(pcm)
                    print(lang, prompt, probe["duration_s"], flush=True)
                    if not args.tts_only:
                        for hint in (
                            ["", HINTS[lang]] if args.engine == ENGINE else [""]
                        ):
                            t = time.perf_counter()
                            hit = voice.transcribe(pcm, lang, hints=hint)
                            probe["with_hint" if hint else "asr"] = dict(
                                **vars(hit),
                                ms=milliseconds(t),
                                match=normalize(hit.text) == normalize(probe["spoken"]),
                            )
                            print("ASR", hit, flush=True)
                    results["probes"].append(probe)
                    save()
                if args.tts_only:
                    continue
                for trial in range(args.trials):
                    d = Dialogue(ix, True, router)
                    d.switch(lang)
                    for i, ((expected, action, fact, source), pcm) in enumerate(
                        zip(EXAMPLES[lang], clips[len(NAMES[lang]) :])
                    ):
                        t = time.perf_counter()
                        hit = voice.transcribe(pcm, lang)
                        row = dict(
                            trial=trial,
                            input=results["probes"][len(NAMES[lang]) + i]["input"],
                            expected=expected,
                            asr=vars(hit),
                            asr_ms=milliseconds(t),
                            passed=False,
                        )
                        results["dialogs"].append(row)
                        if not hit.text:
                            row["failure"] = "ASR"
                            save()
                            continue
                        router.ms = 0
                        calls = router.calls
                        start = time.perf_counter()
                        answer = d.respond(hit.text)
                        row.update(
                            dialog_ms=milliseconds(start),
                            llm_ms=router.ms,
                            calls=router.calls - calls,
                            action=d.action,
                            expected_action=action,
                            answer=answer,
                            source=d.last.source,
                        )
                        row["lookup_and_validation_ms"] = round(
                            max(0, row["dialog_ms"] - router.ms), 2
                        )
                        path = dest / f"answer-{trial}-{i:02d}.wav"
                        start = time.perf_counter()
                        if args.play:
                            voice.speak(answer, d.rate, cancel, lang=lang)
                            if voice.first_output:
                                row["until_dac_ms"] = round(
                                    1000 * (voice.first_output - t), 2
                                )
                            start = time.perf_counter()
                        voice.speak(answer, d.rate, cancel, path, lang)
                        row.update(
                            tts_file_ms=milliseconds(start),
                            wav=path.name,
                            output_sha256=sha(path),
                            output_duration_s=check_audio(path),
                        )
                        if not args.play:
                            row["until_file_ms"] = milliseconds(t)
                        if (
                            model_root / ("vosk-" + lang)
                        ).exists() and args.engine != "vosk":
                            row["reverse"] = vars(
                                voice.transcribe(load_wav(path), lang, engine="vosk")
                            )
                        elif (
                            model_root / "asr/model.bin"
                        ).exists() and args.engine == "vosk":
                            row["reverse"] = vars(
                                voice.transcribe(load_wav(path), lang, engine=ENGINE)
                            )
                        row["passed"] = bool(
                            d.action == action
                            and fact in normalize(answer)
                            and source in d.last.source
                            and (
                                action != "search_law" or row["calls"] and d.last.source
                            )
                        )
                        print(
                            lang,
                            hit.text,
                            d.action,
                            answer,
                            d.last.source,
                            row["passed"],
                            flush=True,
                        )
                        save()
                router.close()
                warm = [r for r in results["dialogs"] if r["trial"] > 0 and r["passed"]]
                results["warm"] = {}
                for key in (
                    "asr_ms",
                    "llm_ms",
                    "lookup_and_validation_ms",
                    "tts_file_ms",
                    "until_file_ms",
                    "until_dac_ms",
                ):
                    values = sorted(r[key] for r in warm if key in r)
                    if values:
                        results["warm"][key] = {
                            "n": len(values),
                            "median": statistics.median(values),
                            "p95": values[(len(values) * 95 + 99) // 100 - 1],
                        }
                save()
        finally:
            router.close()
            voice.close()
    return all(
        row["passed"]
        for result in report["results"].values()
        for row in result["dialogs"]
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, default=ROOT / "evidence" / "audio")
    p.add_argument(
        "--early", action="store_true", help="Фиксировать результаты до полной сборки"
    )
    p.add_argument("--tts-only", action="store_true")
    p.add_argument("--engine", choices=[ENGINE, "vosk", "vosk-large"], default="vosk")
    p.add_argument("--languages", nargs="+", choices=["ru", "kk"], default=["kk", "ru"])
    p.add_argument("--speaker", type=int, default=0)
    p.add_argument("--play", action="store_true")
    p.add_argument("--trials", type=int, default=2)
    a = p.parse_args()
    if a.trials < 1 or a.tts_only and not a.early:
        p.error("tts-only requires --early and trials >= 1")
    raise SystemExit(0 if run(a) else 1)
