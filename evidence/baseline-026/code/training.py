"""Optional accessibility evaluation. Never records participant identity or utterances."""

import json

TASKS = [
    (
        "Нажмите пробел и спросите адрес участка 123. Уточните город Лазурск. Проверьте, слышно ли название Облачная и число семь.",
        "Бос орын пернесін басыңыз. 123-учаскенің мекенжайын сұрап, Лазурск қаласын нақтылаңыз. Облачная және жеті сөздерін тексеріңіз.",
    ),
    (
        "Попросите список кандидатов, прервите его пробелом, спросите, кто второй. Ожидается Данияр Облачный.",
        "Кандидаттар тізімін сұраңыз. Бос орынмен тоқтатып, екінші адамды сұраңыз. Жауап Данияр Облачный болуы тиіс.",
    ),
    (
        "Смените язык и запросите источник. Проверьте голос, название и редакцию списка.",
        "Тілді ауыстырып, дереккөзді сұраңыз. Дауысты, тізім атауын және редакциясын тексеріңіз.",
    ),
    (
        "Проверьте удобство без экрана и понятность произношения. Оцените результат.",
        "Экрансыз пайдалану ыңғайлылығы мен айтылымның анықтығын бағалаңыз.",
    ),
]


class Guide:
    def __init__(self, home):
        self.file = home / "accessibility.jsonl"
        self.cancel()

    def cancel(self):
        self.active = False
        self.answers = []

    def step(self, value, lang):
        if value == "start":
            self.cancel()
            self.lang = lang
            self.active = True
        elif (
            self.active and value in ("pass", "fail") and len(self.answers) < len(TASKS)
        ):
            self.answers.append(value)
        elif self.active and value == "save" and len(self.answers) == len(TASKS):
            with self.file.open("a", encoding="utf8") as f:
                print(
                    json.dumps(dict(version=1, lang=self.lang, results=self.answers)),
                    file=f,
                )
            self.cancel()
            return ("Сохранено.", "Сақталды.")[lang == "kk"]
        else:
            self.cancel()
            return ("Без сохранения.", "Сақталмады.")[lang == "kk"]
        kk = lang == "kk"
        if len(self.answers) == len(TASKS):
            return (
                "Согласны сохранить только оценки и язык? Нажмите 5. Для отмены нажмите 6.",
                "Тек баға мен тілді сақтауға келіссеңіз 5, бас тарту үшін 6 басыңыз.",
            )[kk]
        return (
            TASKS[len(self.answers)][kk]
            + (
                " Задание выполнено — 3, нет — 4, выход — 6.",
                " Орындалса 3, орындалмаса 4, шығу үшін 6 басыңыз.",
            )[kk]
        )
