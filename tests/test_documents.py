"""Значок «Документы предоставлены» и порядок выдачи с ним.

Схема и запросы берутся из исходников (`app/database.py`, `app/crud.py`),
модули проекта не импортируются - как в test_pinned.py.

Запуск из корня проекта:

    python3 -m unittest discover tests
"""

import ast
import re
import sqlite3
import unittest
from pathlib import Path

КОРЕНЬ = Path(__file__).resolve().parent.parent
_база = (КОРЕНЬ / "app" / "database.py").read_text()
_crud = (КОРЕНЬ / "app" / "crud.py").read_text()

_блоки = {
    узел.targets[0].id: ast.literal_eval(узел.value)
    for узел in ast.parse(_база).body
    if isinstance(узел, ast.Assign)
    and getattr(узел.targets[0], "id", "") in ("SCHEMA", "INDEXES")
}
RATING_COLUMNS = next(
    ast.literal_eval(узел.value)
    for узел in ast.parse(_crud).body
    if isinstance(узел, ast.Assign)
    and getattr(узел.targets[0], "id", "") == "RATING_COLUMNS"
)
_сортировки = re.findall(r'"(ORDER BY [^"]+)"', _crud)
СОРТИРОВКА_БЕЗ_ГОРОДА = next(
    s for s in _сортировки if "docs_verified" in s and "is_pinned" not in s
)


def база():
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(_блоки["SCHEMA"])
    conn.executescript(_блоки["INDEXES"])
    return conn


def карточка(conn, название, оценка=None):
    conn.execute(
        "INSERT INTO providers (provider_type, name, city, created_at)"
        " VALUES ('specialist', ?, 'Алматы', '2026-12-12')",
        (название,),
    )
    pid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    if оценка is not None:
        conn.execute(
            "INSERT INTO reviews (provider_id, author_name, rating, text, status,"
            " created_at) VALUES (?, 'Р', ?, 'т', 'published', '2026-12-12')",
            (pid, оценка),
        )
    return pid


def документ(conn, pid, статус="checked", до=""):
    conn.execute(
        "INSERT INTO documents (provider_id, status, valid_until, created_at,"
        " updated_at) VALUES (?, ?, ?, 'x', 'x')",
        (pid, статус, до),
    )


def значок(conn, pid):
    return conn.execute(
        f"SELECT {RATING_COLUMNS} FROM providers p WHERE p.id = ?", (pid,)
    ).fetchone()[-1]


class Значок(unittest.TestCase):
    def test_без_документов_значка_нет(self):
        conn = база()
        self.assertEqual(значок(conn, карточка(conn, "А")), 0)

    def test_проверенный_документ_даёт_значок(self):
        conn = база()
        pid = карточка(conn, "А")
        документ(conn, pid)
        self.assertEqual(значок(conn, pid), 1)

    def test_на_проверке_значка_не_даёт(self):
        conn = база()
        pid = карточка(conn, "А")
        документ(conn, pid, статус="pending")
        self.assertEqual(значок(conn, pid), 0)

    def test_истёкший_срок_значка_не_даёт(self):
        conn = база()
        pid = карточка(conn, "А")
        документ(conn, pid, до="2020-01-01")
        self.assertEqual(значок(conn, pid), 0)
        документ(conn, pid, до="2099-01-01")
        self.assertEqual(значок(conn, pid), 1)

    def test_удаление_карточки_удаляет_документы(self):
        conn = база()
        pid = карточка(conn, "А")
        документ(conn, pid)
        conn.execute("DELETE FROM providers WHERE id = ?", (pid,))
        n = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        self.assertEqual(n, 0)


class Порядок(unittest.TestCase):
    def test_проверенные_выше_остальных(self):
        conn = база()
        карточка(conn, "С оценкой", оценка=5)
        pid = карточка(conn, "Проверенный")
        документ(conn, pid)
        sql = (
            f"SELECT p.name, {RATING_COLUMNS} FROM providers p"
            f" {СОРТИРОВКА_БЕЗ_ГОРОДА}"
        )
        имена = [row[0] for row in conn.execute(sql)]
        self.assertEqual(имена, ["Проверенный", "С оценкой"])


if __name__ == "__main__":
    unittest.main()
