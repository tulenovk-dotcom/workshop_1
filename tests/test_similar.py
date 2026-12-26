"""Блок «Ещё места в этом городе»: кто в него попадает и в каком порядке."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import similar  # noqa: E402

TODAY = "2026-12-26"


def place(number, kind="center", promo_until="", is_test=0, ages=(None, None)):
    return {"id": number, "provider_type": kind, "promo_until": promo_until,
            "is_test": is_test, "age_from": ages[0], "age_to": ages[1]}


def methods(**by_id):
    return {int(key[1:]): [{"code": code} for code in codes.split()]
            for key, codes in by_id.items()}


def ids(rows):
    return [row["id"] for row in rows]


class PickTest(unittest.TestCase):
    def test_more_common_methods_go_first(self):
        found = similar.pick(
            place(1), [place(1), place(2), place(3), place(4)],
            methods(p1="aba speech", p2="", p3="aba", p4="aba speech"), TODAY)
        self.assertEqual(ids(found), [4, 3, 2])

    def test_same_kind_wins_when_methods_equal(self):
        found = similar.pick(
            place(1), [place(2, "specialist"), place(3)], {}, TODAY)
        self.assertEqual(ids(found), [3, 2])

    def test_catalog_order_kept_and_limited(self):
        found = similar.pick(place(1), [place(n) for n in (9, 5, 7, 2)], {}, TODAY)
        self.assertEqual(ids(found), [9, 5, 7])

    def test_nothing_under_paid_card(self):
        self.assertEqual(
            similar.pick(place(1, promo_until=TODAY), [place(2)], {}, TODAY), [])

    def test_shown_again_when_promo_ended(self):
        found = similar.pick(place(1, promo_until="2026-12-25"), [place(2)], {}, TODAY)
        self.assertEqual(ids(found), [2])

    def test_test_records_hidden_under_real_card(self):
        rows = [place(2, is_test=1), place(3)]
        self.assertEqual(ids(similar.pick(place(1), rows, {}, TODAY)), [3])
        self.assertEqual(ids(similar.pick(place(1, is_test=1), rows, {}, TODAY)), [2, 3])


class AgeRangeTest(unittest.TestCase):
    def test_empty_bounds_are_open(self):
        self.assertEqual(similar.age_range(place(1)), (0, 200))
        self.assertEqual(similar.age_range(place(1, ages=(0, 7))), (0, 7))


if __name__ == "__main__":
    unittest.main()
