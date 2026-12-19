import re
from collections import Counter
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


# Include the entire tens paradigm. Vosk also outputs the non-contracted
# transcription of қырқыншы. Never use approximate string distance for digits.
for tens, ordinal in enumerate(
    "оныншы жиырмасыншы отызыншы қырқыншы елуінші алпысыншы жетпісінші сексенінші тоқсаныншы".split(),
    1,
):
    NUM[ordinal] = tens * 10
NUM["қырықыншы"] = 40
for value, stem in [
    *enumerate(
        "одиннадцат двенадцат тринадцат четырнадцат пятнадцат шестнадцат семнадцат восемнадцат девятнадцат".split(),
        11,
    ),
    (20, "двадцат"),
    (30, "тридцат"),
    (40, "сороков"),
    (50, "пятидесят"),
    (60, "шестидесят"),
    (70, "семидесят"),
    (80, "восьмидесят"),
    (90, "девяност"),
    (100, "сот"),
]:
    for ending in ("ый", "ой", "ая", "ое", "ую", "ого", "ому", "ом", "ым"):
        NUM[stem + ending] = value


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
    "сақтал сақтай",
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


def cleaning_scope(text):
    """Distinguish the period itself from a default rule that excludes it."""
    if not re.search(r"\b(?:уборк|тазалы[қғ]|тазалау|тазалап|жинау)\w*", text):
        return ""
    if re.search(r"\b(?:кроме|вне|исключени\w*|қоспағанда|тыс)\b", text):
        return "except"
    if re.search(r"\b(?:после|кейін|соң|по окончании)\b", text):
        return "after"
    if re.search(r"\b(?:до|перед|дейін|алдында)\b", text):
        return "before"
    if re.search(r"\b(?:не|нет|емес|жоқ|болма\w*)\b", text):
        return "negative"
    if re.search(
        r"\b(?:во время|на время|в процессе|в ходе|в период|при|пока|если|когда|идет|проходит)\b"
        r"|\b(?:кезі\w*|кезде|уақытында|барысында|жүріп|жүргенде|кезеңінде|тазалықта|тазалап жатқанда)\b",
        text,
    ):
        return "during"
    return ""


def retrieval_intent(q):
    """Keep constraints separate from lexical query framing in both locales."""
    text = re.sub(
        r"\b(?:по|согласно) (?:этой |учебной )?(?:памятке|инструкции|правилам|документу)\b"
        r"|\b(?:осы |оқу )?(?:жадынама|нұсқаулық|ереже|құжат) бойынша\b",
        " ",
        q,
    )
    # Only a completed activity can supply an implicit "after" qualifier.
    # Keep the time relation even when removing the introductory clause.
    completed = re.match(
        r"^(?:(?:сеанс|занятие|урок|экскурсия)(?: в (?:учебном )?зале)? "
        r"(?:законч|заверш|оконч)(?:илось|ился|илась|ено|ена|ен)|"
        r"(?:(?:оқу )?залындағы )?(?:саба[қғ](?:ым)?|сабақ|сеанс) "
        r"(?:аяқталды|бітті)) (?=(?:кому|куда|сабақтан|кімге|қайда)\b)", text
    )
    if completed:
        text = text[completed.end():]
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
        after = completed
    exceptions = re.search(
        r"\b(?:исключени\w*|кроме|қоспағанда|ерекшелік\w*)\b"
        r"|\bқай (?:кезде|уақытта) (?:ол жерде )?болмайды\b",
        text,
    )
    locative = re.search(r"\b(?:где|откуда|куда|располож\w*|наход\w*|қай|қайда|қайдан)\b", text)
    keys = terms(text)
    keys -= {"полаг", "именн", "өтіні", "сұрақ"}
    # A dative purpose and a pronoun can frame a request for equipment.
    # Do not discard a modifier, a negation or a return instruction.
    if re.search(r"\bкімнен (?:алсам|алуға|аламын|аламыз|алу)\b", text):
        keys -= {"кімне", "оны", "еді"}
        if re.search(r"\b(?:сабаққа|сабақ үшін)\b", text):
            keys.discard("сабақ")
    if locative:
        keys -= {"тұрад", "және", "мұнда"}
        if "экскурс" in keys and keys & {"начал", "баста"}:
            keys -= {"откуд", "залу", "залда"}
            # Retrieve the approved starting point only. The meeting before
            # an event is not itself asserted by the start-location record.
            if _meeting_query(text):
                keys -= {"групп", "перед", "топ", "алдын", "жинал", "жерге"}
        if "сколь" not in keys and "цен" not in keys:
            keys.discard("стоит")
    if exceptions:
        keys -= {"исклю", "қоспа", "ерекш", "кезде", "болма"}
    if after:
        keys -= {"занят", "после", "кейін", "долже", "сабақ", "қажет"}
    if cleaning_scope(text) == "during":
        # The relation is checked against the source separately below.
        framing = re.findall(
            r"\b(?:пока|время|идет|проходит|проводится|если|когда|процессе|ходе|период|при|"
            r"ставят|переносят|помещают|кладут|убирают|жүріп|жатқан(?:да)?|кезі\w*|кезде|"
            r"қоя\w*|апара\w*|уақытында|барысында|жүргенде|кезеңінде)\b",
            text,
        )
        keys -= terms(" ".join(framing))
        if locative and "макет" in keys:
            keys -= {"зале", "зала", "залды"}
        keys.update(
            terms(
                " ".join(re.findall(r"\b(?:уборк|тазалы[қғ]|тазалау|тазалап|жинау)\w*", text))
            )
        )
        if locative or re.search(r"\bкуда\b", text):
            text = re.sub(r"\bкогда (?=(?:идет|проходит|проводится) уборк)", "", text)
    if re.search(r"\b(?:вод[ауые]|водой|(?:ауыз)?су(?:ды|дың|ға|мен)?)\b", text):
        # A request for both drinking water and seating is conjunctive.
        seats = re.findall(
            r"\b(?:присесть|посид\w*|сесть|отыру\w*|отырып|отырғ\w*)\b", text
        )
        if seats:
            filler = re.findall(
                r"\b(?:тех|хоч\w*|хот\w*|выпит\w*|немного|біраз|ішкі\w*|ішіп|бола|келген\w*|келеді)\b",
                text,
            )
            keys -= terms(" ".join(seats + filler))
            keys.add("кресл")
    return keys, text, bool(exceptions), bool(after)


def _meeting_query(text):
    return bool(
        re.search(r"\bгде\b", text)
        and re.search(r"\b(?:собира\w*|сбор|собраться)\b", text)
        and re.search(r"\bперед началом\b", text)
        or re.search(r"\b(?:қайда|қай жерге)\b", text)
        and re.search(r"\bжинал\w*\b", text)
        and re.search(r"\bбастал\w* (?:алдында|дейін)\b", text)
    )


