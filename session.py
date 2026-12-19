"""Only typed context and approved output survive between turns."""

import re
import threading
import time

from engine import ALL_POINTS, ALL_SUBPOINTS, QUOTED_NUMBER, Answer, normalize, requests_endorsement, terms
from ru import HELP
from voice_worker import _negated, switch as requested_language

HELLO_KK = "Қазақша сөйлесу үшін «Қазақша» деп айтыңыз немесе 1 пернесін басыңыз. Сөйлеу үшін бос орын пернесін басыңыз."
HELLO_RU = "Для разговора на русском скажите «Русский» или нажмите 2. Чтобы говорить, нажмите пробел. Для справки нажмите F1."
HELP_KK = "Бос орын — сұрақ қою немесе жазуды тоқтату. Escape — тоқтату. F2 — қайталау. F3 — жалғастыру. F4 — баяу. F5 — жылдам. F6 — дереккөз. F7 — толық оқу. F8 — аяқтау. F9 — сәлемдесу. F10 — мәтін енгізу."
COMMANDS = {
    "finish": r"(?:заверш\w*|законч\w*) (?:разговор|сеанс|диалог)|до свидания|(?:әңгімені|сеансты|сөйлесуді) (?:аяқта(?:ңыз)?|тоқтат(?:ыңыз)?)(?:шы|ші)?|сау бол\w*",
    "help": r"помощь|справка|как пользоваться|көмек\w*|анықтама",
    "slower": r".*(?:медленнее|помедленней|баяу\w*).*",
    "faster": r".*(?:быстрее|побыстрей|жылдам\w*|тезірек).*",
    "pause": r"тоқтата тұр(?:айық|амыз|ыңыз|шы)?|кідіре тұр(?:айық|амыз|ыңыз|шы)?|пауза|стоп|останови\w*|кідіріс|тоқта(?:ңыз|т(?:ыңыз)?|й тұр(?:ыңыз)?)?(?:шы|ші)?(?: тұрыңыз)?",
    "resume": r"продолж\w*(?: чтение)?|дальше|жалғастыр(?:ыңыз)?(?:шы|ші)?",
    "read_source": (
        r"(?:теперь |а )?(?:назов\w* |укаж\w* |прочт\w* |дайте |покаж\w* )?"
        r"(?:мне )?источник (?:этой |этого |последней |последнего |данного |данной )?"
        r"(?:записи|ответа|сообщения|информации|цитаты)|"
        r"(?:а )?(?:назов\w* |прочитай |какой |каков |укажи |скажи |где )?"
        r"(?:у вас )?источник\w*(?: информации| сведений| данных)?|"
        r"откуда (?:эта |эти )?(?:информация|сведения|данные)|"
        r"(?:енді )?(?:осы |бұл )?(?:жазбаның |ақпараттың |жауаптың )?"
        r"дереккөз\w*(?: қандай| атаңыз\w*| айтыңыз\w*| көрсетіңіз\w*)?|"
        r"(?:осы |бұл )?(?:ақпарат |мәлімет )?қайдан алын\w*"
    ),
    "full": r"(?:проч\w*|озвуч\w*|читай) (?:эту |этот )?(?:статью|список|ответ|пункт) от начала до конца|(?:осы |сол )?(?:бапты |тізімді |жауапты |тармақты )?басынан (?:соңына|аяғына) дейін оқ\w*(?: бер\w*)?|(?:(?:а )?теперь )?(?:проч\w* |читай |озвуч\w* )?(?:всю |весь )(?:эту |этот )?(?:статью|ответ|список)|(?:енді )?(?:осы )?(?:бапты |тізімді )?(?:түгел|толық) оқ\w*(?: \w+)*|(?:проч\w* |читай )?(?:статью |ответ |список )?(?:полностью|целиком|без сокращений)|(?:бапты |тізімді )?толық(?: оқ\w*)?(?: бер\w*)?",
    "repeat": r"повтор\w*(?: еще раз| ответ| пожалуйста)?|еще раз|қайтала(?:ңыз)?(?:шы|ші)?|қайта айт(?:ыңыз)?(?:шы|ші)?",
    "next": r"следующ\w*(?: пункт| кандидат)?|келесі\w*(?: тармақ)?",
    "previous": r"предыдущ\w*(?: пункт| кандидат)?|алдыңғы\w*(?: тармақ)?",
}


# Context is a closed set of referents. Do not extract a position or a citation
# from a new question just because it happens to contain a number or a name.
_FRAME = (
    r"а|ал|и|из|в|на|по|с|под|за|от|только|еще|раз|теперь|тогда|там|тут|пожалуйста|"
    r"мне|меня|я|вы|мы|у|вас|них|того|ее|ней|эт(?:от|ом|ой|и|у|им|ого|о)|"
    r"как|где|можно|ли|уточни(?:те)?|назов\w*|скаж\w*|покаж\w*|повтор\w*|"
    r"енді|сонда|сіз|біз|мен|маған|осы|бұл|сол|солардың|ше|еді|тек|қайта|рет|"
    r"ата(?:п|ған|ңыз\w*)?|айт(?:ып|ыңыз\w*)?|қайтала(?:ңыз\w*)?|бер(?:іңіз\w*)?|керек"
)
_PEOPLE = (
    r"кандидат(?:ы|а|ов|у|ом|тар\w*|тың)?|человек\w*|люди|людей|имя|имена|фамил\w*|"
    r"үміткер\w*|адам\w*|аты(?:-жөн\w*)?|есім\w*|тег\w*|тек(?:ті|тер\w*)"
)
_SOURCE_SUBJECT = {
    "candidates": _PEOPLE + r"|переч(?:ень|ня|не)|списк\w*|список|тізім\w*",
    "station": r"адрес\w*|дом\w*|улиц\w*|участ(?:ок|к\w*)|үй\w*|мекенжай\w*|көше\w*|учаске\w*",
    "law": r"стать[яиюе]|пункт\w*|цитат\w*|бап\w*|тармақ\w*|үзінді\w*",
}


def _passage_origin(cmd, source):
    """A reading-origin question may name only levels present in this citation."""
    ru = r"(?:какой статьи|какого (?:под)?пункта)"
    if not re.fullmatch(
        rf"из {ru}(?: (?:(?:и )?(?:из )?{ru}|и подпункта)){{0,2}} "
        r"(?:вы )?(?:это )?(?:про|за)читали|"
        r"(?:мұны |осыны |оны )?(?:қай (?:баптың|бабының) )?(?:қай (?:тармақтың|тармағының) )?"
        r"қай (?:баптан|бабынан|тармақтан|тармағынан|тармақша(?:дан|сынан)) (?:оқыдыңыз|алдыңыз)",
        cmd,
    ):
        return False
    for level, marker in (
        (r"пункта|тармақ(?:тың|тан)|тармағы(?:ның|нан)", r"пункт \d|\d+(?:-\d+)*-тармақ\b"),
        (r"подпункта|тармақша\w*", r"подпункт \d|\d+(?:-\d+)*-тармақша\b"),
    ):
        if re.search(rf"\b(?:{level})\b", cmd) and not re.search(rf"\b(?:{marker})", source):
            return False
    return True


