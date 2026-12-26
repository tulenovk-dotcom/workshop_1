"""Проверки полосы «Успейте до 31 января» в анкете (app/reference.py)."""

import unittest
from datetime import date

from app.reference import promo_price_ends_soon


class ПолосаСоСроком(unittest.TestCase):
    def test_последний_день_ещё_видна(self):
        self.assertTrue(promo_price_ends_soon(date(2026, 12, 26)))
        self.assertTrue(promo_price_ends_soon(date(2027, 1, 31)))

    def test_с_первого_февраля_исчезает(self):
        self.assertFalse(promo_price_ends_soon(date(2027, 2, 1)))


if __name__ == "__main__":
    unittest.main()