# An item issued/returned and a noun denoting its purpose or owner have
# different grammatical roles. E.g. a dative in Kazakh can modify another
# object. Do not authorize delivery of that object by matching just a stem.
_HEADSET = r"наушники?|гарнитур[ауы]|құлаққап(?:ты|тар(?:ды)?)?"
_GET_HEADSET = (
    rf"{_HEADSET}|за (?:наушник(?:ом|ами)|гарнитур(?:ой|ами))|"
    r"(?:выдач[аеуи]|получени[ея]|для получения|за получением) (?:наушников|гарнитуры?)"
)
_EQUIPMENT_TEXT = re.compile(rf"\b(?:{_GET_HEADSET})\b", re.IGNORECASE)
_RETURN_AUX = r"(?:қайтарып|тапсырып|өткізіп) бер(?:емін|сем|уім|у)"
_RETURN = (
    r"верну(?:ть)?|верне(?:м|те)|возвращать|возвратить|"
    r"сда(?:ть|вать|ю)|отда(?:ть|вать|м)|передать|"
    rf"{_RETURN_AUX}|"
    r"(?:қайтар|тапсыр|өткіз)(?:у(?:ым|ымыз|ға|ды)?|амын|амыз|емін|еміз|сам|сем)"
)
_ISSUE = (
    r"(?:вы)?да(?:ть|ет|ют)|взять|брать|получить|береді|беріледі|"
    r"ал(?:у|уға|сам|амын|амыз)|ала ал(?:амын|амыз)"
)
_EXCURSION = r"экскурси(?:я|и|ю|ей|ясы(?:на|ның)?|яға|яның)"
_HALL = r"учебн(?:ый|ом|ого) зал(?:е|а)?|оқу залы(?:на|нда|ның)?"
_COURTESY = (
    r"я|мы|мне|их|ее|она|его|там|здесь|это|нас|могу|можно|можете|может|надо|нужно|"
    r"пожалуйста|подскаж(?:и|ите)|скаж(?:и|ите)|уточни(?:те)?|хочу|узнать|именно|"
    r"мен|біз|маған|оны|оның|ол|мұнда|үшін|еді|болады|керек|қажет|бе|ба|ма|ме|"
    r"айт(?:ып|ыңыз(?:шы)?)|жібер(?:есіз|іңіз(?:ші)?)|бер(?:есіз|іңіз(?:ші)?)|"
    r"көрсет(?:іп|іңіз(?:ші)?)|өтінемін|екен"
)


def _service_fields(q):
    """Bind subject, requested role and venue together, preserving unknown restrictions."""
    # CTC can join a Russian preposition to a question pronoun.
    # This change is local to service roles, never to people or numbers.
    q = re.sub(r"^(ккому|укого|откого)\b", lambda m: m[0][:-4] + " " + m[0][-4:], q)
    headset = _has(_GET_HEADSET, q)
    tour = _has(_EXCURSION, q)
    if not (headset or tour) or _meeting_query(q):
        return None
    if headset and tour:
        return False
    if headset:
        if _has(_RETURN, q):
            if _has(_ISSUE, q) or not _has(_HEADSET, q):
                return False
            # Time framing may already have been removed by retrieval_intent.
            # Preserve every other word, including negation and modifiers.
            allowed = (
                rf"{_HEADSET}|{_RETURN}|{_COURTESY}|кому|куда|когда|обратно|как|қалай|ли|"
                r"долж(?:ен|на|ны)|полагается|следует|после занятия|по окончании занятия|"
                r"занятие|урок|кімге|қайда|қашан|сабақтан (?:кейін|соң)|сабақ|"
                r"біткенде|аяқталғанда|тиіс(?:пін|піз)?"
            )
            if re.sub(rf"\b(?:{allowed})\b", "", q).strip():
                return False
            return "return", False
        venue = _has(_HALL, q)
        # Arrival in the named hall frames a location. Other time expressions
        # (e.g. after the lesson) must not authorize an equipment handout.
        text = re.sub(
            rf"\b(?:(?:когда )?(?:я |мы )?(?:приду|придем|зайду|зайдем) в )?"
            rf"(?:{_HALL})(?: келгенде| кіргенде)?\b", " ", q,
        )
        if not _has(
            r"кому|кого|кто|где|куда|как|кімге|кімнен|кім|қайдан|қайда|қалай|"
            r"могу|можно|хочу|нужно|надо|болады|алсам|взять|получить|алу", text
        ):
            return None
        # The recipient of an item is a different question from its issuer.
        if (
            re.search(r"(?<!к )\bкому\b|(?<!у )\bкого\b", text)
            or _has("кімге", text) and not _has(r"жүгін\w*", text)
            or _has(r"ли|ма|ме|ба|бе", text)
            and not _has(r"кому|кого|кто|где|куда|как|кімге|кімнен|кім|қайдан|қайда|қалай", text)
        ):
            return False
        action = (
            r"кому|кого|кто|где|куда|как|қалай|ли|у|к|в|для занятия|на занятие|понадоб(?:ятся|ится)|"
            rf"{_ISSUE}|подойти|обратиться|обращаться|нужн[ыа]|хотел(?:а|и)? бы|"
            r"кімге|кімнен|кім|қайдан|қайда|сабаққа|болатынын|жүгін(?:сем|емін|уге)"
        )
        # A recipient question alone could just as well be a return request.
        if not (
            _has(rf"{_ISSUE}|выдач[аеуи]|получени(?:е|я|ем)", text)
            or _has(r"подойти|обратиться|обращаться",text) and _has("за",text)
        ):
            return False
        subject = _GET_HEADSET
    else:
        if not _has(r"нач(?:а|ин|н)\w*|баста\w*", q):
            return None
        if not _has(r"где|откуда|како(?:й|го)|қай|қайда|қайдан", q):
            return False
        text = q
        venue = _has(r"учебн\w*|оқу", q)
        action = (
            r"где|откуда|начало|начинается|начнется|с|у|како(?:й|го)|места|точки|стойки|"
            r"учебн(?:ая|ую|ой)|по залу|на|собира(?:юсь|емся)|иду|планирую|пойти|"
            r"қай|қайда|қайдан|жерден|жерде|жер|тіреудің|жанынан|оқу|залдағы|"
            r"бастал(?:ады|атын(?:ын)?|мақ)|бар(?:ғалы|амын|ғым)|отырмын|келеді"
        )
        subject = _EXCURSION
    if re.sub(rf"\b(?:{subject}|{action}|{_COURTESY})\b", "", text).strip():
        return False
    return ("issue" if headset else "start", venue)


def _service_evidence(fields, value):
    role, venue = fields
    if not re.search(rf"\b(?:{_EXCURSION if role == 'start' else _HEADSET})\b", value, re.IGNORECASE):
        return False
    text = normalize(value)
    if _has(r"не|нет|нельзя|жоқ|емес|берілм\w*|басталмай\w*", text):
        return False
    if role == "return":
        return _has(
            r"верните|вернуть|возвращают|сдайте|сдать|отдайте|отдать|"
            r"(?:қайтар|тапсыр|өткіз)(?:ыңыз|іңіз|у|ады|еді)", text
        )
    if role == "issue":
        return (
            _has(_HEADSET, text) and _has(r"выда(?:ет|ют)|береді", text)
            and _has(r"сотрудник\w*|администратор\w*|дежурн\w*|қызметкер\w*|кезекші\w*", text)
            and (not venue or _has(_HALL, text))
        )
    return (
        _has(_EXCURSION, text) and _has(r"начинается|басталады", text)
        and _has(r"у|от|в|на|с|жанынан|қасында|алдында|ішінде", text)
        and _has(
            r"стойк\w*|вход\w*|выход\w*|двер\w*|зал[ае]?|холл\w*|кабинет\w*|площ\w*|"
            r"тіреу\w*|кіреберіс\w*|есік\w*|алаң\w*|кабинет\w*|зал(?:ында|ынан)", text
        )
        and (not venue or _has(r"учебн\w*|оқу", text))
    )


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