def _citation(cmd, record, source=""):
    """Ask for the origin of the last answer, with no unrelated subject or number."""
    kind = record.kind
    if record.article and source and _passage_origin(cmd, source):
        return True
    noun = (
        r"источник\w*|запис[ьи]\w*|документ\w*|справочник\w*|"
        r"дереккөз\w*|жазба\w*|құжат\w*|анықтамалық\w*|откуда|қайдан|"
        r"ссылк\w*|ссыла\w*|опира\w*|основани\w*|сілтеме\w*|негіздел\w*|сүйен\w*"
    )
    if not re.search(rf"\b(?:{noun})\b", cmd):
        return False
    if not re.search(
        r"\b(?:как\w*|откуда|қай\w*|қандай|қалай|назов(?:и|ите)|"
        r"укаж(?:и|ите)|атаңыз(?:шы)?|көрсетіңіз(?:ші)?)\b", cmd
    ):
        return False
    subject = _SOURCE_SUBJECT.get("law" if kind == "faq" else kind, r"(?!)")
    if record.campaign:
        subject += (
            r"|выдвижени[еиюя]|выдвинут\w*|ұсыну\w*|ұсыныл\w*"
            if record.args == (True,)
            else r"|регистраци[ияю]|зарегистрирован\w*|тіркеу\w*|тіркел\w*"
        )
    if kind in ("law", "faq"):
        # Match a single, explicitly named subject against the prior answer.
        # Limit the work to one token regardless of document size.
        topic = re.search(r"\b(?:про ([^\W\d_]{5,})|([^\W\d_]{5,}) туралы)\b", cmd)
        if topic:
            noun_form = re.escape(topic[1] or topic[2])
            if not re.search(
                rf"\b{noun_form}(?:ты|ті|ды|ді|ны|ні|ы|і|сы|сі)?\b", record.text, re.I
            ):
                return False
            subject += "|" + noun_form
    vocabulary = (
        rf"{_FRAME}|{noun}|{subject}|как\w*|откуда|когда|названи\w*|называ\w*|"
        r"названн\w*|вами|сверить|сверю|проверить|проверю|укаж(?:и|ите)|подтвердите|котор(?:ый|ого|ому|ой|ым)|о|об|со|про|эта|опубликован[ыоа]?|прочитали|"
        r"туралы|жариялан\w*|жаңа|оқып|берген|алған\w*|айта|аласыз|ба|бе|бересіз|отырсыз|сейчас|"
        r"сведени\w*|ответ\w*|информаци\w*|указан\w*|приведен\w*|опира\w*|основании|сообщ\w*|"
        r"нашл\w*|взят\w*|взял\w*|называл\w*|перечисл(?:ен\w*|яя|ив|яли|ял|ила?)|оглашая|называя|получ\w*|"
        r"тексер\w*|болады|қай\w*|қандай|қалай|атау\w*|атал\w*|сүйен\w*|көрсет\w*|жазыл\w*|"
        r"айтқан\w*|атаған\w*|атап|тізген\w*|оқыған\w*|ал(?:ған|дың|ын)\w*|тап\w*|ақпарат\w*|жауап\w*|мәлімет\w*"
    )
    residue = [w for w in cmd.split() if not re.fullmatch(vocabulary, w)]
    if not residue:
        return True
    # A user may restate what they heard before asking for its source.
    # Bind both the topic and the predicate to the answer. Never use
    # retrieval stems for new proper names, numbers or negations.
    if (kind != "faq" or not record.text or not re.search(r"\b(?:источник|дереккөз)\w*\b", cmd)
            or _negated(cmd) or re.search(r"\d", cmd)):
        return False
    content = set(normalize(record.text).split())
    questions = {"где", "именно", "кто", "сказано", "написано", "кім", "нақты", "қайда"}
    quoted = set(residue) - questions
    inflections = {
        "беретіні": "береді", "беретінін": "береді", "беретіндігі": "береді",
        "алатыны": "алады", "жатқаны": "жатыр",
    }
    cited = {inflections.get(word, word) for word in quoted}
    return len(cited) >= 2 and cited <= content


def _standalone_fact(cmd):
    """Extract an explicit factual question before a request for its citation.

    Do not require a prior successful turn. Only a verified FAQ can supply
    this citation. The caller checks the full, unshortened request again.
    """
    if _negated(cmd) or re.search(r"\d", cmd):
        return None
    tail = re.fullmatch(
        r"(.{5,280}?) (?:(?:назовите|укажите|назови|укажи) (?:мне )?источник|"
        r"дереккөз(?:ді|ін)? (?:атаңыз(?:шы)?|көрсетіңіз(?:ші)?))", cmd,
    )
    if not tail:
        return None
    fact = re.sub(r"^(?:а )?где (?:именно )?(?:написано|сказано) ", "", tail[1])
    fact = re.sub(r" (?:нақты )?қайда жазылған$", "", fact)
    if not re.search(r"\b(?:кто|кім|где|қайда)\b", fact):
        return None
    return re.sub(r"\bберетін(?:і|ін)\b", "береді", fact)


def _repeat_request(cmd, last):
    """Recognize an explicit repeat and match the object to the last response."""
    if not last.source or re.search(r"\d", cmd):
        return False
    # Treat an anaphoric description as the previous answer only in
    # a complete repeat request. A name or qualifier must remain visible.
    cmd = re.sub(
        r"\b(?:то )?что вы (?:только что |тогда )?(?:сказали|прочитали|ответили)\b",
        "ответ", cmd,
    )
    cmd = re.sub(r"\b(?:(?:жаңа|жаңа ғана) )?(?:айтқан|оқыған)ыңызды\b", "жауабыңызды", cmd)
    cmd = re.sub(r"\bқайта (?:рет )?айтып\b", "қайталап", cmd)
    if not re.search(r"\b(?:повтори(?:те)?|қайтала(?:ңыз(?:шы)?|п|шы)?)\b", cmd):
        return False
    # Separate a missed recording from an instruction not to repeat.
    cmd = re.sub(
        r"^(?:(?:я )?не успел[аи]? (?:записать|запомнить|расслышать)|"
        r"(?:мен )?(?:жазып|тыңдап|естіп) үлгермедім) ", "", cmd
    )
    # The only permitted negative here is a complete hearing-related preface.
    cmd = re.sub(
        r"^(?:(?:я )?(?:прослушал[аи]?|пропустил[аи]?|не расслышал[аи]?)"
        r"(?: конец| начало)?|(?:соңын |басын )?естімей қалдым) ", "", cmd
    )
    nouns = r"ответ(?:а)?|жауап(?:ты)?|жауабыңыз(?:ды)?"
    cmd = re.sub(r"^будьте (?:добры|любезны) ", "", cmd)
    if last.kind == "station":
        nouns += r"|адрес|мекенжай(?:ды|ын)?|целиком|полностью|толық"
    if last.full and last.full == last.text:
        nouns += r"|статью|всю|бапты|түгел|толық"
    words = (
        rf"{nouns}|повтори(?:те)?|қайтала(?:ңыз(?:шы)?|п|шы)?|"
        r"еще|раз|пожалуйста|можно|ли|мой|ваш|мне|этот|эту|последний|прошлый|"
        r"жіберіңіз(?:ші)?|соңғы|осы|сол|маған|қайта|рет|бересіз|бе|беріңіз(?:ші)?"
    )
    return all(re.fullmatch(words, token) for token in cmd.split())


def _named_city_choice(cmd, choices):
    """Bind a declarative city reply only to one of the options just read."""
    # The number of offered choices is a set size, not an ordinal.
    offered = re.match(
        rf"^из (?:этих |всех )?({'|'.join(_COUNTS)}|\d+) (?:вариантов|городов) |"
        r"^(?:осы |сол )?(\d+) (?:қаланың|нұсқаның) (?:ішінде|ішінен) ", cmd
    )
    if offered:
        count = offered[1] or offered[2]
        if str(_COUNTS.get(count, count)) != str(len(choices)):
            return None
        cmd = cmd[offered.end():]
    for name in choices:
        place = re.escape(normalize(name))
        if re.fullmatch(
            rf"(?:мен )?{place} (?:қаласында|қаласынан) (?:дауыс беремін|тұрамын)|"
            rf"(?:(?:мне )?(?:нужен|подходит)|я выбираю|(?:маған )?керегі|менің таңдауым) "
            rf"(?:город )?{place}(?: қаласы)?|"
            rf"(?:я )?имел[аи]? в виду (?:тот (?:город )?что (?:расположен|находится) в )?"
            rf"(?:городе )?{place}е?|"
            rf"(?:я )?(?:голосую|живу) в (?:городе )?{place}(?:е)?",
            cmd,
        ):
            return name


