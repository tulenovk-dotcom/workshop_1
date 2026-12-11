"""Проверки правил напоминаний о продлении (app/renewal.py).

Ошибка здесь - либо надоедливые сообщения (номер блокируют за спам),
либо забытый клиент. Модуль чистый, тест запускается и на старом Python.
"""

import unittest
from datetime import date
from urllib.parse import unquote

from app import renewal

СЕГОДНЯ = date(2026, 12, 9)
ЧИСЛА = {"shows": 120, "opens": 14, "clicks": 5, "opens_usual": "3", "clicks_usual": "1"}


class КогдаПисать(unittest.TestCase):
    def test_первое_за_неделю(self):
        self.assertEqual(renewal.next_step("2026-12-16", [], False, СЕГОДНЯ), renewal.FIRST)

    def test_рано(self):
        self.assertIsNone(renewal.next_step("2026-12-17", [], False, СЕГОДНЯ))

    def test_повтор_через_три_дня(self):
        self.assertIsNone(renewal.next_step("2026-12-15", ["2026-12-07"], False, СЕГОДНЯ))
        self.assertEqual(
            renewal.next_step("2026-12-15", ["2026-12-06"], False, СЕГОДНЯ), renewal.REPEAT
        )

    def test_ответил_и_тишина(self):
        self.assertIsNone(renewal.next_step("2026-12-15", ["2026-12-01"], True, СЕГОДНЯ))
        self.assertIsNone(renewal.next_step("2026-12-15", [], True, СЕГОДНЯ))

    def test_не_больше_четырёх(self):
        sent = ["2026-11-27", "2026-11-30", "2026-12-03", "2026-12-06"]
        self.assertIsNone(renewal.next_step("2026-12-12", sent, False, СЕГОДНЯ))

    def test_после_конца_повторы_стихают(self):
        # Кончилось 5 дней назад, писали неделю назад - повторять поздно.
        self.assertIsNone(renewal.next_step("2026-12-04", ["2026-12-02"], False, СЕГОДНЯ))
        # Кончилось 2 дня назад - ещё можно.
        self.assertEqual(
            renewal.next_step("2026-12-07", ["2026-12-04"], False, СЕГОДНЯ), renewal.REPEAT
        )

    def test_первое_можно_и_после_конца(self):
        self.assertEqual(renewal.next_step("2026-12-01", [], False, СЕГОДНЯ), renewal.FIRST)

    def test_следующая_дата(self):
        self.assertEqual(
            renewal.next_date("2026-12-15", ["2026-12-08"], False, СЕГОДНЯ), date(2026, 12, 11)
        )
        self.assertIsNone(renewal.next_date("2026-12-15", ["2026-12-08"], True, СЕГОДНЯ))


class Тексты(unittest.TestCase):
    def test_первое_с_аналитикой_и_ценами(self):
        text = renewal.first_text("Сенім", "2026-12-15", ЧИСЛА, СЕГОДНЯ)
        self.assertIn("«Сенім»", text)
        self.assertIn("осталось 6 дней", text)
        self.assertIn("120", text)
        self.assertIn("обычно 3", text)
        self.assertIn("1 999 ₸", text)

    def test_нули_не_показываем(self):
        text = renewal.first_text("Сенім", "2026-12-15", {}, СЕГОДНЯ)
        self.assertNotIn("показов", text)
        self.assertIn("наверху каталога", text)

    def test_сравнение_только_если_лучше(self):
        text = renewal.first_text(
            "Сенім", "2026-12-15", dict(ЧИСЛА, clicks=1, clicks_usual="2"), СЕГОДНЯ
        )
        self.assertIn("1 раз родители нажали «Связаться», чтобы написать или позвонить вам.\n", text)

    def test_маленькую_разницу_не_пишем(self):
        # 13 против 10 и 8 против 6 - меньше чем в 1,5 раза, сравнения нет.
        text = renewal.first_text(
            "Сенім", "2026-12-15",
            dict(ЧИСЛА, opens=13, opens_usual="10", clicks=8, clicks_usual="6"), СЕГОДНЯ,
        )
        self.assertNotIn("обычно", text)
        self.assertIn("13 раз родители открыли", text)

    def test_большую_разницу_пишем(self):
        text = renewal.first_text(
            "Сенім", "2026-12-15", dict(ЧИСЛА, clicks=9, clicks_usual="6"), СЕГОДНЯ
        )
        self.assertIn("«Связаться», чтобы написать или позвонить вам. У карточек без продвижения обычно 6.", text)

    def test_повторы_разные(self):
        one = renewal.repeat_text("Сенім", "2026-12-15", ЧИСЛА, 1, СЕГОДНЯ)
        two = renewal.repeat_text("Сенім", "2026-12-15", ЧИСЛА, 2, СЕГОДНЯ)
        self.assertNotEqual(one.splitlines()[0], two.splitlines()[0])

    def test_ссылка(self):
        url = renewal.wa_url("8 707 828 19 11", "Привет\nмир")
        self.assertTrue(url.startswith("https://wa.me/77078281911?text="))
        self.assertEqual(unquote(url.split("text=")[1]), "Привет\nмир")
        self.assertEqual(renewal.wa_url("", "x"), "")


if __name__ == "__main__":
    unittest.main()
