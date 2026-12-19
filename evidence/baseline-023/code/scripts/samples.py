"""Build a local, script-free player from self-check recordings with no synthesis."""

from hashlib import sha256
from html import escape
import json
from pathlib import Path
import wave

HEADER = """<!doctype html>
<html lang="ru-KZ"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; media-src 'self' file:">
<title>Самғай · Аудио / Примеры диалога</title>
<style>
:root{color-scheme:light;--ink:#0d3035;--pine:#095a53;--line:#b8ceca}
*{box-sizing:border-box}body{margin:0;background:#f5f7f2;color:var(--ink);font:1.14rem/1.5 system-ui,sans-serif}
main,header>div,footer{max-width:67rem;padding:1.7rem clamp(1rem,5vw,3.5rem);margin:auto}
header{background:#093c3b;color:white;border-bottom:5px solid #efc06e}
h1,h2,h3,p{margin:0 0 .7em}h1{font-size:clamp(1.9rem,5vw,3rem);line-height:1.15;letter-spacing:-.03em}
h2{font-size:2rem;line-height:1.2}h3{font-size:1.25rem}header p{max-width:46rem}
nav{display:flex;gap:1rem;flex-wrap:wrap}nav a{display:block;padding:.45em 1em;background:white;color:var(--pine);border-radius:.35em;font-weight:650}
a{color:var(--pine);text-underline-offset:.15em}a:focus-visible,audio:focus-visible,summary:focus-visible{outline:4px solid #cf602d;outline-offset:5px}
section{scroll-margin-top:1rem;padding:.8rem 0 2rem}article{border-top:1px solid var(--line);padding:1.45rem 0 1.2rem}
audio{display:block;width:100%;margin:.6rem 0 1rem}summary{cursor:pointer;font-weight:650}
.pair{display:grid;grid-template-columns:1fr 1.35fr;gap:1.25rem}
.pair>div{min-width:0}small,.label{color:#365757;font-size:1rem;font-weight:600}
.lead{background:white;border:1px solid var(--line);border-left:6px solid var(--pine);border-radius:.6rem;padding:1.3rem;margin-bottom:1.8rem}
.lead audio{margin-bottom:0}.ref{margin:1em 0;padding-left:1rem;border-left:3px solid var(--line)}
footer{border-top:1px solid var(--line)}@media(max-width:700px){.pair{display:block}}
</style></head><body id="top"><header><div>
<h1>Самғай · 0.2.3</h1>
<p lang="kk-KZ">Оқу деректері. Сұрақтар мен жауаптар синтезделген. Жазбаларда адамдардың дауысы жоқ.</p>
<p>Учебные диалоги. Вопросы и ответы синтезированы. Адреса и правила вымышлены.</p>
<nav aria-label="Тіл / Язык"><a lang="kk-KZ" href="#kk">Қазақша</a><a href="#ru">Русский</a></nav>
</div></header><main>"""


def combine(files, dest):
    shape = (1, 2, 22050)
    data = bytearray()
    for path in files:
        with wave.open(str(path), "rb") as reader:
            if reader.getparams()[:3] != shape or reader.getnframes() < 2205:
                raise ValueError(path)
            if data:
                data.extend(bytes(shape[2]))  # 500 ms mono, signed 16-bit PCM
            data.extend(reader.readframes(reader.getnframes()))
    with wave.open(str(dest), "wb") as result:
        result.setparams((*shape, 0, "NONE", "not compressed"))
        result.writeframes(data)
    with wave.open(str(dest), "rb") as check:
        if check.readframes(check.getnframes()) != data:
            raise ValueError(dest)


def build(root):
    lines = [HEADER]
    for lang in ("kk", "ru"):
        path = root / lang

        def tr(ru, kk):
            return kk if lang == "kk" else ru

        def audio(name, label):
            return f'<audio controls preload="none" aria-label="{escape(label)}" src="{lang}/{name}"></audio>'

        rows = json.loads((path / "protocol.json").read_bytes())
        if len(rows) != 3:
            raise ValueError("sample count")
        for n, row in enumerate(rows, 1):
            files = [f"{n}-question.wav", f"{n}-answer.wav"]
            if (
                [row["input"], row["output"]] != files
                or row["lang"] != lang
                or not row["synthetic"]
                or not row["source"]
                or [sha256((path / f).read_bytes()).hexdigest() for f in files]
                != row["sha256"]
            ):
                raise ValueError(files)
        test = json.loads((path / "S091.json").read_bytes())
        if not test["content_ok"] or not test["synthetic"]:
            raise ValueError("S091")
        rows.append(
            dict(
                input="S091-input.wav",
                output="S091-output.wav",
                question=test["query"],
                answer=test["answer"],
                source=test["source"],
                transcript=test["asr"],
            )
        )
        combined = path / "dialogue.wav"
        combine(
            [path / r[key] for r in rows[:2] for key in ("input", "output")], combined
        )
        title = tr(
            "Выдача наушников и источник ответа", "Құлаққап алу және жауаптың дереккөзі"
        )
        lines += [
            f'<section id="{lang}" lang="{lang}-KZ"><h2>{tr("Русский", "Қазақша")}</h2>',
            '<div class="lead"><h3>'
            + title
            + "</h3><p>"
            + tr(
                "Вопрос, ответ, уточнение и источник. Между репликами вставлены паузы по полсекунды. Реальное ожидание ответа здесь не слышно.",
                "Сұрақ, жауап, нақтылау және дереккөз. Сөйлемдер арасына жарты секунд үзіліс қойылды. Нақты күту уақыты көрсетілмейді.",
            )
            + "</p>",
            audio("dialogue.wav", title),
            f'<a href="{lang}/dialogue.wav">{tr("Открыть диалог в WAV", "Диалогты WAV форматында ашу")}</a></div>',
        ]
        for n, r in enumerate(rows, 1):
            subject = [
                tr("Наушники", "Құлаққап"),
                tr("Уточнение источника", "Дереккөзді нақтылау"),
                tr("Питьевая вода", "Ауызсу"),
                tr("Адрес участка № 45", "№ 45 учаскенің мекенжайы"),
            ][n - 1]
            lines.append(f'<article><h3>{n:02d} · {subject}</h3><div class="pair">')
            for key, caption, text in [
                ("input", tr("Вопрос", "Сұрақ"), r["question"]),
                ("output", tr("Ответ", "Жауап"), r["answer"]),
            ]:
                lines.append(
                    '<div><span class="label">'
                    + caption
                    + "</span><p>"
                    + escape(text)
                    + "</p>"
                    + audio(r[key], subject + " · " + caption)
                    + "</div>"
                )
            lines += [
                "</div><details><summary>"
                + tr(
                    "Что распознано и на чём основан ответ",
                    "Танылған сөздер мен жауаптың негізі",
                )
                + "</summary>",
                '<div class="ref"><p>'
                + escape(r["transcript"])
                + "</p><p>"
                + escape(r["source"])
                + "</p></div></details></article>",
            ]
        lines.append(
            '<a href="#top">' + tr("К выбору языка", "Тіл таңдау") + "</a></section>"
        )
    lines.append(
        '</main><footer><a href="../VERIFICATION.md">Проверки и ограничения</a> · <a href="../architecture.html">Архитектура</a></footer></body></html>'
    )
    (root / "index.html").write_text("\n".join(lines) + "\n", encoding="utf8")


if __name__ == "__main__":
    build(Path(__file__).resolve().parents[1] / "dist/release/samples")