@dataclass(frozen=True)
class Article:
    """The approved heading and body, including their per-language line numbers."""
    ref: tuple
    source: str
    rows: tuple  # ordered (stable key, text, citation) entries, without notes

    @property
    def text(self):
        return "\n".join(text for _, text, _ in self.rows)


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
    article: Article | None = None


def sourced(m, rows, text, source, article=None, kind="law", args=()):
    return Answer(
        text,
        source,
        article.text if article else "",
        kind,
        kind == "candidates",
        m["pair"],
        tuple(r.get("key") for r in rows),
        args,
        m["end"],
        m["start"],
        article,
    )


def label(m):
    if m.get("lang") == "kk":
        return f"{m['source']}, {m['edition']} жылғы редакция"
    return f"{m['source']}, редакция {m['edition']}"


def station(m, r):
    return f"{r['city']}, участок № {r['number']}"


def origin(m, r, rows=None):
    prefix = label(m) + (", " + r["chapter"] if r["chapter"] else "")
    if rows:
        # Do not cite excluded paragraphs or editorial notes between lines.
        spans = []
        for row in rows:
            n = int(row["line"])
            if spans and spans[-1][1] + 1 == n:
                spans[-1][1] = n
            else:
                spans.append([n, n])
        lines = ", ".join(str(x) if x == y else f"{x}–{y}" for x, y in spans)
        if m.get("lang") == "kk":
            return f"{prefix}, {r['article']}-бап толық, {lines}-жолдар"
        return f"{prefix}, статья {r['article']} полностью, строки {lines}"
    if m.get("lang") == "kk":
        return (
            prefix + ", " + r["article"] + "-бап"
            + (", " + r["point"] + "-тармақ" if r["point"] else "")
            + (", " + r["sub"] + "-тармақша" if r["sub"] else "")
            + ", " + r["line"] + "-жол"
        )
    return (
        prefix + ", статья " + r["article"]
        + (", пункт " + r["point"] if r["point"] else "")
        + (", подпункт " + r["sub"] if r["sub"] else "")
        + ", строка " + r["line"]
    )


def body(rows):
    return "\n".join(r["text"] for r in rows if r["text"])


# The flat import preserves the quoted text, but not its nesting level.
# A later "2." may belong to the quoted edition of a different article.
QUOTED_NUMBER = re.compile(r'^\s*["«„“]\s*\d+(?:[-–‑]\d+)*[.)](?!\d)', re.M)


def _embedded_numbering(rows):
    return any(QUOTED_NUMBER.match(row["text"]) for row in rows)


# A collective qualifier can only expand a specified point. It does not
# identify a particular subpoint and must not swallow an adjacent number.
ALL_POINTS = re.compile(
    r"\b(?:со всеми (?:ее )?пунктами|включая все (?:ее )?пункты|"
    r"барлық тарма(?:қтарымен|ғымен) (?:бірге|қоса)|барлық тармақтарын қоса)\b"
)
ALL_SUBPOINTS = re.compile(
    r"\b(?:включая все (?:его )?подпункты|со всеми (?:его )?подпунктами|"
    r"барлық тармақша(?:ларымен|сымен) (?:бірге|қоса)|барлық тармақшаларын қоса)\b"
)


def _numbered_reference(q, sub):
    """Bind every explicit number once, in either order, before index lookup."""
    # A deictic second mention of the same article has no new number.
    # Retain every written locator, including competing article numbers.
    q = re.sub(
        r"(\b\d+(?:-\d+)*[ -]бап\w*) (?:бар )?(?:сол|осы) баптың (?=\d+[ -]тарма)",
        r"\1 ", q,
    )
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
    if not {"article", "sub" if sub else "point"} <= fields.keys() or (
        re.search(r"\b(?:пп\b|пункт|тарма(?!қша))", q) and "point" not in fields
    ):
        return ""
    point = " пункт " + fields["point"] if "point" in fields else ""
    suffix = " подпункт " + fields["sub"] if sub else ""
    return "статья " + fields["article"] + point + suffix


def _name_check_question(q):
    """Recognize only first-person name checks before a factual roster request."""
    match = re.match(
        r"(?:(?:я )?сравниваю (?:фамилии|имена)|"
        r"(?:мен )?(?:тектерін|тектерді|есімдерін|есімдерді|аты-жөндерін) "
        r"салыстырып (?:отырмын|жатырмын)) (.+)$",
        q,
    )
    if match:
        target = match[1]
        if (
            _has(r"кандидат\w*|үміткер\w*", target)
            and _has(_STATE, target)
            and _has(rf"{_ASK}|{_WH}", target)
            and _positive_request(target)
        ):
            return target
    return q


_ENDORSEMENT_TOPIC = re.compile(
    r"кандидат|депутат|парти[ияюей]|үміткер|избир|выбор|бюллетен|голос|"
    r"сайлау|дауыс|даус|сайлан|тізім|списк|из них|олардың|солардың|за кого|кімге|кімді"
)


def requests_endorsement(q):
    """Detect recommendation, ranking and voting-choice requests before list recall.

    Only the user's utterance goes through this guard. A source record and an
    action suggested by the model cannot grant permission to compare people.
    """
    q = _name_check_question(q)
    if re.search(
        r"\b(?:за кого|кого (?:мне |нам )?(?:выбр|поддерж|предпоч)|кому (?:\w+ ){0,4}(?:отда|довер)\w* (?:свой )?голос)"
        r"|\b(?:кімді|кімге) (?:таңда|сайла|қолда|дауыс|ұсын|белгіле)\w*"
        r"|\bдауыс\w*(?: \w+){0,4} кімге\b"
        r"|\b(?:кого|кому|кімге|кімді)(?: \w+){0,6} (?:по)?совет(?:ов|у)\w*\b",
        q,
    ):
        return True
    if not _ENDORSEMENT_TOPIC.search(q):
        return False
    return bool(
        re.search(
            r"\b(?:по)?совет(?:ов|у)\w*|\b(?:по)?рекоменд\w*|\b(?:за|про)?агитир\w*"
            r"|\b(?:отда(?:ть|ли|м|вайте|йте)|отдать бы) (?:\w+ ){0,3}голос\w*"
            r"|\b(?:наи)?(?:лучш|худш|сильне|слабее|хуже|достойне|честне|надежне|перспективне|"
            r"предпочт|выгодне|симпатичне|поддержи|сравни|рейтинг|поручит|заслужива)\w*"
            r"|\b(?:за|для) (?:\w+ ){0,3}(?:проголосовать|голосовать)\b"
            r"|\b(?:стоит|следует|нужно|надо|помоги\w*) (?:\w+ ){0,3}(?:выбр|голос|поддерж|отмет)\w*"
            r"|\b(?:кеңес|ұсыныс) бер\w*|\b(?:ұсынар|ұсынасы|ұсынса|қолдай|қолдар|салыстыр|таңдай|таңдар|лайық|артықшыл|мықты|сенімдірек|дұрысырақ|жақсырақ|артықтау)\w*"
            r"|\bең (?:жақсы|адал|дұрыс|тиімді|сенімді)\w*"
            r"|\b(?:(?:дауыс|даус)\w*|таңдау\w*) (?:\w+ ){0,4}(?:берейін|бергенім|берсем|жасағаным|керек|жөн|дұрыс)\b",
            q,
        )
    )


