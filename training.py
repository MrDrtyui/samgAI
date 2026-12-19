"""Voluntary accessibility self-assessment. No participant input is persisted."""

import json
import os


# Bilingual prompts refer only to the built-in fictional teaching material.
INTRO = (
    "Участие добровольное. Всего четыре задания. Не называйте личных данных. Перед каждым вопросом нажимайте пробел и говорите после сигнала. Для текста нажмите F10, введите вопрос и нажмите Enter.",
    "Қатысу ерікті. Барлығы төрт тапсырма. Жеке деректерді айтпаңыз. Әр сұрақ алдында бос орын пернесін басып, дыбыстан кейін сөйлеңіз. Мәтінмен сұрау үшін F10 басып, сұрағыңызды жазыңыз да, Enter басыңыз.",
)
TASKS = (
    (
        "Спросите, где участок номер 123, пока не называя город. Дождитесь выбора городов.",
        "Қаланың атауын айтпай, 123-учаскенің қайда екенін сұраңыз. Қалалар тізімін күтіңіз.",
    ),
    (
        "Спросите список кандидатов. Пока он звучит, прервите чтение пробелом и спросите, кто второй. Без микрофона остановите чтение клавишей Esc или командой экранного диктора и введите второй вопрос через F10.",
        "Кандидаттар тізімін сұраңыз. Оқылып жатқанда бос орын пернесін басып, екінші адамды сұраңыз. Микрофон болмаса, Esc пернесімен немесе экран дикторының пәрменімен оқуды тоқтатып, келесі сұрақты F10 арқылы енгізіңіз.",
    ),
    (
        "Смените язык голосом или клавишей 1 или 2. На другом языке запросите источник списка кандидатов.",
        "Дауыспен немесе 1 не 2 пернесімен тілді ауыстырыңыз. Басқа тілде кандидаттар тізімінің дереккөзін сұраңыз.",
    ),
    (
        "Оцените удобство без экрана. Были ли понятны подсказки и произношение?",
        "Экрансыз жұмыс істеуді бағалаңыз. Нұсқаулар мен айтылым түсінікті болды ма?",
    ),
)
SCORE = ("Да — 3. Нет — 4.", "Иә — 3. Жоқ — 4.")
REPEAT = ("Повторить задание — 0. Выйти без сохранения — 6.",
          "Тапсырманы қайталау — 0. Сақтамай шығу — 6.")
FAIL = ("Если не получилось, нажмите 4.", "Орындай алмасаңыз, 4 пернесін басыңыз.")
CONFIRM = (
    "Сохранить на этом компьютере только четыре оценки, начальный язык и версию формы? Голос и вопросы не сохраняются. Для согласия нажмите 5, для выхода без сохранения — 6. Повтор — 0.",
    "Осы компьютерде тек төрт бағаны, бастапқы тіл мен сауалнама нұсқасын сақтауға келісесіз бе? Дауыс пен сұрақтар сақталмайды. Келіссеңіз 5, сақтамай шығу үшін 6, қайталау үшін 0 басыңыз.",
)
CHOOSE = (
    "Алдымен қазақ тілі үшін 1, содан соң тапсырмалар үшін 0 басыңыз.\n"
    "Сначала выберите русский клавишей 2, затем нажмите 0 для заданий."
)
NO_SAVE = ("Без сохранения.", "Сақталмады.")


