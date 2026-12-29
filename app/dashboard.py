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
from datetime import date, datetime, timedelta

from . import crud
from .timeutil import KZ_TIME

# За сколько дней рисуется график. Дольше журнал посещений не живёт.
CHART_DAYS = crud.VISIT_LOG_DAYS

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


def people(conn: sqlite3.Connection, today: date, in_kz=None) -> dict:
    """Сколько разных людей заходило и что они открывали."""
    first = today - timedelta(days=CHART_DAYS - 1)
    country = crud._country_filter(conn, in_kz)
    rows = conn.execute(
        "SELECT DISTINCT ip, substr(datetime(created_at, '+5 hours'), 1, 10) AS day,"
        " path FROM visit_log WHERE is_bot = 0"
        f" AND created_at >= ? AND created_at < ?{country}",
        crud.days_range(first, today),
    ).fetchall()

    by_day: dict[str, set] = {}
    week, before, cards_seen, specialists, helper = set(), set(), set(), set(), set()
    cards: dict[int, set] = {}
    week_start = (today - timedelta(days=6)).isoformat()
    before_start = (today - timedelta(days=13)).isoformat()
    for row in rows:
        ip, day = row["ip"], row["day"]
        by_day.setdefault(day, set()).add(ip)
        if day < week_start:
            if day >= before_start:
                before.add(ip)
            continue
        week.add(ip)
        path = _plain_path(row["path"])
        if card := CARD_PATH.match(path):
            cards_seen.add(ip)
            cards.setdefault(int(card.group(1)), set()).add(ip)
        elif path == SPECIALISTS_PATH or path.startswith(SPECIALISTS_PATH + "/"):
            specialists.add(ip)
        elif path == HELPER_PATH:
            helper.add(ip)

    series = []
    for back in range(CHART_DAYS - 1, -1, -1):
        day = today - timedelta(days=back)
        series.append({"day": day, "people": len(by_day.get(day.isoformat(), ()))})
    return {
        "series": series,
        "today": series[-1]["people"],
        "yesterday": series[-2]["people"],
        "week": len(week),
        "week_before": len(before),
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


def contacts(conn: sqlite3.Connection, today: date) -> dict:
    """Нажатия «Связаться» за 7 дней, только проверенные.

    Пока с начала честного счёта не прошло семи дней, вместо «за 7 дней»
    возвращается день начала (`since`), а сравнивать ещё не с чем.
    """
    row = conn.execute(
        "SELECT substr(datetime(MIN(created_at), '+5 hours'), 1, 10) AS day"
        " FROM contact_clicks WHERE is_kz IS NOT NULL"
    ).fetchone()
    started = date.fromisoformat(row["day"]) if row["day"] else None
    week_start = today - timedelta(days=6)
    before_start = week_start - timedelta(days=7)

    def count(first: date, last: date) -> int:
        return conn.execute(
            "SELECT COUNT(*) FROM contact_clicks WHERE is_bot = 0 AND is_kz = 1"
            " AND created_at >= ? AND created_at < ?",
            crud.days_range(first, last),
        ).fetchone()[0]

    return {
        "count": count(week_start, today),
        "since": started if started and started > week_start else None,
        "before": (
            count(before_start, week_start - timedelta(days=1))
            if started and started < before_start else None
        ),
    }


def applications(conn: sqlite3.Connection, today: date) -> dict:
    """Заявки на размещение за 7 дней и за семь дней до них."""
    week_start = today - timedelta(days=6)

    def count(first: date, last: date) -> int:
        return conn.execute(
            "SELECT COUNT(*) FROM applications WHERE created_at >= ? AND created_at < ?",
            crud.days_range(first, last),
        ).fetchone()[0]

    return {
        "week": count(week_start, today),
        "before": count(week_start - timedelta(days=7), week_start - timedelta(days=1)),
    }


def money(conn: sqlite3.Connection, today: date) -> dict:
    """Получено за этот месяц и за прошлый."""
    previous = today.replace(day=1) - timedelta(days=1)
    return {
        "month": crud.promo_money(conn, today.strftime("%Y-%m"))["month"],
        "before": crud.promo_money(conn, previous.strftime("%Y-%m"))["month"],
        "before_month": previous.month,
    }


def today_local() -> date:
    return datetime.now(KZ_TIME).date()
