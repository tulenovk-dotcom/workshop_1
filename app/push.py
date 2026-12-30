"""Кружок с числом на ярлыке админки и уведомления к нему.

Администратор добавляет админку на экран «Домой» и один раз разрешает
уведомления. Дальше о каждой новой заявке и новом отзыве сервер посылает на
это устройство короткое уведомление, а вместе с ним число для красного кружка.
Посылка идёт через службу уведомлений браузера (у Apple, Google, Mozilla или
Microsoft): это стандарт Web Push, отдельной регистрации он не требует.

Правила те же, что у оповещений в Телеграм (`app/notifications.py`):

1. **Сбой не мешает заявке и отзыву.** Отправка идёт отдельным потоком,
   ошибки остаются в журнале.
2. **Ничего личного в уведомлении нет**: ни имён, ни телефонов, только «новая
   заявка» и число. Уведомление видно на заблокированном экране.
3. **Адрес подписки не попадает в журнал**: по нему можно слать уведомления.

Содержимое шифруется по RFC 8291, сервер подписывается по RFC 8292 (VAPID).
Ключ подписи создаётся сам и лежит рядом с базой, как и ключ сессий. Если
пакета `cryptography` нет, сайт работает, просто кружка не будет.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import struct
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

try:
    from cryptography.hazmat.primitives import hashes, hmac, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, utils
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
except ImportError:  # pragma: no cover - зависит от сборки
    ec = None

from . import crud
from .database import db_session, read_or_create_secret

log = logging.getLogger("erekshe.push")

TIMEOUT = 10
# Сколько служба хранит уведомление, если телефон выключен.
TTL_SECONDS = 24 * 60 * 60
TOKEN_SECONDS = 12 * 60 * 60

# Порядок группы P-256: закрытый ключ - число от 1 до ORDER - 1.
ORDER = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551

# Службы уведомлений браузеров. Адрес подписки присылает браузер, и без
# списка сервер можно было бы заставить обращаться куда угодно.
PUSH_HOSTS = (
    "push.apple.com",
    "fcm.googleapis.com",
    "push.services.mozilla.com",
    "notify.windows.com",
)

TITLES = {
    "application": "Новая заявка",
    "review": "Новый отзыв",
    "surge": "Похоже, собирают номера",
    "test": "Проверка уведомлений",
}


def is_available() -> bool:
    return ec is not None


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def server_key():
    """Ключ подписи. Меняется ключ - все подписки перестают работать, и
    страница админки оформляет их заново при следующем открытии."""
    number = int(read_or_create_secret(".push_key"), 16)
    return ec.derive_private_key(number % (ORDER - 1) + 1, ec.SECP256R1())


def point(public_key) -> bytes:
    return public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )


def public_key() -> str:
    """Открытый ключ для браузера. Пусто - уведомления недоступны."""
    return b64(point(server_key().public_key())) if is_available() else ""


def valid_subscription(endpoint, p256dh, auth) -> bool:
    if not all(isinstance(part, str) for part in (endpoint, p256dh, auth)):
        return False
    try:
        address = urlsplit(endpoint)
        host, port = address.hostname or "", address.port
        keys_ok = len(unb64(p256dh)) == 65 and len(unb64(auth)) == 16
    except ValueError:
        return False
    return (
        len(endpoint) <= 1000
        and address.scheme == "https"
        and port in (None, 443)
        and any(host == known or host.endswith("." + known) for known in PUSH_HOSTS)
        and keys_ok
    )


def _hmac(key: bytes, data: bytes) -> bytes:
    mac = hmac.HMAC(key, hashes.SHA256())
    mac.update(data)
    return mac.finalize()


def encrypt(payload: bytes, p256dh: str, auth: str, *, salt=None, sender=None) -> bytes:
    """Зашифровать содержимое для одного браузера (RFC 8291, aes128gcm).
    `salt` и `sender` задаёт только тест: в работе они каждый раз новые."""
    salt = salt or os.urandom(16)
    sender = sender or ec.generate_private_key(ec.SECP256R1())
    receiver_point = unb64(p256dh)
    receiver = ec.EllipticCurvePublicKey.from_encoded_point(
        ec.SECP256R1(), receiver_point
    )
    sender_point = point(sender.public_key())

    shared = sender.exchange(ec.ECDH(), receiver)
    info = b"WebPush: info\x00" + receiver_point + sender_point + b"\x01"
    secret = _hmac(_hmac(unb64(auth), shared), info)
    base = _hmac(salt, secret)
    key = _hmac(base, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(base, b"Content-Encoding: nonce\x00\x01")[:12]

    # \x02 отмечает последнюю (и единственную) часть сообщения.
    body = AESGCM(key).encrypt(nonce, payload + b"\x02", None)
    return salt + struct.pack("!IB", 4096, len(sender_point)) + sender_point + body


def authorization(endpoint: str, subject: str, now: float | None = None) -> str:
    """Заголовок, по которому служба узнаёт наш сервер (RFC 8292)."""
    address = urlsplit(endpoint)
    key = server_key()
    header = {"typ": "JWT", "alg": "ES256"}
    claims = {
        "aud": f"https://{address.netloc}",
        "exp": int(now or time.time()) + TOKEN_SECONDS,
        "sub": subject,
    }
    text = ".".join(
        b64(json.dumps(part, separators=(",", ":")).encode()) for part in (header, claims)
    )
    r, s = utils.decode_dss_signature(
        key.sign(text.encode(), ec.ECDSA(hashes.SHA256()))
    )
    signature = b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return f"vapid t={text}.{signature}, k={b64(point(key.public_key()))}"


def message(kind: str, waiting: int) -> dict:
    """Что покажет устройство: заголовок, строка под ним и число в кружке."""
    if kind == "surge":
        return {
            "title": TITLES[kind],
            "body": "Много нажатий «Связаться» с разных адресов. Проверка включена.",
            "count": waiting,
        }
    return {
        "title": TITLES[kind],
        "body": f"Ждут проверки: {waiting}" if waiting else "Всё проверено.",
        "count": waiting,
    }


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Служба отвечает сразу; уводить запрос на другой адрес ей незачем."""

    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(NoRedirect)


