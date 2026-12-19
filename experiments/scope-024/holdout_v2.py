"""Fresh minimal pairs authored after freezing the proposed engine."""
import csv
import hashlib
from pathlib import Path
import tempfile

import replay_v2 as replay

# Different grammatical roles may contain exactly the same subject words.
PAIRS = [
    ("districts", "Назовите список округов кандидатов.", "Кандидаттардың округтерінің тізімін атаңыз."),
    ("elections", "Назовите список выборов в нашем округе.", "Округіміздегі сайлаулардың тізімін атаңыз."),
    ("polls", "Перечислите участки, на которых зарегистрированы кандидаты.", "Кандидаттар тіркелген учаскелерді атаңыз."),
    ("observers", "Кто участвует в выборах в качестве наблюдателей?", "Оқу сайлауына кімдер бақылаушы ретінде қатысады?"),
    ("parties", "Укажите список организаций, выдвинувших кандидатов.", "Үміткерлерді ұсынған ұйымдарды атаңыз."),
    ("consent", "Все ли кандидаты дали согласие?", "Кандидаттардың барлығы келісім берді ме?"),
    ("exclusion", "Кто из кандидатов снят с регистрации?", "Қандай кандидаттар тіркеуден алынды?"),
    ("named-person", "Выдвинут ли кандидатом Данияр Облачный?", "Данияр Облачный кандидат ретінде ұсынылған ба?"),
    ("maker", "Назовите тех, кто регистрировал кандидатов.", "Кандидаттарды тіркеген адамдарды атаңыз."),
    ("surname", "Какая фамилия у кандидата?", "Үміткердің тегі қандай?"),
    ("source-plus", "Перечислите источники списка кандидатов.", "Кандидаттар тізімі деректерінің көзін атаңыз."),
    ("noise", "Список выборов кандидатам воду округ.", "Кандидаттың тізімі мекеме сайлау атаңыз."),
]
GOOD = [
    ("personal-district", "Можете огласить список кандидатов в моем округе?", "Менің округімдегі кандидаттар тізімін бере аласыз ба?"),
    ("cue", "Пожалуйста, укажите полный список кандидатов.", "Осы округтегі барлық кандидаттарды атап беріңізші."),
    ("short", "Чьи фамилии есть в списке кандидатов?", "Кандидаттар тізімінде кімдер бар?"),
    ("speech", "Хочу, чтобы вы зачитали все фамилии кандидатов.", "Кандидаттардың аты-жөнін естісем деймін."),
    ("district-first", "По округу Север кто выдвинут?", "Солтүстік округінен кімдер ұсынылды?"),
    ("nominal", "Зарегистрированные кандидаты.", "Тіркелген кандидаттар."),
    ("plain", "Покажите мне всех кандидатов.", "Барлық үміткерлерді атаңызшы."),
    ("agree", "Можно список зарегистрированных кандидатов?", "Тіркелген үміткерлер тізімін бересіз бе?"),
]
if __name__ == "__main__":
    target = replay.HERE / "holdout-v2.csv"
    with tempfile.TemporaryDirectory(dir=replay.HERE) as temp, target.open("w") as out:
        get = replay.fixture(Path(temp))
        write = csv.writer(out)
        write.writerow(["lang","id","input","expect_roster","baseline","recommended-v2"])
        for i, lang in enumerate(replay.LANGS):
            for expected, cases in ((False, PAIRS), (True, GOOD)):
                hits = [[], []]
                for name, *prompts in cases:
                    outcomes = []
                    for m, variant in enumerate(("frozen", "recommended-v2")):
                        answer = get("demo",variant).answer(prompts[i], lang=lang, demo=True, tool="list_candidates")
                        if answer.campaign:
                            hits[m].append(name)
                        outcomes.append(answer.kind)
                    write.writerow([lang, name, prompts[i], expected, *outcomes])
                print(lang, expected, len(hits[0]), len(hits[1]), hits[1])
    print(hashlib.sha256(target.read_bytes()).hexdigest())