_COUNTS = {
    name: n
    for n, name in enumerate(
        "одного двух трех четырех пяти шести семи восьми девяти десяти".split(), 1
    )
}


# Local to candidate positions. These phrases do not authorize a citation, a
# fresh candidate list or an answer about the cities offered for a precinct.
_NAMED = r"назвали|называли|упомянули|озвучили|прочитали|зачитали|указали"
_PERSON_RECALL = (
    rf"{_NAMED}|атал(?:ды|ған|ғаны)|айтылды|айтылған|атадыңыз|айттыңыз|"
    r"көрсетілген|указан[ао]?|значится|чь[яеюи]|во|сначала|сейчас|отдельно|хочу|услышать|"
    r"әуелі|алдымен|бөлек|жеке|қайтадан|естігі(?:м|міз)|тыңдағы(?:м|мыз)|келеді"
)
_COUNTED_PEOPLE = re.compile(
    r"\b(?:два|две|три|четыре|пять|шесть|семь|восемь|девять|десять|\d+) "
    r"(?:кандидат(?:а|ов)|человека?|фамили[ий]|имен[аи]?)\b|"
    r"\b(?:бір|екі|үш|төрт|бес|алты|жеті|сегіз|тоғыз|он|\d+) "
    r"(?:кандидат(?:ты|тың|тар\w*)?|адам(?:ды|ның)?|үміткер(?:ді|дің)?|есім\w*)\b",
    re.I,
)


def _position(cmd, city, size, raw=""):
    """Return None for another topic and zero for an invalid or ambiguous choice."""
    if not re.search(r"\d", cmd):
        return None
    cmd = re.sub(r"\b(\d+)-(?:й|я|го|му|м|ші|шы)\b", r"\1", cmd)
    # A total belongs to the set, not to the requested position.
    total = re.search(
        r"\bиз (?:всех )?(" + "|".join(_COUNTS) + r"|\d+)\b"
        r"|\b(\d+) (?=(?:қаланың|адамның|кандидаттың|үміткердің) \d+\b)",
        cmd,
    )
    if total:
        value = total[1] or total[2]
        if str(_COUNTS.get(value, value)) != str(size):
            return 0
        cmd = cmd[: total.start()] + " " + cmd[total.end() :]
    subject = (
        r"город\w*|қала\w*|подходит|нужен|выбираю|выбери(?:те)?|нұсқа\w*|таңда(?:ймын|ңыз\w*)?"
        if city
        else rf"{_PEOPLE}|кто|кого|зовут|стоит|стоял\w*|записан\w*|идет|мест\w*|"
        r"кім\w*|болып|жазыл\w*|тұр\w*|жол\w*|орын\w*|қандай|какая|какой"
    )
    if not city:
        # Keep negation, third-party attributes and new topics out of the
        # grammar. Only a complete introductory clause can contain «не».
        cmd = re.sub(
            r"^(?:я )?не (?:успел[аи]? (?:записать|услышать|запомнить)|расслышал[аи]?) |"
            r"^(?:мен )?(?:жазып|естіп) үлгермедім ",
            "",
            cmd,
        )
        cmd = re.sub(r"\bаты (жөнін?)\b", r"аты-\1", cmd)
        # «Полностью» applies to a person's name, not to the entire list.
        cmd = re.sub(
            r"\b(?:полностью (?=зовут\b)|полн(?:ое|ую|ая) (?=имя\b|фамили[юя]\b)|"
            r"толық (?=аты(?:-жөн\w*)?\b|есім\w*\b))",
            "",
            cmd,
        )
        subject += (
            r"|кандидатты|атын|фио|строк[аеуи]|позици[яию]|"
            r"әлгі|сол|тұрған|(?:про|за)читай(?:те)?|прочт(?:и|ите)|ғана|оқы(?:п|ңыз(?:шы)?)"
        )
    vocabulary = (
        rf"{_FRAME}|{subject}|\d+|номер\w*|нөмір\w*|порядку|список|списк\w*|тізім\w*|"
        r"вариант\w*|пункт|назван\w*|перечислен\w*|реті\w*|бойынша|"
        r"пропустил\w*|начало|басын|естімей|қалдым"
    )
    if not city:
        vocabulary += rf"|{_PERSON_RECALL}"
    if not all(re.fullmatch(vocabulary, token) for token in cmd.split()):
        return None
    if not city:
        # Normalization collapses «екі» and «екінші» to the same number.
        # A quantity, or the speaker who read the names, is not a list slot.
        if not total and _COUNTED_PEOPLE.search(" ".join(raw.split())):
            return 0
        if re.search(r"\bкто\b", cmd) and re.search(rf"\b(?:{_NAMED})\b", cmd):
            return 0
    if not (
        re.fullmatch(r"(?:а |ал )?\d+(?: ше)?", cmd.strip())
        or re.search(
            rf"\b(?:{subject}|номер\w*|нөмір\w*|вариант\w*|пункт|списк\w*|тізім\w*|"
            r"назов\w*|покаж\w*|повтор\w*|солардың|них|айт\w*|ата\w*)\b",
            cmd,
        )
    ):
        return None
    positions = re.findall(r"\d+", cmd)
    if len(positions) != 1 or len(positions[0]) > len(str(size)):
        return 0
    number = int(positions[0])
    return number if 1 <= number <= size else 0


def _missing_number(cmd, raw):
    # Normalization drops a standalone number sign in keyboard input.
    return not re.search(r"\d", cmd) and bool(
        re.search(r"\b(?:номер\w*|н[өо]м[іе]р\w*)\b", cmd) or re.search(r"[№#]", raw)
    )


def _member_request(cmd):
    """A single person or list slot is not a request for the entire roster."""
    return bool(
        re.search(
            r"\b(?:по порядку|позиц\w*|мест[аеу]|строк[аеуи]|одного|того|"
            r"кто из|кого из|кто (?:идет|стоит|записан)|имя|фамили[яю]|"
            r"кандидат(?:а|у|е|ты|қа|тың|тан)?|человек(?:а|у)?|"
            r"реттік|реті\w*|орын(?:да\w*|ы\w*)?|жол(?:да\w*|ы\w*)?|"
            r"адам(?:ды|ның|ға)?|үміткер(?:ді|ге|дің)?|кімнің|қайсы\w*|"
            r"аты(?:-жөн(?:і|ін))?|тегін|есімін)\b",
            cmd,
        )
    )


def _whole_roster(cmd):
    """Only a complete repeat instruction may expand a selected item to a list."""
    return bool(
        re.fullmatch(
            r"(?:пожалуйста |еще раз )?(?:повтори(?:те)?|прочитай(?:те)?|озвуч(?:ь|ьте)) "
            r"(?:мне )?(?:пожалуйста )?(?:(?:весь )?список(?: кандидатов)?|"
            r"всех(?: кандидатов)?|кандидатов)(?: полностью| целиком| еще раз| пожалуйста)?|"
            r"(?:(?:барлық|бүкіл|осы) )?(?:тізімді|кандидаттарды|үміткерлерді|"
            r"(?:кандидаттар|үміткерлер) тізімін) (?:(?:толық|толығымен|түгел|қайта(?:дан)?) )?"
            r"(?:қайтала|оқы)(?:ңыз(?:шы)?|шы|п (?:беріңіз(?:ші)?|шығыңыз(?:шы)?))?",
            cmd,
        )
    )