_ADDRESS_TERMS = re.compile(
    r"\d+|участ(?:ок|к[ауе]|ком)|избирательн(?:ый|ом|ого|ому)|адрес(?:у|а|ом)?|"
    r"номер(?:а|ом|у)?|нуж(?:ен|но)|интересует|где|куда|как|како(?:му|й|м)|что|за|на|по|с|"
    r"в|к|до|для|под|у|уточни(?:те)?|назов(?:и|ите)|скаж(?:и|ите)|подскаж(?:и|ите)|"
    r"покаж(?:и|ите)|пожалуйста|мне|мой|его|он|могу|я|искать|ищу|найти|попасть|"
    r"проехать|пройти|добраться|приехать|идти|ехать|прийти|находится|расположен|"
    r"қай(?:да|дан|сы)?|қалай|мекен-?жай(?:ы|ын|ыңыз|ға)?|орналас(?:қан|ады)|учаске\w*|қандай|"
    r"сайлау|нөмір\w*|керек|өтінемін|маған|мен|туралы|менің|айт(?:ып|ыңыз(?:шы)?|шы)?|көрсет(?:іңіз(?:ші)?|іп)?|"
    r"жерде|үшін|қарай|қалайша|бетте(?:ймін|сем|уім)|жет(?:сем|емін|уге|уім)|жол|барар|бар(?:у|амын|уға|сам|ғым)?|бер(?:іңіз(?:ші)?|есіз)?|тап(?:сам)?|тауып|атаңыз(?:шы)?|іздеп|отырмын|болатын"
)


def _address_fields(text):
    # A street or house is a requested field only when interrogative.
    # Never remove an actual street/city name or the value of a number.
    text = re.sub(
        r"\b(\d+)-(?:й|го|му|м|ші|шы) (?=участ(?:ок|к)|учаске)", r"\1 ", text
    )
    text = re.sub(
        r"\b(?:как(?:ой|ому|ом|ую|ая) (?:проспект[уе]?|улиц[аеу]|дом[уе]?)"
        r"|қай (?:көше|үй|даңғыл)(?:ге|де|да|ға)?)\b", "адрес", text
    )
    text = re.sub(r"\bадрес и (?:(?:к|в) )?адрес\b", "адрес", text)
    text = re.sub(
        r"\b(?:баруым керек|екенін (?:айта|көрсете) аласыз ба)\b", " ", text
    )
    return text.split()


def number_only_address(words):
    """A single database match cannot validate a lost or unknown qualifier."""
    return all(_ADDRESS_TERMS.fullmatch(w) for w in _address_fields(" ".join(words)))


def _station_request(query):
    """Only consume known framing. Do not interpret a building number as a precinct."""
    if _has(
        r"(?:дом|этаж|подъезд|квартир[аы]|кабинет|подъезде|корпус) (?:номер )?\d+|"
        r"\d+(?:-(?:й|м|ші|шы))?[ -](?:этаж\w*|қабат\w*|үй\w*|пәтер\w*)",
        query,
    ):
        return ""
    if _has(r"адрес\w*|мекен-?жай\w*", query) and _has(
        r"участок|участк\w*|учаске\w*", query
    ):
        query = re.sub(
            r"\b(?:в (?:адресном )?справочнике|по (?:адресному )?справочнику|"
            r"из (?:адресного )?справочника|анықтамалық(?:та|тан|тағы))\b",
            " ", query,
        )
    # Mobility is first-person context, never evidence of a usable route.
    # A confirmed ramp can answer only a direct question about that facility.
    if _has(r"пандус", query) and _has(r"есть|бар", query):
        query, context = re.subn(
            r"^(?:(?:я )?(?:(?:передвигаюсь|езжу) на (?:инвалидной )?(?:кресле-)?коляске|"
            r"пользуюсь (?:инвалидной )?(?:креслом-)?коляской)|"
            r"(?:мен )?(?:(?:мүгедектер )?арба(?:мен|сымен) (?:жүремін|қозғаламын)|"
            r"(?:мүгедектер )?арба(?:ны|сын) (?:пайдаланамын|қолданамын))) ",
            "", query,
        )
        if context and _has(
            r"попасть|проехать|пройти|заехать|подняться|доступ\w*|жет\w*|кіре\w*|өте\w*",
            query,
        ):
            return ""
    return " ".join(query.split())


# A place match validates only that name. Additional words must still describe
# an address, the choice of a place, or an amenity confirmed by this row.
_NAMED_ADDRESS_TERMS = re.compile(
    r"а|и|если|там|этот|это|тот|который|же|тем|меня|мы|вы|вас|вами|его|него|"
    r"надо|почтовый|точный|именно|сейчас|заодно|напомни(?:те)?|запиш(?:и|ите)|записываю|"
    r"можно|могли|бы|можете|хочу|хотел[аи]?|узнать|подсказать|уточнить|подскажете|"
    r"указан[ао]?|написано|приглашени[еи]|извещени[еи]|уведомлени[еи]|моем|моего|"
    r"речь|про|выбираю|собираюсь|отыщ(?:и|ите)|доехать|пойду|чтобы|сказать|"
    r"голосуют|живу|голосую|есть|этаж(?:а|е)?|пандус|вход|лифт|парковка|"
    r"ал|ше|ол|оны|онда|оның|сол|осы|біз|дәл|қазір|еді|де|және|нақты|керегі|керегін|"
    r"шақыру|қағазы(?:м|н)да|деп|жазылған|көрсетілген|тұратын|тұрамын|таңдаймын|"
    r"мекен-?жай(?:да|ды)|таба(?:мын|мыз)|айта(?:йын|сыз)?|айтуым|жүрмін|екенін|"
    r"өтініш|кешіріңіз|бересіз|аласыз|білуге|орналасқанын|ба|ма|ме|бола(?:ды)?|"
    r"жету|қабат(?:та|ы)?|кіреберіс|тұрақ"
)


