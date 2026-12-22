"""Откуда пришёл посетитель: метки в ссылке и сайт, с которого перешли.

Источник определяется при каждом открытии страницы и пишется в журнал
посещений рядом с адресом страницы. Порядок такой:

1. Метка в ссылке (`utm_source`, по-старому `from`). Её ставим мы сами в
   ссылках для Threads, Instagram, WhatsApp, поэтому ей и верим первой.
2. Сайт, с которого перешли (заголовок Referer). Из него берётся только
   имя сайта - `google.com`, без остального адреса: полный адрес чужой
   страницы может содержать поисковый запрос или личные данные.
3. Встроенный браузер приложения по подписи браузера: Instagram, Threads и
   Facebook открывают ссылки у себя и часто не сообщают, откуда переход.
4. Ничего из этого нет - «без ссылки»: адрес ввели руками, открыли из
   закладки или из WhatsApp (WhatsApp откуда перешли не сообщает).

Переход между страницами самого сайта помечается как `internal` и в
таблицу «Откуда пришли» не идёт: это тот же человек, он уже пришёл.

Модуль без зависимостей от FastAPI и базы, чтобы тесты шли на любом Python.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

# Переход внутри сайта.
INTERNAL = "internal"
# Пришли без ссылки: WhatsApp, закладка, ввели адрес руками.
DIRECT = "direct"

# Свои адреса: переход с них - это навигация по сайту, а не приход. Адрес
# сервера цифрами здесь же: «перешли с него» присылают программы, которые
# обходят серверы по номерам, а не люди с какого-то другого сайта.
OWN_HOSTS = {"erekshe.kz", "erekshe-test.onrender.com", "212.116.233.87"}

# Какие источники в таблицу «Откуда пришли» не идут: записи до появления
# учёта, переходы внутри сайта и свои адреса. Свои перечислены отдельно,
# потому что адрес сервера с 20 по 22.12.2026 записывался как чужой сайт.
NOT_ARRIVALS = ("", INTERNAL, *sorted(OWN_HOSTS))

# Имя сайта -> источник. Сравнивается с концом имени, поэтому
# `l.instagram.com` и `www.google.kz` попадают куда надо.
HOST_SOURCES = (
    (("google.",), "google"),
    (("yandex.", "ya.ru"), "yandex"),
    (("instagram.com",), "instagram"),
    (("threads.net", "threads.com"), "threads"),
    (("facebook.com", "fb.com", "fb.me"), "facebook"),
    (("whatsapp.com", "wa.me"), "whatsapp"),
    (("t.me", "telegram.org", "telegram.me"), "telegram"),
    (("bing.com",), "bing"),
    (("mail.ru",), "mail.ru"),
    (("2gis.",), "2gis"),
    (("tiktok.com",), "tiktok"),
    (("youtube.com", "youtu.be"), "youtube"),
    (("vk.com",), "vk"),
)

# Android передаёт вместо сайта имя приложения: android-app://com.whatsapp/
ANDROID_APPS = {
    "com.google.android.googlequicksearchbox": "google",
    "com.google.android.gm": "gmail",
    "com.whatsapp": "whatsapp",
    "com.whatsapp.w4b": "whatsapp",
    "org.telegram.messenger": "telegram",
    "com.instagram.android": "instagram",
    "com.instagram.barcelona": "threads",
    "com.facebook.katana": "facebook",
    "ru.yandex.searchplugin": "yandex",
    "com.yandex.browser": "yandex",
}

# Короткие и разные написания одной метки - к одному имени.
SOURCE_ALIASES = {
    "ig": "instagram",
    "insta": "instagram",
    "wa": "whatsapp",
    "whatsup": "whatsapp",
    "tg": "telegram",
    "fb": "facebook",
    "yandex.ru": "yandex",
    "google.com": "google",
}

# Подписи для админки. Чего нет в списке, показывается как есть (имя сайта
# или метка).
LABELS = {
    "google": "Google",
    "yandex": "Яндекс",
    "instagram": "Instagram",
    "threads": "Threads",
    "facebook": "Facebook",
    "whatsapp": "WhatsApp",
    "telegram": "Telegram",
    "bing": "Bing",
    "mail.ru": "Mail.ru",
    "2gis": "2ГИС",
    "tiktok": "TikTok",
    "youtube": "YouTube",
    "vk": "ВКонтакте",
    "gmail": "Почта Gmail",
    DIRECT: "Без ссылки (WhatsApp, закладка, адрес вручную)",
}

_SAFE = re.compile(r"[^a-z0-9_.\-]+")


def clean_tag(value: str, limit: int = 60) -> str:
    """Метка из ссылки: строчными буквами, только латиница, цифры, `_.-`.

    Метку может подставить кто угодно, поэтому в журнал она идёт короткой
    и без лишних знаков.
    """
    value = _SAFE.sub("_", (value or "").strip().lower()).strip("_")
    return value[:limit]


def label(source: str) -> str:
    return LABELS.get(source, source)


def _host_source(host: str) -> str:
    for endings, source in HOST_SOURCES:
        for ending in endings:
            if ending.endswith("."):
                # «google.» - любой домен Google: google.com, google.kz.
                if host.startswith(ending) or ("." + ending) in host:
                    return source
            elif host == ending or host.endswith("." + ending):
                return source
    return host


def _agent_source(agent: str) -> str:
    """Встроенный браузер приложения по подписи браузера."""
    if "Barcelona" in agent:  # так называется браузер внутри Threads
        return "threads"
    if "Instagram" in agent:
        return "instagram"
    if "FBAN" in agent or "FBAV" in agent:
        return "facebook"
    return ""


def detect(
    referrer: str,
    params: dict,
    agent: str = "",
    own_host: str = "",
) -> dict:
    """Источник открытия страницы.

    Возвращает словарь с полями для журнала: `source`, `ref_host`,
    `utm_source`, `utm_medium`, `utm_campaign`.
    """
    utm_source = clean_tag(params.get("utm_source") or params.get("from") or "")
    utm_source = SOURCE_ALIASES.get(utm_source, utm_source)
    utm_medium = clean_tag(params.get("utm_medium") or "")
    utm_campaign = clean_tag(params.get("utm_campaign") or "")

    ref_host = ""
    ref_source = ""
    if referrer:
        parts = urlsplit(referrer.strip())
        host = (parts.hostname or "").lower()
        if parts.scheme == "android-app":
            ref_host = host[:100]
            ref_source = ANDROID_APPS.get(host, host)
        elif host:
            if host.startswith("www."):
                host = host[4:]
            ref_host = host[:100]
            own = set(OWN_HOSTS)
            if own_host:
                mine = own_host.lower().split(":")[0]
                own.add(mine[4:] if mine.startswith("www.") else mine)
            ref_source = INTERNAL if host in own else _host_source(host)

    if ref_source == INTERNAL:
        # Переход со своей же страницы - даже если в адресе осталась метка
        # (вернулись «назад» на страницу, куда пришли по ссылке): человек
        # уже пришёл, второй раз его не считаем.
        source = INTERNAL
    elif utm_source:
        source = utm_source
    elif ref_source:
        source = ref_source
    else:
        source = _agent_source(agent) or DIRECT

    return {
        "source": source[:60],
        "ref_host": ref_host,
        "utm_source": utm_source,
        "utm_medium": utm_medium,
        "utm_campaign": utm_campaign,
    }
