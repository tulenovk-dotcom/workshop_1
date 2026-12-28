"""Ограничение частоты для кнопок связи.

Зачем: номер телефона и ссылку в WhatsApp сайт отдаёт только по нажатию.
Человек нажимает несколько раз за визит, а программа-сборщик - сотни раз
подряд. Счётчик ниже пропускает первых и останавливает вторых.

Устройство простое и без зависимостей: в памяти процесса для каждого адреса
хранится время последних обращений за окно. Перезапуск сайта счётчик
обнуляет - это не страшно, сборщик просто упрётся в лимит заново.
Сами адреса нигде не сохраняются и в базу не попадают.
"""

import ipaddress
import threading
import time
from datetime import datetime

from .timeutil import KZ_TIME

CONTACT_WINDOW_SECONDS = 60
# 30 нажатий в минуту с одного адреса. Человеку хватает с большим запасом,
# даже если за одним адресом сидят многие (мобильный оператор, офис).
CONTACT_MAX_HITS = 30

# Не больше стольких разных карточек в день с одного адреса, у которых открыли
# телефон или WhatsApp. По журналу посещений за месяц (28.11-28.12.2026) никто
# из казахстанских посетителей не открывал за день больше 24 карточек, если не
# считать трёх дней с программной проверкой всего каталога.
CONTACT_DAILY_CARDS = 30


class RateLimiter:
    def __init__(self, max_hits: int, window_seconds: float, clock=time.monotonic):
        self.max_hits = max_hits
        self.window = window_seconds
        self._clock = clock
        self._hits = {}
        self._lock = threading.Lock()
        self._calls = 0

    def allow(self, key: str) -> bool:
        """Отметить обращение и ответить, укладывается ли оно в лимит."""
        now = self._clock()
        with self._lock:
            recent = [t for t in self._hits.get(key, []) if now - t < self.window]
            if len(recent) >= self.max_hits:
                self._hits[key] = recent
                return False
            recent.append(now)
            self._hits[key] = recent
            self._calls += 1
            if self._calls % 500 == 0:
                self._forget_old(now)
            return True

    def _forget_old(self, now: float) -> None:
        # Чтобы память не росла: адреса без свежих обращений выбрасываем.
        stale = [k for k, v in self._hits.items() if not v or now - v[-1] >= self.window]
        for key in stale:
            del self._hits[key]


def network_key(ip: str) -> str:
    """Адрес, по которому считаем день.

    У IPv6 одному устройству достаётся целая сеть /64, и адрес внутри неё
    меняется сам. Считаем сеть, иначе предел обходится без усилий.
    """
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if address.version == 6:
        return str(ipaddress.ip_network((address, 64), strict=False))
    return ip


def kz_today():
    return datetime.now(KZ_TIME).date()


class DailyCardLimiter:
    """Сколько разных карточек за день открыл один адрес.

    Повторное нажатие на ту же карточку не считается и проходит всегда.
    В полночь по Казахстану счёт начинается заново. Всё лежит в памяти, как и
    у счётчика выше: перезапуск обнуляет день, зато адреса нигде не хранятся.
    """

    def __init__(self, max_cards: int, today=kz_today):
        self.max_cards = max_cards
        self._today = today
        self._day = None
        self._cards = {}
        self._lock = threading.Lock()

    def allow(self, ip: str, card_id: int) -> bool:
        key = network_key(ip)
        today = self._today()
        with self._lock:
            if today != self._day:
                self._day = today
                self._cards = {}
            cards = self._cards.setdefault(key, set())
            if card_id in cards:
                return True
            if len(cards) >= self.max_cards:
                return False
            cards.add(card_id)
            return True


contact_limiter = RateLimiter(CONTACT_MAX_HITS, CONTACT_WINDOW_SECONDS)
