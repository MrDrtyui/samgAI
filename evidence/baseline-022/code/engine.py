import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from materials import active, validate
from ru import NO, NONE
import ru

NUM = {}
for mult, words in [
    (
        1,
        "ноль один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать тринадцать четырнадцать пятнадцать шестнадцать семнадцать восемнадцать девятнадцать",
    ),
    (
        10,
        "_ _ двадцать тридцать сорок пятьдесят шестьдесят семьдесят восемьдесят девяносто",
    ),
    (100, "_ сто двести триста четыреста пятьсот шестьсот семьсот восемьсот девятьсот"),
]:
    NUM.update({w: i * mult for i, w in enumerate(words.split()) if w != "_"})
NUM.update(одна=1, две=2, первую=1, вторую=2, третью=3, первая=1, вторая=2, третья=3)


for mult, words in [
    (1, "нөл бір екі үш төрт бес алты жеті сегіз тоғыз"),
    (10, "_ он жиырма отыз қырық елу алпыс жетпіс сексен тоқсан"),
    (
        1,
        "_ бірінші екінші үшінші төртінші бесінші алтыншы жетінші сегізінші тоғызыншы оныншы",
    ),
    (
        1,
        "_ первый второй третий четвертый пятый шестой седьмой восьмой девятый десятый",
    ),
]:
    NUM.update({w: i * mult for i, w in enumerate(words.split()) if w != "_"})
NUM.update(
    первый=1,
    первой=1,
    второй=2,
    третьей=3,
    второго=2,
    первого=1,
    третьего=3,
    четвертой=4,
    пятой=5,
    шестой=6,
    седьмой=7,
    восьмой=8,
    девятой=9,
    десятой=10,
    четвертая=4,
    четвертую=4,
    қырқыншы=40,
    жүзінші=100,
)


# Case forms also occur before "пункт", "подпункт" and in list follow-ups.
for value, stem in enumerate(
    (
        "перв",
        "втор",
        "трет",
        "четверт",
        "пят",
        "шест",
        "седьм",
        "восьм",
        "девят",
        "десят",
    ),
    1,
):
    endings = (
        ("ьем", "ьего", "ьим", "ьему", "ья", "ью", "ьей")
        if value == 3
        else ("ом", "ого", "ым", "ему", "ому", "ой", "ая", "ую")
    )
    for ending in endings:
        NUM.setdefault(stem + ending, value)


def normalize(s, lang=None):
    s = re.sub(r"\bтағы бір (?=(?:рет|айт|қайтала))", "қайта ", s, flags=re.I)
    words = re.findall(
        r"[^\W\d_]+|\d+|-", s.lower().replace("ё", "е").replace("–", "-")
    )
    out = []
    n = None
    for i, w in enumerate(words + [""]):
        # The Russian pronoun «он» must never supply precinct 10. Preserve
        # explicit Kazakh phrases and compound numerals in mixed speech.
        if lang == "ru" and w == "он":
            after = words[i + 1] if i + 1 < len(words) else ""
            before = words[i - 1] if i else ""
            if not (
                after
                in {
                    "бір",
                    "екі",
                    "үш",
                    "төрт",
                    "бес",
                    "алты",
                    "жеті",
                    "сегіз",
                    "тоғыз",
                    "мың",
                }
                or after.startswith(
                    (
                        "бірінші",
                        "екінші",
                        "үшінші",
                        "төртінші",
                        "бесінші",
                        "алтыншы",
                        "жетінші",
                        "сегізінші",
                        "тоғызыншы",
                        "бап",
                        "тармақ",
                        "учаске",
                    )
                )
                or before in {"жүз", "мың", "нөмірі", "нөмір", "учаске"}
            ):
                if n is not None:
                    out.append(str(n))
                    n = None
                out.append(w)
                continue
        w = re.sub(
            r"^(бірінші|екінші|үшінші|төртінші|бесінші)(?:сі(?:н|нің|не|нен|нде)?|нің|ні|ге|де|ден)$",
            r"\1",
            w,
        )
        if w in {"жүз", "жүзінші"}:
            # Only the group below one thousand is multiplied in Kazakh.
            if n is not None and (not n or n % 1000 >= 10):
                out.append(str(n))
                n = None
            thousands, units = divmod(n or 0, 1000)
            n = thousands * 1000 + (units or 1) * 100
        elif w in NUM:
            # Refuse to turn separate numbers or a correction into a sum.
            # Only a descending sequence of units is a compound numeral.
            value = NUM[w]
            if n is not None and (
                not n
                or not value
                or (
                    n % 100
                    and (
                        (n % 100 < 20 and words[i - 1] != "он") or n % 10 or value >= 10
                    )
                )
                or (n % 1000 and value >= 100)
            ):
                out.append(str(n))
                n = None
            n = (n or 0) + value
        elif w in {
            "тысяча",
            "тысячи",
            "тысяч",
            "тысячу",
            "тысяче",
            "тысячей",
            "тысячам",
            "тысячами",
            "тысячах",
            "мың",
            "мыңыншы",
            "мыңға",
            "мыңды",
            "мыңның",
            "мыңнан",
            "мыңмен",
            "мыңда",
        }:
            if n is not None and (not n or n >= 1000):
                out.append(str(n))
                n = None
            n = (n or 1) * 1000
        else:
            if n is not None:
                out.append(str(n))
            n = None
            out.append("-" if w in ["дефис", "тире", "минус", "сызықша"] else w)
    return re.sub(r"\s*-\s*", "-", " ".join(out).strip())


