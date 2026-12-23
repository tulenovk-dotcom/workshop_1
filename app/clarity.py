"""Microsoft Clarity: записи визитов и карты нажатий.

Это чужой счётчик, данные уходят в Microsoft, поэтому запись включается по
белому списку страниц. Новая страница по умолчанию не записывается: чтобы
она попала в Clarity, её шаблон надо добавить сюда осознанно.

Не записываются: админка, анкета специалиста, обращение о персональных
данных, помощник «Помогите выбрать» (там возраст ребёнка и что беспокоит,
а на странице обещано, что ответы никуда не сохраняются) и поиск словами -
в строку поиска могут вписать что угодно, а она видна в адресе страницы.
"""

# Код проекта из панели Clarity. Не секрет: он виден в коде любой страницы.
# Пустая строка выключает Clarity на всём сайте.
CLARITY_PROJECT_ID = "zxiq5n1wdb"

RECORDED_TEMPLATES = frozenset({
    "index.html",
    "provider.html",
    "city.html",
    "direction.html",
    "methods.html",
    "early_signs.html",
    "free_help.html",
    "safety.html",
    "about.html",
})


def should_record(template: str, method: str, search: str, is_admin: bool) -> bool:
    """Записывать ли эту страницу.

    method - только GET: ответ на POST показывает карточку уже с номером
    телефона. is_admin - владелец сайта, его визиты исказили бы картину.
    """
    return (
        template in RECORDED_TEMPLATES
        and method == "GET"
        and not search.strip()
        and not is_admin
    )
