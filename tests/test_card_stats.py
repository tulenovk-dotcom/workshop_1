"""Проверка личной страницы статистики карточки (app/card_stats.py).

Схема берётся из `app/database.py`, запросы - настоящие из модуля, так что
проверяется тот же SQL, что работает на сайте. Модуль написан так, чтобы
импортироваться и на старом Python.

Запуск из корня проекта:

    python3 -m unittest discover tests
"""

import ast
import sqlite3
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(КОРЕНЬ))

from app import card_stats  # noqa: E402
from app.timeutil import KZ_TIME  # noqa: E402


def _схема():
    дерево = ast.parse((КОРЕНЬ / "app" / "database.py").read_text())
    for узел in дерево.body:
        if isinstance(узел, ast.Assign) and getattr(узел.targets[0], "id", "") == "SCHEMA":
            return ast.literal_eval(узел.value)
    raise AssertionError("в database.py нет SCHEMA")


def _база():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(_схема())
    for pid in (1, 2):
        conn.execute(
            "INSERT INTO providers (id, provider_type, name, city, created_at)"
            " VALUES (?, 'center', ?, 'Алматы', '2026-11-01T00:00:00+00:00')",
            (pid, f"Центр {pid}"),
        )
    return conn


class Ссылка(unittest.TestCase):
    def test_создаётся_и_находится(self):
        conn = _база()
        self.assertEqual(card_stats.link_token(conn, 1), "")
        код = card_stats.create_link(conn, 1, "2026-12-20T00:00:00+00:00")
        self.assertGreaterEqual(len(код), 32)
        self.assertEqual(card_stats.provider_id_by_token(conn, код), 1)
        self.assertEqual(card_stats.link_token(conn, 1), код)

    def test_смена_ссылки_закрывает_старую(self):
        conn = _база()
        старый = card_stats.create_link(conn, 1, "t")
        новый = card_stats.create_link(conn, 1, "t")
        self.assertNotEqual(старый, новый)
        self.assertIsNone(card_stats.provider_id_by_token(conn, старый))
        self.assertEqual(card_stats.provider_id_by_token(conn, новый), 1)

    def test_мусор_не_открывает(self):
        conn = _база()
        card_stats.create_link(conn, 1, "t")
        for плохой in ("", "x", "' OR 1=1 --", "a" * 200):
            self.assertIsNone(card_stats.provider_id_by_token(conn, плохой))

    def test_удаление_карточки_удаляет_ссылку(self):
        conn = _база()
        код = card_stats.create_link(conn, 1, "t")
        conn.execute("DELETE FROM providers WHERE id = 1")
        self.assertIsNone(card_stats.provider_id_by_token(conn, код))


class Числа(unittest.TestCase):
    def setUp(self):
        self.conn = _база()
        self.now = datetime(2026, 12, 20, 12, 0, tzinfo=KZ_TIME)
        сейчас = self.now.astimezone(timezone.utc)
        недавно = (сейчас - timedelta(days=2)).isoformat(timespec="seconds")
        давно = (сейчас - timedelta(days=20)).isoformat(timespec="seconds")
        for путь, когда, робот in (
            ("/providers/1", недавно, 0),
            ("/kk/providers/1", недавно, 0),
            ("/providers/1", давно, 0),
            ("/providers/1", недавно, 1),
            ("/providers/2", недавно, 0),
            ("/providers/12", недавно, 0),
        ):
            self.conn.execute(
                "INSERT INTO visit_log (ip, created_at, path, is_bot)"
                " VALUES ('1.1.1.1', ?, ?, ?)",
                (когда, путь, робот),
            )
        for вид, когда, робот, pid in (
            ("whatsapp", недавно, 0, 1),
            ("whatsapp", давно, 0, 1),
            ("phone", недавно, 0, 1),
            ("phone", недавно, 1, 1),
            ("website", недавно, 0, 2),
        ):
            self.conn.execute(
                "INSERT INTO contact_clicks (provider_id, kind, created_at, is_bot)"
                " VALUES (?, ?, ?, ?)",
                (pid, вид, когда, робот),
            )
        for день, показы, pid in (("2026-12-19", 10, 1), ("2026-11-30", 5, 1), ("2026-12-19", 99, 2)):
            self.conn.execute(
                "INSERT INTO promo_views (day, provider_id, views) VALUES (?, ?, ?)",
                (день, pid, показы),
            )

    def test_семь_дней(self):
        начало = card_stats.period_start(7, self.now)
        self.assertEqual(card_stats.card_opens(self.conn, 1, начало), 2)
        нажатия = card_stats.clicks_by_kind(self.conn, 1, начало)
        self.assertEqual(нажатия, {"whatsapp": 1, "phone": 1, "instagram": 0, "website": 0})
        self.assertEqual(card_stats.promo_shows(self.conn, 1, начало), 10)

    def test_тридцать_дней(self):
        начало = card_stats.period_start(30, self.now)
        self.assertEqual(card_stats.card_opens(self.conn, 1, начало), 3)
        self.assertEqual(card_stats.clicks_by_kind(self.conn, 1, начало)["whatsapp"], 2)
        self.assertEqual(card_stats.promo_shows(self.conn, 1, начало), 15)


class Подписи(unittest.TestCase):
    def test_срок(self):
        today = date(2026, 12, 20)
        self.assertEqual(card_stats.promo_state("2027-01-14", today)["left"], 25)
        self.assertEqual(card_stats.promo_state("2026-12-20", today)["status"], "active")
        self.assertEqual(card_stats.promo_state("2026-12-19", today)["status"], "ended")
        self.assertEqual(card_stats.promo_state("", today)["status"], "none")

    def test_остаток_текстом(self):
        self.assertEqual(card_stats.left_text(25, "ru"), "Осталось 25 дней")
        self.assertEqual(card_stats.left_text(1, "ru"), "Осталось 1 день")
        self.assertEqual(card_stats.left_text(3, "kk"), "3 күн қалды")
        self.assertEqual(card_stats.left_text(0, "ru"), "Сегодня последний день")

    def test_срок_из_адреса(self):
        self.assertEqual(card_stats.clean_days("7"), 7)
        self.assertEqual(card_stats.clean_days("30"), 30)
        self.assertEqual(card_stats.clean_days("365"), 30)
        self.assertEqual(card_stats.clean_days("abc"), 30)

    def test_сравнение_от_полутора_раз(self):
        self.assertTrue(card_stats.worth_comparing(15, 10))
        self.assertFalse(card_stats.worth_comparing(14, 10))
        self.assertFalse(card_stats.worth_comparing(5, 0))


class ПодборКода(unittest.TestCase):
    def test_после_десяти_промахов_отказ(self):
        from app.ratelimit import RateLimiter
        часы = [0.0]
        лимит = RateLimiter(10, 600, clock=lambda: часы[0])
        for _ in range(10):
            self.assertFalse(лимит.blocked("1.2.3.4"))
            лимит.allow("1.2.3.4")
        self.assertTrue(лимит.blocked("1.2.3.4"))
        self.assertFalse(лимит.blocked("5.6.7.8"))
        часы[0] = 601.0
        self.assertFalse(лимит.blocked("1.2.3.4"))


if __name__ == "__main__":
    unittest.main()
