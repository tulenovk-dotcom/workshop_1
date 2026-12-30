"""Проверка защиты номеров (app/guard.py) и распознавания обхода каталога
через много адресов (find_wave, hide_wave, restore_wave в crud.py).

    python3 -m unittest discover tests
"""

import re
import sqlite3
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(КОРЕНЬ))

from app.guard import KEY_SECONDS, Surge, key_is_good, make_key  # noqa: E402

try:
    from app import crud
except TypeError:  # старый Python: запись типов в других модулях
    crud = None


class Ключ(unittest.TestCase):
    def test_свой_ключ_подходит_только_своей_карточке(self):
        ключ = make_key("тайна", 5, now=1000)
        self.assertTrue(key_is_good("тайна", 5, ключ, now=1010))
        self.assertFalse(key_is_good("тайна", 6, ключ, now=1010))
        self.assertFalse(key_is_good("другая", 5, ключ, now=1010))

    def test_просроченный_и_чужой_текст(self):
        ключ = make_key("тайна", 5, now=1000)
        self.assertTrue(key_is_good("тайна", 5, ключ, now=1000 + KEY_SECONDS))
        self.assertFalse(key_is_good("тайна", 5, ключ, now=1001 + KEY_SECONDS))
        for мусор in ("", None, "1000", "1000.", ".", "абв.где", "²." + "0" * 24, "9" * 50 + ".a", "1000.ы"):
            self.assertFalse(key_is_good("тайна", 5, мусор, now=1010), мусор)


class Наплыв(unittest.TestCase):
    def setUp(self):
        self.время = 0
        self.наплыв = Surge(addresses=3, window=600, hold=1800, clock=lambda: self.время)

    def test_один_человек_наплыва_не_делает(self):
        for _ in range(50):
            self.assertFalse(self.наплыв.hit("а"))
        self.assertFalse(self.наплыв.active())

    def test_редкие_нажатия_не_наплыв(self):
        for адрес in "абвгдежз":
            self.время += 301
            self.assertFalse(self.наплыв.hit(адрес))

    def test_начало_сообщается_один_раз_и_проходит_само(self):
        self.assertEqual([self.наплыв.hit(а) for а in "абвг"], [False, False, True, False])
        self.assertTrue(self.наплыв.active())
        self.время += 1801
        self.assertFalse(self.наплыв.active())


@unittest.skipIf(crud is None, "нужен Python 3.10 или новее")
class Обход(unittest.TestCase):
    ДЕНЬ = date(2026, 12, 30)

    def setUp(self):
        self.база = sqlite3.connect(":memory:")
        self.база.row_factory = sqlite3.Row
        self.база.executescript(
            "CREATE TABLE visit_log (id INTEGER PRIMARY KEY, ip, user_agent, created_at,"
            " path, source DEFAULT 'direct', is_kz DEFAULT 1, is_bot DEFAULT 0);"
            "CREATE TABLE contact_clicks (id INTEGER PRIMARY KEY, provider_id, created_at,"
            " is_bot DEFAULT 0);"
            "CREATE TABLE visit_days (day TEXT PRIMARY KEY, views INTEGER);"
            "INSERT INTO visit_days VALUES ('2026-12-30', 100);"
        )
        self.начало = datetime(2026, 12, 30, 12, 10, tzinfo=timezone.utc)

    def зашёл(self, адрес, путь, минута, источник="direct", подпись="chrome"):
        self.база.execute(
            "INSERT INTO visit_log (ip, user_agent, created_at, path, source)"
            " VALUES (?, ?, ?, ?, ?)",
            (адрес, подпись, self.время(минута), путь, источник),
        )

    def время(self, минута):
        return (self.начало + timedelta(minutes=минута)).isoformat(timespec="seconds")

    def нажал(self, карточка, минута):
        self.база.execute(
            "INSERT INTO contact_clicks (provider_id, created_at) VALUES (?, ?)",
            (карточка, self.время(минута)),
        )

    def обход(self, сколько=20):
        for n in range(сколько):
            self.зашёл(f"10.0.0.{n}", f"/providers/{n + 1}", n / 4)
            self.нажал(n + 1, n / 4 + 0.1)

    def люди(self):
        return {r["ip"] for r in self.база.execute("SELECT ip FROM visit_log WHERE is_bot = 0")}

    def test_обход_находится_а_люди_остаются(self):
        self.обход()
        self.зашёл("1.1.1.1", "/", 1)
        self.зашёл("1.1.1.1", "/providers/50", 2, "internal")
        self.нажал(50, 3)
        self.зашёл("2.2.2.2", "/providers/51", 2, "threads")
        # Тот же адрес, что у программы, но другой браузер и пришёл с главной.
        self.зашёл("10.0.0.3", "/", 1, "google", "iphone")
        crud.hide_wave(self.база, self.ДЕНЬ)
        self.assertEqual(self.люди(), {"1.1.1.1", "2.2.2.2", "10.0.0.3"})
        нажатия = self.база.execute(
            "SELECT provider_id FROM contact_clicks WHERE is_bot = 0").fetchall()
        self.assertEqual([r[0] for r in нажатия], [50])
        self.assertEqual(self.база.execute("SELECT views FROM visit_days").fetchone()[0], 80)
        self.assertEqual(crud.wave_summary(self.база, self.ДЕНЬ), {"counted": 0, "hidden": 20})

    def test_повтор_ничего_не_вычитает_а_возврат_всё_возвращает(self):
        self.обход()
        crud.hide_wave(self.база, self.ДЕНЬ)
        crud.hide_wave(self.база, self.ДЕНЬ)
        self.assertEqual(self.база.execute("SELECT views FROM visit_days").fetchone()[0], 80)
        crud.restore_wave(self.база, self.ДЕНЬ)
        self.assertEqual(len(self.люди()), 20)
        self.assertEqual(self.база.execute("SELECT views FROM visit_days").fetchone()[0], 100)
        self.assertEqual(self.база.execute(
            "SELECT COUNT(*) FROM contact_clicks WHERE is_bot = 0").fetchone()[0], 20)

    def test_одну_карточку_переслали_в_чат(self):
        for n in range(40):
            self.зашёл(f"10.0.0.{n}", "/providers/7", n / 10)
        self.assertEqual(crud.find_wave(self.база, *crud.visit_log_range(1, self.ДЕНЬ)), [])

    def test_обычный_день_не_обход(self):
        for n in range(60):
            self.зашёл(f"10.0.0.{n}", f"/providers/{n + 1}", n * 5)
        self.assertEqual(crud.find_wave(self.база, *crud.visit_log_range(1, self.ДЕНЬ)), [])


class Страницы(unittest.TestCase):
    def test_у_каждой_ссылки_whatsapp_есть_ключ(self):
        """Кнопка без ключа не сломается, но попросит лишнее нажатие."""
        for файл in (КОРЕНЬ / "app" / "templates").rglob("*.html"):
            for тег in re.findall(r"<a [^>]*/go/whatsapp/.*?>\s", файл.read_text(), re.S):
                self.assertIn("data-go-key", тег, файл.name)


if __name__ == "__main__":
    unittest.main()
