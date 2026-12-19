"""Index measured synthetic audio for offline listening, without changing any scores."""

import re
import shutil
import tempfile
import wave
from html import escape
from pathlib import Path

from scripts.release import require, sha
from scripts.verify_docs import read_page

STYLE = """
:root{color-scheme:light;--ink:#0d3035;--pine:#095a53;--line:#b8ceca}
*{box-sizing:border-box}body{margin:0;background:#f5f7f2;color:var(--ink);font:1.11rem/1.54 system-ui,sans-serif}
main,header>div,footer{max-width:68rem;padding:1.6rem clamp(1rem,4vw,3rem);margin:auto}
header{background:#093c3b;color:white;border-bottom:5px solid #efc06e}
h1,h2,h3,p{margin:0 0 .7em}h1{font-size:clamp(1.9rem,5vw,3rem);line-height:1.2}
h2{font-size:1.6rem;line-height:1.3;margin:1.5em 0 .7em}
h3{font-size:1.22rem}a{color:var(--pine);text-underline-offset:.17em}
header a{color:white}nav{display:flex;gap:.65rem;flex-wrap:wrap;margin:.75rem 0 1.2rem}
nav a{padding:.45em .8em;background:white;border:1px solid var(--line);border-radius:.35em}
.hearing{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,19rem),1fr))}
.hearing div{display:flex;align-items:stretch;flex-wrap:wrap;gap:.25rem}
.hearing a:first-child{flex:1;font-weight:650}.hearing a:last-child{background:var(--pine);color:white}
:focus-visible{outline:4px solid #de7224;outline-offset:4px}
details{border-top:1px solid var(--line);background:white}
details[open]{margin:.8rem 0;border:1px solid var(--line);border-radius:.3rem}
summary{padding:.85em;cursor:pointer}summary strong{margin-right:1em;color:var(--pine)}
article{padding:1rem 1.35rem;border-top:1px solid var(--line)}
section,details{scroll-margin-top:1rem}audio{display:block;width:100%;margin:.6rem 0 1rem}
.pair{display:grid;grid-template-columns:1fr 1.25fr;gap:1.65rem}.pair>div{min-width:0}
.said{white-space:pre-line;font-size:1.14em}.issue{color:#842c1d;font-weight:650}
code{font-size:.96em}article,summary{overflow-wrap:anywhere}
aside{border-left:5px solid #efc06e;font-size:.97em;padding:.2rem .8rem;margin:.8rem 0}
footer{border-top:1px solid var(--line)}@media(max-width:700px){.pair{display:block}}
"""
LABELS = {
    "ru": (
        "Русский",
        "Вопрос",
        "Ответ",
        "Распознано",
        "Обратная расшифровка",
        "Источник",
        "Основные сценарии",
        "Новые формулировки",
        "Шаг",
        "Ошибки",
        "Сверить на слух",
        "Подтверждено автоматически",
        "К разделам",
        "Ожидалось",
        "выбрано",
        "нет текста",
    ),
    "kk": (
        "Қазақша",
        "Сұрақ",
        "Жауап",
        "Танылған мәтін",
        "Жауаптан танылған мәтін",
        "Дереккөз",
        "Негізгі сценарийлер",
        "Жаңа тұжырымдар",
        "Қадам",
        "Қателер",
        "Тыңдап тексеру керек",
        "Автоматты тексеруден өтті",
        "Бөлімдерге оралу",
        "Күтілген әрекет",
        "таңдалған әрекет",
        "мәтін жоқ",
    ),
}


def add_clip(root, dest, rel, digest, tag, label):
    path = root / rel
    require(
        path.is_file()
        and not path.is_symlink()
        and path.resolve().is_relative_to(root.resolve())
        and sha(path) == digest,
        rel,
    )
    with wave.open(str(path)) as reader:
        require(reader.getnframes() and reader.getframerate(), rel)
    filename = tag + "-" + rel.parent.name + "-" + rel.name
    target = dest / filename
    require(not target.exists(), filename)
    shutil.copyfile(path, target)
    require(sha(target) == digest, target)
    return f'<audio controls preload="none" aria-label="{escape(label)}" src="{filename}"></audio>'


