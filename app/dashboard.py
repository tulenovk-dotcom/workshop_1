"""Сводка для владельца: главные числа сайта на одной странице.

Здесь только подсчёт, страница - `admin/dashboard.html`. Правила те же, что
на подробных страницах, иначе числа спорили бы друг с другом:

- человек - это адрес, роботы не считаются, другие страны тоже (если есть
  справочник мест);
- «Связаться» считается только по записям, где страна известна: до
  26.12.2026 этот счётчик накручивали программы, и показывать те числа
  рядом с настоящими нельзя;
- карточки стоят по числу разных людей, а не открытий: один человек,
  обновивший страницу двадцать раз, не делает её популярной.
"""

import re
import sqlite3
from datetime import date, timedelta

from . import crud

# Дальше журнала посещений выбирать даты нет смысла: тех записей уже нет.
MAX_DAYS = crud.VISIT_LOG_DAYS

# Готовые сроки сводки: код в адресе и подпись кнопки.
PERIODS = (
    ("today", "Сегодня"),
    ("yesterday", "Вчера"),
    ("7", "7 дней"),
    ("30", "30 дней"),
)
DEFAULT_PERIOD = "today"

# Сколько карточек показывать в «Кого открывали чаще».
TOP_CARDS = 6

# Разделы сайта, о которых говорит блок «Что делали на сайте».
CARD_PATH = re.compile(r"^/providers/(\d+)$")
SPECIALISTS_PATH = "/dlya-specialistov"
HELPER_PATH = "/podbor"


def _plain_path(path: str) -> str:
    """Адрес страницы без языка и параметров: /kk/podbor - тот же раздел."""
    path = path.split("?")[0]
    if path == "/kk" or path.startswith("/kk/"):
        path = path[3:]
    return path.rstrip("/") or "/"


def oldest_day(today: date) -> date:
    """Самый ранний день, за который журнал посещений ещё полон."""
    return today - timedelta(days=MAX_DAYS - 1)


def period_days(code: str, today: date) -> tuple[date, date]:
    """Первый и последний день готового срока, оба включительно."""
    if code == "today":
        return today, today
    if code == "yesterday":
        return today - timedelta(days=1), today - timedelta(days=1)
    return today - timedelta(days=int(code) - 1), today


def custom_days(first: str, last: str, today: date) -> tuple[date, date] | None:
    """Свои даты из адреса. None - не заполнены, перепутаны или слишком старые."""
    try:
        begin, end = date.fromisoformat(first.strip()), date.fromisoformat(last.strip())
    except ValueError:
        return None
    return (begin, end) if oldest_day(today) <= begin <= end <= today else None


def days_before(first: date, last: date) -> tuple[date, date]:
    """Такой же по длине срок сразу перед выбранным: с ним сравниваем."""
    length = (last - first).days + 1
    return first - timedelta(days=length), first - timedelta(days=1)


def people(conn: sqlite3.Connection, first: date, last: date, today: date,
           in_kz=None) -> dict:
    """Сколько разных людей заходило за срок и что они открывали.

    `before` - столько же дней до срока; None, если журнал их уже не помнит.
    `series` - столбики графика: по дням, а если выбран один день - по часам.
    """
    before_first, before_last = days_before(first, last)
    known = before_first >= oldest_day(today)
    country = crud._country_filter(conn, in_kz)
    rows = conn.execute(
        "SELECT DISTINCT ip, substr(datetime(created_at, '+5 hours'), 1, 13) AS hour,"
        " path FROM visit_log WHERE is_bot = 0"
        f" AND created_at >= ? AND created_at < ?{country}",
        crud.days_range(before_first if known else first, last),
    ).fetchall()

    by_day: dict[str, set] = {}
    by_hour: dict[int, set] = {}
    everyone, before = set(), set()
    cards_seen, specialists, helper = set(), set(), set()
    cards: dict[int, set] = {}
    for row in rows:
        ip, day = row["ip"], row["hour"][:10]
        if day < first.isoformat():
            before.add(ip)
            continue
        everyone.add(ip)
        by_day.setdefault(day, set()).add(ip)
        by_hour.setdefault(int(row["hour"][11:13]), set()).add(ip)
        path = _plain_path(row["path"])
        if card := CARD_PATH.match(path):
            cards_seen.add(ip)
            cards.setdefault(int(card.group(1)), set()).add(ip)
        elif path == SPECIALISTS_PATH or path.startswith(SPECIALISTS_PATH + "/"):
            specialists.add(ip)
        elif path == HELPER_PATH:
            helper.add(ip)

    if first == last:
        series = [
            {"day": first, "hour": hour, "people": len(by_hour.get(hour, ()))}
            for hour in range(24)
        ]
    else:
        days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
        series = [
            {"day": day, "hour": None, "people": len(by_day.get(day.isoformat(), ()))}
            for day in days
        ]
    return {
        "series": series,
        "total": len(everyone),
        "before": len(before) if known else None,
        "cards": len(cards_seen),
        "specialists": len(specialists),
        "helper": len(helper),
        "top": _top_cards(conn, cards),
    }


