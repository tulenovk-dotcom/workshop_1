"""Блок «Ещё места в этом городе» внизу карточки.

Зачем: если место не подошло по цене или возрасту, у человека под рукой
есть куда пойти дальше, а не только кнопка «назад».

Правила (решены с владельцем 26.12.2026):

- только тот же город и пересекающийся возраст детей;
- выше те, у кого больше общих методов с открытой карточкой, потом тот же
  вид места. При равенстве остаётся порядок каталога;
- в карточке с оплаченным продвижением блока нет: центр платит за внимание
  к себе, и показывать под ним соседей нечестно;
- тестовые записи не показываются под настоящими.
"""

from . import promo

# Сколько мест в блоке.
LIMIT = 3


def age_range(provider) -> tuple[int, int]:
    """Возраст детей с открытыми границами вместо пустых полей."""
    low, high = provider["age_from"], provider["age_to"]
    return (0 if low is None else low, 200 if high is None else high)


def pick(provider, candidates, methods_map, today: str, limit: int = LIMIT) -> list:
    """Выбрать похожие места из `candidates` - карточек того же города.

    `methods_map` - методы по номеру карточки, вместе с самой открытой.
    """
    if promo.is_paid(provider, today):
        return []

    def codes(row) -> set:
        return {m["code"] for m in methods_map.get(row["id"], [])}

    own = codes(provider)
    suitable = [
        row for row in candidates
        if row["id"] != provider["id"]
        and (provider["is_test"] or not row["is_test"])
    ]
    # Сортировка устойчивая: у равных сохраняется порядок каталога.
    suitable.sort(key=lambda row: (
        -len(own & codes(row)),
        row["provider_type"] != provider["provider_type"],
    ))
    return suitable[:limit]