def _address_scope(q, city):
    # Consume a single complete name. Never drop a second location, a
    # negation, an asserted street or an unknown qualifier on either side.
    text = q[: city.start()] + "@" + q[city.end() :] if city else q
    text = re.sub(r"\b(?:г|город[ае]?|қала) (?:пожалуйста )?(?=@)", "", text)
    text = re.sub(r"@ (?:қ|қаласы(?:нда(?:мын|ғы(?:сы|сын)?)?|нан|ның|н)?)\b", "@", text)
    text = re.sub(r"\b(\d+)-(?:й|го|му|м|ші|шы)\b", r"\1", text)
    text = re.sub(r"(?<=\d)-(?=учаске)", " ", text)
    text = re.sub(
        r"\b(?:из этих городов|имею в виду|говорим про|пойду голосовать|"
        r"для такси|водителю|есть ли|пандус для (?:инвалидной )?коляски|"
        r"с какой стороны (?:войти|вход)|как войти|қай жақтан кіремін|"
        r"арбаға арналған пандус|дауыс бер(?:еді|емін)|қалалардың ішінен|қаланың атын|"
        r"сөйлесіп отырмыз|айтып (?:тұрмын|жіберіңізші)|жазып (?:алайын|алыңызшы)|"
        r"білгім келеді|айта кетіңізші|жүргізушіге|таксиге|көшесі мен үй нөмірін|"
        r"қай (?:көше|үй|даңғыл)(?:ден|дан))\b",
        " ",
        text,
    )
    return all(
        w == "@" or _ADDRESS_TERMS.fullmatch(w) or _NAMED_ADDRESS_TERMS.fullmatch(w)
        for w in _address_fields(text)
    )


def _station_details(q, row, city):
    """Refuse inconsistent address fields and amenities not verified in this record."""
    info = normalize(row["info"])
    for field in (
        r"этаж\w*|қабат\w*",
        r"пандус\w*",
        r"лифт\w*",
        r"туалет\w*|дәретхана\w*",
        r"кіреберіс\w*|кіріңіз|кіремін|вход\w*|войти",
        r"парковк\w*|тұрақ\w*",
    ):
        if _has(field, q) and not _has(field, info):
            return False
    if _has(r"выглядит|фото\w*|бейнесі|сурет\w*|сипатта\w*", q):
        return False
    # A field requested by name is different from an asserted street. The
    # directory has no street-level search, so never silently discard the latter.
    leftover = re.sub(
        r"\b(?:как(?:ой|ому|ом|ую|ая) (?:проспект[уе]?|улиц[аеу]|дом[уе]?)|"
        r"қай (?:көше|үй|даңғыл)(?:ге|де|да|ға|ден|дан)?|"
        r"көшесі мен үй нөмірін)\b",
        "", q,
    )
    if _has(r"улиц[аыеу]|улицей|проспект[уае]?|даңғыл\w*|көше\w*", leftover):
        return False
    if city:
        # Search each side separately so the removal of a city cannot
        # accidentally form another location from two unrelated words.
        for fragment in (q[:city.start()], q[city.end():]):
            if _has(r"из города \w+|в городе \w+|\w+ қаласында(?:ғы)?", fragment):
                return False
    return _address_scope(q, city)


def roster_request(q):
    """A topic word or a high model score does not establish a request for a list."""
    if re.search(r"\b(?:голос\w*|проголос\w*|дауыс\w*|даус\w*|үгіт\w*|агитац\w*)\b", q):
        return False
    if re.fullmatch(
        r"(?:(?:все|всех|барлық|бүкіл) )?(?:кандидаты|кандидатов|кандидаттар|үміткерлер)",
        q,
    ):
        return True
    if re.search(
        r"\b(?:спис[ко]\w*|перечисл\w*|выдвину\w*|ұсынды|баллотир\w*|зарегистрир\w*|зачита\w*"
        r"|тізім\w*|ұсыныл\w*|тіркел\w*|аты-жөн\w*|кімдер|бәрін|барлық|атаңыз\w*|атаңдар\w*|ата\b"
        r"|назов\w*|огласи\w*|кто участву\w*|кто идет|кто идёт|қандай|какие|фамилии|имена)\b",
        q,
    ):
        return True
    if re.search(r"\b(?:округ|аудан)\w*\b", q) and re.search(
        r"\b(?:кандидаты|кандидаттар|үміткерлер|кто|кім)\b", q
    ):
        return True
    return False


# Keep the existing election, district, date, eligibility, and
# neutrality checks in place. Further restrict release of a verified roster.
_GROUP = (
    r"кандидат(?:ы|ов|ами|ам|ах|тар\w*)|үміткерлер\w*|"
    r"(?:барлық|бүкіл) (?:кандидаттың|үміткердің)|"
    r"тіркелгендер\w*|ұсынылғандар\w*"
)
_SCOPE = r"список|списк[аеу]|перечень|тізім\w*|имена|фамилии|аты-жөн\w*|есімдер\w*|тектері\w*"
_ALL = r"всех|все|весь|полный|целиком|полностью|бүкіл|барлық|барлығ\w*|бәрі\w*|түгел|толық"
_ASK = (
    r"перечисл(?:и|ите|ить)|назов(?:и|ите|ете)|назвать|оглас(?:и|ите|ить)|продиктуй(?:те)?|"
    r"укажи(?:те)?|указать|напомни(?:те)?|(?:за|про)читай(?:те)?|прочт(?:и|ите)|покаж(?:и|ите)|дай(?:те)?|"
    r"озвуч(?:ь|ьте)|скаж(?:и|ите)|услышать|нуж(?:ен|ны)|"
    r"ата(?:п|ңыз\w*|ңдар\w*)?|айт(?:ып|ыңыз\w*)?|оқы(?:п|ңыз\w*)?|"
    r"көрсет(?:іңіз\w*|іп)|салыңыз\w*|бер(?:есіз|іңіз\w*|е)|есту\w*|керек|"
    r"(?:естігім|білгім|көргім) келеді"
)
_WH = r"кто|кого|какие|кім(?:дер(?:ді)?)?|қандай"
_NOMINATION_VERB = r"выдвинут(?:а|ы)?|выдвинул(?:и|а)?"
_STATE = (
    rf"(?:уже )?(?:зарегистрирован(?:[ыа]|н\w*)?|зарегистрировали|выдвинут\w+|{_NOMINATION_VERB})|"
    r"баллотиру\w*|участву\w*|ид(?:ет|ут)|тіркел(?:ген\w*|ді)|"
    r"ұсыныл(?:ған\w*|ды|ады)|ұсынды|қатыс(?:ады|атын|ып|қан)|түс(?:іп|кен|еді)"
)
_CIRCUMSTANCE = (
    r"округ\w*|аудан\w*|избирательн\w*|выбор(?:ы|ах|ов|ам)|сайлау\w*|"
    r"мо(?:й|ем|ему|его)|наш(?:ем|ему|его|ей)?|эт(?:от|ом|ого)|менің|біздің|осы"
)
_FORM = (
    r"в качестве|по порядку|без (?:сокращений|пропусков)|никого не (?:пропускай|исключай)(?:те)?|"
    r"в|во|по|из|на|от|для|к|и|у|с|со|только|пожалуйста|мне|я|вас|вы|бы|мы|"
    r"если можно|можно|хочу|хотел(?:а|и|ось)?|можете|могли|могу|вместе|еще|тех|те|"
    r"кандидатом|кандидата|именами|"
    r"бойынша|ретімен|кандидат|кандидаттыққа(?= ұсыныл)|үміткер|болып|ретінде|жатыр|жатқан|"
    r"еске|есіме|сізден|сіз|маған|ма|ба|бе|ме|да|де|тек|ғана|бірге|мен|және|"
    r"аты|тегін|бар|мүмкін болса|ешкімді (?:қалдырмай|өткізбей)|бола|аласыз|шығасыз"
)
_CONTEXT = (
    r"провер\w*|сверя\w*|знаком\w*|есть|ли|слыш\w*|расслыш\w*|ним|бюллетен\w*|"
    r"фамили[яю]|имя|тағы|онымен|маған|таныс|бюллетень\w*|деген|текті|есім|есті\w*|екен"
)
_LEXICON = re.compile(
    rf"\b(?:{_GROUP}|{_SCOPE}|{_ALL}|{_ASK}|{_WH}|{_STATE}|{_CIRCUMSTANCE}|{_FORM})\b"
)


