"""Проверки сроков размещения рекламы (app/ads.py).

От этих правил зависит, висит баннер на сайте или нет: оплаченный срок
кончился - место пустеет само. Ошибка здесь видна не сразу, поэтому
каждое правило проверяется отдельно. Модуль чистый, базы и приложения ему
не нужно, и тест запускается и на старом Python.
"""

import unittest
from datetime import date

from app import ads

СЕГОДНЯ = date(2026, 12, 6)


class СрокПоУмолчанию(unittest.TestCase):
    def test_месяц_от_дня_размещения(self):
        self.assertEqual(
            ads.default_term("2026-12-06"), ("2026-12-06", "2027-01-06")
        )

    def test_принимает_запись_через_точки(self):
        """В форме админа дата пишется по-нашему, 06.12.2026."""
        self.assertEqual(
            ads.default_term("06.12.2026"), ("2026-12-06", "2027-01-06")
        )

    def test_короткий_месяц_берёт_последнее_число(self):
        """31 января плюс месяц - 28 февраля, а не 3 марта."""
        self.assertEqual(
            ads.default_term("2027-01-31"), ("2027-01-31", "2027-02-28")
        )


class ВиденЛиБаннер(unittest.TestCase):
    def test_срок_идёт(self):
        self.assertTrue(ads.is_active("2027-01-06", СЕГОДНЯ))

    def test_последний_день_входит_в_срок(self):
        """«Оплачено до 06.12» значит, что шестого баннер ещё виден."""
        self.assertTrue(ads.is_active("2026-12-06", СЕГОДНЯ))

    def test_срок_кончился(self):
        self.assertFalse(ads.is_active("2026-12-05", СЕГОДНЯ))

    def test_без_срока_баннера_нет(self):
        self.assertFalse(ads.is_active("", СЕГОДНЯ))
        self.assertFalse(ads.is_active("не дата", СЕГОДНЯ))


class Продление(unittest.TestCase):
    def test_идущий_срок_не_пропадает(self):
        """Продлили за неделю до конца - неделя не сгорает."""
        self.assertEqual(ads.extended("2026-12-13", today=СЕГОДНЯ), "2027-01-13")

    def test_кончившийся_срок_считается_от_сегодня(self):
        self.assertEqual(ads.extended("2026-11-20", today=СЕГОДНЯ), "2027-01-06")

    def test_без_срока_считается_от_сегодня(self):
        self.assertEqual(ads.extended("", today=СЕГОДНЯ), "2027-01-06")


class ПораНаписать(unittest.TestCase):
    def test_за_неделю_до_конца(self):
        self.assertTrue(ads.needs_message("2026-12-10", "", СЕГОДНЯ))

    def test_задолго_до_конца_не_пора(self):
        self.assertFalse(ads.needs_message("2027-01-06", "", СЕГОДНЯ))

    def test_уже_написали_про_этот_срок(self):
        self.assertFalse(ads.needs_message("2026-12-10", "2026-12-10", СЕГОДНЯ))

    def test_после_продления_напоминание_возвращается(self):
        """Отметка хранит прежний срок и к новому уже не подходит."""
        self.assertTrue(ads.needs_message("2026-12-12", "2026-12-10", СЕГОДНЯ))

    def test_давно_кончившийся_уже_не_напоминает(self):
        self.assertFalse(ads.needs_message("2026-10-01", "", СЕГОДНЯ))


class ИмяБаннера(unittest.TestCase):
    def test_известный_ключ(self):
        self.assertEqual(ads.ad_name("hometutors"), "Home Tutors")

    def test_незнакомый_ключ_остаётся_собой(self):
        self.assertEqual(ads.ad_name("новый"), "новый")


if __name__ == "__main__":
    unittest.main()
