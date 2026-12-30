"""Новогоднее оформление: в какие дни оно стоит на сайте.

Решение владельца от 30.12.2026: оформление видно по 5 января включительно,
потом страница сама возвращается к обычному виду. Дни считаются по времени
Казахстана, а не по часам сервера.

Чтобы убрать оформление раньше срока, достаточно поставить NEW_YEAR_LAST_DAY
вчерашним днём. На следующий год поменять обе даты; год в поздравлении
берётся из второй.
"""

from __future__ import annotations

from datetime import date, datetime

from .timeutil import KZ_TIME

NEW_YEAR_FIRST_DAY = date(2026, 12, 30)
NEW_YEAR_LAST_DAY = date(2027, 1, 5)


def new_year_on(now: datetime | None = None) -> bool:
    today = (now or datetime.now(KZ_TIME)).astimezone(KZ_TIME).date()
    return NEW_YEAR_FIRST_DAY <= today <= NEW_YEAR_LAST_DAY
