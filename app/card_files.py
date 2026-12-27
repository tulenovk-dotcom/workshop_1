"""Личная ссылка, по которой специалист сам добавляет фото и документы.

Фото и дипломы раньше присылали в WhatsApp, и администратор загружал их в
карточку руками. Теперь у карточки может быть своя секретная ссылка:
/files/<код>. Специалист открывает её с телефона, без логина и пароля, и
выбирает файлы сам.

Правила:

- присланное на сайте не появляется, пока администратор его не примет.
  До этого и фото, и документы лежат в закрытой папке (DOCS_DIR);
- принятое фото становится фото карточки, принятый документ - обычным
  документом карточки со статусом «Проверен», и он даёт значок;
- отклонённый файл стирается;
- ссылку создаёт администратор. Попала к чужим - «Сменить ссылку» выдаёт
  новый код, старый перестаёт открываться;
- на странице нет ни номеров, ни самих документов: только название
  карточки, её фото и сколько файлов ждёт проверки.
"""

from __future__ import annotations

import re
import secrets
import sqlite3

PHOTO = "photo"
DOCUMENT = "document"

# 24 случайных байта - 32 знака в ссылке: перебором не подобрать.
TOKEN_BYTES = 24
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{16,64}")

# Сколько документов одной карточки может ждать проверки. Фото ждёт одно:
# новое заменяет прежнее, пока его не посмотрели.
MAX_WAITING_DOCUMENTS = 5


def link_token(conn: sqlite3.Connection, provider_id: int) -> str:
    """Код ссылки карточки. Пусто - ссылку ещё не создавали."""
    row = conn.execute(
        "SELECT token FROM file_links WHERE provider_id = ?", (provider_id,)
    ).fetchone()
    return row["token"] if row else ""


def create_link(conn: sqlite3.Connection, provider_id: int, now: str,
                token: str = "") -> str:
    """Создать ссылку или заменить старую. Старый код больше не работает."""
    token = token or secrets.token_urlsafe(TOKEN_BYTES)
    conn.execute(
        "INSERT INTO file_links (provider_id, token, created_at) VALUES (?, ?, ?)"
        " ON CONFLICT(provider_id) DO UPDATE SET"
        " token = excluded.token, created_at = excluded.created_at",
        (provider_id, token, now),
    )
    return token


def provider_id_by_token(conn: sqlite3.Connection, token: str) -> int | None:
    if not _TOKEN_RE.fullmatch(token or ""):
        return None
    row = conn.execute(
        "SELECT provider_id FROM file_links WHERE token = ?", (token,)
    ).fetchone()
    return row["provider_id"] if row else None


def waiting(conn: sqlite3.Connection, provider_id: int) -> list[sqlite3.Row]:
    """Файлы карточки, которые ещё не проверили. Фото первым."""
    return conn.execute(
        "SELECT * FROM card_files WHERE provider_id = ? ORDER BY kind = 'document', id",
        (provider_id,),
    ).fetchall()


def waiting_cards(conn: sqlite3.Connection, limit: int = 5) -> list[sqlite3.Row]:
    """Карточки с непроверенными файлами, давние сверху."""
    return conn.execute(
        "SELECT p.id, p.name, p.city, MIN(f.created_at) AS created_at,"
        " SUM(f.kind = 'photo') AS photos, SUM(f.kind = 'document') AS documents"
        " FROM card_files f JOIN providers p ON p.id = f.provider_id"
        " GROUP BY p.id ORDER BY MIN(f.created_at) LIMIT ?",
        (limit,),
    ).fetchall()


def get(conn: sqlite3.Connection, file_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM card_files WHERE id = ?", (file_id,)
    ).fetchone()


def add(conn: sqlite3.Connection, provider_id: int, kind: str, file_name: str,
        original_name: str, now: str) -> None:
    conn.execute(
        "INSERT INTO card_files (provider_id, kind, file_name, original_name,"
        " created_at) VALUES (?, ?, ?, ?, ?)",
        (provider_id, kind, file_name, original_name, now),
    )


def drop_waiting_photo(conn: sqlite3.Connection, provider_id: int) -> list[str]:
    """Убрать прежнее непроверенное фото. Возвращает имена файлов на стирание."""
    names = [
        row["file_name"] for row in waiting(conn, provider_id) if row["kind"] == PHOTO
    ]
    conn.execute(
        "DELETE FROM card_files WHERE provider_id = ? AND kind = 'photo'", (provider_id,)
    )
    return names


def take(conn: sqlite3.Connection, file_id: int) -> bool:
    """Снять файл с проверки. False - его уже кто-то разобрал: двойное
    нажатие кнопки не должно завести два документа."""
    return conn.execute(
        "DELETE FROM card_files WHERE id = ?", (file_id,)
    ).rowcount > 0
