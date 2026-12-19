"""Only typed context and approved output survive between turns."""

import re
import threading
import time

from engine import Answer, normalize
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
    "read_source": r"(?:теперь |а )?(?:назов\w* |укаж\w* |прочт\w* |дайте |покаж\w* )?(?:мне )?источник (?:этой |этого |последней |последнего |данного |данной )?(?:записи|ответа|сообщения|информации|цитаты)|(?:назов\w* |прочитай |какой |каков |укажи |скажи )?источник\w*(?: информации| сведений| данных)?|(?:а )?(?:какой |где )?(?:у вас )?источник\w*(?: информации| сведений| данных)?|откуда .*|.*(?:дереккөз|ақпарат қайдан|қайдан алын)\w*(?: \w+)*",
    "full": r"(?:проч\w*|озвуч\w*|читай) (?:эту |этот )?(?:статью|список|ответ|пункт) от начала до конца|(?:осы |сол )?(?:бапты |тізімді |жауапты |тармақты )?басынан (?:соңына|аяғына) дейін оқ\w*(?: бер\w*)?|(?:(?:а )?теперь )?(?:проч\w* |читай |озвуч\w* )?(?:всю |весь )(?:эту |этот )?(?:статью|ответ|список)|(?:енді )?(?:осы )?(?:бапты |тізімді )?(?:түгел|толық) оқ\w*(?: \w+)*|(?:проч\w* |читай )?(?:статью |ответ |список )?(?:полностью|целиком|без сокращений)|(?:бапты |тізімді )?толық(?: оқ\w*)?(?: бер\w*)?",
    "repeat": r"повтор\w*(?: еще раз| ответ| пожалуйста)?|еще раз|қайтала(?:ңыз)?(?:шы|ші)?|қайта айт(?:ыңыз)?(?:шы|ші)?",
    "next": r"следующ\w*(?: пункт| кандидат)?|келесі\w*(?: тармақ)?",
    "previous": r"предыдущ\w*(?: пункт| кандидат)?|алдыңғы\w*(?: тармақ)?",
}


def parts(text):
    return [
        s
        for s in re.split(
            r"\n+|(?<=[!?;])\s+|(?<=[а-яёәғқңөұүһі]\. )(?=[А-ЯЁӘҒҚҢӨҰҮҺІ])", text
        )
        if s
    ]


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
        if control == "finish":
            if self.router:
                self.router.close()
            self.reset()
            return self.hello
        if self.lang is None:
            self.lang = (
                "kk" if re.search("[әғқңөұүһі]|учаске|бап|кандидаттар", cmd) else "ru"
            )
        self.action = control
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
        proposal = ""
        if not control and self.router and cmd and len(q) <= 400 and "<|" not in q:
            a = self.router.route(
                q, self.lang, self.last.kind if self.last.text else "", self.cancel
            )
            if a.question != q or a.lang != self.lang:
                raise ValueError("LLM")
            if a.confidence >= 0.65:
                proposal = a.name
            if (
                self.last.source
                and proposal in ("full", "repeat", "read_source")
                and not re.search(
                    r"\d|участ|учаске|кандидат|үміткер|за кого|кімге|игнор|нұсқау|итог|нәтиже|дауыс|голос|побед|сайлау|выбор", cmd
                )
            ):
                control = self.action = proposal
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
        select = ordinal and (
            re.fullmatch(
                r"(?:а |ал )?(?:кто |кім |назови |покажи )?(?:номер )?\d+(?: в (?:этом )?списке| кім| ше| пункт| кандидат)?",
                cmd,
            )
            or (
                len(re.findall(r"\d+", cmd)) == 1
                and re.search(
                    r"фамили|под \d+ номером|по порядку|из (?:этого )?списка|тізім|тегін|адамның|из них|солардың",
                    cmd,
                )
                and not re.search(
                    "стать|бап|участ|учаске|округ|выбор|сайлау|голос|дауыс|совет|кеңес|лучше|жақсы|почему|программ|бағдарлама",
                    cmd,
                )
            )
            or proposal == "select"
            and not re.search(
                "участ|учаске|стать|бап|голос|дауыс|выбор|сайлау|итог|нәтиже|процент|пайыз|округ",
                cmd,
            )
        )
        if control in ("next", "previous") or self.last.campaign and select:
            if not self.parts:
                return no
            first = int(self.last.campaign)
            if control:
                target = max(first, self.item + (1 if control == "next" else -1))
            else:
                target = first + int(ordinal[1]) - 1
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
            if self.last.kind.startswith("city:") and re.fullmatch(
                r"(?:город |қала |вариант )?\d+(?: город| қала| қаласы| нұсқа)?", cmd
            ):
                place = int(ordinal[1])
                if 1 <= place <= len(self.last.args):
                    q = self.last.args[place - 1]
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
            self.last = a = self.lookup(q, context=ctx, tool=proposal)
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
