"""Повтор заявки: ищем карточку с тем же номером."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.duplicates import cards_with_phone, digits


def card(card_id, phone="", whatsapp=""):
    return {"id": card_id, "phone": phone, "whatsapp": whatsapp}


class DigitsTest(unittest.TestCase):
    def test_any_spelling_is_the_same_number(self):
        for value in ("+7 702 230 15 13", "8 (702) 230-15-13", "87022301513",
                      "77022301513", "702 230 15 13", "7022301513"):
            with self.subTest(value=value):
                self.assertEqual(digits(value), "7022301513")

    def test_incomplete_number_is_not_a_number(self):
        for value in ("", None, "702", "702 230 15 1", "702 230 15 13 44"):
            with self.subTest(value=value):
                self.assertEqual(digits(value), "")


class CardsWithPhoneTest(unittest.TestCase):
    CARDS = [
        card(7, "+7 702 230 15 13", "+7 702 230 15 13"),
        card(8, "8 701 000 00 01", "https://wa.me/77020000002"),
        card(9),
        card(10, "уточняется", None),
    ]

    def found(self, *numbers):
        return [row["id"] for row in cards_with_phone(self.CARDS, *numbers)]

    def test_phone_matches(self):
        self.assertEqual(self.found("7022301513", ""), [7])

    def test_whatsapp_matches_phone_and_back(self):
        self.assertEqual(self.found("", "701 000 00 01"), [8])
        self.assertEqual(self.found("702 000 00 02"), [8])

    def test_each_card_once(self):
        self.assertEqual(self.found("7022301513", "7022301513"), [7])

    def test_cards_without_number_never_match(self):
        self.assertEqual(self.found("", ""), [])
        self.assertEqual(self.found("702", None), [])

    def test_other_number_is_not_a_repeat(self):
        self.assertEqual(self.found("7779999999"), [])


if __name__ == "__main__":
    unittest.main()
