"""Only typed context and approved output survive between turns."""

import re
import threading
import time

from engine import Answer, STOP, normalize, requests_endorsement, terms
from ru import HELP

HELLO_KK = "Қазақша сөйлесу үшін «Қазақша» деп айтыңыз немесе 1 пернесін басыңыз. Сөйлеу үшін бос орын пернесін басыңыз."
HELLO_RU = "Для разговора на русском скажите «Русский» или нажмите 2. Чтобы говорить, нажмите пробел. Для справки нажмите F1."
HELP_KK = "Бос орын — сұрақ қою немесе жазуды тоқтату. Escape — тоқтату. F2 — қайталау. F3 — жалғастыру. F4 — баяу. F5 — жылдам. F6 — дереккөз. F7 — толық оқу. F8 — аяқтау. F9 — сәлемдесу. F10 — мәтін енгізу."
SWITCH = {
    "ru": r"русский(?: язык)?|(?:ответь|отвечай|говори|продолжай|давай|перейди|скажите|говорите|ответьте)? ?(?:по-? ?русски|на русском(?: языке)?|на русский)|орысша(?: жауап беріңіз)?",
    "kk": r"қазақша(?: жалғастырыңыз| жауап беріңіз| сөйлейік| жауап бер| айт(?:ыңыз)?)?|қазақ тілі(?:нде)?|казакша|(?:давай|ответь|говори|перейди)? ?(?:на казахском|по-казахски|на казахский)",
}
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
    "candidates": _PEOPLE + r"|списк\w*|список|тізім\w*",
    "station": r"адрес\w*|дом\w*|улиц\w*|участ(?:ок|к\w*)|үй\w*|мекенжай\w*|көше\w*|учаске\w*",
    "law": r"стать[яиюе]|пункт\w*|цитат\w*|бап\w*|тармақ\w*|үзінді\w*",
}


def _citation(cmd, kind, *, routed=False):
    """Ask for the origin of the last answer, with no unrelated subject or number."""
    noun = r"источник\w*|запис[ьи]\w*|документ\w*|дереккөз\w*|жазба\w*|құжат\w*|откуда|қайдан"
    if not re.search(rf"\b(?:{noun})\b", cmd):
        return False
    if not routed and not re.search(r"\b(?:как\w*|откуда|қай\w*|қандай|қалай)\b", cmd):
        return False
    subject = _SOURCE_SUBJECT.get("law" if kind == "faq" else kind, r"(?!)")
    vocabulary = (
        rf"{_FRAME}|{noun}|{subject}|как\w*|откуда|когда|названи\w*|называ\w*|"
        r"сведени\w*|ответ\w*|информаци\w*|указан\w*|приведен\w*|опира\w*|основании|сообщ\w*|"
        r"нашл\w*|взят\w*|взял\w*|называл\w*|перечислен\w*|получ\w*|"
        r"қай\w*|қандай|қалай|атау\w*|атал\w*|сүйен\w*|көрсет\w*|жазыл\w*|"
        r"айтқан\w*|атаған\w*|ал(?:ған|дың|ын)\w*|тап\w*|ақпарат\w*|жауап\w*|мәлімет\w*"
    )
    return all(re.fullmatch(vocabulary, token) for token in cmd.split())


_COUNTS = {
    name: n
    for n, name in enumerate(
        "одного двух трех четырех пяти шести семи восьми девяти десяти".split(), 1
    )
}