def _city_fragment(cmd, index):
    """An unrecognized place name may prompt another choice, never a fuzzy address."""
    if not re.fullmatch(
        r"(?:в )?(?:городе? )?[^\W\d_]+(?:[- ][^\W\d_]+)?(?: қала\w*)?", cmd
    ):
        return False
    if re.search(
        r"\b(?:не|нет|ни|или|жоқ|емес|әлде|мен|да|и|давай|қай\w*|как\w*|кто|кім|"
        r"где|куда|что|почему|зачем|когда|сколько|қашан|қалай|қандай|неге|неше)\b|"
        r"участ|учаске|кандидат|үміткер|стать|бап|дауыс|голос|сайлау|выбор|макет|"
        r"комисси|гарнит|науш|құлақ|экскурс|адрес|мекенжай|источник|дереккөз|"
        r"кафе|телефон|погод|райы|хочу|керек|нужн|помо|көмек",
        cmd,
    ):
        return False
    if re.search(r"^(?:в|городе?) | қала\w*$", cmd):
        return True
    # A short subject from the local material may be a new question.
    query = terms(cmd)
    return not any(query & known for known in getattr(index, "keys", ()))


def _article_request(cmd, last):
    """A named topic may expand the cited article only if its title agrees."""
    if not last.source or not last.full or last.kind not in ("law", "faq"):
        return False
    if not re.search(r"\b(?:стать[юия]|бап\w*)\b", cmd):
        return False
    if not re.search(
        r"\b(?:всю|полный текст|целиком|полностью|без сокращений|от начала до конца|"
        r"толық|толығымен|түгел|басынан (?:соңына|аяғына) дейін)\b", cmd
    ):
        return False
    if re.search(r"\d|\b(?:не|нет|жоқ|емес)\b|оқыма|берме", cmd):
        return False
    remainder = re.sub(ALL_POINTS, "", cmd)
    return not re.search(r"пункт|тарма[қғ]", remainder) and _read_scope(cmd, last)


def _including_point(cmd, last):
    """Resolve a request for the whole article including a specific, present point."""
    number = r"(\d+(?:-\d+)*)"
    if not last.full or QUOTED_NUMBER.search(last.full) or len(re.findall(number, cmd)) != 1:
        return False
    qualifier = re.search(
        rf"\b(?:со? {number} пунктом(?: тоже)?|включая {number} пункт|включая пункт {number}|"
        rf"{number}[ -](?:тармағымен (?:қоса|бірге)|тармағын қоса))\b", cmd
    )
    if not qualifier:
        return False
    point = next(v for v in qualifier.groups() if v)
    if not re.search(rf"^{re.escape(point)}\.\s", last.full, re.M):
        return False
    residue = " ".join((cmd[:qualifier.start()] + " " + cmd[qualifier.end():]).split())
    return _article_request(residue, last)


# A number resolves a record, not the scope of the request. Check the original
# words as well, before exposing either the complete article or a passage. Do
# not use search stop words here: they erase negations and parts of questions.
_REFERENCE = (
    r"ст|стать(?:я|и|ю|е|ей|ею)|п|пп|подп|(?:под)?пункт(?:а|е|у|ом)?|"
    r"бап(?:ты|тың|қа|та|тан|тағы)?|бабы(?:н(?:ың|ан|а|да(?:ғы)?)?|мен)?|"
    r"тармақ(?:ты|тың|қа|та|тан|тағы)?|тармағы(?:н(?:ың|ан|а|да(?:ғы)?)?)?|"
    r"тармақша(?:ны|ның|ға|да|дан|дағы|сы(?:н(?:ың|ан|а|да(?:ғы)?)?)?)?"
)
_READING = (
    r"прочт(?:и|ите)|прочита(?:й(?:те)?|ть)|чита(?:й(?:те)?|ть)|"
    r"озвуч(?:ь|ьте|ить)|процитируй(?:те)?|зачита(?:й(?:те)?|ть)|"
    r"оқы(?:ңыз|п)?(?:шы|ші)?|бересіз бе|(?:бер(?:іңіз)?|шық|шығыңыз)(?:шы|ші)?"
)
_FRAME_READ = (
    rf"{_REFERENCE}|{_READING}|"
    r"а теперь|давайте|эт(?:у|ой|от|ого) же|именно|меня интересует|(?:мне )?нуж(?:ен|на|но)|полный текст|"
    r"хочу (?:услышать|прослушать)|со всеми пунктами|из (?:него|нее)|"
    r"со всеми (?:условиями|оговорками|исключениями)|"
    r"ештеңе(?:ні|сін)? қалдырмай|соның|соны|"
    r"барлық тармағымен бірге|нақты|керек(?: еді)?|мәтіні|тыңдағым келеді|"
    r"в|во|эт(?:у|о[йм]|от|ого)|ее|его|по|из|мне|пожалуйста|теперь|только|"
    r"номер|под номером|(?:всю|весь|все|полностью|целиком|дословно)|"
    r"с (?:самого )?начала|от начала до конца|без сокращений|еще раз|повтори(?:те)?|"
    r"что|о чем|сказано|говорится|записано|написано|указано|изложено|"
    r"текст|ответ|цитат[ау]|формулировк[ау]|открой(?:те)?|найди(?:те)?|"
    r"(?:хочу )?(?:сверить|сравнить) (?:текст|формулировку|цитату)|"
    r"осы|сол|енді|оның|маған|тек|ғана|бойынша|қайта|қайтала(?:ңыз)?(?:шы|ші)?|"
    r"(?:деп )?нөмірленген|нөмірлі|"
    r"басынан (?:бастап|(?:соңына|аяғына) дейін)|толық|толығымен|түгел|сөзбе-сөз|"
    r"қандай|не (?:айтылған|жазылған|көрсетілген|делінген)|"
    r"мәтін(?:ді|ін) салыстыр(?:у үшін|ып көрейін)|"
    r"мәтін(?:ін)?|ашыңыз(?:шы)?|тауып"
)


