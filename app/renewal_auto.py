"""Агент напоминаний о продлении: сам пишет в WhatsApp и сам ставит статусы.

Владелец решил (09.12.2026): писать со своего номера WhatsApp, без кнопок
в админке. Номер подключается к сервису Green API как ещё одно устройство
(как WhatsApp на компьютере), сайт отправляет через него сообщения и
читает входящие. Кому и что писать, решает `app/renewal.py`; здесь только
отправка, проверка ответов и расписание.

Включается переменными окружения (без них агент молчит, а блок в админке
работает по-старому, кнопками):

- `GREEN_API_INSTANCE`, `GREEN_API_TOKEN` - номер подключения и ключ из
  личного кабинета Green API. Ключ секретный: по нему пишут от имени
  владельца. Место ему - только файл переменных на сервере.
- `GREEN_API_URL` - адрес сервиса из того же кабинета (у каждого
  подключения свой), по умолчанию https://api.green-api.com.
- `RENEWAL_AUTO=1` - разрешение отправлять. Без него агент только
  проверяет ответы, но ничего не шлёт: так подключение можно проверить,
  не написав ни одному клиенту.

Чтобы номер не заблокировали, агент ведёт себя как человек, а не как
рассылка:

- пишет только днём, с `WORK_FROM` до `WORK_TILL` по Казахстану;
- одно сообщение за проход, проходы раз в `CHECK_EVERY` минут - значит,
  между сообщениями не меньше 20 минут;
- не больше `DAILY_LIMIT` сообщений в день;
- только тем, кто уже платил за продвижение, и никогда тестовым записям;
- текст у каждого свой (числа по карточке, разные первые фразы повторов).

Ответ клиента ищется во входящих за последние дни: если с номера карточки
пришло что-то после первого напоминания об этом сроке, ставится «ответил»,
и повторы прекращаются. Владельцу в Телеграм приходит, кому отправлено и
кто ответил - отвечать клиенту про оплату он будет сам.

Работает в фоне внутри сайта, как обновление справочника мест: отдельного
планировщика в проекте нет, а сайт запущен одним процессом.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from . import crud, notifications, payments, promo, renewal
from .database import db_session
from .timeutil import KZ_TIME

log = logging.getLogger(__name__)

WORK_FROM = 10
WORK_TILL = 19
DAILY_LIMIT = 8
CHECK_EVERY = 20  # минут
FIRST_DELAY = 5  # минут после запуска сайта
REPLY_LOOKBACK_MINUTES = 7 * 24 * 60
TIMEOUT = 20

_started = False
_lock = threading.Lock()
last_run = {"at": "", "result": ""}


# --- Настройки -----------------------------------------------------------------


def instance() -> str:
    return os.environ.get("GREEN_API_INSTANCE", "").strip()


def token() -> str:
    return os.environ.get("GREEN_API_TOKEN", "").strip()


def base_url() -> str:
    return (os.environ.get("GREEN_API_URL", "").strip() or "https://api.green-api.com").rstrip("/")


def is_configured() -> bool:
    return bool(instance() and token())


def sending_enabled() -> bool:
    return is_configured() and os.environ.get("RENEWAL_AUTO", "") == "1"


def status() -> dict:
    """Для админки: включён ли агент и что он делал последним."""
    return {
        "configured": is_configured(),
        "sending": sending_enabled(),
        "daily_limit": DAILY_LIMIT,
        "work_from": WORK_FROM,
        "work_till": WORK_TILL,
        "last_at": last_run["at"],
        "last_result": last_run["result"],
    }


# --- Запросы к Green API -------------------------------------------------------


def _call(method: str, payload: dict | None = None, query: str = ""):
    """Запрос к Green API. Возвращает (ответ, ошибка). Ключ в журнал не
    попадает: он стоит в адресе, поэтому адрес не выводится никогда."""
    url = f"{base_url()}/waInstance{instance()}/{method}/{token()}"
    if query:
        url += "?" + query
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers,
                                     method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return json.loads(response.read().decode("utf-8", "replace") or "null"), ""
    except urllib.error.HTTPError as error:
        return None, f"Green API ответил {error.code}"
    except Exception as error:  # сеть, таймаут, неожиданный ответ
        return None, type(error).__name__


def chat_id(number: str) -> str:
    digits = renewal.wa_digits(number)
    return f"{digits}@c.us" if digits else ""


def send_text(number: str, text: str):
    """Отправить сообщение. (получилось, причина)."""
    chat = chat_id(number)
    if not chat:
        return False, "нет номера WhatsApp"
    answer, error = _call("sendMessage", {"chatId": chat, "message": text})
    if error:
        return False, error
    if not isinstance(answer, dict) or not answer.get("idMessage"):
        return False, "ответ без номера сообщения"
    return True, ""


def incoming_since():
    """Кто писал нам за последние дни: номер (только цифры) -> время
    последнего входящего, по Гринвичу. None - не удалось узнать."""
    answer, error = _call(
        "lastIncomingMessages", query=f"minutes={REPLY_LOOKBACK_MINUTES}"
    )
    if error or not isinstance(answer, list):
        return None
    result = {}
    for item in answer:
        chat = str(item.get("chatId") or "")
        if not chat.endswith("@c.us"):
            continue  # группы и рассылки - не ответ клиента
        digits = chat.split("@", 1)[0]
        try:
            moment = datetime.fromtimestamp(int(item.get("timestamp") or 0), timezone.utc)
        except (TypeError, ValueError, OSError):
            continue
        if digits not in result or moment > result[digits]:
            result[digits] = moment
    return result


# --- Числа для текста ----------------------------------------------------------


def payoff_numbers(conn, paid_ids, today):
    """Показы, открытия и нажатия за 30 дней по каждой платной карточке и
    сколько за столько же дней набрала бы обычная. То же, что таблица
    «Что дало продвижение» на странице «Оплаты»."""
    days_total = crud.VISIT_LOG_DAYS
    shows = crud.promo_views_by_provider(conn, days_total)
    opens = crud.provider_card_views(conn, days_total)
    clicks = crud.contact_clicks_counts(conn, days_total)
    starts = crud.provider_start_days(conn)
    window_start = today - timedelta(days=days_total - 1)
    paid_ids = set(paid_ids)
    free_ids = [pid for pid in starts if pid not in paid_ids]
    opens_rate = promo.usual_per_day(free_ids, opens, starts, window_start, today)
    clicks_rate = promo.usual_per_day(free_ids, clicks, starts, window_start, today)
    result = {}
    for pid in paid_ids:
        days = promo.days_online(starts.get(pid, ""), window_start, today)
        result[pid] = {
            "shows": shows.get(pid, 0),
            "opens": opens.get(pid, 0),
            "clicks": clicks.get(pid, 0),
            "days": days,
            "opens_usual": promo.usual_text(promo.usual_for_days(opens_rate, days)),
            "clicks_usual": promo.usual_text(promo.usual_for_days(clicks_rate, days)),
        }
    return result, len(free_ids)


# --- Один проход ---------------------------------------------------------------


def _first_sent(sent_at):
    moments = []
    for value in sent_at:
        try:
            moment = datetime.fromisoformat(value)
        except (TypeError, ValueError):
            continue
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        moments.append(moment)
    return min(moments) if moments else None


def check_replies(conn, rows, sends):
    """Поставить «ответил» тем, кто написал после первого напоминания.
    Возвращает названия ответивших."""
    waiting = []
    for row in rows:
        sent_at = sends.get(row["id"], [])
        state = renewal.state(row, sent_at)
        if state["replied"] or not state["sent_count"] or not sent_at:
            continue
        digits = renewal.wa_digits(row["whatsapp"])
        if digits:
            waiting.append((row, digits, _first_sent(sent_at)))
    if not waiting:
        return []
    incoming = incoming_since()
    if incoming is None:
        return []
    replied = []
    for row, digits, first in waiting:
        moment = incoming.get(digits)
        if moment and first and moment > first:
            crud.mark_promo_replied(conn, row["id"])
            replied.append(row["name"])
    return replied


def sent_today(sends_all, today):
    return sum(
        1 for values in sends_all for value in values
        if renewal.local_day(value) == today
    )


def run_once(now=None) -> str:
    """Один проход агента. Возвращает, что сделано, - для журнала и админки."""
    if not is_configured():
        return "не подключён"
    now_local = now or datetime.now(KZ_TIME)
    today = now_local.date()
    with db_session() as conn:
        rows = [row for row in crud.promo_providers(conn) if not row["is_test"]]
        sends = crud.promo_reminder_days(conn)
        replied = check_replies(conn, rows, sends)
    for name in replied:
        notifications.send_in_background(
            f"Клиент ответил на напоминание о продлении: {name}. "
            "Повторы остановлены, ответьте ему в WhatsApp.",
            "renewal-replied",
        )
    done = [f"ответили: {', '.join(replied)}"] if replied else []

    if not sending_enabled():
        return "; ".join(done + ["отправка выключена"])
    if not (WORK_FROM <= now_local.hour < WORK_TILL):
        return "; ".join(done + ["не рабочее время"])

    with db_session() as conn:
        rows = [row for row in crud.promo_providers(conn) if not row["is_test"]]
        sends = [r["sent_at"] for r in conn.execute("SELECT sent_at FROM promo_reminders WHERE channel = 'api' ORDER BY id DESC LIMIT 50")]
        if sent_today([sends], today) >= DAILY_LIMIT:
            return "; ".join(done + ["дневной предел"])
        current = crud.promo_reminder_days(conn)
        due = []
        for row in rows:
            state = renewal.state(row, current.get(row["id"], []), today)
            if state["step"] and renewal.wa_digits(row["whatsapp"]):
                due.append((payments.days_left(row["promo_until"], today), row, state))
        if not due:
            return "; ".join(done + ["писать некому"])
        due.sort(key=lambda item: item[0])
        _, row, state = due[0]
        numbers, _ = payoff_numbers(conn, [r["id"] for r in rows], today)
        text = renewal.message(
            state["step"], row["name"], row["promo_until"],
            numbers.get(row["id"], {}), state["sent_count"], today, crud.VISIT_LOG_DAYS,
        )
        ok, reason = send_text(row["whatsapp"], text)
        if ok:
            crud.add_promo_reminder(conn, row["id"], state["step"], channel="api")
    kind = "первое" if state["step"] == renewal.FIRST else f"повтор {state['sent_count']}"
    if ok:
        notifications.send_in_background(
            f"Отправил напоминание о продлении ({kind}): {row['name']}.",
            "renewal-sent",
        )
        return "; ".join(done + [f"отправлено: {row['name']} ({kind})"])
    notifications.send_in_background(
        f"Не смог отправить напоминание {row['name']}: {reason}. "
        "Проверьте, подключён ли WhatsApp в Green API.",
        "renewal-error",
    )
    return "; ".join(done + [f"ошибка: {reason}"])


def _loop() -> None:
    time.sleep(FIRST_DELAY * 60)
    while True:
        with _lock:
            try:
                result = run_once()
            except Exception:
                log.exception("Агент напоминаний о продлении упал")
                result = "сбой, см. журнал"
            last_run["at"] = crud.now_iso()
            last_run["result"] = result
            log.info("Напоминания о продлении: %s", result)
        time.sleep(CHECK_EVERY * 60)


def start_background() -> bool:
    """Запустить агента в фоне. True, если запущен."""
    global _started
    if _started or not is_configured():
        return False
    _started = True
    threading.Thread(target=_loop, name="renewal-auto", daemon=True).start()
    return True
