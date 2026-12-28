"""Файл /robots.txt: кому из роботов можно ходить по сайту и куда.

Это просьба, а не замок: добросовестные роботы её соблюдают, остальные нет.
Модуль отдельный и без зависимостей, чтобы живой вариант файла проверял тест:
тестовый стенд закрыт целиком, и увидеть его там нельзя.
"""

# Роботы, которые собирают страницы для обучения ИИ. Названия сверены
# 28.12.2026 с официальными страницами их владельцев.
#
# Поисковых роботов здесь быть не должно, в том числе поисковых роботов ИИ:
# OAI-SearchBot, ChatGPT-User, Claude-SearchBot, Claude-User, PerplexityBot,
# meta-webindexer, Amzn-SearchBot. Через них сайт находят люди.
#
# Google-Extended не закрыт намеренно: кроме обучения он отвечает и за то,
# может ли Gemini опираться на страницы сайта в ответах людям.
AI_TRAINING_BOTS = (
    "GPTBot",              # OpenAI
    "ClaudeBot",           # Anthropic
    "CCBot",               # Common Crawl, открытый архив для обучения
    "meta-externalagent",  # Meta
    "Applebot-Extended",   # Apple; на поиск Siri и Spotlight не влияет
    "Amazonbot",           # Amazon
)


def robots_txt(site_url, closed):
    """Текст файла. closed - сайт закрыт целиком (тестовый стенд)."""
    if closed:
        return "User-agent: *\nDisallow: /\n"
    # Одна группа на всех: несколько User-agent подряд делят общее правило.
    training = "".join(f"User-agent: {name}\n" for name in AI_TRAINING_BOTS)
    # Админка закрыта и так - без пароля туда не войти, - но и звать в неё
    # робота незачем: он будет ходить по страницам входа и ничего не найдёт.
    return (
        "User-agent: *\n"
        "Disallow: /admin\n"
        # Кнопки связи ведут через /go, и робот, пройдя по ним, накрутил бы
        # счётчик переходов. Пометка is_bot ловит известных роботов, но не
        # всех, поэтому проще туда не звать.
        "Disallow: /go\n"
        "Disallow: /kk/go\n"
        # Нажатия на рекламный баннер - по той же причине.
        "Disallow: /ad\n"
        "Disallow: /kk/ad\n"
        "\n"
        f"{training}"
        "Disallow: /\n"
        "\n"
        f"Sitemap: {site_url}/sitemap.xml\n"
    )
