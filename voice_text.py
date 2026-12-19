"""Render a separate text for the synthesizer, preserving the approved source."""

import re
import unicodedata

UNITS = {
    "ru": "ноль один два три четыре пять шесть семь восемь девять".split(),
    "kk": "нөл бір екі үш төрт бес алты жеті сегіз тоғыз".split(),
}
TENS = {
    "ru": "_ десять двадцать тридцать сорок пятьдесят шестьдесят семьдесят восемьдесят девяносто".split(),
    "kk": "_ он жиырма отыз қырық елу алпыс жетпіс сексен тоқсан".split(),
}
TEENS = "десять одиннадцать двенадцать тринадцать четырнадцать пятнадцать шестнадцать семнадцать восемнадцать девятнадцать".split()
HUNDREDS = (
    "_ сто двести триста четыреста пятьсот шестьсот семьсот восемьсот девятьсот".split()
)
SCALES = [
    "тысяча тысячи тысяч",
    "миллион миллиона миллионов",
    "миллиард миллиарда миллиардов",
]
MONTHS = {
    "ru": "_ января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split(),
    "kk": "_ қаңтар ақпан наурыз сәуір мамыр маусым шілде тамыз қыркүйек қазан қараша желтоқсан".split(),
}
LETTERS = dict(
    zip(
        "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ",
        "а бэ вэ гэ дэ е ё жэ зэ и и-краткое ка эль эм эн о пэ эр эс тэ у эф ха цэ че ша ща твёрдый-знак ы мягкий-знак э ю я".split(),
    )
)
KK_LETTERS = dict(LETTERS, **dict(zip("ӘҒҚҢӨҰҮҺІ", "ә ғэ қа ың ө ұ ү һа і".split())))


