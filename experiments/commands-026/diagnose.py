"""Optional exploratory decodes. These vocabulary variants are not application rules."""
import argparse
import json

import replay


def vocabulary(lang, branch, observed):
    import voice_text

    numbers = voice_text.UNITS[lang] + voice_text.TENS[lang]
    if lang == "ru":
        words = (
            "прочти прочтите прочитай прочитать читай озвучь озвучьте целиком полностью "
            "подпункт пункт пункта статью статья статьи статье первую вторую третью дефис "
            "не нет пожалуйста содержание в тысяча тысяч"
        ).split() + voice_text.TEENS + voice_text.HUNDREDS
        alternatives = (
            "прочитали прочитал прочитала читали читают читал читать прочитает прочитают "
            "читайте меня не надо только прежде зачем когда"
        ).split()
        competitors = [
            stem + ending
            for stem in ("чита", "прочита")
            for ending in ("л", "ли", "ла", "ло", "йте", "ют", "ет")
        ] + "посчитали сосчитали надо когда зачем менять никогда".split()
    else:
        words = (
            "бірінші екінші үшінші төртінші бесінші алтыншы жетінші сегізінші тоғызыншы "
            "оныншы жүз мың тармағы тармақ тармағын тармақша тармақшасын толық оқыңыз "
            "оқып беріңіз мәтін не айтылған не жазылған көрсетілген жоқ емес оқымаңыз "
            "сызықша бап бапты бапта баптың баптан бапқа"
        ).split()
        alternatives = (
            "батты баты бақта бақыт затты баптар баптан бөлім құжат оқу айту ой "
            "айтылмаған жазылмаған көрсетілмеген оқымай болмайды"
        ).split()
        competitors = observed[1:2] + "айтылмаған жазылмаған көрсетілмеген емес оқымай".split()
    tokens = words + numbers + (alternatives if branch == "wide" else [])
    base = [word for word in dict.fromkeys(tokens) if word != "_"]
    return base + competitors if branch == "competitors" else base


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("probe", "rates", "scan"))
    parser.add_argument("--project", type=replay.Path, default=replay.ROOT)
    args = parser.parse_args()
    replay.ROOT = args.project.resolve()
    replay.ARCHIVE = replay.ROOT / "evidence" / "baseline-025"
    replay.CODE = replay.ARCHIVE / "code"
    replay.verify()
    model = replay.load_candidate()
    stages = {
        "probe": ((1, .97, 1.03, .94, 1.06, .90, 1.10), ("free", "small", "wide")),
        "rates": ((1, .97, 1.03, 1.05, 1.07, 1.08, 1.09, 1.10, 1.11, 1.12), ("competitors",)),
        "scan": ((1, .97, 1.03, 1.10), ("wide",)),
    }
    rates, branches = stages[args.stage]
    rows = replay.records("validation") if args.stage == "scan" else replay.targets()
    for meta in rows:
        lang = meta["lang"]
        pcm = replay.read_pcm(model, meta, False)
        observed = model.vosk.decode(pcm, lang)[0].split() if args.stage != "probe" else []
        for rate in rates:
            for branch in branches:
                grammar = None if branch == "free" else vocabulary(lang, branch, observed)
                text, words = model.vosk.decode(replay.variation(pcm, rate), lang, grammar=grammar)
                print(json.dumps(
                    dict(wav=meta["wav"], grammar=branch, scale=rate, text=text,
                         confidence=[round(p, 3) for _, p in words]),
                    ensure_ascii=False,
                ))


if __name__ == "__main__":
    main()
