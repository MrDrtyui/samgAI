"""Measure a second, closed-vocabulary Vosk pass on held-out synthetic commands and noncommands."""

import argparse
import difflib
import hashlib
import json
import re
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from session import COMMANDS
from speech import Voice, load_wav
from voice_vosk import Vosk
from voice_worker import normalized, numeric, recognition

GRAMMAR = {
    "ru": tuple(
        """назови источник|источник|назовите источник|полностью|прочитай полностью|полностью пожалуйста|пауза|повтори|повторите|ещё раз|повтори ещё раз|медленнее|повтори медленнее|быстрее|помощь|справка|продолжи|продолжите|дальше|до свидания|заверши разговор|заверши сеанс|завершить разговор|завершить сеанс|остановись|стоп|следующий|предыдущий""".split(
            "|"
        )
    ),
    "kk": tuple(
        """дереккөз|дереккөзді атаңыз|толық|толық оқыңыз|толық оқып беріңіз|кідіріс|қайталаңыз|қайтала|қайта айтыңыз|баяуырақ|баяуырақ қайталаңыз|жылдамырақ|тезірек|көмек|анықтама|жалғастыр|жалғастырыңыз|сау бол|сау болыңыз|әңгімені аяқтаңыз|тоқта|тоқтаңыз|келесі|алдыңғы""".split(
            "|"
        )
    ),
}
EXAMPLES = [
    ("read_source", "Источник.", "Дереккөз."),
    ("full", "Прочитай полностью.", "Толық оқып беріңіз."),
    ("pause", "Пауза.", "Кідіріс."),
    ("repeat", "Ещё раз.", "Қайта айтыңыз."),
    ("faster", "Быстрее.", "Жылдамырақ."),
    ("help", "Справка.", "Анықтама."),
    ("resume", "Дальше.", "Жалғастыр."),
    ("next", "Следующий.", "Келесі."),
    ("previous", "Предыдущий.", "Алдыңғы."),
    ("finish", "До свидания.", "Сау болыңыз."),
    ("", "Не продолжай.", "Жалғастырмаңыз."),
    ("", "Это справочник?", "Анықтама бар ма?"),
    ("", "Подождите.", "Күте тұрыңыз."),
    ("", "Тот же пункт?", "Сол тармақ па?"),
    ("", "Не останавливай.", "Тоқтатпаңыз."),
    ("", "Посторонний.", "Бөтен адам."),
    ("", "Воды пожалуйста.", "Су беріңізші."),
    ("", "Осторожно.", "Абайлаңыз."),
    ("", "Сколько времени?", "Сағат қанша?"),
    ("", "Номер двенадцать.", "Он екінші нөмір."),
    ("", "Где список?", "Тізім қайда?"),
    ("", "Не надо заканчивать.", "Аяқтамаңыз."),
    ("", "Подольше.", "Дәлірек."),
    ("", "Я ещё раз спрошу.", "Тағы бір сұрақ."),
]


def command(s):
    return next(
        (
            k
            for k, v in COMMANDS.items()
            if re.fullmatch(v, normalized(s).replace("ё", "е"))
        ),
        "",
    )


def propose(lang, heard, candidate, score):
    if not heard or command(heard) or candidate not in GRAMMAR[lang] or score < 0.90:
        return heard
    if numeric(heard) or {"не", "нет", "жоқ"}.intersection(heard.split()):
        return heard
    a, b = normalized(heard).replace(" ", ""), candidate.replace(" ", "")
    if len(a) < 4 or len(b) < 4 or a[0] != b[0]:
        return heard
    ratio = difflib.SequenceMatcher(a=a, b=b).ratio()
    if ratio < 0.62 or (command(candidate) == "finish" and a[:5] != b[:5]):
        return heard
    return candidate


def verify(out):
    report = json.loads((out / "results.json").read_text("utf8"))
    voice = Voice(ROOT)
    voice.allowed = True
    measured = dict(
        origin="synthetic", mode="application-asr", physical_audio=False, results={}
    )
    try:
        for lang, records in report["results"].items():
            rows = measured["results"][lang] = []
            for r in records:
                wav = ROOT / "evidence" / r["wav"]
                if hashlib.sha256(wav.read_bytes()).hexdigest() != r["sha256"]:
                    raise ValueError("Input changed")
                hit = voice.transcribe(load_wav(wav), lang)
                action = command(hit.text)
                rows.append(
                    dict(
                        dataset=r["dataset"],
                        prompt=r["prompt"],
                        wav=r["wav"],
                        expected=r["expected"],
                        action=action,
                        recognition=vars(hit),
                        passed=action == r["expected"],
                    )
                )
            for positive in (True, False):
                chosen = [r for r in rows if bool(r["expected"]) == positive]
                print(
                    lang,
                    positive,
                    sum(r["passed"] for r in chosen),
                    len(chosen),
                    [r["prompt"] for r in chosen if not r["passed"]],
                    flush=True,
                )
            (out / "application.json").write_text(
                json.dumps(measured, ensure_ascii=False, indent=2), "utf8"
            )
    finally:
        voice.close()


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dev", type=Path, default=ROOT / "evidence/app-voice-dev")
    parser.add_argument("--output", type=Path, default=ROOT / "evidence/grammar")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.verify:
        return verify(args.output)
    args.output.mkdir(exist_ok=True, parents=True)
    previous = json.loads((args.dev / "results.json").read_text("utf8"))["results"]
    voice = Voice(ROOT)
    voice.allowed = True
    open_model = Vosk(ROOT / "models")
    report = dict(origin="synthetic", runtime="vosk", grammar=GRAMMAR, results={})
    try:
        for lang in ("ru", "kk"):
            rows = report["results"][lang] = []

            def add(dataset, text, expected, wav):
                pcm = load_wav(wav)
                raw, conf = open_model.decode(pcm, lang)
                observed = recognition(lang, raw, conf, "vosk")["text"]
                closed, words = open_model.decode(pcm, lang, grammar=GRAMMAR[lang])
                score = min((c for w, c in words), default=0)
                final = propose(lang, observed, closed, score)
                rows.append(
                    dict(
                        dataset=dataset,
                        prompt=text,
                        wav=wav.relative_to(ROOT / "evidence").as_posix(),
                        sha256=hashlib.sha256(wav.read_bytes()).hexdigest(),
                        expected=expected,
                        transcribed=observed,
                        closed=closed,
                        confidence=score,
                        after=final,
                        before_correct=command(observed) == expected,
                        after_correct=command(final) == expected,
                        change=final != observed,
                    )
                )
                if final != observed or command(final) != expected:
                    print(
                        lang,
                        text,
                        expected,
                        observed,
                        closed,
                        score,
                        "=>",
                        final,
                        flush=True,
                    )

            for rec in previous[lang]:
                if rec["expected"] == "switch":
                    continue
                action = rec["expected"]
                add(
                    "dev",
                    rec["prompt"],
                    action if action in COMMANDS else "",
                    args.dev / rec["wav"],
                )
            for i, (expected, ru, kk) in enumerate(EXAMPLES):
                text = ru if lang == "ru" else kk
                path = args.output / f"{lang}-{i:02d}.wav"
                if not path.is_file():
                    voice.speak(
                        text,
                        1,
                        threading.Event(),
                        path,
                        lang,
                        speaker=0 if lang == "ru" else 1,
                    )
                add("extra", text, expected, path)
            (args.output / "results.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), "utf8"
            )
    finally:
        voice.close()


if __name__ == "__main__":
    run()