def _top_cards(conn: sqlite3.Connection, cards: dict[int, set]) -> list[dict]:
    """Самые открываемые карточки. Удалённые с сайта пропускаются."""
    names = {
        row["id"]: row for row in conn.execute("SELECT id, name, city FROM providers")
    }
    rows = [
        {"id": pid, "name": names[pid]["name"], "city": names[pid]["city"],
         "people": len(ips)}
        for pid, ips in cards.items() if pid in names
    ]
    rows.sort(key=lambda row: (-row["people"], row["name"].casefold()))
    return rows[:TOP_CARDS]


def contacts(conn: sqlite3.Connection, first: date, last: date) -> dict:
    """Нажатия «Связаться» за срок, только проверенные.

    `since` - день, с которого счёт честный, если срок начинается раньше.
    `count` - None, если весь срок раньше этого дня: там мы числа не знаем,
    и ноль был бы неправдой.
    """
    row = conn.execute(
        "SELECT substr(datetime(MIN(created_at), '+5 hours'), 1, 10) AS day"
        " FROM contact_clicks WHERE is_kz IS NOT NULL"
    ).fetchone()
    started = date.fromisoformat(row["day"]) if row["day"] else None

    def count(begin: date, end: date) -> int:
        return conn.execute(
            "SELECT COUNT(*) FROM contact_clicks WHERE is_bot = 0 AND is_kz = 1"
            " AND created_at >= ? AND created_at < ?",
            crud.days_range(begin, end),
        ).fetchone()[0]

    before = days_before(first, last)
    return {
        "count": None if started and last < started else count(first, last),
        "since": started if started and started > first else None,
        # День начала считался не целиком, поэтому сравниваем только с тем,
        # что позже него.
        "before": count(*before) if started and started < before[0] else None,
    }


def applications(conn: sqlite3.Connection, first: date, last: date) -> dict:
    """Заявки на размещение за срок и за столько же дней до него."""

    def count(begin: date, end: date) -> int:
        return conn.execute(
            "SELECT COUNT(*) FROM applications WHERE created_at >= ? AND created_at < ?",
            crud.days_range(begin, end),
        ).fetchone()[0]

    return {"count": count(first, last), "before": count(*days_before(first, last))}


def reviews(conn: sqlite3.Connection, first: date, last: date) -> int:
    """Сколько отзывов оставили за срок, в любом состоянии."""
    return conn.execute(
        "SELECT COUNT(*) FROM reviews WHERE created_at >= ? AND created_at < ?",
        crud.days_range(first, last),
    ).fetchone()[0]


def money(conn: sqlite3.Connection, first: date, last: date, today: date) -> dict:
    """Получено за срок по дню оплаты и за весь нынешний месяц."""
    return {
        "count": int(conn.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM promo_payments"
            " WHERE paid_on >= ? AND paid_on <= ?",
            (first.isoformat(), last.isoformat()),
        ).fetchone()[0]),
        "month": crud.promo_money(conn, today.strftime("%Y-%m"))["month"],
    }