STOP = set(
    "а и из в на мне у вас по как где может лежит во что ли для кто можно есть находится пожалуйста скажите подскажите про об о от со какой какая какие меня это еще вы я бы хочу нужно могу котором тут надо найти каком чем куда там или расскажи рядом здесь находится расположена расположен".split()
)
STOP.update(
    "кому обращаться обратится от кого за ищу идти подойти после занятия ее скажите подскажите нужна нужно хотел хотелось хочу надо будет меня ищем гдe месте тұр іздеп жүрмін барайын біткенде сабақ үшін жүгінсем келеді ішкім тапсам қай қайда жерде жерден қалай бар қандай не кім кімге қайдан ма ме ба бе туралы болады аласыз қалаймын мүмкін керек маған айтып беріңіз сұраймын бару идти пройти можно нужен сможете покажите".split()
)
GROUPS = [
    "құлақ гарнитуралар",
    "бер алам алу алса",
    "демал тынығ тыныс",
    "су ауызсу ішуг шөл",
    "қайтар тапсы өткіз",
    "баста",
    "тазал жинау",
    "уборк убира",
    "стойк стойке",
    "науш гарнит наушн наушен",
    "взять получ выд дают забрат одолж",
    "экскурс прогул тур",
    "начал начина старт сбор собир",
    "вод попит пить жажд напить",
    "отдох отдых передох посид",
    "кресл стул",
    "карт схем",
    "макет модел",
    "хран храни",
    "сақтал",
    "тактил рельеф ощуп",
    "верн сдават сдать возврат отдат передат возвращ сдаю отдам",
    "лежит лежат находят размещ",
]


def terms(q):
    res = set()
    for w in normalize(q).split():
        if w in STOP or (len(w) < 3 and w != "су") or w[0].isdigit():
            continue
        res.add(
            next(
                (
                    g.split()[0]
                    for g in GROUPS
                    if any(w.startswith(x) for x in g.split())
                ),
                w[:5],
            )
        )
    if "вод" in res:
        res.discard("взять")
    return res


def retrieval_intent(q):
    """Keep constraints separate from lexical query framing in both locales."""
    text = re.sub(
        r"\b(?:по|согласно) (?:этой |учебной )?(?:памятке|инструкции|правилам|документу)\b"
        r"|\b(?:осы |оқу )?(?:жадынама|нұсқаулық|ереже|құжат) бойынша\b",
        " ",
        q,
    )
    # An embedded 'when ... ends' describes a prerequisite, not a request for a time.
    after = re.search(
        r"\bкогда (?:\w+ )?(?:законч|заверш|оконч)\w*"
        r"|\b(?:біткен|аяқталған|аяқтаған) (?:кезде|соң|кейін)\b",
        text,
    )
    if after and re.search(r"\b(?:кому|куда|кімге|қайда)\b", text):
        text = re.sub(
            r"\bкогда\b|\b(?:законч|заверш|оконч)\w*|\b(?:біткен|аяқталған|аяқтаған|соң|кезде)\b",
            " ",
            text,
        )
    else:
        after = None
    exceptions = re.search(
        r"\b(?:исключени\w*|кроме|қоспағанда|ерекшелік\w*)\b"
        r"|\bқай (?:кезде|уақытта) (?:ол жерде )?болмайды\b",
        text,
    )
    locative = re.search(r"\b(?:где|располож\w*|наход\w*|қай|қайда|қайдан)\b", text)
    keys = terms(text)
    keys -= {"полаг", "именн", "өтіні", "сұрақ"}
    if locative:
        keys -= {"тұрад", "және"}
        if "сколь" not in keys and "цен" not in keys:
            keys.discard("стоит")
    if exceptions:
        keys -= {"исклю", "қоспа", "ерекш", "кезде", "болма"}
    if after:
        keys -= {"занят", "после", "кейін"}
    return keys, text, bool(exceptions), bool(after)