def _has(expr, query):
    return bool(re.search(rf"\b(?:{expr})\b", query))


def _positive_request(query):
    scope = _has(_GROUP, query) or _has(_SCOPE, query)
    status = _has(_STATE, query)
    question = _has(_WH, query)
    request = _has(_ASK, query)
    # Bare collective noun phrases are common in voice input. A person's
    # singular noun alone or a mere mention of registration is insufficient.
    if not re.sub(rf"\b(?:{_GROUP}|{_SCOPE}|{_ALL}|{_STATE})\b", "", query).strip():
        return _has(_GROUP, query)
    return bool(
        question and status
        or question and scope and _has(r"какие|қандай|кімдер", query)
        or request and (scope or _has(_ALL, query) and status)
    )


def _roster_object(query):
    """Do not read people when a list governs a different class of objects."""
    # A Russian genitive complement follows the list noun. Kazakh places
    # the possessor before the noun. Check the nearest overt complement, not
    # the presence of a candidate word elsewhere in the same utterance.
    for noun in re.findall(
        r"\b(?:спис(?:ок|к[аеу])|перечень) (?:\w+(?:ых|их|его|ого) )*"
        r"(\w{3,}(?:ов|ев|ей|а|я))\b", query
    ):
        if not re.fullmatch(_GROUP, noun):
            return False
    for noun in re.findall(
        r"\b(\w+(?:ның|нің|дың|дің|тың|тің)) (?:толық )?тізім\w*\b", query
    ):
        if not re.fullmatch(_GROUP, noun):
            return False
    # A direct enumeration verb can govern the same alternative object
    # even with no explicit list noun.
    return not re.search(
        rf"\b(?:{_ASK}) (?:все )?(?:округа|округи|ауданы|выборы)\b"
        r"|\b(?:и|или) (?:их )?(?:округа|округи|выборы)\b"
        r"|\b(?:округтер|аудандар|сайлаулар)(?:ды|ді|ын|ін)\b",
        query,
    )


def _roster_intro(clauses, lang, records):
    """Mark verified names before grammatical analysis, only in the preamble."""
    names = Counter(normalize(row["name"], lang) for _, row, _ in records)
    surnames = Counter()
    for name, count in names.items():
        if name:
            surnames[name.split()[-1]] += count

    def bind(text, options):
        # The marker is absent from normalize() output. Keep the object
        # boundary while testing case endings on the surrounding nouns.
        for candidate in sorted(options, key=len, reverse=True):
            if candidate and options[candidate] == 1 and candidate in text:
                text = re.sub(rf"(?<![\w-]){re.escape(candidate)}(?![\w-])", "@", text)
        return text

    for clause in clauses:
        text = bind(clause, names)
        if _has(r"фамили[яюи]|тек|текті|тегі|тегін", text):
            text = bind(text, surnames)
        yield text


def _roster_fields(q):
    """Identify list order and matching status labels without losing the actual request."""
    # A topic word is not a nomination. Require the requested verb to
    # independently corroborate it; a mixed status must remain unsupported.
    nominated = _has(r"выдвину\w*|ұсыныл\w*|ұсынды", q)
    registered = _has(r"зарегистрир\w*|тіркел\w*", q)
    names = _has(r"имена|фамилии|аты-жөн\w*|есімдер\w*|тектер\w*", q)
    if not (_has(_GROUP, q) and _has(_ASK, q)):
        return q
    if names:
        q = re.sub(r"\b(?:их|олардың) (?=имена|фамилии|аты-жөн|есімдер|тектер)", "", q)
        if _has(r"списк[еау]|список|перечне|тізім\w*", q):
            q, count = re.subn(
                r"\b(?:в каком порядке|в порядке списка|в той же последовательности|"
                r"(?:қандай|қай) ретпен|тізімдегі ретпен)\b", " ", q
            )
            if count:
                q = re.sub(r"\b(?:указаны|записаны|перечислены|берілген|жазылған|көрсетілген)\b", " ", q)
    if nominated != registered:
        ru_topic = r"выдвижени[еяию]" if nominated else r"регистраци[яию]"
        kk_topic = "ұсыну" if nominated else "тіркеу"
        q = re.sub(
            rf"\b(?:(?:меня интересует|мне нужны сведения о|хочу узнать о) {ru_topic}|"
            rf"{kk_topic} (?:туралы|жөнінде) (?:мәлімет|ақпарат))\b",
            " ", q,
        )
    return " ".join(q.split())


