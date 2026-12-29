"""Проверка подсчёта «Сводки»: люди, карточки, «Связаться», заявки, деньги.

Запуск из корня проекта (нужен Python 3.11, как и самому сайту):

    python3 -m unittest discover tests
"""

import sqlite3
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if sys.version_info >= (3, 10):
    from app import dashboard
    from app.timeutil import KZ_TIME

СЕГОДНЯ = date(2026, 12, 29)


def срок(код):
    return dashboard.period_days(код, СЕГОДНЯ)


@unittest.skipIf(sys.version_info < (3, 10), "код сайта требует Python 3.11")
class Сводка(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript("""
            CREATE TABLE visit_log (ip TEXT, created_at TEXT, path TEXT, is_bot INT);
            CREATE TABLE providers (id INTEGER, name TEXT, city TEXT);
            CREATE TABLE contact_clicks (created_at TEXT, is_bot INT, is_kz INT);
            CREATE TABLE applications (created_at TEXT);
            CREATE TABLE reviews (created_at TEXT);
            CREATE TABLE promo_payments (amount INT, paid_on TEXT);
            INSERT INTO providers VALUES (1, 'Первый', 'Астана'), (2, 'Второй', '');
        """)

    def время(self, назад, час=12):
        день = СЕГОДНЯ - timedelta(days=назад)
        момент = datetime(день.year, день.month, день.day, час, tzinfo=KZ_TIME)
        return момент.astimezone(timezone.utc).isoformat(timespec="seconds")

    def заход(self, ip, назад, path="/", bot=0, час=12):
        self.conn.execute("INSERT INTO visit_log VALUES (?, ?, ?, ?)",
                          (ip, self.время(назад, час), path, bot))

    def test_люди_считаются_по_одному_разу_без_роботов_и_других_стран(self):
        self.заход("kz1", 0)
        self.заход("kz1", 0, "/podbor")
        self.заход("kz1", 1)
        self.заход("kz2", 7)
        self.заход("kz3", 14)
        self.заход("nl", 0)
        self.заход("робот", 0, bot=1)
        итог = dashboard.people(self.conn, *срок("7"), СЕГОДНЯ, lambda ip: ip.startswith("kz"))
        self.assertEqual((итог["total"], итог["before"], итог["helper"]), (1, 1, 1))
        self.assertEqual([д["people"] for д in итог["series"]], [0, 0, 0, 0, 0, 1, 1])

    def test_каждый_срок_считает_своё(self):
        for назад in (0, 1, 2, 10, 29):
            self.заход(f"ip{назад}", назад)
        ответ = {
            код: (итог["total"], итог["before"]) for код, _ in dashboard.PERIODS
            for итог in [dashboard.people(self.conn, *срок(код), СЕГОДНЯ)]
        }
        self.assertEqual(ответ, {"today": (1, 1), "yesterday": (1, 1),
                                 "7": (3, 1), "30": (5, None)})

    def test_один_день_показан_по_часам(self):
        self.заход("a", 0, час=9)
        self.заход("a", 0, "/podbor", час=9)
        self.заход("b", 0, час=9)
        self.заход("b", 0, час=20)
        итог = dashboard.people(self.conn, *срок("today"), СЕГОДНЯ)
        часы = {ч["hour"]: ч["people"] for ч in итог["series"] if ч["people"]}
        self.assertEqual((len(итог["series"]), часы, итог["total"]), (24, {9: 2, 20: 1}, 2))

    def test_свои_даты(self):
        def даты(с, по):
            return dashboard.custom_days(с, по, СЕГОДНЯ)
        self.assertEqual(даты("2026-12-20", "2026-12-22"),
                         (date(2026, 12, 20), date(2026, 12, 22)))
        for с, по in (("2026-12-22", "2026-12-20"), ("2026-11-29", "2026-12-20"),
                      ("2026-12-20", "2026-12-30"), ("", "2026-12-20"), ("мусор", "x")):
            self.assertIsNone(даты(с, по), (с, по))

    def test_вечер_относится_к_своему_дню_по_казахстану(self):
        self.заход("a", 1, час=23)
        self.заход("b", 0, час=1)
        итог = dashboard.people(self.conn, *срок("today"), СЕГОДНЯ)
        self.assertEqual((итог["total"], итог["before"]), (1, 1))

    def test_карточки_стоят_по_числу_людей_и_оба_языка_вместе(self):
        for _ in range(5):
            self.заход("a", 0, "/providers/1")
        self.заход("a", 0, "/kk/providers/2")
        self.заход("b", 0, "/providers/2")
        self.заход("b", 0, "/providers/99")
        self.заход("b", 0, "/kk/dlya-specialistov/sent")
        итог = dashboard.people(self.conn, *срок("7"), СЕГОДНЯ)
        self.assertEqual([(к["id"], к["people"]) for к in итог["top"]], [(2, 2), (1, 1)])
        self.assertEqual((итог["cards"], итог["specialists"]), (2, 1))

    def нажатие(self, назад, kz, bot=0):
        self.conn.execute("INSERT INTO contact_clicks VALUES (?, ?, ?)",
                          (self.время(назад), bot, kz))

    def test_связаться_не_берёт_старые_непроверенные_нажатия(self):
        self.нажатие(3, None)
        self.нажатие(2, 1)
        self.нажатие(1, 0)
        self.нажатие(1, 1, bot=1)
        итог = dashboard.contacts(self.conn, *срок("7"))
        self.assertEqual(итог["count"], 1)
        self.assertEqual(итог["since"], СЕГОДНЯ - timedelta(days=2))
        self.assertIsNone(итог["before"])

    def test_связаться_сравнивается_когда_накопились_две_недели(self):
        for назад in (20, 8, 7, 1):
            self.нажатие(назад, 1)
        итог = dashboard.contacts(self.conn, *срок("7"))
        self.assertEqual((итог["count"], итог["since"], итог["before"]), (1, None, 2))

    def test_до_начала_честного_счёта_прочерк_а_не_ноль(self):
        self.нажатие(3, None)
        self.нажатие(0, 1)
        self.assertIsNone(dashboard.contacts(self.conn, *срок("yesterday"))["count"])

    def test_без_нажатий_ноль(self):
        self.assertEqual(dashboard.contacts(self.conn, *срок("7")),
                         {"count": 0, "since": None, "before": None})

    def test_заявки_и_деньги(self):
        for назад in (0, 6, 7, 13, 14):
            self.conn.execute("INSERT INTO applications VALUES (?)", (self.время(назад),))
        self.assertEqual(dashboard.applications(self.conn, *срок("7")), {"count": 2, "before": 2})
        self.conn.executemany("INSERT INTO promo_payments VALUES (?, ?)",
                              [(1999, "2026-12-31"), (9999, "2027-01-02")])
        self.assertEqual(
            dashboard.money(self.conn, date(2026, 12, 31), date(2027, 1, 1), date(2027, 1, 5)),
            {"count": 1999, "month": 9999})


if __name__ == "__main__":
    unittest.main()