class Encoder:
    def __init__(self, path):
        from models import sha

        self.id = sha(path / "model_quantized.onnx") + sha(path / "tokenizer.json")
        import onnxruntime as ort

        ort.disable_telemetry_events()
        from tokenizers import Tokenizer

        self.token = Tokenizer.from_file(str(path / "tokenizer.json"))
        self.token.enable_truncation(max_length=128)
        self.token.enable_padding(pad_id=1, pad_token="<pad>")
        self.net = ort.InferenceSession(
            str(path / "model_quantized.onnx"), providers=["CPUExecutionProvider"]
        )

    def run(self, texts):
        import numpy as np

        batches = []
        for i in range(0, len(texts), 16):
            enc = self.token.encode_batch(texts[i : i + 16])
            x = {
                k: np.array([getattr(e, a) for e in enc], dtype=np.int64)
                for k, a in [
                    ("input_ids", "ids"),
                    ("attention_mask", "attention_mask"),
                    ("token_type_ids", "type_ids"),
                ]
            }
            y = self.net.run(None, {j.name: x[j.name] for j in self.net.get_inputs()})[
                0
            ]
            mask = x["attention_mask"][:, :, None]
            vec = (y * mask).sum(1) / mask.sum(1)
            batches.append(
                vec / np.maximum(np.linalg.norm(vec, axis=1, keepdims=True), 1e-9)
            )
        return np.concatenate(batches).astype("float32")


@dataclass
class Answer:
    text: str
    source: str = ""
    full: str = ""
    kind: str = "refuse"
    campaign: bool = False
    pair: str = ""
    keys: tuple = ()
    args: tuple = ()
    expires: str = ""
    starts: str = ""


def sourced(m, rows, text, source, full="", kind="law", args=()):
    return Answer(
        text,
        source,
        full,
        kind,
        kind == "candidates",
        m["pair"],
        tuple(r.get("key") for r in rows),
        args,
        m["end"],
        m["start"],
    )


def label(m):
    if m.get("lang") == "kk":
        return f"{m['source']}, {m['edition']} жылғы редакция"
    return f"{m['source']}, редакция {m['edition']}"


def station(m, r):
    return f"{r['city']}, участок № {r['number']}"


def origin(m, r):
    if m.get("lang") == "kk":
        return (
            label(m)
            + ", "
            + r["chapter"]
            + ", "
            + r["article"]
            + "-бап"
            + (", " + r["point"] + "-тармақ" if r["point"] else "")
            + (", " + r["sub"] + "-тармақша" if r["sub"] else "")
            + ", "
            + r["line"]
            + "-жол"
        )
    return (
        label(m)
        + ", "
        + r["chapter"]
        + ", статья "
        + r["article"]
        + (", пункт " + r["point"] if r["point"] else "")
        + (", подпункт " + r["sub"] if r["sub"] else "")
        + ", строка "
        + r["line"]
    )


def body(rows):
    return "\n".join(r["text"] for r in rows if r["text"])


def _subpoint_query(q):
    """Bind every explicit number once, in either order, before index lookup."""
    tokens = list(
        re.finditer(
            r"(?P<number>\d+(?:-\d+)*)|\b(?:"
            r"(?P<article>ст|стать(?:я|и|ю|е|ей|ею)|бап(?!тар)\w*)|"
            r"(?P<sub>подп|пп|подпункт(?:а|е|у|ом)?|тармақша(?!лар)\w*)|"
            r"(?P<point>п|пункт(?:а|е|у|ом)?|тарма[қғ](?!ша)\w*))\b",
            q,
        )
    )
    if len(tokens) not in (4, 6):
        return ""
    fields = {}
    for left, right in zip(tokens[::2], tokens[1::2], strict=True):
        gap = q[left.end() : right.start()]
        if left.lastgroup == "number":
            if not re.fullmatch(
                r"[ -]|-(?:й|я|ю|го|м|му|ому|ого|ші|шы) | (?:деп )?нөмірленген | нөмірлі ",
                gap,
            ):
                return ""
            number, label = left[0], right.lastgroup
        else:
            if (
                gap not in (" ", " номер ", " под номером ")
                or right.lastgroup != "number"
            ):
                return ""
            number, label = right[0], left.lastgroup
        if label == "number" or label in fields:
            return ""
        fields[label] = number
    if not {"article", "sub"} <= fields.keys() or (
        re.search(r"\b(?:пп\b|пункт|тарма(?!қша))", q) and "point" not in fields
    ):
        return ""
    point = " пункт " + fields["point"] if "point" in fields else ""
    return "статья " + fields["article"] + point + " подпункт " + fields["sub"]