class Guide:
    def __init__(self, home):
        self.file = home / "accessibility.jsonl"
        self.revision = 0
        self.cancel()

    def cancel(self):
        self.revision += 1
        self.active = self.ready = self.phase = self.roster = False
        self.used_text = False
        self.answers = []
        self.lang = self.before_switch = None

    @property
    def consent(self):
        return self.active and len(self.answers) == len(TASKS)

    def state(self, lang):
        return dict(guide=self.active, guideStep=self.revision,
                    guideReady=self.ready, guideConsent=self.consent,
                    guideText=self.prompt(lang) if self.active else "")

    def prompt(self, lang):
        kk = lang == "kk"
        if self.consent:
            return CONFIRM[kk]
        i = len(self.answers)
        header = (f"Задание {i+1} из 4.",
                  ("Бірінші", "Екінші", "Үшінші", "Төртінші")[i] + " тапсырма.")[kk]
        body = TASKS[i][kk]
        if self.ready and i < 3:
            body = (
                ("Вы услышали или прочитали название Облачная и число семь?",
                 "Облачная деген атау мен жеті санын естідіңіз бе немесе оқыдыңыз ба?"),
                ("Удалось прервать чтение и получить второе имя Данияр Облачный?",
                 "Оқуды тоқтатып, екінші адамның аты-жөнін, Данияр Облачный деген жауапты, алдыңыз ба?"),
                ("Язык сменился, а источник и редакция списка понятны?",
                 "Тіл ауысты ма, тізімнің дереккөзі мен редакциясы түсінікті ме?"),
            )[i][kk]
            if self.used_text:
                body += (" Оцените свой способ ввода.", " Өзіңіз қолданған енгізу тәсілін бағалаңыз.")[kk]
        elif i == 0 and self.phase:
            body = ("Уточните город. Скажите Лазурск или первый город.",
                    "Қаланы нақтылаңыз. Лазурск немесе бірінші қала деп айтыңыз.")[kk]
        elif i == 1 and self.phase:
            body = ("Теперь спросите, кто второй.", "Енді екінші адамды сұраңыз.")[kk]
        elif i == 2:
            if not self.roster:
                body = ("Сначала запросите список кандидатов.",
                        "Алдымен кандидаттар тізімін сұраңыз.")[kk] + ("" if self.phase else " " + body)
            elif self.phase:
                body = ("Запросите источник списка голосом или нажмите F6.",
                        "Тізімнің дереккөзін дауыспен сұраңыз немесе F6 басыңыз.")[kk]
            else:
                body = ("Скажите «Қазақша жауап беріңіз» или нажмите 1.",
                        "«Ответь по-русски» деп айтыңыз немесе 2 басыңыз.")[kk]
        return " ".join([header, body, (SCORE if self.ready else FAIL)[kk], REPEAT[kk]])

    def observe(self, dialog, microphone):
        """Only inspect validated, committed demo actions. Never keep the dialog."""
        if not self.active or self.consent or self.ready:
            return ""
        i = len(self.answers)
        a, record = dialog.action, dialog.last
        was = self.phase, self.roster
        roster = bool(record.campaign and record.source and "north-d" in record.keys)
        if i == 0:
            if self.phase and a == "find_precinct" and record.source and record.keys == ("az-123",):
                self.ready = True
            else:
                self.phase = record.kind == "city:123"
        elif i == 1:
            if self.phase and roster and a in ("select", "next", "previous") and dialog.item == 2:
                self.ready = len(record.keys) >= 2 and record.keys[1] == "north-d"
            else:
                self.phase = roster and (self.phase or a == "list_candidates")
        elif i == 2:
            self.roster = roster
            if a == "switch":
                self.phase = dialog.lang != self.before_switch
            elif self.phase and roster and a == "read_source" and dialog.source:
                self.ready = True
        if self.ready or was != (self.phase, self.roster):
            self.revision += 1
            self.used_text |= not microphone
            return self.prompt(dialog.lang)
        if a not in ("pause", "resume", "repeat", "faster", "slower", "help", "welcome"):
            return ("Шаг не подтверждён. Повтор задания — 0. Если не получилось, нажмите 4.",
                    "Бұл қадам расталмады. Тапсырманы қайталау үшін 0, орындай алмасаңыз 4 басыңыз.")[
                        dialog.lang == "kk"]
        return ""

    def step(self, value, lang, *, roster=False):
        kk = lang == "kk"
        if value == "cancel":
            self.cancel()
            return NO_SAVE[kk]
        if lang not in ("ru", "kk"):
            return CHOOSE
        if value == "start" and not self.active:
            self.cancel()
            self.lang = lang
            self.active = True
            return INTRO[kk] + " " + self.prompt(lang)
        if not self.active:
            return NO_SAVE[kk]
        if value == "repeat" and not (self.answers or self.phase or self.ready):
            return INTRO[kk] + " " + self.prompt(lang)
        if value == "save" and self.consent:
            # The persistence boundary has no access to the microphone,
            # dialog, actions, timings, or typed input.
            line = json.dumps(dict(version=1, lang=self.lang, results=self.answers)) + "\n"
            flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
            try:
                with os.fdopen(os.open(self.file, flags, 0o600), "w", encoding="utf8") as out:
                    out.write(line)
            except OSError:
                return ("Не удалось сохранить. ", "Сақтау мүмкін болмады. ")[kk] + CONFIRM[kk]
            self.cancel()
            return ("Сохранено.", "Сақталды.")[kk]
        if not self.consent and (value == "fail" or (value == "pass" and self.ready)):
            self.answers.append(value)
            self.revision += 1
            self.phase = self.used_text = False
            self.ready = len(self.answers) == len(TASKS) - 1
            self.before_switch = lang
            self.roster = bool(roster)
        return self.prompt(lang)
