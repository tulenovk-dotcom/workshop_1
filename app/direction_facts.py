"""Короткие ответы внизу страницы «город + логопеды».

Всё считается по карточкам, которые стоят на этой же странице, и руками
не пишется: добавилась карточка или сменилась цена - ответ поменялся сам.
Чего в карточках не хватает, о том страница молчит.
"""

from __future__ import annotations

from statistics import median_low

# По одной-двум ценам говорить «обычно» нельзя.
MIN_PRICES = 3

# Возраст, о котором родители спрашивают чаще всего: речь ещё не появилась.
EARLY_AGE = 2


def lesson_prices(providers) -> dict | None:
    """Самая низкая и обычная цена занятия, обе «от».

    Берём только нижнюю границу: верхняя у центров часто оказывается ценой
    за месяц («6 000–120 000 ₸ за занятие»). «Обычная» - середина списка,
    а не среднее: одна карточка со 110 000 ₸ её не сдвинет.
    """
    prices = [
        p["price_from"] for p in providers
        if p["pricing"] != "free" and p["price_from"]
    ]
    if len(prices) < MIN_PRICES:
        return None
    return {"low": min(prices), "usual": median_low(prices)}


def early_count(providers) -> int:
    """Сколько мест прямо указали, что берут детей двух лет.

    «До 14 лет» без нижней границы не считаем: с какого возраста, там
    не сказано.
    """
    return sum(
        1 for p in providers
        if p["age_from"] is not None
        and p["age_from"] <= EARLY_AGE
        and (p["age_to"] is None or p["age_to"] >= EARLY_AGE)
    )