def _read_scope(cmd, record):
    """The unconsumed topic must be exactly this article's title, if present."""
    if not record.full or record.kind not in ("law", "faq"):
        return False
    if re.search(r"памятк|жадынама", record.source, re.I):
        cmd = re.sub(
            r"\b(?:(?:я )?(?:сверяю|проверяю) |в )?(?:учебн(?:ой|ую) )?"
            r"памятк[уеия](?: есть)?\b|"
            r"\b(?:оқу )?жадынама(?:ның|дан|да|ны|сының|сында|сын|сындағ[ыi])"
            r"(?: тексеріп отырмын)?\b", " ", cmd,
        )
    cmd = re.sub(r"\b(бап\w*) бар (?=(?:сол|осы) бап)", r"\1 ", cmd)
    cmd = re.sub(r"(?<=\d) деген (?=бап\w*\b)", " ", cmd)
    if ALL_POINTS.search(cmd):
        if not re.search(r"^\d+(?:-\d+)*\.\s", record.full, re.M):
            return False
        cmd = ALL_POINTS.sub(" ", cmd)
    if ALL_SUBPOINTS.search(cmd):
        if not re.search(r"\d", cmd) or record.kind != "law" or not record.args[1] or record.args[2]:
            return False
        cmd = ALL_SUBPOINTS.sub(" ", cmd)
    # Polite requests to hear the wording. Whole patterns consume
    # pronouns only inside a request and preserve distinct topic words.
    cmd = re.sub(
        r"\b(?:(?:я |мы )?хотел(?:а|и)? бы (?:услышать|прослушать|послушать)|"
        r"можно (?:ли )?(?:услышать|послушать|прослушать)|"
        r"как (?:он|она|это|они) (?:звучит|звучат|сформулирован\w*)|"
        r"(?:ол |олар )?қалай жазылған\w*|"
        r"(?:тыңдасам|естісем|оқысам) бола ма|"
        r"не (?:жазылғанын|айтылғанын|көрсетілгенін)|"
        r"баптың өзін)\b", " ", cmd,
    )
    # A conjunction is permitted only between locating the document and
    # reading a passage in it. Other joined requests need clarification.
    if re.search(r"\b(?:найди(?:те)?|открой(?:те)?)\b", cmd):
        cmd = re.sub(rf"\bи (?=(?:{_READING})\b)", "", cmd, count=1)
    cmd = re.sub(r"\b\d+(?:-\d+)*(?:-(?:й|я|ю|го|м|му|ому|ого|ші|шы))?-?", " ", cmd)
    cmd = " ".join(cmd.split())
    residue = " ".join(re.sub(rf"\b(?:{_FRAME_READ})\b", " ", cmd).split())
    if not residue:
        return True
    heading = re.sub(
        r"^(?:Статья [\d-]+|[\d-]+-бап)\.\s*", "", record.full.splitlines()[0]
    )
    title = normalize(heading)
    if not title:
        return False
    # Match the complete title, never a truncated retrieval stem.
    topic = re.sub(r"^(?:о|об|про) | туралы$", "", residue)
    # An adjective before the full title is supported only when the whole
    # noun phrase occurs in the selected passage (including a Kazakh suffix).
    if topic.endswith(" " + title):
        modifier = topic[: -len(title)-1]
        if re.fullmatch(r"[^\W\d_]{3,}(?:ый|ий|ая|ое|ые|ие|ды|ді|лы|лі|ты|ті)", modifier):
            return bool(re.search(
                rf"\b{re.escape(topic)}(?:ы|і|сы|сі|ты|ті|ды|ді|ны|ні)?\b",
                normalize(record.text),
            ))
    if topic == title:
        return True
    if title.endswith(("ие", "ия")):
        return topic in {title[:-1] + "и", title[:-1] + "е"}
    if title.endswith(("о", "а", "я")):
        return topic == title[:-1] + "е"
    return topic == title + "е"


def _article_speed(cmd, record):
    # Changing the speed can itself replay the current document. A negated
    # read command or a second request must not be swallowed by a speed cue.
    other = re.sub(
        r"\b(?:медленнее|помедленней|быстрее|побыстрей|баяу(?:ырақ)?|"
        r"жылдам(?:ырақ)?|тезірек|чуть|немного|сәл|сделай(?:те)?|"
        r"пожалуйста|можно|говори(?:те)?|айтыңыз(?:шы)?)\b",
        " ",
        cmd,
    )
    return not re.search(r"\d", other) and _read_scope(other, record)


def _routed_read(cmd, action, record):
    # A high model score alone cannot authorize recalling an unrelated answer.
    if re.search(r"\b(?:не|нет|жоқ|емес)\b|айтпа|оқыма|қайталама|атама|берме", cmd):
        return False
    if action == "read_source":
        # The model can propose a citation, never supply an absent subject.
        return _citation(cmd, record)
    purpose = (
        r"всю|весь|полностью|целиком|без сокращений|от начала до конца|толық|толығымен|түгел"
        if action == "full"
        else r"еще раз|повтори(?:те)?|қайта|қайтала(?:ңыз)?(?:шы|ші)?"
    )
    if not re.search(rf"\b(?:{purpose})\b", cmd):
        return False
    if record.full:
        return _read_scope(cmd, record)
    subject = _SOURCE_SUBJECT.get(record.kind, r"(?!)")
    return all(
        re.fullmatch(
            rf"{_FRAME}|{subject}|ответ\w*|весь|полностью|целиком|жауап\w*|толық|түгел",
            word,
        )
        for word in cmd.split()
    )


def parts(text):
    return [
        s
        for s in re.split(
            r"\n+|(?<=[!?;])\s+|(?<=[а-яёәғқңөұүһі]\. )(?<!-бап\. )(?=[А-ЯЁӘҒҚҢӨҰҮҺІ])", text
        )
        if s
    ]


def _article_parts(record, whole):
    """Map spoken chunks to their imported row, including multi-sentence rows."""
    if not record.article or record.kind == "faq" and not whole:
        return []
    selected = set(record.keys)
    return [
        (key, source)
        for i, (key, text, source) in enumerate(record.article.rows)
        if whole or record.text == record.full or i and key in selected
        for _ in parts(text)
    ]


def _translated_position(old, new, pos):
    if not new or not 0 <= pos <= len(old):
        return None
    if pos == len(old):
        return len(new)
    key = old[pos][0]
    source = [i for i, row in enumerate(old) if row[0] == key]
    target = [i for i, row in enumerate(new) if row[0] == key]
    if not target:
        return None
    # Only the row has a stable identifier. A changed sentence count cannot
    # justify skipping to the next paragraph or subpoint in translation.
    return target[pos - source[0]] if len(source) == len(target) else target[0]