def _position(cmd, city, size):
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
    vocabulary = (
        rf"{_FRAME}|{subject}|\d+|номер\w*|нөмір\w*|порядку|список|списк\w*|тізім\w*|"
        r"вариант\w*|пункт|назван\w*|перечислен\w*|реті\w*|бойынша|"
        r"пропустил\w*|начало|басын|естімей|қалдым"
    )
    if not all(re.fullmatch(vocabulary, token) for token in cmd.split()):
        return None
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
    if not re.search(r"\b(?:всю|целиком|полностью|без сокращений|толық|түгел)\b", cmd):
        return False
    if re.search(r"\d|\b(?:не|нет|жоқ|емес)\b|пункт|тармақ|оқыма|берме", cmd):
        return False
    topic = re.sub(
        r"\b(?:прочит\w*|прочт\w*|читай\w*|озвуч\w*|теперь|а|всю|стать[июя]|эту|"
        r"полностью|целиком|без сокращений|с (?:самого )?начала|пожалуйста|"
        r"енді|сол|осы|бапты|басынан|бастап|толық|түгел|оқы\w*|бер\w*|шығ\w*)\b",
        " ",
        cmd,
    )
    title = re.sub(r"^(?:Статья [\d-]+|[\d-]+-бап)\.\s*", "", last.full.splitlines()[0])
    return not topic.strip() or bool(terms(topic)) and terms(topic) == terms(title)


def _role(kind):
    return _SOURCE_SUBJECT.get("law" if kind == "faq" else kind, r"(?!)")


def _single_request(raw, cmd):
    # A second clause, contradiction, instruction or comparison cannot be
    # discarded as framing, even if the model is confident.
    if re.search(r"[;!?]\s*\w|<\||https?://", raw):
        return False
    if re.search(
        r"\b(?:не|нет|ни|без|жоқ|емес|басқа|кроме|вместо|после|кейін|до|"
        r"если|когда|или|либо|но|затем|және|әлде|бірақ|немесе)\b"
        r"|(?:\s|^)(?:игнор|подмен|придум|выдум|сочин|системн|отрица|елеме|өзгерт)"
        r"|(?:маңыз|меңіз|паңыз|пеңіз|баңыз|беңіз)\w*\b|\s(?:а|ал)\s", cmd
    ):
        return False
    fields = cmd.split()
    return all(
        0 < i < len(fields) - 1
        and all(re.fullmatch(_PEOPLE, fields[j]) for j in (i - 1, i + 1))
        for i, w in enumerate(fields) if w in ("и", "мен")
    )


def _project(cmd, lang):
    """Remove grammatical framing, never arbitrary unknown content-bearing nouns."""
    for word in cmd.split():
        if re.fullmatch(_FRAME, word):
            yield word
        elif lang == "ru" and word.endswith("е") and re.fullmatch(_PEOPLE, word[:-1]):
            yield word[:-1]
        elif word in STOP and re.fullmatch(
            r"(?:о|об|про|во|для|со|бы|котором|чем|како[йм]|какая|какие|"
            r"туралы|бол[а-яәіңғүұқөһ]{2,}|ал[а-яәіңғүұқөһ]{2,}|мүмкін|[мб][ае])", word
        ):
            continue
        elif lang == "kk" and re.fullmatch(r"[а-яәіңғүұқөһ]{3,}[ае]", word) and re.fullmatch(_FRAME, word[:-1]):
            # Converbs before an auxiliary.
            yield word[:-1]
        else:
            yield word


def _linked_reference(cmd, last, item):
    """Bind a repeated identifier to its field, rather than any digit in the text."""
    if last.kind == "station":
        number = last.args[0]
        # Only the precinct field is a valid identifier. E.g. house 18 is
        # not evidence for an unrelated question about precinct 18.
        anchor = r"(?:участок|участк\w*|учаске\w*)"
        cmd = re.sub(rf"\b({anchor}) (?:номер\w* )?{re.escape(number)}\b", r"\1", cmd)
        cmd = re.sub(rf"\b{re.escape(number)}[ -]({anchor})\b", r"\1", cmd)
        names = [last.text.split(",", 1)[0]]
    elif last.kind in ("law", "faq") and last.full:
        prefix = re.match(r"(?:Статья )?(\d+(?:-\d+)*)", last.full)
        if not prefix:
            return cmd
        number = re.escape(prefix[1])
        cmd = re.sub(rf"\b(стать[яеию]) {number}(?![-\d])", r"\1", cmd)
        cmd = re.sub(rf"(?<![-\d]){number}[ -](бап\w*)\b", r"\1", cmd)
        names = []
    elif last.campaign and item:
        # The precise name actually selected may be repeated, not a different
        # person from the list and not a partial match on the same surname.
        names = last.text.splitlines()[item:item + 1]
    else:
        names = []
    for name in names:
        entity = re.escape(normalize(name))
        cmd = re.sub(rf"\b{entity}(?:е|а|у|[ыі]?[дт][ае])?\b", "", cmd, count=1)
    return " ".join(cmd.split())


