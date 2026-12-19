"""Measure voices and commands through Samgai's packaged worker (controlled PCM only)."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from engine import Encoder, Index, normalize
from materials import Store, demo
from models import verify
from router import Router
from session import Dialogue
from speech import Voice, check_audio, load_wav

COMMANDS = [
    (None, "switch", "Русский", "Қазақша"),
    ("selected", "search_law", "Кто выдаёт наушники?", "Құлаққапты кім береді?"),
    ("selected", "read_source", "Назовите источник.", "Дереккөзді атаңыз."),
    ("selected", "repeat", "Повтори.", "Қайталаңыз."),
    ("selected", "slower", "Повтори медленнее.", "Баяуырақ қайталаңызшы."),
    ("selected", "pause", "Стоп.", "Тоқта."),
    ("selected", "resume", "Продолжи.", "Жалғастырыңыз."),
    ("opposite", "switch", "Ответь по-русски.", "Қазақша жауап беріңіз."),
    ("selected", "help", "Помощь.", "Көмек."),
    ("selected", "finish", "Заверши разговор.", "Әңгімені аяқтаңыз."),
]
NAMES = [
    ("Данияр Облачный.", "Данияр Облачный."),
    ("В списке есть Данияр Облачный.", "Тізімде Данияр Облачный бар."),
    ("Фамилия кандидата Облачный.", "Кандидаттың тегі Облачный."),
    ("Алина Сказочная.", "Алина Сказочная."),
    ("В списке есть Алина Сказочная.", "Тізімде Алина Сказочная бар."),
    ("Ирина Морская.", "Ирина Морская."),
    ("Соловьёв и Тихонов.", "Мырзағалиев пен Тұңғыш."),
    ("В Лазурске.", "Лазурск қаласында."),
    ("В Янтарске.", "Янтарск қаласында."),
    ("Участок сто двадцать три.", "Жүз жиырма үш нөмірлі учаске."),
    ("Участок сорок пять.", "Қырық бесінші учаске."),
]


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("bundle", type=Path)
    p.add_argument("--output", type=Path, default=ROOT / "evidence/packaged-voice")
    p.add_argument("--speaker", type=int, default=3)
    args = p.parse_args()
    bundle = args.bundle.resolve()
    dest = args.output.resolve()
    dest.mkdir(exist_ok=True, parents=True)
    root = bundle / "Contents/Resources" if bundle.suffix == ".app" else bundle
    command = (
        [root / "runtime/python.exe", root / "app.py"]
        if os.name == "nt"
        else [root / "Samgai"]
    )
    if root == ROOT:
        command = [Path(sys.executable), root / "app.py"]
    verify(root / "models")
    version = sha(command[-1])
    report = dict(
        origin="synthetic",
        packaged=root != ROOT,
        status="RUNNING",
        dialogue="source",
        synthesis="--voice-worker",
        transcription="--voice-worker",
        dialogue_sha256={
            name: sha(ROOT / name)
            for name in ("session.py", "router.py", "engine.py", "speech.py")
        },
        os=sys.platform,
        worker_sha256=version,
        model_manifest_sha256=sha(root / "models/manifest.json"),
        program="--voice-worker",
        physical_audio=False,
        results={},
    )
    voice = Voice(root)
    voice.allowed = True
    cancel = threading.Event()
    router = Router(root / "models", timeout=90)

    def save():
        tmp = dest / "results.tmp"
        tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf8")
        tmp.replace(dest / "results.json")

    try:
        with tempfile.TemporaryDirectory() as work:

            def spawn():
                return subprocess.Popen(
                    [*command, "--voice-worker"],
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
            index = Index(
                Store(Path(work) / "demo.sqlite"),
                Encoder(root / "models/semantic"),
                demo(root),
            )
            for lang in ("ru", "kk"):
                results = report["results"][lang] = []
                speaker = args.speaker if lang == "kk" else 0
                opposite = "ru" if lang == "kk" else "kk"
                d = Dialogue(index, True, router)
                for i, (mode, action, ru, kk) in enumerate(
                    [*COMMANDS, *[("raw", "names", ru, kk) for ru, kk in NAMES]]
                ):
                    text = kk if lang == "kk" else ru
                    path = dest / f"{lang}-{i:02d}.wav"
                    start = time.perf_counter()
                    voice.speak(text, 0, cancel, path, lang, speaker)
                    tts = round(1000 * (time.perf_counter() - start))
                    duration = check_audio(path)
                    pcm = load_wav(path)
                    selected = (
                        opposite if mode == "opposite" else lang if mode else None
                    )
                    if mode == "opposite":
                        d.switch(opposite)
                    start = time.perf_counter()
                    hit = voice.transcribe(pcm, selected)
                    row = dict(
                        prompt=text,
                        speaker=speaker,
                        wav=path.name,
                        sha256=sha(path),
                        tts_file_ms=tts,
                        duration=duration,
                        recognition=vars(hit),
                        asr_ms=round(1000 * (time.perf_counter() - start)),
                        expected=action,
                        exact=normalize(text) == normalize(hit.text),
                    )
                    if mode == "raw":
                        row["passed"] = row["exact"]
                    elif hit.text:
                        calls = router.calls
                        answer = d.respond(hit.text)
                        row.update(
                            action=d.action,
                            source=d.last.source,
                            calls=router.calls - calls,
                            answer=answer,
                            passed=d.action == action
                            and (
                                d.lang == lang if action != "finish" else d.lang is None
                            ),
                        )
                        if action == "search_law":
                            row["passed"] = bool(
                                row["passed"]
                                and row["calls"]
                                and "2-1" in d.last.source
                                and ("қызметкер" if lang == "kk" else "сотрудник")
                                in answer
                            )
                        if action == "read_source":
                            row["passed"] = bool(
                                row["passed"]
                                and d.last.source
                                and d.last.source == answer
                            )
                        if action in ("slower", "repeat"):
                            row["passed"] = bool(
                                row["passed"]
                                and d.last.source
                                and ("қызметкер" if lang == "kk" else "сотрудник")
                                in answer
                            )
                        if row["passed"] and action in (
                            "search_law",
                            "read_source",
                            "repeat",
                        ):
                            wav = dest / f"{lang}-{i:02d}-reply.wav"
                            voice.speak(answer, d.rate, cancel, wav, lang)
                            row.update(
                                reply=wav.name,
                                reply_sha256=sha(wav),
                                reply_duration=check_audio(wav),
                            )
                    else:
                        row["passed"] = False
                    results.append(row)
                    save()
                    print(lang, i, action, hit.text, row["passed"], flush=True)
                router.close()
        if sha(command[-1]) != version:
            report["status"] = "CHANGED_DURING_TEST"
            save()
            raise RuntimeError("bundle changed during test")
        passed = all(
            r["passed"] for subset in report["results"].values() for r in subset
        )
        report["status"] = "PASS" if passed else "FAIL"
        report["summary"] = {}
        for lang, rows in report["results"].items():
            report["summary"][lang] = {}
            for name, group in (
                ("commands_and_questions", rows[: len(COMMANDS)]),
                ("names", rows[-11:-4]),
                ("cities", rows[-4:-2]),
                ("numbers", rows[-2:]),
            ):
                report["summary"][lang][name] = {
                    "total": len(group),
                    "passed": sum(r["passed"] for r in group),
                }
        save()
        return 0 if passed else 1
    finally:
        router.close()
        voice.close()


if __name__ == "__main__":
    raise SystemExit(main())