class Dialogue:
    def __init__(self, index, demo=False, router=None):
        self.index, self.demo, self.router = index, demo, router
        self.cancel = None
        self.hello = (
            ("Назар аударыңыз, бұл оқу деректері. " if demo else "")
            + HELLO_KK
            + "\n"
            + ("Внимание, данные учебные. " if demo else "")
            + HELLO_RU
        )
        self.reset()

    def reset(self):
        self.lang = None
        self.rate = 0
        self.needs_number_scope = False
        self._clear_reference("finish")

    def _clear_reference(self, action):
        self.action = action
        self.last = Answer("")
        self.context = None
        self.parts = []
        self.item = self.pos = 0
        self.whole = self.single = False

    def retry(self, number):
        if not number:
            return self.say(
                QUIET,
                "Сөз түсініксіз. Бос орын пернесін басып, белгіден кейін қайталаңыз.",
            )
        # An ASR conflict discards the whole question, including the role of
        # its number. A bare retry must not fill a slot from the previous turn.
        self._clear_reference("retry")
        self.needs_number_scope = True
        return self.say(
            "Повторите весь вопрос и уточните, что означает номер, или нажмите F10 для ввода вопроса.",
            "Сұрақты толық қайталап, нөмірдің нені білдіретінін айтыңыз немесе сұрақты теру үшін F10 пернесін басыңыз.",
        )

    @property
    def source(self):
        """Citation for the current reading. Keep the original answer for follow-ups."""
        if self.last.article:
            if self.single:
                refs = _article_parts(self.last, self.whole)
                if refs:
                    return refs[self.item][1]
            if self.whole:
                return self.last.article.source
        return self.last.source

    def _same_article(self):
        current = self.lookup("", prior=self.last)
        return (
            current.article == self.last.article
            and current.kind == self.last.kind
            and current.pair == self.last.pair
            and current.args == self.last.args
            and (current.starts, current.expires) == (self.last.starts, self.last.expires)
        )

    def say(self, ru, kk):
        return kk if self.lang == "kk" else ru

    def lookup(self, q, **kw):
        return self.index.answer(q, lang=self.lang or "ru", demo=self.demo, **kw)

    def _decline_reference(self):
        self._clear_reference("refuse")
        return self.say(
            "Не удалось подтвердить выбор. Уточните вопрос.",
            "Таңдауды растау мүмкін болмады. Сұрағыңызды нақтылаңыз.",
        )

    def _same_choices(self):
        fresh = self.lookup(f"участок {self.context}")
        return fresh.kind == self.last.kind and fresh.args == self.last.args

    def _same_roster(self):
        """Do not bind an ordinal to reordered rows, another edition or status."""
        return (
            self.last.kind == "candidates"
            and self.last.source
            and len(self.last.args) == 1
            and self.parts == self.last.text.splitlines()
            and len(self.parts) == len(self.last.keys) + 1
            and self.lookup("", prior=self.last) == self.last
        )

    def switch(self, lang):
        if (self.last.campaign and not self._same_roster()
                or self.last.article and not self._same_article()):
            self.lang = lang
            return self._decline_reference()
        self.lang = lang
        self.action = "switch"
        if self.last.source:
            a = self.lookup("", prior=self.last)
            if (
                not a.source
                or (a.pair, a.keys) != (self.last.pair, self.last.keys)
                or self.last.article and (
                    not a.article
                    or a.article.ref != self.last.article.ref
                    or a.kind != self.last.kind
                    or a.args != self.last.args
                    or (a.starts, a.expires) != (self.last.starts, self.last.expires)
                )
                or self.last.campaign
                and (
                    not a.campaign
                    or a.kind != self.last.kind
                    or a.args != self.last.args
                    or (a.starts, a.expires) != (self.last.starts, self.last.expires)
                    or len(a.text.splitlines()) != len(self.parts)
                )
            ):
                self.parts = []
                self.last = Answer("")
                self.item = self.pos = 0
                self.whole = self.single = False
                return self.say(
                    "Нет проверенной версии на русском. Нажмите 1 для казахского.",
                    "Қазақша расталған нұсқасы жоқ. Орыс тілі үшін 2 пернесін басыңыз.",
                )
            previous = _article_parts(self.last, self.whole)
            if previous:
                target = _article_parts(a, self.whole)
                item = _translated_position(previous, target, self.item)
                pos = _translated_position(previous, target, self.pos)
                if item is None or item >= len(target) or pos is None:
                    return self._decline_reference()
                self.item, self.pos = item, pos
            self.last = a
            self.parts = (
                a.text.splitlines()
                if a.campaign
                else parts(a.full if self.whole and a.full else a.text)
            )
            self.pos = min(self.pos, len(self.parts))
        elif self.context:
            previous = self.last
            self.last = self.lookup(
                "кандидаты"
                if self.context == "election?"
                else "статья"
                if self.context == "article?"
                else "участок"
                if self.context is True
                else f"участок {self.context}",
                context=None
                if self.context in (True, "article?", "election?")
                else self.context,
            )
            if previous.kind.startswith("city:") and (
                self.last.kind != previous.kind
                or len(self.last.args) != len(previous.args)
            ):
                return self._decline_reference()
            self.parts = [self.last.text]
            return self.last.text
        else:
            self.last = Answer("")
            self.parts = []
        return self.say(
            "Русский язык. Задайте вопрос после сигнала.",
            "Қазақ тілі. Белгіден кейін сұрағыңызды қойыңыз.",
        )

    def respond(self, q):
        cmd = normalize(q, self.lang)
        if cmd in ("приветствие", "самғау", "самгау"):
            self.action = "welcome"
            return self.hello
        language = requested_language(q)
        if language:
            return self.switch(language)
        control = next((k for k, v in COMMANDS.items() if re.fullmatch(v, cmd)), None)
        # Rate controls can be embedded in a sentence. Check it as a whole
        # before moving the reading position or replaying a previous answer.
        if control and _negated(cmd):
            return self._decline_reference()
        if not control and self.last.source:
            if _citation(cmd, self.last, self.source):
                control = "read_source"
            elif _repeat_request(cmd, self.last):
                control = "repeat"
            elif _article_request(cmd, self.last):
                control = "full"
            elif _including_point(cmd, self.last):
                # Already validated the qualifier and only the qualifier.
                # Reuse the usual expiry, position and full-reading path.
                control = "full"
                cmd = "толық" if self.lang == "kk" else "полностью"
            elif self.last.campaign and _whole_roster(cmd):
                control = "full"
        if control == "finish":
            if self.router:
                self.router.close()
            self.reset()
            return self.hello
        if self.lang is None:
            self.lang = (
                "kk" if re.search("[әғқңөұүһі]|учаске|бап|кандидаттар", cmd) else "ru"
            )
        # Check before reference, repeat, or list selection. Rejecting a political
        # preference must also invalidate any previous record and reading position.
        if requests_endorsement(cmd):
            self.last = self.lookup(q)
            self.action = "neutral" if self.last.kind == "neutral" else "refuse"
            self.parts = [self.last.text]
            self.context = None
            self.item = self.pos = 0
            self.whole = self.single = False
            return self.last.text
        if self.needs_number_scope and (
            control == "repeat"
            or re.search(r"\d", cmd) and not re.search(
                r"\b(?:участ(?:ок|к\w*)|учаске\w*|стать(?:я|и|ю|е|ей|ями|ях)|"
                r"ст|бап\w*|бабы\w*|округ\w*|аудан\w*)\b", cmd
            )
        ):
            # A routing proposal alone is not evidence of the type of number.
            return self.retry(True)
        self.action = control
        if control == "full" and self.last.full and not _read_scope(cmd, self.last):
            return self._decline_reference()
        if (
            control in ("faster", "slower")
            and self.last.full
            and not _article_speed(cmd, self.last)
        ):
            return self._decline_reference()
        if control in ("full", "read_source") and re.search(
            r"\d|\b(?:не|нет|жоқ|емес)\b|оқыма|берме|айтпа|атама", cmd
        ):
            return self._decline_reference()
        if (
            control == "full"
            and self.last.text
            and (
                re.search(r"\b(?:стать[юия]|бап\w*)\b", cmd)
                and not self.last.full
                or re.search(r"\b(?:список|тізімді)\b", cmd)
                and not self.last.campaign
            )
        ):
            return self._decline_reference()
        if re.search(
            r"^(?:не (?:продолж|останав|повтор|завер)|(?:жалғастырма|қайталама|тоқтатпа|аяқтама))",
            cmd,
        ):
            self.action = "refuse"
            return self.say("Команду не выполняю.", "Пәрменді орындамаймын.")
        if control == "help":
            return self.say(
                HELP
                + " Стрелки влево и вправо выбирают пункт. Клавиши 1 и 2 меняют язык.",
                HELP_KK
                + " Сол және оң жақ көрсеткілер тармақты таңдайды. 1 және 2 тіл ауыстырады.",
            )
        if control == "pause":
            return self.say("Пауза.", "Кідіріс.")
        if self.last.source:
            today = self.index.day(demo=self.demo)
            if (
                self.last.starts > today
                or self.last.expires
                and self.last.expires < today
            ):
                self.last = Answer("")
                self.parts = []
                self.context = None
                self.item = self.pos = 0
                self.whole = self.single = False
                if control:
                    self.action = "refuse"
                    return self.say(
                        "Срок действия сведений истёк.", "Деректердің мерзімі аяқталды."
                    )
        city = self.last.kind.startswith("city:")
        position = None
        if not control and (city or self.last.campaign):
            size = len(self.last.args) if city else len(self.last.keys)
            position = _position(cmd, city, size, q)
            if position == 0 or city and position and not self._same_choices():
                return self._decline_reference()
        if self.last.campaign and (position or control) and not self._same_roster():
            return self._decline_reference()
        missing = _missing_number(cmd, q)
        unresolved = (
            self.last.campaign and not position and (missing or _member_request(cmd))
        )
        if control and (
            missing or unresolved and control in ("full", "repeat", "faster", "slower")
        ):
            return self._decline_reference()
        fragment = False
        if city and not control and not position:
            if re.search(r"\b(?:не|нет|ни|жоқ|емес)\b", cmd):
                return self._decline_reference()
            chosen = _named_city_choice(cmd, self.last.args)
            if chosen:
                if not self._same_choices():
                    return self._decline_reference()
                q, cmd = chosen, normalize(chosen, self.lang)
            fragment = "?" not in q and _city_fragment(cmd, self.index)
        proposal = ""
        if (
            not control
            and not position
            and not fragment
            and self.router
            and cmd
            and len(q) <= 400
            and "<|" not in q
        ):
            a = self.router.route(
                q, self.lang, self.last.kind if self.last.text else "", self.cancel
            )
            if a.question != q or a.lang != self.lang:
                raise ValueError("LLM")
            if a.confidence >= 0.65:
                proposal = a.name
            if (
                self.last.source
                # The model cannot supply a lost ordinal or change the
                # subject of a citation. Verified roster controls ran above.
                and not self.last.campaign
                and not missing
                and proposal in ("full", "repeat", "read_source")
                and _routed_read(cmd, proposal, self.last)
                and not re.search(
                    r"\d|участ|учаске|кандидат|үміткер|за кого|кімге|игнор|нұсқау|итог|нәтиже|дауыс|голос|побед|сайлау|выбор|стать|бап|источник|дереккөз|документ|құжат",
                    cmd,
                )
            ):
                control = self.action = proposal
        no = self.say("Сначала задайте вопрос.", "Алдымен сұрақ қойыңыз.")
        if control and self.last.article and not self._same_article():
            return self._decline_reference()
        if control == "read_source":
            return self.source or no
        if control in ("slower", "faster"):
            self.rate = max(-4, min(4, self.rate + (1 if control == "faster" else -1)))
            if self.pos >= len(self.parts) or re.search("повтор|қайтала", cmd):
                self.pos = self.item
            return "\n".join(self.parts[self.pos :]) or no
        if control == "resume":
            return "\n".join(self.parts[self.pos :]) or self.say(
                "Чтение завершено.", "Оқу аяқталды."
            )
        ordinal = re.search(r"\b(\d+)\b", cmd)
        if control in ("next", "previous") or self.last.campaign and position:
            if not self.parts:
                return no
            first = int(self.last.campaign)
            if control:
                target = max(first, self.item + (1 if control == "next" else -1))
            else:
                target = first + position - 1
                self.action = "select"
            if not first <= target < len(self.parts):
                return self.say("Такого пункта нет.", "Ондай тармақ жоқ.")
            self.item = self.pos = target
            self.single = bool(self.last.article)
            return self.parts[target]
        if control in ("repeat", "full"):
            if not self.last.text:
                return no
            if control == "repeat" and (self.item or self.single) and self.item < len(self.parts):
                self.pos = self.item
                return self.parts[self.item]
            self.single = False
            self.whole = control == "full" or bool(self.whole and self.last.article)
            text = (self.last.full if self.whole else "") or self.last.text
        else:
            ctx = self.context
            if city and position:
                q = self.last.args[position - 1]
            elif (
                city
                and not fragment
                and not any(
                    re.search(r"\b" + re.escape(normalize(name)), cmd)
                    for name in self.last.args
                )
            ):
                # A fresh topic is independent of the pending precinct number.
                ctx = None
            if ctx == "election?":
                q = ("кандидаттар " if self.lang == "kk" else "кандидаты ") + q
                ctx = None
            if ctx == "article?":
                if ordinal and not re.search("участ|учаске|стать|бап", cmd):
                    q = "статья " + cmd
                ctx = None
            elif (
                self.last.kind == "station"
                and (
                    re.match(r"^(?:а |ал |в |номер |нөмір|\d)", cmd)
                    or re.search(r"сол нөмір|тот же номер|тем же номером", cmd)
                    or proposal == "find_precinct"
                )
                and not re.search("стать|бап|кандидат", cmd)
            ):
                ctx = self.last.args[0]
            if ctx and re.search(
                "кандидат|стать|бап|дауыс|за кого|экскурс|гарнит|науш|құлақ", cmd
            ):
                ctx = None
            if proposal == "neutral" and re.search(
                "голос|кандидат|выбор|дауыс|үміткер", cmd
            ):
                q = "за кого голосовать"
            fact = _standalone_fact(cmd) if not control and not position else None
            if fact is not None:
                a = self.lookup(fact, tool=proposal)
                if a.kind != "faq" or not a.source or not _citation(cmd, a, a.source):
                    return self._decline_reference()
                self.last = a
                self.context = None
                self.whole = self.single = False
                self.parts = parts(a.text)
                self.item = self.pos = 0
                self.action = "read_source"
                self.needs_number_scope = False
                return self.source
            a = self.lookup(q, context=ctx, tool=proposal)
            # Allow an independent topic, but never convert an incomplete
            # choice into another listing via the regular search path.
            if (
                unresolved
                and (a.campaign or missing and a.kind == "refuse")
                or missing
                and a.source
                and a.source == self.last.source
            ):
                return self._decline_reference()
            if a.kind == "law" and a.full:
                original = normalize(q, self.lang)
                if (
                    a.text == a.full or re.search(rf"\b(?:{_REFERENCE})\b", original)
                ) and not _read_scope(original, a):
                    return self._decline_reference()
            if fragment and a.kind == "refuse" and self._same_choices():
                a = self.last
            if (
                self.last.full
                and a.full == self.last.full
                and re.search(r"\b(?:всю|целиком|полностью|толық|түгел)\b", cmd)
                and re.search(r"\b(?:стать[юия]|бап\w*)\b", cmd)
                and not re.search(r"\d", cmd)
            ):
                # Expansion of the same article with conflicting extra terms.
                return self._decline_reference()
            self.last = a
            self.context = (
                a.kind.split(":")[1]
                if a.kind.startswith("city:")
                else True
                if a.kind == "ask"
                else a.kind
                if a.kind in ("article?", "election?")
                else None
            )
            self.action = (
                "clarify"
                if self.context or a.kind == "election?"
                else {
                    "law": "search_law",
                    "faq": "search_law",
                    "station": "find_precinct",
                    "candidates": "list_candidates",
                    "neutral": "neutral",
                }.get(a.kind, "refuse")
            )
            if self.context or a.source:
                self.needs_number_scope = False
            self.whole = self.single = False
            text = a.text
        self.parts = (
            self.last.text.splitlines()
            if self.last.campaign
            else parts(text)
            if self.last.source
            else [text]
        )
        self.item = self.pos = 0
        return "\n".join(self.parts)


