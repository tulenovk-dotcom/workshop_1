"""Проверка счётчиков «только Казахстан»: открытия карточек и переходы.

Зарубежные программы под видом обычных браузеров давали большую часть
открытий и нажатий «Связаться». Здесь проверяется, что в счёт идёт только
Казахстан, что старые переходы без страны не считаются и что обход карточек
подряд распознаётся. Функции берутся из исходника `crud.py` без запуска
приложения - проверяется настоящий SQL.

Запуск из корня проекта:

    python3 -m unittest discover tests
"""

import __future__
import ast
import sqlite3
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(КОРЕНЬ))

from app import renewal  # noqa: E402
from app.timeutil import KZ_TIME  # noqa: E402

АЛМАТЫ, АМСТЕРДАМ = "2.72.0.1", "91.92.47.1"

ФУНКЦИИ = {
    "now_iso", "visit_day", "visit_log_since", "visit_log_range", "days_range",
    "period_first_day", "_country_filter", "card_sweep", "mark_card_sweep",
    "_sweep_since", "record_contact_click", "contact_clicks_by_provider",
    "contact_clicks_counts", "contact_clicks_total", "contact_clicks_unplaced",
    "contact_clicks_first_day", "provider_card_views", "rollup_card_views",
    "_fill_card_views_kz", "card_views_first_day", "card_views_rolled",
}
ЧИСЛА = {"VISIT_LOG_DAYS", "CLICK_SOURCES", "SWEEP_CARDS", "SWEEP_SECONDS"}


def _дерево(файл):
    return ast.parse((КОРЕНЬ / "app" / файл).read_text())


def _имя(узел):
    return getattr(узел.targets[0], "id", "") if isinstance(узел, ast.Assign) else ""


def _crud():
    узлы = [
        у for у in _дерево("crud.py").body
        if (isinstance(у, ast.FunctionDef) and у.name in ФУНКЦИИ) or _имя(у) in ЧИСЛА
    ]
    окружение = {
        "sqlite3": sqlite3, "date": date, "datetime": datetime,
        "timedelta": timedelta, "timezone": timezone, "KZ_TIME": KZ_TIME,
    }
    флаги = __future__.annotations.compiler_flag
    exec(compile(ast.Module(body=узлы, type_ignores=[]), "crud.py", "exec",
                 flags=флаги), окружение)
    return окружение


crud = _crud()
СХЕМА = {
    _имя(у): ast.literal_eval(у.value)
    for у in _дерево("database.py").body if _имя(у) in ("SCHEMA", "INDEXES")
}


def из_казахстана(ip):
    return ip.startswith("2.72.")


