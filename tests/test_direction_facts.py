"""Короткие ответы на страницах логопедов: числа из карточек."""

import unittest

from app.direction_facts import early_count, lesson_prices
from app.reference import DIRECTION_PAGES


def место(цена=None, с=None, до=None, оплата="paid"):
    return {"price_from": цена, "pricing": оплата, "age_from": с, "age_to": до}


class Цены(unittest.TestCase):
    def test_одна_странная_цена_не_сдвигает_обычную(self):
        места = [место(ц) for ц in (3500, 5000, 6000, 7000, 110000)]
        self.assertEqual(lesson_prices(места), {"low": 3500, "usual": 6000})

    def test_мало_цен_молчим(self):
        self.assertIsNone(lesson_prices([место(5000), место(6000), место()]))

    def test_бесплатные_не_считаем(self):
        места = [место(5000), место(6000), место(1, оплата="free")]
        self.assertIsNone(lesson_prices(места))


class Возраст(unittest.TestCase):
    def test_считаем_только_указанный_возраст(self):
        места = [
            место(с=1, до=14), место(с=2), место(с=3, до=9),
            место(до=14), место(), место(с=0, до=1),
        ]
        self.assertEqual(early_count(места), 2)


class Заголовки(unittest.TestCase):
    def test_короткий_заголовок_только_у_логопедов(self):
        self.assertEqual(
            [s for s, p in DIRECTION_PAGES.items() if p.get("short_title")],
            ["logoped"],
        )


if __name__ == "__main__":
    unittest.main()