READY = "Готово"
MIC = "Проверьте микрофон, разрешение на запись и наушники. Нажмите пробел ещё раз или F10 для ввода."
QUIET = "Не удалось разобрать речь. Говорите после сигнала в тихом месте. Повторите, нажав пробел."
MODEL = "Распознавание недоступно. Проверьте локальные модели. Для ввода нажмите F10."


class Controller:
    def __init__(self, dialog, voice, send):
        self.d, self.voice, self.send = dialog, voice, send
        self.lock = threading.RLock()
        self.audio = threading.Lock()
        self.search = threading.Lock()
        self.cancel = threading.Event()
        self.stop = threading.Event()
        self.status = READY
        self.mute = self.warn = False
        self.on_turn = None
        self.waking = False
        self.voice.on_interrupt = lambda: self.start()
        self.voice.on_pause = lambda: self.start(
            "тоқта" if self.d.lang == "kk" else "стоп"
        )
        self.touch()

    def touch(self):
        self.t = time.monotonic()
        self.warn = False

    def tick(self):
        with self.lock:
            if self.status != READY:
                return
            if not self.d.lang and not self.warn:
                if (
                    getattr(self.voice, "wake_enabled", False)
                    and not self.waking
                    and not self.mute
                ):
                    self.waking = True
                    threading.Thread(
                        target=self.listen, args=(self.cancel,), daemon=True
                    ).start()
                return
            elapsed = time.monotonic() - self.t
            if self.warn and elapsed >= 30:
                self.start("завершить сеанс")
            elif not self.warn and elapsed >= 120:
                self.start(
                    "",
                    notice=self.d.say(
                        "Через тридцать секунд сеанс завершится. Для продления нажмите Enter.",
                        "Сеанс отыз секундтан кейін аяқталады. Ұзарту үшін Enter пернесін басыңыз.",
                    ),
                )
                self.warn = True

    def listen(self, c):
        try:
            with self.audio:
                detected = not c.is_set() and self.voice.wake(c)
            with self.lock:
                if detected and not c.is_set():
                    self.start()
        except Exception:
            if not c.is_set():
                self.voice.wake_enabled = False
                self.send(error="Микрофонды тексеріңіз. Проверьте микрофон.")
        finally:
            self.waking = False

    def forget_if_finished(self, q):
        # Under self.lock, before a following key can cancel the greeting.
        if q and re.fullmatch(COMMANDS["finish"], normalize(q)):
            self.d.reset()
            if hasattr(self, "on_finish"):
                self.on_finish()

    def start(self, q=None, notice=None):
        with self.lock:
            self.touch()
            if q is None and self.status in ("Слушаю", "Тыңдап тұрмын"):
                self.stop.set()
                return
            self.cancel.set()
            if not notice:
                self.forget_if_finished(q)
            self.voice.stop()
            self.cancel = c = threading.Event()
            self.stop = stop = threading.Event()
            if q == "esc":
                self.status = READY
                self.send(
                    status=READY,
                    text=self.d.say(
                        "Отменено. Для нового вопроса нажмите пробел.",
                        "Тоқтатылды. Сұрақ қою үшін бос орын пернесін басыңыз.",
                    ),
                )
                return
            self.status = (
                "Подготовка микрофона" if q is None and not notice else "Ищу ответ"
            )
            self.send(status=self.status, text="", clear=True)
            threading.Thread(
                target=self.run, args=(q, c, stop, notice), daemon=True
            ).start()

    def run(self, q, c, stop, notice):
        microphone = q is None and not notice
        guide_hint = ""
        def state(s, **kw):
            with self.lock:
                if not c.is_set():
                    self.status = s
                    self.send(status=s, **kw)

        try:
            if q is None and not notice:
                try:
                    with self.audio:
                        if c.is_set():
                            return
                        samples = self.voice.record(stop, c, state, self.d.lang or "kk")
                    if c.is_set():
                        return
                    state("Распознаю")
                    if samples is None:
                        notice = QUIET
                    else:
                        try:
                            with self.search:
                                if c.is_set():
                                    return
                                asr = self.voice.transcribe(samples, self.d.lang, c)
                                del samples
                                q = asr.text
                                with self.lock:
                                    if c.is_set():
                                        return
                                    if asr.uncertain_number:
                                        q = None
                                        notice = self.d.retry(True) if self.d.lang else self.d.hello
                                    else:
                                        self.forget_if_finished(q)
                                        if not self.d.lang and not requested_language(q):
                                            notice = self.d.hello
                            if not q and not notice:
                                notice = QUIET
                        except Exception:
                            notice = MODEL
                except LookupError:
                    notice = MODEL
                except Exception:
                    notice = MIC
            if c.is_set():
                return
            state("Ищу ответ")
            reading = False
            if notice:
                localized = {
                    MIC: "Микрофон мен құлаққапты тексеріңіз. Мәтін үшін F10 басыңыз.",
                    QUIET: "Сөз түсініксіз. Бос орын пернесін басып, белгіден кейін қайталаңыз.",
                    MODEL: "Сөйлеуді тану қолжетімсіз. Мәтін үшін F10 басыңыз.",
                }
                text = (
                    self.d.say(notice, localized.get(notice, notice))
                    if self.d.lang
                    else (
                        localized[notice] + "\n" + notice
                        if notice in localized
                        else notice
                    )
                )
            else:
                import copy

                with self.search:
                    if c.is_set():
                        return
                    tmp = copy.copy(self.d)
                    tmp.cancel = c
                    timer = None
                    if tmp.router and not self.mute:

                        def pending():
                            with self.audio:
                                if not c.is_set() and not done.is_set():
                                    try:
                                        self.voice.speak(
                                            tmp.say(
                                                "Проверяю источник.",
                                                "Дереккөзді тексеріп жатырмын.",
                                            ),
                                            0,
                                            c,
                                            lang=tmp.lang or "ru",
                                        )
                                    except Exception:
                                        pass

                        done = threading.Event()
                        timer = threading.Timer(3.0, pending)
                        timer.daemon = True
                        timer.start()
                    try:
                        text = tmp.respond(q)
                    finally:
                        if timer:
                            done.set()
                            timer.cancel()
                    with self.lock:
                        if c.is_set():
                            return
                        self.d = tmp
                        if self.on_turn:
                            guide_hint = self.on_turn(tmp, microphone)
                reading = text == "\n".join(tmp.parts[tmp.pos :]) or tmp.action in (
                    "select",
                    "next",
                    "previous",
                )
            if text == self.d.hello and getattr(self.voice, "wake_enabled", False):
                text = (
                    text.replace("\n", " «Самғау» сөзін күтіп тұрмын.\n")
                    + " Слушаю имя Самгау."
                )
            state(
                "Читаю" if not self.mute else READY,
                text=text + ("\n" + guide_hint if guide_hint else ""),
                lang=self.d.lang or "",
                action=self.d.action,
            )
            if not self.mute:
                with self.audio:
                    for i, part in enumerate(text.splitlines()):
                        if c.is_set():
                            return
                        if part.strip():
                            lang = (
                                ("kk" if not i else "ru")
                                if "\n" in text
                                and (
                                    text.startswith(
                                        ("Назар аударыңыз", "Қазақша сөйлесу")
                                    )
                                    or not self.d.lang
                                )
                                else self.d.lang or "ru"
                            )
                            if hasattr(self.voice, "transcribe"):
                                self.voice.speak(part, self.d.rate, c, lang=lang)
                            else:
                                self.voice.speak(part, self.d.rate, c)
                        with self.lock:
                            if reading and not c.is_set():
                                self.d.pos += 1
                    if guide_hint and not c.is_set():
                        # Prompts stay out of source text and reading position.
                        self.voice.speak(guide_hint, self.d.rate, c, lang=self.d.lang)
                    if not c.is_set():
                        self.send(unavailable=False)
        except Exception:
            state(
                "Ошибка",
                unavailable=True,
                error=self.d.say(
                    "Проверьте локальные модели, звук и индекс. Для текста нажмите F10.",
                    "Жергілікті модельдерді, дыбыс пен индексті тексеріңіз. Мәтін үшін F10 басыңыз.",
                ),
            )
            if not self.mute and not c.is_set() and hasattr(self.voice, "emergency"):
                try:
                    with self.audio:
                        for l in [self.d.lang] if self.d.lang else ["kk", "ru"]:
                            self.voice.emergency(l, c)
                except Exception:
                    pass
        finally:
            with self.lock:
                if not c.is_set():
                    self.t = time.monotonic()
                    state(READY)