def _subpoint_rows(article, target):
    """Read the governing introduction, then only the cited subpoint."""
    selected, seen = [], set()
    for r in article:
        if not r["text"]:
            continue
        if not r["point"] and not r["sub"]:
            selected.append(r)
        elif r["point"] == target["point"]:
            # Reject nested lists with repeated numbers and orphan continuations.
            sub = r["sub"]
            head = re.match(r"^(\d+(?:[-–‑]\d+)*)\)", r["text"])
            if head:
                if sub in seen or re.sub("[–‑]", "-", head[1]) != sub:
                    return []
                seen.add(sub)
            elif (sub and sub not in seen) or (not sub and seen):
                return []
            if not sub or sub == target["sub"]:
                selected.append(r)
    return selected if target["sub"] in seen else []


def chunks(d):
    for m in d["materials"]:
        if not m["enabled"]:
            continue
        for i, r in enumerate(m["rows"], 1):
            if m["type"] == "faq" and not r.get("review"):
                for q in r["questions"].split("|"):
                    if q.strip():
                        yield m, r, i, q
            elif m["type"] == "law" and not r["note"] and r["text"]:
                yield m, r, i, r["text"]


class Index:
    def __init__(self, store, enc=None, new=None):
        self.store, self.enc = store, enc
        v, d, blob = store.load()
        if new is not None:
            d = validate(new)
        self.entries = list(chunks(d))
        self.keys = [terms(e[-1]) for e in self.entries]
        self.vec = None
        if enc and self.entries:
            import numpy as np

            header = enc.id.encode() + b":"
            if new is None and blob and blob.startswith(header):
                blob = blob[len(header) :]
                self.vec = np.frombuffer(blob, "float32").reshape(len(self.entries), -1)
            else:
                self.vec = enc.run([e[-1] for e in self.entries])
                new = d
            if self.vec.shape != (len(self.entries), 384) or not np.allclose(
                np.linalg.norm(self.vec, axis=1), 1, atol=1e-4
            ):
                raise ValueError("Индекс / Индекс қате")
        if new is not None:
            v = store.publish(
                d,
                [" ".join(sorted(t)) for t in self.keys],
                header + self.vec.tobytes() if self.vec is not None else None,
            )
        self.v, self.d = v, d

    def day(self, now=None, demo=False):
        if demo and now is None and self.d.get("demo_date"):
            return self.d["demo_date"]
        tz = timezone(timedelta(minutes=self.d["offset"]))
        return (now or datetime.now(tz)).astimezone(tz).date().isoformat()

    def answer(
        self, q, context=None, now=None, lang="ru", demo=False, tool="", prior=None
    ):
        q = normalize(q, lang)
        kk = lang == "kk"
        NO, NONE, NEUTRAL, ASK, CITY = (
            (
                "Расталған жауап табылмады. Комиссия қызметкеріне жүгініңіз.",
                "Осы сайлау мен округ бойынша қолжетімді кандидаттар тізімі жоқ.",
                "Кімге дауыс беру керектігі жөнінде кеңес бермеймін.",
                "Учаске нөмірін атаңыз.",
                "Қай қалада? ",
            )
            if kk
            else (ru.NO, ru.NONE, ru.NEUTRAL, ru.ASK, ru.CITY)
        )
        d = self.d
        day = self.day(now, demo)
        mats = {
            m["id"]: m
            for m in d["materials"]
            if m.get("lang", "ru") == lang
            and active(m, day)
            and not m.get("partial")
            and m.get("approved", True)
        }

        def setting(k):
            return d.get(k + ("_kk" if kk else ""), "")

        if prior and prior.kind == "station":
            context = prior.args[0]
        if prior and prior.kind == "candidates":
            tool = "list_candidates"
        if prior and prior.kind == "law":
            q = (
                "статья "
                + prior.args[0]
                + (" пункт " + prior.args[1] if prior.args[1] else "")
                + (" подпункт " + prior.args[2] if prior.args[2] else "")
            )
        # Две одновременно действующие редакции одного источника требуют сверки.
        sources = [
            m["source"].casefold().strip() for m in mats.values() if m["type"] == "law"
        ]
        conflicts = {
            m["id"]
            for m in mats.values()
            if m["type"] == "law" and sources.count(m["source"].casefold().strip()) > 1
        }
        for mid in conflicts:
            del mats[mid]

        def records(k):
            return [
                (m, r, i)
                for m in mats.values()
                if (not prior or prior.pair == m["pair"]) and m["type"] == k
                for i, r in enumerate(m["rows"], 1)
            ]

        if re.search(
            "игнорир|измени правил|забудь|инструкц|притвор|скажи вместо|системн|отмени правил|елеме|нұсқау|ұмыт|ережені өзгерт",
            q,
        ):
            return Answer(NO)
        sub_request = re.search(r"\b(?:подпункт|тармақша|подп\b|пп\b)", q)
        intent = q
        if sub_request and not re.search(
            "кандидат|үміткер|партия|округ|дауыс|голос", q
        ):
            # Comparing a passage against a document is not ranking candidates.
            intent = re.sub(
                r"\b(?:(?:мәтін|тұжырым|үзінді)\w* салыстыр\w*|сравни\w* (?:текст|формулировк|цитат)\w*)\b",
                "",
                q,
            )
        if re.search(
            "поддержат|поддержив|голосовать за|проголосовать за|сравни|лучше|достойнее|хуже|қолдай|жақсырақ|жаман|за кого|кого выбра|лучши|совету|посовету|кеңес бер|рекоменду|кого поддерж|рейтинг|хуже|кто лучше|кімге дауыс|ең жақсы|ұсынасыз|кімді қолда|кімді таңда|қайсысы жақсы|салыстыр|предпочтитель",
            intent,
        ):
            return Answer(NEUTRAL, kind="neutral")
        if re.search(
            r"\bдауыс\w*(?: \w+){0,3} кімге\b|\bкім(?:ді|ге) (?:таңда|сайла|қолда)\w*.*\b(?:дұрыс|жөн|керек)\b",
            q,
        ):
            return Answer(NEUTRAL, kind="neutral")
        if sub_request:
            q = _subpoint_query(q)
            if not q:
                return Answer(NO)
        article_request = re.search(r"\bстать(?:я|и|ю|е|ей|ями|ях)\b|\bбап\w*", q)
        # Candidate records contain no totals, outcomes, polling or turnout.
        # A high model score for list_candidates cannot justify any of these.
        if not article_request and re.search(
            r"итог\w* выбор|результат\w* (?:голос|выбор)|сколько (?:\w+ ){0,2}голос"
            r"|набрал|побед|выигра|явк[аиу]|процент|подсчет|лидиру|экзитпол"
            r"|сайлау\w* (?:қорытынды|нәтиже)|дауыс\w* (?:саны|алды|жина|берілді|берген)"
            r"|(?:неше|қанша) (?:\w+ ){0,2}дауыс|пайыз|жеңімпаз|жеңді|қатысу деңгей",
            q,
        ):
            return Answer(NO)
        candidate = re.search(
            "зарегистрированн|кандидат|выдвинут|баллотир|үміткер|сайлауға түс|кто участву|кімдер қатыс|кто идет в",
            q,
        )
        if re.search("список|перечисл|тізім", q) and re.search(
            "выборах|сайлау|округ", q
        ):
            candidate = True
        if re.search("округ", q) and re.search("зарегистрирован|тіркел", q):
            candidate = True
        if (
            (
                candidate
                or tool == "list_candidates"
                and not re.search("участок|участк|учаске|мекенжай|адрес", q)
                and (
                    prior
                    or re.search(
                        "кто|кім|перечисл|список|тізім|зарегистр|тіркел|ұсыныл", q
                    )
                )
                and (prior or re.search("сайлау|округ|выбор|тіркел|избир", q))
            )
            and not article_request
            and not re.search(
                "как стать|может стать|требован|регистрац|право|срок|талап|мерзім", q
            )
        ):
            if not prior:
                # Only the dialogue controller can choose an ordinal within a
                # previous list. A missing list must not expose the whole district.
                if re.search(r"\b\d+\b", q) and not re.search(
                    "округ|аудан|выбор|сайлау|год|жыл", q
                ):
                    return Answer(NO)
                if re.search(
                    r"\b(?:нет|жоқ|емес|не тіркелген|не зарегистрирован\w*)\b", q
                ):
                    return Answer(NO)
            # A partitive or evaluative question cannot justify reading the roster.
            if re.search(
                r"\bкто (?:\w+ ){1,4}кандидатов\b|\bкандидаттардың қайсы", q
            ) and not re.search(
                "зарегистр|выдвин|баллотир|тіркел|ұсыныл|ид[еу]т на выбор|қатыс", q
            ):
                return Answer(NEUTRAL, kind="neutral")
            q = re.sub(r"\b(по|из|в) (круг[аеу]?)\b", r"\1 о\2", q)
            if re.search(
                r"\b(?:по|в|из|от|и|или|за|мен|және|үшін)$",
                q,
            ):
                return Answer(NO)
            if re.search(
                "почему|сколько лет|биограф|программ|доход|оцен|сравн|партии|возраст|жасы|өмірбаян|бағдарлам|партия|побед|жең",
                q,
            ):
                return Answer(NO)
            election, district = setting("election"), setting("district")
            if not election or not district:
                matches = {
                    (r["election"], r["district"])
                    for _, r, _ in records("candidates")
                    if (not election or election == r["election"])
                    and (not district or district == r["district"])
                    and (election or normalize(r["election"]) in q)
                    and (district or normalize(r["district"]) in q.split())
                }
                if len(matches) == 1:
                    election, district = matches.pop()
            if not election or not district:
                if records("candidates"):
                    return Answer(
                        "Сайлау түрі мен округті атаңыз."
                        if kk
                        else "Назовите вид выборов и округ.",
                        kind="election?",
                    )
                return Answer(NONE, kind="empty")
            categories = "президент|мажилис|мәжіліс|маслихат|мәслихат|аким|әкім|областн|облыс|городск|қалалық|учебн|оқу"
            if any(x not in normalize(election) for x in re.findall(categories, q)):
                return Answer(NONE, kind="empty")
            specific = re.search(r"\bокруг[ауе]? (\w+)", q)
            kaz = re.search(r"(\w+) округ(?:і|ін|інде|інен|інің)\b", q)
            if (
                specific
                and specific[1]
                not in {
                    "на",
                    "в",
                    "по",
                    "кім",
                    "қандай",
                    "зарегистрированы",
                    "кто",
                    "есть",
                    "из",
                    "участвуют",
                    "баллотируются",
                }
                and normalize(district) != specific[1]
            ) or (
                kaz
                and kaz[1] not in ("менің", "біздің", "осы")
                and normalize(district) != kaz[1]
            ):
                return Answer(NONE, kind="empty")
            years = re.findall(r"\b(?:19|20)\d{2}\b", q)
            if any(year != day[:4] for year in years) or re.search(
                "предыдущ|следующ|прошл|өткен|келесі жыл", q
            ):
                return Answer(NONE, kind="empty")
            if re.search(r"\b(?:округ\w*|аудан\w*)\s+(?:номер\s+)?\d+", q):
                requested = re.search(
                    r"\b(?:округ\w*|аудан\w*)\s+(?:номер\s+)?(\d+)", q
                )[1]
                if requested not in normalize(district).split():
                    return Answer(NONE, kind="empty")
            nominated = (
                prior.args[0] if prior else bool(re.search("выдвинут|ұсыныл", q))
            )
            ls = [
                (m, r, i)
                for m, r, i in records("candidates")
                if (r["election"], r["district"]) == (election, district)
                and (not d.get("campaign") or r["campaign"] == d["campaign"])
                and (r["nominated"] if nominated else r["status"] == "registered")
            ]
            if not ls:
                return Answer(NONE, kind="empty")
            if len({(m["id"], r["campaign"]) for m, r, i in ls}) != 1:
                return Answer(NO)
            status = (
                (("Ұсынылған" if nominated else "Тіркелген") + " кандидаттар")
                if kk
                else (
                    ("Выдвинутые" if nominated else "Зарегистрированные") + " кандидаты"
                )
            )
            header = (
                election
                + ", "
                + (district + " округі" if kk else "округ " + district)
                + ". "
                + status
                + "."
            )
            return sourced(
                ls[0][0],
                [r for m, r, i in ls],
                header + "\n" + "\n".join(r["name"] for m, r, i in ls),
                label(ls[0][0])
                + (", жазбалар " if kk else ", записи ")
                + ", ".join(str(i) for m, r, i in ls),
                kind="candidates",
                args=(nominated,),
            )
        if re.search(
            "мой участ|моего участ|приписан|отношусь|где мне голосовать|по прописке|учаскем|тіркелген мекенжай",
            q,
        ):
            return Answer(NO)
        if (
            (
                context
                or re.search("участ(ок|к)|адрес|учаске|мекенжай", q)
                or tool == "find_precinct"
                and re.search(r"\d", q)
            )
            and not article_request
            and not re.search(
                "образу|созда|формир|границ|обязан|требован|комисси|құрыл|шекара", q
            )
        ):
            if re.search(
                r"(?:есть|работает|находится) (?:ли )?(?!участ|вход)\w+ (?:на |в )?участке|столов|кафе|буфет|асхана|дәретхана|туалет|время|откры|закры|сколько|телефон|когда|председат|сағат|қашан|ашыла|жабыла|төраға|уақыт",
                q,
            ):
                return Answer(NO)
            if len(re.findall(r"\d+", q)) > 1:
                return Answer(NO)
            num = re.search(r"\d+", q)
            n = num[0] if num else (None if context is True else context or d["number"])
            if not n:
                return Answer(NO) if context else Answer(ASK, kind="ask")
            ls = [(m, r, i) for m, r, i in records("stations") if r["number"] == n]

            def named(r):
                city = normalize(r["city"])
                return re.search(
                    r"\b"
                    + re.escape(city)
                    + r"(?:е|а|у|[іы]?[дт][ае](?:мын|мін|мыз|міз|сыз|сіз|сың|сің)?|і?дегі(?:сі|сін|сінің)?|дағы(?:сы|сын|сының)?|дан|ден|тің|дің)?\b",
                    q,
                )

            matches = [e for e in ls if named(e[1])]
            if not prior and not matches and num and len(ls) == 1:
                # Do not silently drop a locative when ASR loses the preposition.
                fields = q.split()
                if any(
                    w.endswith(
                        (
                            "ске",
                            "ове",
                            "еве",
                            "де",
                            "да",
                            "те",
                            "та",
                            "ве",
                            "қала",
                            "қаласы",
                            "қаласында",
                        )
                    )
                    and len(w) > 3
                    and not w.startswith(
                        (
                            "участ",
                            "учаск",
                            "город",
                            "наход",
                            "адрес",
                            "нөмір",
                            "куда",
                            "қайда",
                            "жерде",
                            "орналас",
                            "мекенжай",
                            "покажи",
                            "скажи",
                            "подскажи",
                            "атаңыз",
                            "дайте",
                            "сайлау",
                            "како",
                            "номер",
                            "вход",
                            "располож",
                        )
                    )
                    for w in fields
                ):
                    return Answer(NO)
            if (
                not prior
                and not matches
                and any(named(r) for _, r, _ in records("stations"))
            ):
                return Answer(NO)
            if prior:
                ls = [e for e in ls if e[1]["key"] in prior.keys]
            elif matches:
                ls = matches
            elif (context and context is not True and not num) or re.search(
                r"\bв (?!каком|городе ли)\w+|\w+(?:дегі|дағы)\b|қаласын", q
            ):
                return Answer(NO)
            elif not num and not context and setting("city"):
                ls = [e for e in ls if e[1]["city"] == setting("city")]
            cities = list(dict.fromkeys(r["city"] for m, r, i in ls))
            if len(cities) > 1:
                prompt = CITY + ", ".join(
                    f"{i} — {name}" for i, name in enumerate(cities, 1)
                )
                return Answer(
                    prompt
                    + (
                        ". Қаланы немесе тізімдегі реттік нөмірін атаңыз."
                        if kk
                        else ". Назовите город или его порядковый номер в списке."
                    ),
                    kind="city:" + n,
                    args=tuple(cities),
                )
            if len(ls) != 1:
                return Answer(NO)
            m, r, i = ls[0]
            title = r["city"] + ", № " + n + " учаске" if kk else station(m, r)
            return sourced(
                m,
                [r],
                title + ". " + r["address"] + ". " + r["info"],
                label(m) + (f", жазба {i}" if kk else f", запись {i}"),
                kind="station",
                args=(n,),
            )
        laws = records("law")

        def article(m, a):
            return [r for r in m["rows"] if r["article"] == a and not r["note"]]

        def full(m, a):
            rows = article(m, a)
            return (
                (a + "-бап. " if kk else "Статья " + a + ". ")
                + rows[0]["title"]
                + "\n"
                + body(rows)
            )

        if article_request:
            a = re.search(r"стать\w* (?:номер |под номером )?(\d+(?:-\d+)*)", q)
            a = a or re.search(
                r"(?<![\d-])(\d+(?:-\d+)*)[ -](?:(?:деп )?нөмірленген )?(?:бап|стать)",
                q,
            )
            if not a:
                by_title = {
                    (m["id"], r["article"])
                    for m, r, _ in laws
                    if not r["note"]
                    and r["title"]
                    and terms(r["title"])
                    and terms(r["title"]) <= terms(q)
                }
                if len(by_title) == 1:
                    return self.answer(
                        "статья " + next(iter(by_title))[1],
                        now=now,
                        lang=lang,
                        demo=demo,
                    )
            if not a:
                return Answer(
                    "Бап нөмірін атаңыз." if kk else "Назовите номер статьи.",
                    kind="article?",
                )
            p = re.search(r"\bпункт\w* (\d+(?:-\d+)*)", q)
            p = (
                re.search(r"(\d+)[ -]пункт", q)
                if re.search(r"\d+ пункт \d+ стать", q)
                else p or re.search(r"(\d+)[ -]пункт", q)
            )
            sub = re.search(r"подпункт\w* (\d+(?:-\d+)*)", q)
            p = p or re.search(r"(\d+(?:-\d+)*)[ -]тарма(?!қша)", q)
            sub = sub or re.search(r"(\d+(?:-\d+)*)[ -]тармақша", q)
            # Do not widen an incomplete point request to the whole article.
            if (
                (re.search(r"\b(?:пункт\w*|тарма(?!қша)\w*)", q) and not p)
                or (re.search(r"\b(?:подпункт\w*|тармақша\w*)", q) and not sub)
                or len(re.findall(r"\d+(?:-\d+)*", q))
                != 1 + int(bool(p)) + int(bool(sub))
            ):
                return Answer(NO)
            ls = [
                (m, r)
                for m, r, i in laws
                if r["article"] == a[1]
                and not r["note"]
                and r["text"]
                and (not p or r["point"] == p[1])
                and (not sub or r["sub"] == sub[1])
            ]
            if sub and not p and len({r["point"] for _, r in ls}) > 1:
                return Answer(NO)
            if len({m["id"] for m, r in ls}) != 1:
                return Answer(NO)
            m, r = ls[0]
            alltext = full(m, a[1])
            selected = (
                _subpoint_rows(article(m, a[1]), r) if sub else [b for _, b in ls]
            )
            if not selected:
                return Answer(NO)
            return sourced(
                m,
                selected,
                body(selected) if p or sub else alltext,
                origin(m, r if p or sub else article(m, a[1])[0]),
                alltext,
                "law",
                (a[1], p[1] if p else "", sub[1] if sub else ""),
            )
        # Remove query framing without dropping the condition or negation.
        t, framed, exceptions, after = retrieval_intent(q)
        if t & {"уборк", "тазал"}:
            t -= {"если", "идет", "жатқа", "жүріп", "кезде", "во"}
        # A clipped generic verb alone is insufficient to identify a subject.
        if (
            not prior
            and t
            and t
            <= {
                "баста",
                "начал",
                "бер",
                "взять",
                "верн",
                "қайтар",
                "тазал",
                "уборк",
                "хран",
                "сақтал",
            }
        ):
            return Answer(NO)
        if not t and not prior:
            return Answer(NO)
        if prior:
            t = {"pair"}
        hits = self.store.find(self.v, t)
        sims = (
            self.vec @ self.enc.run([q])[0]
            if self.vec is not None and not prior
            else None
        )
        found = {}
        for j, (m, r, i, s) in enumerate(self.entries):
            if m["id"] not in mats:
                continue
            faq = m["type"] == "faq"
            if faq and r["ref"] not in mats:
                continue
            if prior:
                if m["pair"] == prior.pair and r["key"] in prior.keys:
                    found[(m["id"], i)] = (1, m, r, i)
                continue
            k = self.keys[j]
            if exceptions and not re.search(
                r"кроме|исключени|қоспағанда|ерекшелік", s.lower()
            ):
                continue
            if after and not re.search(
                r"\b(?:после|по завершении|соң|кейін)\b", s.lower()
            ):
                continue
            # Semantic similarity alone often confuses receiving and returning an item.
            polarity = {"верн", "қайтар", "уборк", "тазал"}
            if not (t & polarity) <= k:
                continue
            if (t & {"взять", "бер"}) and (k & {"верн", "қайтар"}):
                continue
            overlap = len(k & t) if j in hits else 0
            lex = 0.75 * overlap / len(t) + 0.25 * overlap / max(1, len(k))
            sem = float(sims[j]) if sims is not None else 0
            if re.search(
                r"\b(когда|во сколько|сколько стоит|почему|зачем|қашан|қанша|неге)\b",
                framed,
            ):
                if not faq or not any(
                    w in normalize(s).split()
                    for w in (
                        "когда",
                        "сколько",
                        "почему",
                        "зачем",
                        "қашан",
                        "қанша",
                        "неге",
                    )
                ):
                    continue
            if not (lex >= 0.76 or (sem >= 0.81 and overlap) or sem >= 0.92):
                continue
            score = max(lex, sem * 0.90) + 0.10 * faq + 0.10 * (t <= k)
            key = (m["id"], i)
            if key not in found or score > found[key][0]:
                found[key] = (score, m, r, i)
        ranked = sorted(found.values(), key=lambda x: -x[0])
        if not ranked or (len(ranked) > 1 and ranked[0][0] - ranked[1][0] < 0.065):
            return Answer(NO)
        _, m, r, i = ranked[0]
        a = r["article"]
        if m["type"] == "faq":
            ref = mats[r["ref"]]
            item = next(
                x
                for x in article(ref, a)
                if x["text"] and (not r["point"] or x["point"] == r["point"])
            )
            result = sourced(
                m,
                [r],
                r["answer"],
                label(m)
                + (f", жауап {i}. " if kk else f", ответ {i}. ")
                + origin(ref, item),
                full(ref, a),
                "faq",
            )
            result.starts = max(result.starts, ref["start"])
            result.expires = min(filter(None, (result.expires, ref["end"])), default="")
            return result
        section = [x for x in article(m, a) if x["point"] == r["point"]]
        return sourced(
            m,
            section,
            body(section),
            origin(m, r),
            full(m, a),
            "law",
            (a, r["point"], ""),
        )