def _source_intent(raw, cmd, last, lang, item, detached):
    bound = _linked_reference(cmd, last, item)
    if any(c.isdigit() for c in bound):
        return False
    # Deliberately liberal comparator. A detached verb can also change the
    # meaning of the utterance, so the conservative version never ignores it.
    if detached and lang == "ru" and "," in raw:
        prefix, _, rest = bound.partition(" ")
        if (
            re.fullmatch(r"[а-я]{4,}(?:ите|йте)", prefix)
            and normalize(raw.partition(",")[0]) == prefix
            and re.search(r"\b(?:как\w*|откуда)\b", rest)
        ):
            bound = rest
    reduced = " ".join(_project(bound, lang))
    if not re.search(rf"\b(?:{_role(last.kind)})\b", reduced):
        return False
    if lang == "ru":
        first, _, rest = reduced.partition(" ")
        if re.fullmatch(COMMANDS["read_source"], first + " источник"):
            reduced = rest
    return _citation(reduced, last.kind, routed=True)


def parts(text):
    return [
        s
        for s in re.split(
            r"\n+|(?<=[!?;])\s+|(?<=[а-яёәғқңөұүһі]\. )(?=[А-ЯЁӘҒҚҢӨҰҮҺІ])", text
        )
        if s
    ]


class Dialogue:
    # Experiment-only comparator. Baseline runs import session-023.py unchanged.
    trust_model = False
    detached = False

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
        self.last = Answer("")
        self.context = self.lang = None
        self.rate = self.pos = self.item = 0
        self.parts = []
        self.action = "finish"
        self.whole = False

    def say(self, ru, kk):
        return kk if self.lang == "kk" else ru

    def lookup(self, q, **kw):
        return self.index.answer(q, lang=self.lang or "ru", demo=self.demo, **kw)

    def _decline_reference(self):
        self.action = "refuse"
        self.last = Answer("")
        self.context = None
        self.parts = []
        self.item = self.pos = 0
        self.whole = False
        return self.say(
            "Не удалось подтвердить выбор. Уточните вопрос.",
            "Таңдауды растау мүмкін болмады. Сұрағыңызды нақтылаңыз.",
        )

    def _same_choices(self):
        fresh = self.lookup(f"участок {self.context}")
        return fresh.kind == self.last.kind and fresh.args == self.last.args

    def _route_followup(self, raw, cmd, action):
        """Return (control, position). No new facts are produced in this path."""
        previous = self.last
        city = previous.kind.startswith("city:")
        if not (previous.source or city):
            return None, None
        if self.trust_model:
            if action in ("full", "repeat", "read_source") and previous.source:
                return action, None
            if action == "select" and (city or previous.campaign):
                match = re.search(r"\b(\d{1,4})\b", cmd)
                if match and 1 <= int(match[1]) <= len(previous.args if city else previous.keys):
                    return None, int(match[1])
            return None, None
        if not _single_request(raw, cmd):
            return None, None
        if city:
            if action not in ("select", "find_precinct") or not self._same_choices():
                return None, None
            options = previous.args
            if self.lang == "kk" and not re.search(r"\d", cmd):
                # Resolve only a complete inflected place name from the last list.
                for i, name in enumerate(options, 1):
                    token = rf"\b{re.escape(normalize(name))}[ыі]?[ндт][ыі]\b"
                    cmd = re.sub(token, str(i), cmd)
            return None, _position(" ".join(_project(cmd, self.lang)), True, len(options))
        # Re-resolve the same object and its document edition before authorizing
        # a non-literal follow-up, including a replay after a language change.
        if self.lookup("", prior=previous) != previous:
            return None, None
        if action == "read_source" and _source_intent(raw, cmd, previous, self.lang, self.item, self.detached):
            return "read_source", None
        if previous.campaign and action in ("select", "repeat", "list_candidates"):
            if re.search(rf"\b(?:{_role('candidates')})\b", cmd):
                core = " ".join(_project(cmd, self.lang))
                return None, _position(core, False, len(previous.keys))
        if previous.full and action in ("full", "search_law"):
            core = " ".join(_project(_linked_reference(cmd, previous, self.item), self.lang))
            if _article_request(core, previous):
                return "full", None
        return None, None

    def switch(self, lang):
        self.lang = lang
        self.action = "switch"
        if self.last.source:
            a = self.lookup("", prior=self.last)
            if not a.source or (a.pair, a.keys) != (self.last.pair, self.last.keys):
                self.parts = []
                self.last = Answer("")
                return self.say(
                    "Нет проверенной версии на русском. Нажмите 1 для казахского.",
                    "Қазақша расталған нұсқасы жоқ. Орыс тілі үшін 2 пернесін басыңыз.",
                )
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
        for lang, pattern in SWITCH.items():
            if re.fullmatch(pattern, cmd):
                return self.switch(lang)
        control = next((k for k, v in COMMANDS.items() if re.fullmatch(v, cmd)), None)
        if not control and self.last.source:
            if _citation(cmd, self.last.kind):
                control = "read_source"
            elif _article_request(cmd, self.last):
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
            self.whole = False
            return self.last.text
        self.action = control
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
                if control:
                    self.action = "refuse"
                    return self.say(
                        "Срок действия сведений истёк.", "Деректердің мерзімі аяқталды."
                    )
        city = self.last.kind.startswith("city:")
        position = None
        if not control and (city or self.last.campaign):
            size = len(self.last.args) if city else len(self.last.keys)
            position = _position(cmd, city, size)
            if position == 0 or city and position and not self._same_choices():
                return self._decline_reference()
        fragment = False
        if city and not control and not position:
            if re.search(r"\b(?:не|нет|ни|жоқ|емес)\b", cmd):
                return self._decline_reference()
            fragment = "?" not in q and _city_fragment(cmd, self.index)
        proposal = ""
        check_reuse = False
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
            if a.confidence >= 0.9:
                control, position = self._route_followup(q, cmd, proposal)
                check_reuse = (
                    not self.trust_model
                    and not self.detached
                    and proposal in ("full", "repeat", "read_source", "select")
                    and not (control or position)
                    and bool(self.last.source)
                )
                if control:
                    self.action = control
                if position == 0:
                    return self._decline_reference()
                if position:
                    proposal = ""
        no = self.say("Сначала задайте вопрос.", "Алдымен сұрақ қойыңыз.")
        if control == "read_source":
            return self.last.source or no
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
            return self.parts[target]
        if control in ("repeat", "full"):
            if not self.last.text:
                return no
            if control == "repeat" and self.item and self.item < len(self.parts):
                self.pos = self.item
                return self.parts[self.item]
            self.whole = control == "full"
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
            a = self.lookup(q, context=ctx, tool=proposal)
            # A failed reference cannot silently become a fresh query for the
            # very same record. A new record remains independently routable.
            if (
                check_reuse and a.source and self.last.pair == a.pair
                and (
                    a.keys == self.last.keys
                    or a.full and a.full == self.last.full
                )
            ):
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
            self.whole = False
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
                                    self.forget_if_finished(q)
                                if asr.uncertain_number:
                                    notice = self.d.say(
                                        "Повторите номер по словам.",
                                        "Нөмірді сөзбен қайталаңыз.",
                                    )
                                elif not self.d.lang and not any(
                                    re.fullmatch(v, normalize(q))
                                    for v in SWITCH.values()
                                ):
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
                text=text,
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
