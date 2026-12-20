"""Личная страница статистики для владельца карточки.

Центры, которые платят за продвижение, спрашивают, что оно им дало. Чтобы
не пересылать им цифры руками, у карточки может быть своя секретная
ссылка: /stats/<код>. По ней без логина и пароля видно только числа этой
одной карточки - показы в блоке продвижения, открытия страницы и нажатия
кнопок связи за 7 или 30 дней, и до какого числа оплачен показ.

Правила решены с владельцем (20.12.2026):

- ссылка не появляется сама: администратор создаёт её кнопкой в карточке
  и отправляет центру. Попала к чужим - кнопка «Сменить ссылку» выдаёт
  новый код, старый перестаёт открываться;
- на странице нет ничего чужого: ни номеров, ни чисел других карточек.
  Единственное сравнение - «обычная карточка без продвижения», одно
  среднее число, и то только когда разница от полутора раз;
- больше 30 дней не показываем: журнал посещений, из которого считаются
  открытия, живёт ровно месяц.

Модуль нарочно без записи типов `str | None` в заголовках функций: так
тесты запускаются и на старом Python, на котором всё приложение не стартует.
"""
from __future__ import annotations

import re
import secrets
import sqlite3
from datetime import date, datetime, timedelta, timezone

from .timeutil import KZ_TIME

# За сколько дней можно смотреть. Первое значение - по умолчанию.
PERIODS = (30, 7)
DEFAULT_DAYS = PERIODS[0]

# Длина кода: 24 случайных байта - 32 знака в ссылке. Подобрать такой
# перебором нельзя, а в WhatsApp ссылка ещё помещается целиком.
TOKEN_BYTES = 24
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")

# Кнопки связи в том порядке, в каком они стоят на странице. Ключ - вид
# нажатия в contact_clicks.kind.
CLICK_KINDS = ("whatsapp", "phone", "instagram", "website")

# Во сколько раз карточка должна обгонять обычную, чтобы сравнение имело
# смысл показывать (правило владельца для всех сообщений центрам).
COMPARE_RATIO = 1.5


def clean_days(value) -> int:
    """Срок из адреса страницы. Всё непонятное - срок по умолчанию."""
    try:
        days = int(str(value))
    except (TypeError, ValueError):
        return DEFAULT_DAYS
    return days if days in PERIODS else DEFAULT_DAYS


def looks_like_token(token: str) -> bool:
    """Похожа ли строка на код ссылки. Мусор отсеивается до запроса к базе."""
    return bool(_TOKEN_RE.match(token or ""))


def new_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


def link_token(conn: sqlite3.Connection, provider_id: int) -> str:
    """Код ссылки карточки. Пусто - ссылку ещё не создавали."""
    row = conn.execute(
        "SELECT token FROM stats_links WHERE provider_id = ?", (provider_id,)
    ).fetchone()
    return row["token"] if row else ""


def create_link(conn: sqlite3.Connection, provider_id: int, now_iso: str) -> str:
    """Создать ссылку или заменить старую новой. Старый код больше не работает."""
    token = new_token()
    conn.execute(
        "INSERT INTO stats_links (provider_id, token, created_at) VALUES (?, ?, ?)"
        " ON CONFLICT(provider_id) DO UPDATE SET"
        " token = excluded.token, created_at = excluded.created_at",
        (provider_id, token, now_iso),
    )
    return token


def provider_id_by_token(conn: sqlite3.Connection, token: str):
    """Номер карточки по коду ссылки, или None."""
    if not looks_like_token(token):
        return None
    row = conn.execute(
        "SELECT provider_id FROM stats_links WHERE token = ?", (token,)
    ).fetchone()
    return int(row["provider_id"]) if row else None


def period_start(days: int, now: datetime = None) -> datetime:
    """Начало срока по Казахстану: «7 дней» - сегодня и шесть полных суток до."""
    now = now or datetime.now(KZ_TIME)
    return (now - timedelta(days=days - 1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )


def _since_utc(start: datetime) -> str:
    return start.astimezone(timezone.utc).isoformat(timespec="seconds")


def clicks_by_kind(conn: sqlite3.Connection, provider_id: int, start: datetime) -> dict:
    """Нажатия кнопок связи с начала срока, по видам. Роботы не считаются."""
    counts = {kind: 0 for kind in CLICK_KINDS}
    rows = conn.execute(
        "SELECT kind, COUNT(*) AS n FROM contact_clicks"
        " WHERE provider_id = ? AND is_bot = 0 AND created_at >= ?"
        " GROUP BY kind",
        (provider_id, _since_utc(start)),
    ).fetchall()
    for row in rows:
        if row["kind"] in counts:
            counts[row["kind"]] = int(row["n"])
    return counts


def card_opens(conn: sqlite3.Connection, provider_id: int, start: datetime) -> int:
    """Сколько раз открывали страницу карточки, обе языковые версии вместе."""
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM visit_log"
        " WHERE is_bot = 0 AND created_at >= ? AND path IN (?, ?)",
        (_since_utc(start), f"/providers/{provider_id}", f"/kk/providers/{provider_id}"),
    ).fetchone()
    return int(row["n"] or 0)


def promo_shows(conn: sqlite3.Connection, provider_id: int, start: datetime) -> int:
    """Показы карточки в блоке продвижения с начала срока."""
    row = conn.execute(
        "SELECT SUM(views) AS n FROM promo_views WHERE provider_id = ? AND day >= ?",
        (provider_id, start.date().isoformat()),
    ).fetchone()
    return int(row["n"] or 0)


def promo_state(promo_until: str, today: date) -> dict:
    """Срок продвижения для плашки: идёт, кончился или его не было.

    `left` - сколько дней осталось, как в админке: в последний день ноль.
    """
    until = (promo_until or "").strip()
    try:
        end = date.fromisoformat(until)
    except ValueError:
        return {"status": "none", "until": "", "left": 0}
    if end >= today:
        return {"status": "active", "until": until, "left": (end - today).days}
    return {"status": "ended", "until": until, "left": 0}


def worth_comparing(mine: int, usual: float) -> bool:
    """Показывать ли «обычная карточка - около N»: только при заметной разнице."""
    return usual > 0 and mine >= usual * COMPARE_RATIO


def date_dots(value: str) -> str:
    """«2027-01-14» -> «14.01.2027»: одинаково понятно на обоих языках."""
    try:
        return date.fromisoformat((value or "").strip()).strftime("%d.%m.%Y")
    except ValueError:
        return value or ""


def plural_days_ru(count: int) -> str:
    """«1 день», «2 дня», «5 дней»."""
    count = abs(count)
    if 11 <= count % 100 <= 14:
        return "дней"
    tail = count % 10
    if tail == 1:
        return "день"
    if tail in (2, 3, 4):
        return "дня"
    return "дней"


def left_text(left: int, lang: str) -> str:
    """Подпись под сроком: «Осталось 25 дней» / «25 күн қалды»."""
    if left <= 0:
        return "Бүгін соңғы күн" if lang == "kk" else "Сегодня последний день"
    if lang == "kk":
        return f"{left} күн қалды"
    return f"Осталось {left} {plural_days_ru(left)}"