def render(root, dest, name, path, record, reverse, lang, allow_partial=False, secondary=None):
    require(record.get("origin") == "synthetic", "Only synthetic inputs")
    require((name, path) in {("final", "final-in"), ("v7-wav", "external-v7"), ("v8-wav", "external-v8"), ("v9-wav", "external-v9")}, name)
    labels = LABELS[lang]
    groups = [[], [], []]
    prefix = name + "-" + lang
    for row in record["results"][lang]:
        if row["status"] == "NOT_RUN" and not row["steps"]:
            continue
        code = row["id"]
        require(re.fullmatch("[SU][0-9]{3}", code), code)
        bucket = 2 if row["status"] == "PASS" else 0
        pieces = []
        for i, step in enumerate(row["steps"], 1):
            uid = f"{code}-{i}"
            rel = Path(lang) / (uid + ".wav")
            rev = reverse["results"][lang][uid]
            require(rev["sha256"] == step["output_sha256"], uid)
            other = secondary["results"][lang][uid] if secondary is not None else None
            if other is not None:
                require(other["sha256"] == rev["sha256"], uid + " second decoding")
            if bucket == 2 and any(
                item["status"] != "PASS" for item in (rev, other) if item is not None
            ):
                bucket = 1
            voice = step.get("lang") or lang
            require(voice in LABELS, voice)
            actual = step.get("asr_lang") or lang
            spoken = step.get("input_lang") or actual
            require(actual in LABELS and spoken in LABELS, actual)
            clips = [
                add_clip(
                    root / folder,
                    dest,
                    rel,
                    step[key + "_sha256"],
                    name + "-" + key,
                    f"{labels[index]} {uid}",
                )
                for folder, key, index in (
                    (path, "input", 1),
                    (name + ".audio", "output", 2),
                )
            ]
            pieces.append(f'<article id="{prefix}-{uid}"><h3>{labels[8]} {i}</h3><div class="pair"><div>')
            for j, (key, text, locale) in enumerate(
                (("input", "transcript", actual), ("answer", None, voice))
            ):
                val = step.get(text) if text else rev.get("reverse_text")
                title = labels[j + 3]
                if j and reverse.get("engine"):
                    title += " · " + escape(reverse["engine"])
                pieces.extend(
                    [
                        f"<strong>{labels[j + 1]}</strong>{clips[j]}",
                        f'<p lang="{spoken if j == 0 else voice}-KZ" class="said">{escape(step.get(key) or labels[15])}</p>',
                        f'<p>{title} · <span lang="{locale}-KZ">{escape(val or labels[15])}</span></p>',
                    ]
                )
                if j == 0:
                    pieces.append("</div><div>")
            if other is not None:
                text = escape(other.get("reverse_text") or labels[15])
                pieces.append(
                    f'<p>{labels[4]} · faster-whisper-small · <span lang="{voice}-KZ">{text}</span></p>'
                )
            if step.get("source"):
                pieces.append(
                    f'<p>{labels[5]} · <span lang="{voice}-KZ">{escape(step["source"])}</span></p>'
                )
            pieces.append("</div></div>")
            pieces.append(
                f"<p>{labels[13]} <code>{escape(', '.join(step['expected']))}</code>, "
                f"{labels[14]} <code>{escape(step.get('action') or '—')}</code>.</p>"
            )
            if step["errors"]:
                pieces.append(
                    f'<p class="issue">{labels[9]} · {escape(", ".join(step["errors"]))}</p>'
                )
            for item in (rev, other):
                if item is None:
                    continue
                decoder = escape(item.get("reverse_engine") or "ASR")
                details = escape(", ".join(item.get("errors", [])))
                pieces.append(f"<aside>{decoder} ← WAV · {escape(item['status'])} {details}</aside>")
            pieces.append("</article>")
        require(pieces, code)
        prompt = escape(row["steps"][0]["input"])
        groups[bucket].append(
            f'<details id="{prefix}-{code}"><summary><strong>{code}</strong>{prompt}</summary>'
            + "".join(pieces)
            + "</details>"
        )
    count = sum(map(len, groups))
    require(allow_partial or count == (84 if name == "final" else 16), prefix)
    title = f"{labels[0]} · {labels[6 if name == 'final' else 7]} ({count})"
    section = [f'<section lang="{lang}-KZ" id="{prefix}"><h2>{title}</h2>']
    for k, group in enumerate(groups):
        if group:
            section += [
                f"<h3>{labels[k + 9]} · {len(group)}</h3>",
                *group,
                f'<p><a href="#menu">{labels[12]}</a></p>',
            ]
    section.append("</section>")
    return f'<a lang="{lang}-KZ" href="#{prefix}">{title}</a>', "\n".join(section)


TOPICS = {
    "ru": dict(station="Адрес", law="Текст документа", citation="Источник",
               roster="Список", member="Имя", switch="Смена языка",
               disagreement="Расхождение", control="Управление", instruction="Инструкция",
               gap="Пропуск", bilingual="Два языка"),
    "kk": dict(station="Мекенжай", law="Құжат мәтіні", citation="Дереккөз",
               roster="Тізім", member="Есім", switch="Тілді ауыстыру",
               disagreement="Сәйкессіздік", control="Басқару", instruction="Нұсқаулық",
               gap="Жетіспейтін сөз", bilingual="Екі тіл"),
}