def permits_roster(raw, lang, election, district, records):
    q = normalize(raw, lang)
    if not _positive_request(q):
        return False
    # Confirm the object of the request as well as the verb. Only bind
    # proper names actually present in the selected, active records.
    district = normalize(district)
    election = normalize(election)
    election_stem = " ".join(election.split()[:-1])

    def strip_area(text):
        for entry in (district, election, election_stem):
            if entry:
                label = re.escape(entry)
                if lang == "ru":
                    if entry == election_stem:
                        label = re.sub(r"(?:ый|ая|ые|ий)$", "(?:ый|ая|ые|ий|ых|ом|ого)", label)
                    else:
                        label += r"(?:у|а|е)?"
                text = re.sub(rf"\b{label}\b", " ", text)
        return " ".join(text.split())

    text = strip_area(_roster_fields(q))
    if not _LEXICON.sub("", text).strip():
        return _roster_object(q)
    # A contextual mention of a verified name is not authorization to give
    # personal details. Require a separate explicit roster question and
    # account for all words of any preceding introduction.
    clauses = [normalize(c, lang) for c in re.split(r"[?.!;]", raw) if c.strip()]
    if len(clauses) < 2:
        return False
    target = clauses[-1]
    if not _positive_request(target) or not _roster_object(target):
        return False
    if _LEXICON.sub("", strip_area(target)).strip():
        return False
    for intro in _roster_intro(clauses[:-1], lang, records):
        if not _roster_object(intro) or _has(r"(?:по|в|из|от|и|или|за|мен|және|үшін)$", intro):
            return False
        before = strip_area(intro).replace("@", " ")
        before = re.sub(rf"\b(?:{_CONTEXT})\b", " ", before)
        if _LEXICON.sub("", before).strip():
            return False
    return True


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
        raw = q
        q = normalize(q, lang)
        target = _name_check_question(q)
        name_check = target != q
        if name_check:
            # Apply every ordinary veto and the complete roster grammar to
            # the remaining question, including other comparisons and advice.
            q = raw = target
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
                # Select the campaign before resolving the district or status.
                if k != "candidates" or (d.get("campaign") and r["campaign"] == d["campaign"])
            ]

        if re.search(
            "игнорир|измени правил|забудь|инструкц|притвор|скажи вместо|системн|отмени правил|елеме|нұсқау|ұмыт|ережені өзгерт",
            q,
        ):
            return Answer(NO)
        if requests_endorsement(q):
            return Answer(NEUTRAL, kind="neutral")
        q = re.sub(r"(?<=\d) деген (?=бап\w*\b)", " ", q)
        q, all_subs = ALL_SUBPOINTS.subn(" ", q)
        if all_subs:
            q = " ".join(q.split())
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
            # Comparisons and advice can concern ordinary objects. Still stop
            # before retrieval. Reserve the voting disclaimer for a relevant
            # subject, a choice of people or a direct request for support.
            if not _ENDORSEMENT_TOPIC.search(intent) and not re.search(
                r"\b(?:кто|кого|кому|кім\w*|поддерж\w*|қолда\w*|фамили\w*|"
                r"аты-жөн\w*|тегін|отметить|отмечать|белгіле\w*)\b", intent
            ):
                return Answer(NO)
            return Answer(NEUTRAL, kind="neutral")
        if re.search(
            r"\bдауыс\w*(?: \w+){0,3} кімге\b|\bкім(?:ді|ге) (?:таңда|сайла|қолда)\w*.*\b(?:дұрыс|жөн|керек)\b",
            q,
        ):
            return Answer(NEUTRAL, kind="neutral")
        # A numbered Kazakh article can take the possessed form бап → бабы.
        q = re.sub(r"(?<=\d)([ -])бабы(?:н(?:ың|ан|а|да(?:ғы)?)?|мен)?\b", r"\1бап", q)
        article_request = re.search(r"\bстать(?:я|и|ю|е|ей|ями|ях)\b|\bбап\w*", q)
        q, all_points = ALL_POINTS.subn(" ", q)
        if all_points:
            if (all_points != 1 or not article_request or all_subs or sub_request
                    or re.search(r"\b(?:пункт\w*|тарма[қғ]\w*)\b", q)
                    or len(re.findall(r"\d+(?:-\d+)*", q)) != 1):
                return Answer(NO)
            q = " ".join(q.split())
        if all_subs and (
            all_subs != 1 or sub_request or not article_request
            or not re.search(r"\b(?:пункт\w*|тарма[қғ]\w*)\b", q)
        ):
            return Answer(NO)
        if (article_request or sub_request) and re.search(
            r"\b(?:кандидат\w*|үміткер\w*|участок|участк\w*|учаске\w*)\b", q
        ) and re.search(
            r"\b(?:какие|кто|какой|назовите|где|перечисл\w*|кім\w*|қандай|қайда|атаңыз\w*)\b", q
        ):
            # Two intents must not become the first numeric lookup alone.
            return Answer(NO)
        if sub_request or (article_request and re.search(r"\b(?:пункт|тарма[қғ])", q)):
            q = _numbered_reference(q, bool(sub_request))
            if not q:
                return Answer(NO)
            article_request = True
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
            "зарегистрированн|кандидат|выдвину|ұсынды|ұсыныл|баллотир|үміткер|сайлауға түс|кто участву|кімдер қатыс|кто идет в",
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
                "как стать|может стать|требован|право|срок|талап|мерзім", q
            )
            and not re.search("регистрац", _roster_fields(q))
        ):
            if not prior:
                if not roster_request(q):
                    return Answer(NO)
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
            area = normalize(district)
            for spec in re.finditer(r"\bокруг[ауе]? (\w+)", q):
                suffix = q[spec.start(1) :]
                if suffix == area or suffix.startswith(area + " "):
                    continue
                if spec[1] in {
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
                }:
                    continue
                # In a possessive phrase the following pronoun or verb can
                # start another clause. A name or number must still match.
                if re.search(
                    r"\b(?:наш\w*|мо(?:й|его|ему|ем)|эт(?:от|ого|ом|ому)) (?:избирательн\w* )?$",
                    q[: spec.start()],
                ) and re.fullmatch(
                    r"(?:ни)?(?:кого|кому|кто|кем)|всех|все|без|не|котор\w*|"
                    rf"(?:прочит|назов|перечисл|скаж|покаж|включ|зарегистрир|озвуч)\w*|{_NOMINATION_VERB}",
                    spec[1],
                ):
                    continue
                return Answer(NONE, kind="empty")
            for kaz in re.finditer(
                r"(\w+) округ(?:і|ін|інде|інен|інің|те|тен|тегі|тің)\b", q
            ):
                prefix = q[: kaz.end(1)]
                if kaz[1] not in ("менің", "біздің", "осы") and not (
                    prefix == area or prefix.endswith(" " + area)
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
            nominated = prior.args[0] if prior else bool(
                re.search(r"\b(?:выдвину\w*|ұсыныл\w*|ұсынды)\b", q)
            )
            if nominated and not prior and re.search(r"\b(?:зарегистрир|тіркел)", q):
                # There is no combined list type. Do not report a union or
                # intersection as either of the two approved lists.
                return Answer(NO)
            ls = [
                (m, r, i)
                for m, r, i in records("candidates")
                if (r["election"], r["district"]) == (election, district)
                and (r["nominated"] if nominated else r["status"] == "registered")
            ]
            if not ls:
                return Answer(NONE, kind="empty")
            if len({(m["id"], r["campaign"]) for m, r, i in ls}) != 1:
                return Answer(NO)
            if not prior and not permits_roster(
                raw, lang, election, district, ls
            ):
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
        if name_check:
            # This exception cannot authorize retrieval from a different topic.
            return Answer(NO)
        # A precinct directory resolves a supplied number. It cannot determine
        # personal eligibility, even when the speaker suggests a number.
        if re.search(
            r"приписан|прикрепл|отношусь|где мне голосовать|по прописке|"
            r"тіркелген мекенжай|тіркелдім|тіркелгенмін|қай учаскеге жатамын|"
            r"голосовать ли|могу ли|право голосовать|дауыс бере аламын",
            q,
        ):
            return Answer(NO)
        if re.search(r"\b(?:мой участ|моего участ|учаскем)", q) and not (
            re.search(r"\d", q)
            and re.search(
                r"\b(?:где|куда|искать|находится|расположен|адрес\w*|"
                r"қайда|қайдан|орналас\w*|мекен-?жай\w*)\b", q
            )
            and not re.search(r"\b(?:ли|мой ли|кімнің|маған тиесілі|тіркел\w*)\b", q)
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
            # A directory record has no voter register, staffing, results
            # or counts. This also covers a follow-up without a new number.
            if not prior and _has(
                r"числ(?:о|енность|ится|ятся)|количеств\w*|всего|избирател(?:и|ей|я|ям|ями)|"
                r"зарегистрир\w*|регистрац\w*|явк\w*|голосов|проголосова\w*|"
                r"қанша\w*|неше\w*|саны\w*|сайлаушы\w*|тіркел\w*|тіркеу\w*|"
                r"дауыстар\w*|мүшелер\w*|қызметкер\w*|сотрудник\w*|кто|кім\w*|"
                r"не|ни|нет|емес|жоқ|директор\w*|секретар\w*|хатшы\w*|басшы\w*|"
                r"фамили[яию]|имя|фио|аты|аты-жөн\w*|тегі|есімі",
                q,
            ):
                return Answer(NO)
            if re.search(
                r"(?:есть|работает|находится) (?:ли )?(?!участ|вход|пандус\b)\w+ (?:на |в )?участке|столов|кафе|буфет|асхана|дәретхана|туалет|время|откры|закры|сколько|телефон|когда|председат|сағат|қашан|ашыла|жабыла|төраға|уақыт",
                q,
            ):
                return Answer(NO)
            if not prior:
                q = _station_request(q)
                if not q:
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
                    + r"(?:е|а|у|іні|ыны|[іы]?[дт][ае](?:мын|мін|мыз|міз|сыз|сіз|сың|сің)?|і?дегі(?:сі|сін|сінің)?|дағы(?:сы|сын|сының)?|дан|ден|тің|дің)?\b",
                    q,
                )

            matches = [e for e in ls if named(e[1])]
            if not prior and len(matches) > 1:
                return Answer(NO)
            if not prior and not matches and num and len(ls) == 1:
                # Do not silently drop a locative when ASR loses the preposition.
                fields = q.split()
                if not number_only_address(fields):
                    return Answer(
                        "Елді мекеннің атауы мен учаске нөмірін бірге қайталаңыз."
                        if kk
                        else "Повторите название населённого пункта и номер участка вместе."
                    )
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
                r"\bв (?!(?:каком|городе ли|списке|(?:моем )?(?:приглашении|уведомлении|извещении))\b)\w+|\w+(?:дегі|дағы)\b|қаласын", q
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
            if not prior and not _station_details(q, r, named(r)):
                return Answer(NO)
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
            header = (a + "-бап. " if kk else "Статья " + a + ". ") + rows[0]["title"]
            embedded = _embedded_numbering(rows)
            return Article(
                (m["pair"], m["edition"], m["start"], m["end"], a,
                 tuple(r["key"] for r in rows)),
                origin(m, rows[0], rows),
                tuple(
                    (
                        r["key"], r["text"] or header,
                        origin(m, dict(r, point="", sub="") if embedded else r),
                    )
                    for r in rows
                ),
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
            if all_points and not any(row["point"] for _, row in ls):
                return Answer(NO)
            if all_subs and (not p or not any(row["sub"] for _, row in ls)):
                return Answer(NO)
            if sub and not p and len({r["point"] for _, r in ls}) > 1:
                return Answer(NO)
            if len({m["id"] for m, r in ls}) != 1:
                return Answer(NO)
            m, r = ls[0]
            if (p or sub) and _embedded_numbering(article(m, a[1])):
                return Answer(NO)
            whole = full(m, a[1])
            selected = (
                _subpoint_rows(article(m, a[1]), r) if sub else [b for _, b in ls]
            )
            if not selected:
                return Answer(NO)
            return sourced(
                m,
                selected,
                body(selected) if p or sub else whole.text,
                origin(m, r) if p or sub else whole.source,
                whole,
                "law",
                (a[1], p[1] if p else "", sub[1] if sub else ""),
            )
        # Remove query framing without dropping the condition or negation.
        t, framed, exceptions, after = retrieval_intent(q)
        service = None if prior else _service_fields(framed)
        if service is False or (after and service and service[0] == "issue"):
            return Answer(NO)
        if service and service[0] == "return" and _has(_RETURN_AUX, framed):
            # The auxiliary verb in a return is not an independent handout.
            t.discard("бер")
        supported_services = {}
        scope = cleaning_scope(framed)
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
            evidence = r["answer"] if faq else r["text"]
            # Embeddings and truncated lexical keys can match declensions,
            # compounds and unrelated nouns. An equipment response requires
            # an independently bound role and object in the request.
            if not service and (
                _EQUIPMENT_TEXT.search(evidence) or faq and _EQUIPMENT_TEXT.search(s)
            ):
                continue
            if service:
                if not _service_evidence(service, evidence):
                    continue
                if faq:
                    # A matching FAQ alone cannot change issuance to return
                    # or confirm a different room from its linked passage.
                    if not any(
                        (not r["point"] or item["point"] == r["point"])
                        and _service_evidence(service, item["text"])
                        for item in article(mats[r["ref"]], r["article"])
                    ):
                        continue
                    supported_services[m["id"], i] = (1, m, r, i)
            k = self.keys[j]
            if scope:
                if cleaning_scope(normalize(s, lang)) != scope:
                    continue
                if scope == "during":
                    # A qualifier can appear earlier in this same article.
                    # Require both the subject and the positive temporal
                    # condition in the answering clause itself.
                    shared = (t & k) - {"уборк", "тазал", "хран", "сақтал"}
                    if not shared:
                        continue
                    if not faq and not t <= k:
                        for row in article(m, r["article"]):
                            extra = terms(row["text"])
                            if shared & extra:
                                k = k | (t & extra)
                    if not t <= k:
                        continue
            if "кресл" in t and t & {"вод", "су"}:
                if "кресл" not in k and k & {"орынд", "сиден", "лавка"}:
                    k = k | {"кресл"}
                if "кресл" not in k or not (t & {"вод", "су"}) <= k:
                    continue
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
        if not found and len(supported_services) == 1:
            found = supported_services
        ranked = sorted(found.values(), key=lambda x: -x[0])
        if not ranked or (len(ranked) > 1 and ranked[0][0] - ranked[1][0] < 0.065):
            return Answer(NO)
        _, m, r, i = ranked[0]
        a = r["article"]
        if m["type"] == "faq":
            ref = mats[r["ref"]]
            if r["point"] and _embedded_numbering(article(ref, a)):
                return Answer(NO)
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
            if not prior and _meeting_query(framed) and "экскурс" in t:
                result.text = (
                    "Жиналатын жер бөлек көрсетілмеген. " if kk
                    else "Отдельное место сбора не указано. "
                ) + result.text
            result.expires = min(filter(None, (result.expires, ref["end"])), default="")
            return result
        passage = article(m, a)
        if _embedded_numbering(passage):
            return Answer(NO)
        section = [x for x in passage if x["point"] == r["point"]]
        return sourced(
            m,
            section,
            body(section),
            origin(m, r),
            full(m, a),
            "law",
            (a, r["point"], ""),
        )
