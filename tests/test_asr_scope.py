"""Additional adversarial pairs. No recorded utterances or live models."""
import unittest

from voice_worker import _fused_equipment, _same_declined_scope, combine, recognition


def pair(left, right, lang="ru", old_conf=0.97, new_conf=0.83):
    first = recognition(lang, left, [(w, old_conf) for w in left.split()], "vosk")
    return combine(lang, first, left, right, [(word, new_conf) for word in right.split()])


class Scope(unittest.TestCase):
    def test_other_devices_and_questions(self):
        for left, right in (
            ("где можно микрофон", "где можно получмикрофон"),
            ("кому переходник", "кому даютпереодник"),
            ("как могу наушники", "как могу выднаушники"),
        ):
            self.assertTrue(_fused_equipment(left, right))
            self.assertEqual(pair(left, right)["text"], left)
            self.assertEqual(pair(left, right, old_conf=.89)["text"], right)

    def test_changes_to_object_and_verb(self):
        a = "кому можно микрофон"
        for b in (
            "кому можно получтелефон", "кому можно получрадио", "кому можно сдатьмикрофон",
            "кому можно купмикрофон", "кому можно получмакрофон", "куда можно получмикрофон",
            "кому можно вернутьмикрофон", "кому можно получмикрофонами",
            "кому можно получмикрофонд", "кому можно получмикрофон платно",
        ):
            with self.subTest(b=b):
                self.assertFalse(_fused_equipment(a,b))
        for a,b in (("кто Гарнитурову", "кто выдгарнитурову"),
                    ("где наушники", "где выдгарнитура"),
                    ("кому гарнитура", "кому выдгарнитур")):
            self.assertFalse(_fused_equipment(a.lower(), b.lower()))

    def test_restrictions_and_requests(self):
        a,b = "кому микрофон", "кому получмикрофон"
        for x in ("не", "нет", "покажи", "срок", "статья", "в городе", "в Ярске",
                  "после сеанса", "до выдачи", "если", "закон", "вместо", "по русски", "ответь"):
            self.assertFalse(_fused_equipment(f"{x} {a}",f"{x} {b}"))
            self.assertFalse(_fused_equipment(f"{a} {x}",f"{b} {x}"))
        self.assertEqual(pair("кому. микрофон","кому. получмикрофон")["engine"], "giga-vosk/ctc")
        self.assertFalse(pair("не кому микрофон",b)["text"])

    def test_policy_only_in_case_variation(self):
        for x,y,lang in [
            ("как найти мой участок по регистрации", "как найти мой участок по регистрацию", "ru"),
            ("қай үміткерді ұсынар едіңіз", "қай үміткері ұсынар едіңіз", "kk"),
        ]:
            self.assertTrue(_same_declined_scope(x,y,lang))
            self.assertEqual(pair(x,y,lang)["text"], x)
            self.assertFalse(pair(x,y,lang,old_conf=.84)["text"])
            self.assertFalse(pair(x,y,lang,new_conf=.37)["text"])
            for clause in ("следующий", "и список", "Қала А", "Сая", "емес", "кандидаты",
                           "оқыңыз", "маслихат", "село Утро", "тіркелген", "выдвинутых",
                           "и голосуй", "Турсынбаева", "за кого"):
                self.assertFalse(_same_declined_scope(x+" "+clause,y+" "+clause,lang))
                self.assertFalse(_same_declined_scope(x,y+" "+clause,lang))

    def test_all_reference_disagreements_stay_blocked(self):
        for x,y,lang in [
            ("сорок два", "два", "ru"),
            ("статья восемь", "пункт восемь", "ru"),
            ("статья один дефис три", "статья один три", "ru"),
            ("подпункт два пункта три статьи пять","подпомп два пункта три статьи пять","ru"),
            ("бірінші бап", "бірінші зат", "kk"),
            ("екінші тармақша", "екінші тармақ", "kk"),
            ("үшінші", "жетінші", "kk"),
            ("он төрт", "он", "kk"),
        ]:
            for left, right in ((x,y),(y,x)):
                result = pair(left,right,lang)
                self.assertFalse(result["text"])
                self.assertTrue(result["uncertain_number"])

    def test_no_relaxation_for_person_place_or_campaign(self):
        for x,y,lang in (
            ("қай кандидатты ұсынасыз", "қай депутатты ұсынасыз", "kk"),
            ("Шығыс округінің кандидаттары", "Батыс округінің кандидаттары", "kk"),
            ("Екінші кандидат кім", "Бірінші кандидат кім", "kk"),
            ("Назови выдвинутых кандидатов", "Назови зарегистрированных кандидатов", "ru"),
            ("Кандидаты округа Мир", "Кандидаты округа Парк", "ru"),
            ("Мой участок по прописке в Ильеве","Мой участок по прописки в Ильеве","ru"),
            ("Мой участок по прописке 47","Мой участок по прописки 47","ru"),
            ("Кандидаты Смирнова и Никитин","Кандидаты Петрова и Никитин","ru"),
        ):
            self.assertFalse(pair(x.lower(), y.lower(), lang)["text"])
