"""Проверка учёта источников: откуда пришёл посетитель.

Определение источника (`app/sources.py`) не зависит от остального проекта и
проверяется напрямую. Запросы таблицы «Откуда пришли» и миграция журнала
берутся из исходников `crud.py` и `database.py` без запуска приложения:
так проверяется настоящий SQL на старом Python тоже.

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

from app import sources  # noqa: E402
from app.timeutil import KZ_TIME  # noqa: E402


def _функции(файл, имена, окружение):
    дерево = ast.parse((КОРЕНЬ / "app" / файл).read_text())
    узлы = [
        узел for узел in дерево.body
        if isinstance(узел, ast.FunctionDef) and узел.name in имена
    ]
    модуль = ast.Module(body=узлы, type_ignores=[])
    # Записи типов вида `date | None` старый Python (3.9) при определении
    # функции не понимает - откладываем их, как `from __future__ import
    # annotations`.
    флаги = __future__.annotations.compiler_flag
    exec(compile(модуль, файл, "exec", flags=флаги), окружение)
    return окружение


_схема = {
    узел.targets[0].id: ast.literal_eval(узел.value)
    for узел in ast.parse((КОРЕНЬ / "app" / "database.py").read_text()).body
    if isinstance(узел, ast.Assign)
    and getattr(узел.targets[0], "id", "") in ("SCHEMA", "INDEXES")
}


class ОпределениеИсточника(unittest.TestCase):
    def test_метка_главнее_сайта(self):
        итог = sources.detect(
            "https://www.google.com/",
            {"utm_source": "Threads", "utm_medium": "post",
             "utm_campaign": "tulenov_k"},
        )
        self.assertEqual(итог["source"], "threads")
        self.assertEqual(итог["utm_campaign"], "tulenov_k")
        self.assertEqual(итог["ref_host"], "google.com")

    def test_старая_метка_from(self):
        self.assertEqual(sources.detect("", {"from": "instagram"})["source"],
                         "instagram")

    def test_короткие_метки_сводятся(self):
        self.assertEqual(sources.detect("", {"utm_source": "wa"})["source"],
                         "whatsapp")

    def test_поисковики(self):
        for адрес, ждём in (
            ("https://www.google.kz/", "google"),
            ("https://google.com/search?q=логопед", "google"),
            ("https://yandex.kz/search/?text=авa", "yandex"),
            ("https://ya.ru/", "yandex"),
        ):
            with self.subTest(адрес=адрес):
                self.assertEqual(sources.detect(адрес, {})["source"], ждём)

    def test_соцсети(self):
        for адрес, ждём in (
            ("https://l.instagram.com/", "instagram"),
            ("https://www.threads.net/", "threads"),
            ("https://l.threads.com/", "threads"),
            ("https://m.facebook.com/", "facebook"),
            ("android-app://com.whatsapp/", "whatsapp"),
        ):
            with self.subTest(адрес=адрес):
                self.assertEqual(sources.detect(адрес, {})["source"], ждём)

    def test_хранится_только_имя_сайта(self):
        итог = sources.detect("https://www.google.com/search?q=имя+фамилия", {})
        self.assertEqual(итог["ref_host"], "google.com")

    def test_переход_внутри_сайта(self):
        self.assertEqual(
            sources.detect("https://erekshe.kz/kk/", {})["source"],
            sources.INTERNAL,
        )
        self.assertEqual(
            sources.detect("http://localhost:8000/", {}, "", "localhost:8000")[
                "source"
            ],
            sources.INTERNAL,
        )

    def test_метка_при_переходе_внутри_сайта_не_считается(self):
        итог = sources.detect(
            "https://erekshe.kz/methods", {"utm_source": "threads"}
        )
        self.assertEqual(итог["source"], sources.INTERNAL)

    def test_без_ссылки(self):
        self.assertEqual(sources.detect("", {})["source"], sources.DIRECT)

    def test_встроенный_браузер_приложения(self):
        self.assertEqual(
            sources.detect("", {}, "Mozilla/5.0 (iPhone) Instagram 300.0")["source"],
            "instagram",
        )
        self.assertEqual(
            sources.detect("", {}, "Mozilla/5.0 (iPhone) Barcelona 310.0")["source"],
            "threads",
        )

    def test_незнакомый_сайт_показывается_именем(self):
        self.assertEqual(
            sources.detect("https://www.nur.kz/family/", {})["source"], "nur.kz"
        )

    def test_метка_чистится(self):
        итог = sources.detect("", {"utm_source": "<script>alert(1)</script>"})
        self.assertNotIn("<", итог["source"])


class ТаблицаОткудаПришли(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(_схема["SCHEMA"])
        self.conn.executescript(_схема["INDEXES"])
        self.ф = _функции(
            "crud.py",
            {"traffic_sources", "traffic_campaigns", "traffic_started",
             "rollup_traffic", "traffic_report", "_sum_traffic", "days_range",
             "visit_log_range", "visit_log_since", "_country_filter",
             "_fill_traffic_kz"},
            {"sqlite3": sqlite3, "date": date, "datetime": datetime,
             "timedelta": timedelta, "timezone": timezone, "KZ_TIME": KZ_TIME,
             "VISIT_LOG_DAYS": 30, "NOT_ARRIVALS": sources.NOT_ARRIVALS,
             "_NOT_ARRIVALS_SQL": ", ".join("?" for _ in sources.NOT_ARRIVALS)},
        )

    def записать(self, ip, время, источник, бот=0, метка="", кампания=""):
        self.conn.execute(
            "INSERT INTO visit_log (ip, created_at, path, is_bot, source,"
            " utm_source, utm_campaign) VALUES (?, ?, '/', ?, ?, ?, ?)",
            (ip, время, бот, источник, метка, кампания),
        )

    def test_человек_по_первому_приходу(self):
        self.записать("1.1.1.1", "2026-12-10T10:00:00+00:00", "google")
        self.записать("1.1.1.1", "2026-12-10T10:01:00+00:00", "internal")
        self.записать("1.1.1.1", "2026-12-11T09:00:00+00:00", "direct")
        self.записать("2.2.2.2", "2026-12-11T09:00:00+00:00", "threads",
                      метка="threads", кампания="tulenov_k")
        self.записать("3.3.3.3", "2026-12-11T09:00:00+00:00", "google", бот=1)
        self.записать("4.4.4.4", "2026-12-11T09:00:00+00:00", "")  # до учёта
        self.записать("5.5.5.5", "2026-11-01T09:00:00+00:00", "yandex")  # давно

        период = ("2026-12-01", "2099-01-01")
        строки = {r["source"]: r for r in self.ф["traffic_sources"](self.conn, период)}
        self.assertEqual(set(строки), {"google", "direct", "threads"})
        self.assertEqual(строки["google"]["people"], 1)
        self.assertEqual(строки["google"]["visits"], 1)
        self.assertEqual(строки["direct"]["people"], 0)
        self.assertEqual(строки["direct"]["visits"], 1)

        кампании = self.ф["traffic_campaigns"](self.conn, период)
        self.assertEqual(len(кампании), 1)
        self.assertEqual(кампании[0]["utm_campaign"], "tulenov_k")
        self.assertEqual(кампании[0]["people"], 1)

        self.assertEqual(
            self.ф["traffic_started"](self.conn), date(2026, 11, 1)
        )

    def отчёт(self, с, по, сегодня):
        итог = self.ф["traffic_report"](self.conn, с, по, сегодня)
        люди = {r["source"]: (r["people"], r["visits"]) for r in итог["sources"]}
        return итог, люди

    def test_адрес_сервера_не_источник(self):
        self.записать("1.1.1.1", "2026-12-21T09:00:00+00:00", "212.116.233.87")
        self.assertEqual(self.ф["traffic_sources"](
            self.conn, ("2026-12-01", "2099-01-01")), [])
        self.assertEqual(
            sources.detect("http://212.116.233.87/", {})["source"],
            sources.INTERNAL,
        )

    def test_итоги_переживают_чистку_журнала(self):
        # 20:00 по Гринвичу - это уже 21 декабря в Казахстане.
        self.записать("1.1.1.1", "2026-12-20T10:00:00+00:00", "google")
        self.записать("1.1.1.1", "2026-12-20T11:00:00+00:00", "direct")
        self.записать("1.1.1.1", "2026-12-20T20:00:00+00:00", "google")
        self.записать("2.2.2.2", "2026-12-20T10:00:00+00:00", "threads",
                      метка="threads", кампания="official")
        self.записать("3.3.3.3", "2026-12-20T10:00:00+00:00", "google", бот=1)
        self.записать("4.4.4.4", "2026-12-22T05:00:00+00:00", "google")
        self.assertEqual(self.ф["rollup_traffic"](self.conn, "2026-12-22"), 5)
        self.assertEqual(self.ф["rollup_traffic"](self.conn, "2026-12-22"), 0)

        # Пока всё в журнале, год считается точно: человек один раз.
        итог, люди = self.отчёт(
            date(2025, 12, 23), date(2026, 12, 22), date(2026, 12, 22))
        self.assertFalse(итог["by_days"])
        self.assertEqual(люди, {"google": (2, 3), "threads": (1, 1),
                                "direct": (0, 1)})

        # Прошло два месяца, журнал пуст, итоги остались; сегодняшний день
        # досчитывается по журналу.
        self.conn.execute("DELETE FROM visit_log")
        self.записать("5.5.5.5", "2027-02-20T05:00:00+00:00", "google")
        итог, люди = self.отчёт(
            date(2026, 11, 23), date(2027, 2, 20), date(2027, 2, 20))
        self.assertTrue(итог["by_days"])
        self.assertEqual(итог["started"], date(2026, 12, 20))
        self.assertEqual(люди, {"google": (3, 3), "threads": (1, 1),
                                "direct": (0, 1)})
        self.assertEqual(итог["campaigns"], [
            {"utm_source": "threads", "utm_medium": "",
             "utm_campaign": "official", "people": 1, "visits": 1}])

        # Свои даты действительно сужают выборку.
        _, люди = self.отчёт(
            date(2026, 12, 21), date(2026, 12, 21), date(2027, 2, 20))
        self.assertEqual(люди, {"google": (1, 1)})


    def test_только_казахстан(self):
        """Адреса на 1. - казахстанские, остальные из других стран."""
        наш = lambda ip: ip.startswith("1.")
        self.записать("1.1.1.1", "2026-12-20T10:00:00+00:00", "google")
        self.записать("1.1.1.1", "2026-12-20T11:00:00+00:00", "direct")
        self.записать("9.9.9.9", "2026-12-20T10:00:00+00:00", "direct")
        self.записать("9.9.9.8", "2026-12-20T10:00:00+00:00", "bing",
                      метка="threads", кампания="official")
        self.записать("1.1.1.2", "2026-12-21T10:00:00+00:00", "threads",
                      метка="threads", кампания="official")
        def люди(в_кз, сегодня):
            итог = self.ф["traffic_report"](
                self.conn, date(2026, 11, 1), сегодня, сегодня, в_кз)
            return {r["source"]: (r["people"], r["visits"])
                    for r in итог["sources"]}, итог["campaigns"]

        ждём = {"google": (1, 1), "direct": (0, 1), "threads": (1, 1)}
        по_журналу, _ = люди(наш, date(2026, 12, 21))
        self.assertEqual(по_журналу, ждём)

        # Сначала справочника нет - числа по стране остаются пустыми, потом
        # он появился - дописываются, общие при этом не меняются.
        self.ф["rollup_traffic"](self.conn, "2026-12-22")
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM traffic_sources_daily"
            " WHERE people_kz IS NULL").fetchone()[0], 4)
        self.ф["rollup_traffic"](self.conn, "2026-12-22", наш)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM traffic_sources_daily"
            " WHERE people_kz IS NULL").fetchone()[0], 0)

        self.conn.execute("DELETE FROM visit_log")
        из_итогов, метки = люди(наш, date(2027, 2, 20))
        self.assertEqual(из_итогов, ждём)
        self.assertEqual([(м["people"], м["visits"]) for м in метки], [(1, 1)])
        все, метки = люди(None, date(2027, 2, 20))
        self.assertEqual(все["direct"], (1, 2))
        self.assertEqual(все["bing"], (1, 1))
        self.assertEqual(метки[0]["people"], 2)


class МиграцияИтогов(unittest.TestCase):
    def test_старые_итоги_получают_казахстанские_столбцы(self):
        conn = sqlite3.connect(":memory:")
        conn.executescript(
            "CREATE TABLE traffic_sources_daily (day TEXT, source TEXT,"
            " people INTEGER, visits INTEGER);"
            "CREATE TABLE traffic_campaigns_daily (day TEXT, people INTEGER);"
            "INSERT INTO traffic_sources_daily VALUES ('2026-12-20', 'google', 7, 8);"
        )
        миграция = _функции(
            "database.py", {"migrate_traffic_columns"}, {"sqlite3": sqlite3}
        )["migrate_traffic_columns"]
        миграция(conn)
        миграция(conn)
        self.assertEqual(
            conn.execute("SELECT * FROM traffic_sources_daily").fetchone(),
            ("2026-12-20", "google", 7, 8, None, None),
        )
        conn.close()


class МиграцияЖурнала(unittest.TestCase):
    def test_старый_журнал_получает_столбцы(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute(
            "CREATE TABLE visit_log (id INTEGER PRIMARY KEY, ip TEXT NOT NULL,"
            " created_at TEXT NOT NULL, path TEXT NOT NULL,"
            " user_agent TEXT NOT NULL DEFAULT '', device TEXT NOT NULL DEFAULT '')"
        )
        conn.execute(
            "INSERT INTO visit_log (ip, created_at, path)"
            " VALUES ('1.1.1.1', '2026-12-01T00:00:00+00:00', '/')"
        )
        миграция = _функции(
            "database.py", {"migrate_visit_log_columns"}, {"sqlite3": sqlite3}
        )["migrate_visit_log_columns"]
        миграция(conn)
        миграция(conn)  # повторный запуск ничего не ломает
        столбцы = {r[1] for r in conn.execute("PRAGMA table_info(visit_log)")}
        for имя in ("is_bot", "source", "ref_host", "utm_source",
                    "utm_medium", "utm_campaign"):
            self.assertIn(имя, столбцы)
        self.assertEqual(
            conn.execute("SELECT source FROM visit_log").fetchone()[0], ""
        )


if __name__ == "__main__":
    unittest.main()
