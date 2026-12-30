"""Защита номеров от программ, которые обходят каталог.

30.12.2026 программа за сорок минут обошла весь каталог через сотни обычных
казахстанских адресов. Предел «столько-то номеров с одного адреса» её не
заметил: с каждого адреса было всего по нескольку открытий. Отсюда два
правила, которые смотрят не на адрес.

1. **Ключ нажатия.** Ссылка на WhatsApp в странице ведёт на `/go` без ключа и
   номера не даёт. Ключ лежит рядом, и подставляет его скрипт `go.js` в момент
   нажатия. Человек разницы не видит, а программа, которая просто ходит по
   ссылкам, получает карточку с кнопкой подтверждения.
2. **Наплыв.** Если за десять минут контакты открыло больше разных адресов,
   чем бывает у людей, сайт на время просит незнакомых посетителей
   подтвердить, что они не робот.

Всё лежит в памяти процесса: адреса в базу отсюда не попадают, перезапуск
начинает счёт заново. Модуль ни от чего в приложении не зависит.
"""

import hashlib
import hmac
import threading
import time

# Сколько живёт ключ. Карточку держат открытой и день, и два - кнопка должна
# работать. Просроченный ключ не ошибка: человек увидит подтверждение.
KEY_SECONDS = 3 * 24 * 60 * 60

# Обычно за весь день на кнопки связи нажимают около 20 раз, в лучший день
# (29.12.2026, 233 посетителя) - 24. Двенадцать разных адресов за десять
# минут людьми быть не могут; при обходе 30.12.2026 их было около семидесяти.
SURGE_ADDRESSES = 12
SURGE_WINDOW_SECONDS = 10 * 60
# Сколько держится проверка после последнего признака наплыва.
SURGE_HOLD_SECONDS = 30 * 60


def _sign(secret, card_id, stamp):
    text = "go:%s:%s" % (card_id, stamp)
    return hmac.new(secret.encode(), text.encode(), hashlib.sha256).hexdigest()[:24]


def make_key(secret, card_id, now=None):
    """Ключ для кнопки связи одной карточки."""
    stamp = int(time.time() if now is None else now)
    return "%d.%s" % (stamp, _sign(secret, card_id, stamp))


def key_is_good(secret, card_id, key, now=None):
    """Наш ли это ключ, от этой ли карточки и не устарел ли."""
    stamp, dot, sign = (key or "").partition(".")
    if not dot or not (stamp.isascii() and stamp.isdigit()) or len(stamp) > 12:
        return False
    age = (time.time() if now is None else now) - int(stamp)
    if not -60 <= age <= KEY_SECONDS:
        return False
    return hmac.compare_digest(sign.encode(), _sign(secret, card_id, int(stamp)).encode())


class Surge:
    """Замечает, что контакты открывает слишком много разных адресов."""

    def __init__(self, addresses=SURGE_ADDRESSES, window=SURGE_WINDOW_SECONDS,
                 hold=SURGE_HOLD_SECONDS, clock=time.monotonic):
        self.addresses = addresses
        self.window = window
        self.hold = hold
        self._clock = clock
        self._seen = {}
        self._until = None
        self._lock = threading.Lock()

    def hit(self, address):
        """Отметить открытый контакт. True - наплыв начался именно сейчас."""
        now = self._clock()
        with self._lock:
            self._seen[address] = now
            self._seen = {
                a: t for a, t in self._seen.items() if now - t < self.window
            }
            if len(self._seen) < self.addresses:
                return False
            started = self._until is None or now >= self._until
            self._until = now + self.hold
            return started

    def active(self):
        with self._lock:
            return self._until is not None and self._clock() < self._until
