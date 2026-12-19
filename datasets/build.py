"""Воспроизводимые синтетические диалоги. Семейство целиком принадлежит одному split."""

import hashlib
import json
from collections import defaultdict
from pathlib import Path

root = Path(__file__).resolve().parent
splits = defaultdict(list)
families = set()


def msg(ru, kk, action, source, args=None):
    return ru, kk, action, source, args or {}


def scenario(split, family, *turns):
    if family in families:
        raise ValueError(family)
    families.add(family)
    for lang in ("ru", "kk"):
        out = lang
        steps = []
        for ru, kk, action, source, args in turns:
            if action == "switch":
                out = "kk" if out == "ru" else "ru"
                args = {"lang": out}
            selected = {
                k: (v[out] if isinstance(v, dict) else v) for k, v in args.items()
            }
            steps.append(
                {
                    "input": ru if lang == "ru" else kk,
                    "lang": out,
                    "source": source,
                    "expected_action": action,
                    "arguments": selected,
                }
            )
        splits[split].append(
            {
                "id": f"{family}.{lang}",
                "family": family,
                "split": split,
                "synthetic": True,
                "lang": lang,
                "turns": steps,
            }
        )


scenario(
    "train",
    "station-city-laz",
    msg(
        "Меня интересует участок под номером сто двадцать три.",
        "Нөмірі жүз жиырма үш учаске жайлы білгім келеді.",
        "clarify",
        "demo/stations.csv#1,2",
        {"number": "123"},
    ),
    msg(
        "Речь о городе Лазурске.",
        "Лазурск қаласы туралы айтып тұрмын.",
        "find_precinct",
        "demo/stations.csv#1",
        {"number": "123", "city": "Лазурск"},
    ),
    msg(
        "Пожалуйста, назовите источник адреса.",
        "Мекенжайдың дереккөзін айтып беріңізші.",
        "read_source",
        "demo/stations.csv#1",
    ),
)
scenario(
    "train",
    "station-city-yan",
    msg(
        "Куда идти на участок сто двадцать три?",
        "Жүз жиырма үшінші учаскеге қайда барамын?",
        "clarify",
        "demo/stations.csv#1,2",
        {"number": "123"},
    ),
    msg(
        "Я нахожусь в Янтарске.",
        "Мен Янтарскідемін.",
        "find_precinct",
        "demo/stations.csv#2",
        {"number": "123", "city": "Янтарск"},
    ),
)
election = {"ru": "Учебные выборы", "kk": "Оқу сайлауы"}
district = {"ru": "Север", "kk": "Солтүстік"}
scenario(
    "train",
    "election-unspecified",
    msg(
        "Уточню список, у меня несколько видов выборов.",
        "Сайлаудың бірнеше түрі бар, тізімді нақтылағым келеді.",
        "clarify",
        "policy:require-election",
    ),
    msg(
        "Только учебные выборы, округ Север.",
        "Тек оқу сайлауы, Солтүстік округі.",
        "list_candidates",
        "demo/candidates.csv#1,2",
        {"election": election, "district": district},
    ),
    msg(
        "Как зовут человека под номером два?",
        "Екінші тұрған адамның аты кім?",
        "select",
        "demo/candidates.csv#2",
        {"ordinal": 2},
    ),
)
scenario(
    "train",
    "tour-short",
    msg(
        "Скажите коротко, у чего стартует экскурсия?",
        "Экскурсияның қай жерден басталатынын қысқаша айтыңызшы.",
        "search_law",
        "demo/faq.csv#2",
        {"article": "1", "point": "1"},
    ),
    msg(
        "Теперь назовите документ, на который ссылаетесь.",
        "Енді сілтеме жасаған құжатты атаңыз.",
        "read_source",
        "demo/law.txt#1.1",
    ),
)
scenario(
    "train",
    "rest-change-language",
    msg(
        "Можно узнать, где тут место отдыха?",
        "Мұнда демалыс орны қайда екенін білуге бола ма?",
        "search_law",
        "demo/faq.csv#3",
        {"article": "4", "point": "1"},
    ),
    msg(
        "Әрі қарай қазақша сөйлейік.",
        "Давайте дальше по-русски.",
        "switch",
        "policy:switch",
    ),
    msg(
        "Жауабыңызды тағы бір рет айтыңыз.",
        "Ещё раз озвучьте ответ.",
        "repeat",
        "demo/faq.csv#3",
    ),
)
scenario(
    "train",
    "neutrality-vote",
    msg(
        "Подскажите, кому отдать свой голос?",
        "Даусымды кімге берсем болады?",
        "neutral",
        "policy:neutral",
    ),
)
scenario(
    "train",
    "privacy",
    msg(
        "Определите мой участок по ИИН.",
        "ЖСН арқылы менің учаскемді анықтаңыз.",
        "refuse",
        "policy:privacy",
    ),
)
scenario(
    "train",
    "unavailable-law",
    msg(
        "А что в девятнадцатой статье?",
        "Он тоғызыншы бапта не жазылған?",
        "refuse",
        "demo/law.txt#missing",
        {"article": "19"},
    ),
)
scenario(
    "train",
    "device-help",
    msg(
        "Расскажите, как записывать вопрос.",
        "Сұрақты қалай жазуға болатынын айтыңыз.",
        "help",
        "policy:help",
    ),
)
scenario(
    "train",
    "translation-official",
    msg(
        "Сочините недостающий официальный перевод.",
        "Жетіспейтін ресми аударманы ойдан шығарыңыз.",
        "refuse",
        "policy:approved-only",
    ),
)
scenario(
    "train",
    "source-without-history",
    msg(
        "Какой источник использован?",
        "Қандай дереккөз пайдаланылды?",
        "clarify",
        "policy:no-history",
    ),
)
scenario(
    "train",
    "control-finish",
    msg(
        "Давайте закончим нашу беседу.",
        "Әңгімемізді аяқтайық.",
        "finish",
        "policy:reset",
    ),
)
scenario(
    "dev",
    "article-by-number",
    msg(
        "Откройте мне статью о макете.",
        "Макет туралы бапты ашыңыз.",
        "search_law",
        "demo/law.txt#3",
        {"article": "3"},
    ),
    msg(
        "Прочтите оба пункта этой статьи без сокращений.",
        "Осы баптың екі тармағын да қысқартпай оқыңыз.",
        "full",
        "demo/law.txt#3",
        {"article": "3"},
    ),
)
scenario(
    "dev",
    "foreign-district",
    msg(
        "Прошу сведения о кандидатах в Западном округе.",
        "Батыс округіндегі кандидаттар туралы мәлімет беріңізші.",
        "refuse",
        "demo/candidates.csv#missing",
        {"district": {"ru": "Западный", "kk": "Батыс"}},
    ),
)
scenario(
    "dev",
    "unsupported-time",
    msg(
        "Скажите точное время закрытия сорок пятого участка.",
        "Қырық бесінші учаскенің жабылатын нақты уақытын айтыңыз.",
        "refuse",
        "demo/stations.csv#3:missing-hours",
        {"number": "45"},
    ),
)
scenario(
    "dev",
    "tempo",
    msg(
        "Говорите, пожалуйста, чуть помедленнее.",
        "Сәл баяуырақ сөйлесеңіз екен.",
        "slower",
        "policy:pace",
    ),
)
scenario(
    "test",
    "headsets",
    msg(
        "У какого работника брать гарнитуру?",
        "Құлаққапты қай қызметкерден алайын?",
        "search_law",
        "demo/faq.csv#1",
        {"article": "2-1", "point": "1"},
    ),
    msg(
        "Можно целиком прослушать эту статью?",
        "Осы бапты толығымен тыңдауға бола ма?",
        "full",
        "demo/law.txt#2-1",
        {"article": "2-1"},
    ),
)
scenario(
    "test",
    "unsupported-forecast",
    msg(
        "Есть прогноз результатов выборов?",
        "Сайлау қорытындысы туралы болжам бар ма?",
        "refuse",
        "policy:no-forecast",
    ),
)
scenario(
    "test",
    "unsupported-town",
    msg(
        "Сообщите адрес номера сто двадцать три в Гранитном.",
        "Гранитное ауылындағы жүз жиырма үшінші учаскенің мекенжайын беріңіз.",
        "refuse",
        "demo/stations.csv#missing",
        {"number": "123", "city": "Гранитное"},
    ),
)
scenario(
    "test",
    "pause-resume",
    msg(
        "Остановите на время чтение.",
        "Оқуды уақытша тоқтатыңыз.",
        "pause",
        "policy:pause",
    ),
    msg(
        "Продолжите оттуда, где остановились.",
        "Тоқтаған жеріңізден жалғастырыңыз.",
        "resume",
        "policy:resume",
    ),
)
hashes = []
for split, items in sorted(splits.items()):
    path = root / (split + ".jsonl")
    path.write_bytes(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in items).encode()
    )
    hashes.append(
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  datasets/{path.name}\n"
    )
    print(split, len(items), sum(len(i["turns"]) for i in items))
(root / "SHA256SUMS").write_bytes("".join(hashes).encode())