def cardinal(value, lang):
    raw = str(value)
    n = int(raw)
    units = UNITS[lang]
    if len(raw) > 12 or len(raw) > 1 and raw.startswith("0"):
        return " ".join(units[int(c)] for c in raw)
    if n < 10:
        return units[n]
    words = []
    for i in range(3, -1, -1):
        group = n // (1000**i) % 1000
        if not group:
            continue
        h, t = divmod(group, 100)
        if h:
            if lang == "ru":
                words.append(HUNDREDS[h])
            else:
                if h != 1:
                    words.append(units[h])
                words.append("жүз")
        if lang == "ru" and 10 <= t <= 19:
            words.append(TEENS[t - 10])
        else:
            if t >= 10:
                words.append(TENS[lang][t // 10])
            u = t % 10
            if u:
                words.append(
                    ["", "одна", "две"][u]
                    if lang == "ru" and i == 1 and u <= 2
                    else units[u]
                )
        if i:
            if lang == "kk":
                words.append(["", "мың", "миллион", "миллиард"][i])
            else:
                digit = 0 if 11 <= t <= 19 else t % 10
                words.append(
                    SCALES[i - 1].split()[
                        0 if digit == 1 else 1 if 2 <= digit <= 4 else 2
                    ]
                )
    return " ".join(words)


DAYS = (
    "_ первое второе третье четвёртое пятое шестое седьмое восьмое девятое десятое "
    "одиннадцатое двенадцатое тринадцатое четырнадцатое пятнадцатое шестнадцатое "
    "семнадцатое восемнадцатое девятнадцатое двадцатое"
).split()


def _day_ru(n):
    if n == 30:
        return "тридцатое"
    if n <= 20:
        return DAYS[n]
    return TENS["ru"][n // 10] + " " + DAYS[n % 10]


def _year_ru(n):
    if not n:
        return "нулевого"
    if n % 1000 == 0:
        return {1000: "тысячного", 2000: "двухтысячного"}.get(n, cardinal(n, "ru"))
    if n % 100 == 0:
        ending = "_ сотого двухсотого трёхсотого четырёхсотого пятисотого шестисотого семисотого восьмисотого девятисотого".split()[
            n % 1000 // 100
        ]
        last = n % 1000
    elif n % 100 <= 20 or n % 10 != 0:
        last = n % 100 if n % 100 <= 20 else n % 10
        ending = DAYS[last][:-2] + "ого" if last != 3 else "третьего"
    else:
        last = n % 100
        ending = "_ десятого двадцатого тридцатого сорокового пятидесятого шестидесятого семидесятого восьмидесятого девяностого".split()[
            last // 10
        ]
    return (cardinal(n - last, "ru") + " " if n > last else "") + ending


def pronounce(text, dictionary, lang=None):
    if lang is None:  # original public formatting API, without verbalizing digits
        for a, b in dictionary.items():
            if isinstance(b, str):
                text = text.replace(a, b)
        text = re.sub(
            r"(?i)(статья|статьи|статью|ст\.)\s*(\d+)-(\d+)",
            r"статья \2 дефис \3",
            text,
        )
        text = re.sub(r"\b(\d{4})-(\d\d)-(\d\d)\b", r"\3.\2.\1", text)
        for k, v in [
            ("№", " номер "),
            ("РК", "Республики Казахстан"),
            ("ул.", "улица"),
            ("д. ", "дом "),
            ("ст. ", "статья "),
        ]:
            text = re.sub(r"(?<!\w)" + re.escape(k), lambda _: v, text)
        return text
    if lang not in UNITS:
        raise ValueError("locale")
    ru = lang == "ru"
    s = unicodedata.normalize("NFC", text)
    # Strip control sequences for Piper's phoneme and speaker syntax.
    s = s.translate(str.maketrans({c: " " for c in "[]{}<>"}))
    for key, value in dictionary.get(lang, dictionary).items():
        if isinstance(value, str) and value.strip() and not re.search(r"\d", key):
            s = re.sub(r"(?<!\w)" + re.escape(key) + r"(?!\w)", lambda _: value, s)
    s = re.sub(r"\b[Ff](?=\d)", " эф ", s)
    s = re.sub(r"\bEsc(?:ape)?\b", " эскейп ", s)
    s = re.sub(r"\bEnter\b", " энтер ", s)
    s = s.replace("№", " номер " if ru else " нөмір ")
    s = s.replace("%", " процентов " if ru else " пайыз ")

    def date(y, m, d):
        m, d = int(m), int(d)
        if not 1 <= m <= 12 or not 1 <= d <= 31:
            return f"{d} {m} {y}"
        month = MONTHS[lang][m]
        return (
            f"{_day_ru(d)} {month} {_year_ru(int(y))} года"
            if ru
            else f"{y} жыл {d} {month}"
        )

    s = re.sub(r"(?<!\d)(\d{4})-(\d\d)-(\d\d)(?!\d)", lambda m: date(*m.groups()), s)
    s = re.sub(
        r"(?<!\d)(\d{1,2})\.(\d{1,2})\.(\d{4})(?!\d)",
        lambda m: date(*reversed(m.groups())),
        s,
    )
    s = re.sub(r"(?<=\d)[-‐‑](?=\d)", " дефис " if ru else " сызықша ", s)
    s = re.sub(r"(?<=\d)[–—](?=\d)", " до " if ru else " дейін ", s)
    s = re.sub(r"(?<=\d)/(?=\d)", " дробь " if ru else " қиғаш сызық ", s)
    s = re.sub(r"(?<=\d)[-‐‑](?=[а-яәғқңөұүһі])", " ", s)
    letters = LETTERS if ru else KK_LETTERS
    s = re.sub(
        r"(?<!\w)([А-ЯЁӘҒҚҢӨҰҮҺІ])\.(?=\s|[А-ЯЁӘҒҚҢӨҰҮҺІ]|$)",
        lambda m: " " + letters.get(m[1], m[1]) + " ",
        s,
    )
    s = re.sub(r"\d+", lambda m: " " + cardinal(m[0], lang) + " ", s)
    return re.sub(r" +([.,:!?)])", r"\1", " ".join(s.split()))
