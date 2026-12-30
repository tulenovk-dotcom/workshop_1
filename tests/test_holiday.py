"""Новогоднее оформление включается и выключается само, по дням Казахстана."""

import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.holiday import new_year_on  # noqa: E402


def utc(*parts):
    return datetime(*parts, tzinfo=timezone.utc)


class НовогоднееОформление(unittest.TestCase):
    def test_стоит_в_праздники(self):
        self.assertTrue(new_year_on(utc(2026, 12, 31, 12)))
        self.assertTrue(new_year_on(utc(2027, 1, 1, 0)))

    def test_последний_вечер_5_января(self):
        """23:59 по Казахстану - это 18:59 по Гринвичу."""
        self.assertTrue(new_year_on(utc(2027, 1, 5, 18, 59)))

    def test_с_полуночи_6_января_обычный_вид(self):
        self.assertFalse(new_year_on(utc(2027, 1, 5, 19, 0)))

    def test_до_срока_обычный_вид(self):
        self.assertFalse(new_year_on(utc(2026, 12, 29, 12)))


if __name__ == "__main__":
    unittest.main()