def priority_links(priorities, secondary):
    if priorities is None:
        return ""
    require(secondary and set(priorities) == {"ru", "kk", "dual"}, "priority groups")
    blocks = []
    seen = set()
    for group, title in (
        ("kk", "Алдымен тыңдаңыз · Қазақша"),
        ("ru", "Сначала прослушайте · Русский"),
        ("dual", "Екі тіл · Оба языка"),
    ):
        links = []
        for pick in priorities[group]:
            code, origin, n = pick["id"], pick["lang"], pick["step"]
            require(origin in LABELS and re.fullmatch("S[0-9]{3}", code)
                    and type(n) is int and n > 0, "invalid listening target")
            uid = f"{code}-{n}"
            row = secondary["results"][origin][uid]
            require(row["sha256"] == pick["wav_sha256"] and (origin, uid) not in seen, uid)
            seen.add((origin, uid))
            topic = TOPICS["ru" if group == "dual" else group][pick["reason"]]
            if group == "dual":
                topic = f'<span lang="kk-KZ">{TOPICS["kk"][pick["reason"]]}</span> / {topic}'
            label = "Мәтін" if group == "kk" else "Текст" if group == "ru" else "Мәтін / Текст"
            links.append(
                f'<div><a href="final-output-{origin}-{uid}.wav">{topic} · {origin.upper()} {uid} · WAV</a>'
                f'<a href="#final-{origin}-{uid}" aria-label="{label} {origin.upper()} {uid}">{label}</a></div>'
            )
        if links:
            lang = "kk" if group == "kk" else "ru"
            blocks.append(f'<section lang="{lang}-KZ"><h3 id="queue-{group}">{title}</h3>'
                          f'<nav class="hearing" aria-labelledby="queue-{group}">{"".join(links)}</nav></section>')
    return "".join(blocks)


def build(root, target, voice, extra, reverse, *, allow_partial=False, secondary=None, priorities=None):
    """Generate in staging. Never replace an existing directory of unrelated files."""
    target.parent.mkdir(parents=True, exist_ok=True)
    require(not target.is_symlink(), target)
    with tempfile.TemporaryDirectory(dir=target.parent) as scratch:
        stage = Path(scratch) / "review"
        stage.mkdir()
        pages = [
            render(root, stage, name, path, record, reverse[name], lang, allow_partial,
                   secondary if name == "final" else None)
            for lang in ("kk", "ru")
            for name, path, record in (
                ("final", "final-in", voice),
                ("v9-wav", "external-v9", extra),
            )
        ]
        note = ""
        if secondary is not None:
            note = """<p lang="kk-KZ">Негізгі жауаптарды екі модель тексерді. Біреуі растамаған жауапты тыңдап тексеріңіз.
Қосымша тексеріс негізгі сынақ ұпайын өзгертпейді. Алдымен WAV сілтемесі арқылы жауапты тыңдаңыз,
содан кейін «Мәтін» сілтемесі арқылы салыстырыңыз.</p>
<p>Основные ответы проверены двумя моделями. В разделе для прослушивания собраны расхождения
хотя бы с одной расшифровкой. Второй прогон не меняет баллы приёмки.
Чтобы услышать ответ без подсказки, выберите WAV, затем вернитесь и откройте «Текст».</p>"""
        index = stage / "index.html"
        index.write_text(
            f"""<!doctype html>
<html lang="ru-KZ"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; media-src 'self' file:">
<title>Самғай · Тыңдау / Проверка на слух</title><style>{STYLE}</style></head>
<body><header><div><p><a href="../index.html">Самғай · <span lang="kk-KZ">Мысалдар</span> / Примеры</a></p>
<h1><span lang="kk-KZ">Тыңдау</span> / Проверка на слух</h1>
<p lang="kk-KZ">Бұлар оқу деректері. Сұрақ пен жауап синтезделген. Тізімнен сұрақты ашып, екі жазбаны тыңдаңыз.
Автоматты тану қате болуы мүмкін. Баға сақталмайды.</p>
<p>Откройте вопрос и прослушайте оригинал и ответ. В обоих случаях звучит синтезированная речь.
Сначала приведены ошибки диалога, затем ответы, которые не удалось подтвердить обратным распознаванием.
Оценки не сохраняются.</p>{note}</div></header>
<main><nav id="menu" aria-label="Бөлімдер / Разделы">{"".join(p[0] for p in pages)}</nav>
{priority_links(priorities, secondary)}
{"".join(p[1] for p in pages)}</main>
<footer><a href="../../VERIFICATION.md">Сынақ хаттамасы / Протокол проверки</a></footer></body></html>
""",
            "utf-8",
        )
        page = read_page(index)
        wav = {link for _, link in page.links if link.endswith(".wav")}
        require(
            len(wav) == len(list(stage.glob("*.wav")))
            and (allow_partial or len(wav) == 636),
            "Audio review coverage",
        )
        require(all(n == 1 for n in page.ids.values()), "Duplicate ids")
        require(all(link[1:] in page.ids for _, link in page.links if link.startswith("#")),
                "Missing listening target")
        if target.exists():
            require(
                (target / "index.html").is_file()
                and "Самғай · Тыңдау" in (target / "index.html").read_text("utf-8")
                and all(
                    p.name == "index.html"
                    or re.fullmatch(
                        r"(final|v[6789]-wav)-(input|output)-(ru|kk)-[SU]\d{3}-\d+\.wav",
                        p.name,
                    )
                    for p in target.iterdir()
                ),
                target,
            )
            target.rename(Path(scratch) / "old")
        try:
            stage.rename(target)
        except Exception:
            if (Path(scratch) / "old").exists():
                (Path(scratch) / "old").rename(target)
            raise
    return len(wav)