class Счётчики(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(СХЕМА["SCHEMA"])
        self.conn.executescript(СХЕМА["INDEXES"])
        for номер in range(1, 21):
            self.conn.execute(
                "INSERT INTO providers (id, provider_type, name, city, phone,"
                " description, created_at)"
                " VALUES (?, 'center', 'Место', 'Астана', '', '', '2026-11-01')",
                (номер,),
            )
        self.addCleanup(self.conn.close)

    def открыли(self, ip, карточка, назад=timedelta(), префикс=""):
        когда = (datetime.now(timezone.utc) - назад).isoformat(timespec="seconds")
        self.conn.execute(
            "INSERT INTO visit_log (ip, created_at, path) VALUES (?, ?, ?)",
            (ip, когда, f"{префикс}/providers/{карточка}"),
        )

    def test_открытия_только_из_казахстана(self):
        self.открыли(АЛМАТЫ, 1)
        self.открыли(АЛМАТЫ, 1, префикс="/kk")
        self.открыли(АМСТЕРДАМ, 1)
        self.открыли(АМСТЕРДАМ, 2)
        self.assertEqual(crud["provider_card_views"](self.conn, 7, из_казахстана), {1: 2})
        self.assertEqual(crud["provider_card_views"](self.conn, 7), {1: 3, 2: 1})

    def test_переходы_другие_страны_роботы_и_старые_не_считаются(self):
        записать = crud["record_contact_click"]
        записать(self.conn, 1, "whatsapp", "card", False, True)
        записать(self.conn, 1, "whatsapp", "card", False, False)
        записать(self.conn, 1, "whatsapp", "card", True, True)
        self.conn.execute(
            "INSERT INTO contact_clicks (provider_id, kind, created_at)"
            " VALUES (1, 'whatsapp', ?)", (crud["now_iso"](),)
        )
        for срок in (7, None):
            строка = next(
                с for с in crud["contact_clicks_by_provider"](self.conn, срок)
                if с["id"] == 1
            )
            self.assertEqual((строка["total"], строка["all_time"]), (1, 1))
            self.assertEqual(crud["contact_clicks_total"](self.conn, срок), 1)
        self.assertEqual(crud["contact_clicks_counts"](self.conn, 30), {1: 1})
        self.assertEqual(crud["contact_clicks_unplaced"](self.conn), 1)
        self.assertEqual(crud["contact_clicks_first_day"](self.conn), crud["visit_day"]())

    def test_обход_карточек_метится_целиком_а_сосед_нет(self):
        self.открыли(АЛМАТЫ, 1)
        for номер in range(1, crud["SWEEP_CARDS"]):
            self.открыли("2.72.0.9", номер)
            self.assertEqual(crud["mark_card_sweep"](self.conn, "2.72.0.9"), 0)
        self.открыли("2.72.0.9", 20)
        self.assertEqual(
            crud["mark_card_sweep"](self.conn, "2.72.0.9"), crud["SWEEP_CARDS"]
        )
        # Следующая карточка того же обхода - тоже робот.
        self.открыли("2.72.0.9", 19)
        self.assertEqual(crud["mark_card_sweep"](self.conn, "2.72.0.9"), 1)
        self.assertEqual(crud["provider_card_views"](self.conn, 7, из_казахстана), {1: 1})

    def test_неспешный_родитель_не_робот(self):
        for номер in range(1, 21):
            self.открыли(АЛМАТЫ, номер, timedelta(seconds=20 * номер))
        self.assertFalse(crud["card_sweep"](self.conn, АЛМАТЫ))

    def test_одна_карточка_много_раз_не_обход(self):
        for _ in range(30):
            self.открыли(АЛМАТЫ, 1)
        self.открыли(АЛМАТЫ, 1, префикс="/kk")
        self.assertFalse(crud["card_sweep"](self.conn, АЛМАТЫ))

    def test_свод_досчитывает_казахстан_и_не_трогает_старое(self):
        self.открыли(АЛМАТЫ, 1, timedelta(days=3))
        self.открыли(АМСТЕРДАМ, 1, timedelta(days=3))
        self.открыли(АМСТЕРДАМ, 2, timedelta(days=3))
        self.conn.execute(
            "INSERT INTO card_views_daily (day, provider_id, views)"
            " VALUES ('2026-01-01', 1, 50)"
        )
        свести = crud["rollup_card_views"]
        свести(self.conn)  # справочника мест нет: казахстанские числа пусты
        self.assertEqual(crud["card_views_first_day"](self.conn, True), "")
        свести(self.conn, in_kz=из_казахстана)
        свести(self.conn, in_kz=из_казахстана)
        self.открыли(АЛМАТЫ, 1)
        итог = crud["card_views_rolled"](self.conn, None, из_казахстана)
        self.assertEqual({к: ч for к, ч in итог.items() if ч}, {1: 2})
        self.assertEqual(crud["card_views_rolled"](self.conn, None)[1], 53)
        self.assertGreater(crud["card_views_first_day"](self.conn, True), "2026-01-01")


class ТекстКлиенту(unittest.TestCase):
    def test_непосчитанные_нажатия_не_пишем(self):
        числа = {"shows": 120, "opens": 14, "clicks": None}
        for шаг, было in ((renewal.FIRST, 0), ("repeat", 1)):
            текст = renewal.message(
                шаг, "Сенім", "2026-12-28", числа, было, date(2026, 12, 26)
            )
            self.assertIn("120", текст)
            self.assertNotIn("Связаться", текст)
            self.assertNotIn("None", текст)


if __name__ == "__main__":
    unittest.main()