def send(subscription, payload: dict, subject: str) -> tuple[bool, int]:
    """Послать одно уведомление. Возвращает «принято» и код ответа службы
    (0 - до службы не достучались)."""
    try:
        request = urllib.request.Request(
            subscription["endpoint"],
            data=encrypt(
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                subscription["p256dh"],
                subscription["auth"],
            ),
            headers={
                "Authorization": authorization(subscription["endpoint"], subject),
                "Content-Encoding": "aes128gcm",
                "Content-Type": "application/octet-stream",
                "TTL": str(TTL_SECONDS),
                "Urgency": "high",
                # Телефон был выключен - придёт одно последнее уведомление
                # с верным числом, а не вся очередь.
                "Topic": "moderation",
            },
            method="POST",
        )
        with _opener.open(request, timeout=TIMEOUT) as response:
            return True, response.status
    except urllib.error.HTTPError as error:
        log.warning("Служба уведомлений ответила %s.", error.code)
        return False, error.code
    except Exception as error:
        log.warning("Уведомление не отправлено: %s", type(error).__name__)
        return False, 0


def send_all(kind: str, subject: str, only: str | None = None) -> int:
    """Послать уведомление на все подключённые устройства или только на
    одно (`only` - его адрес). Возвращает, сколько принято. Подписки, которых больше нет, убираются."""
    with db_session() as conn:
        subscriptions = [dict(row) for row in crud.push_subscriptions(conn)]
        if only is not None:
            subscriptions = [s for s in subscriptions if s["endpoint"] == only]
        waiting = crud.waiting_count(conn)
    accepted = 0
    for subscription in subscriptions:
        ok, status = send(subscription, message(kind, waiting), subject)
        accepted += ok
        # 404 и 410 значат, что подписки больше нет: ярлык удалили или
        # уведомления запретили.
        if status in (404, 410):
            with db_session() as conn:
                crud.delete_push_subscription(conn, subscription["endpoint"])
    return accepted


def _send_and_log(kind: str, subject: str) -> None:
    try:
        send_all(kind, subject)
    except Exception as error:
        log.warning("Уведомления не отправлены: %s", type(error).__name__)


def notify(kind: str, subject: str) -> None:
    """Уведомить в фоне. Звать после того, как запись сохранена в базе:
    число для кружка поток читает оттуда."""
    if is_available():
        threading.Thread(
            target=_send_and_log, args=(kind, subject), name="web-push", daemon=True
        ).start()
