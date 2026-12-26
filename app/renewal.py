"""Напоминания о продлении продвижения: кому и когда писать, и что.

Правило, о котором договорились с владельцем (09.12.2026):

- **Первое сообщение** - когда до конца срока осталось не больше
  `payments.DUE_SOON_DAYS` дней (или срок уже кончился, но не больше
  `payments.DUE_PAST_DAYS` дней назад). В нём аналитика по карточке:
  показы наверху каталога, открытия карточки и нажатия «Связаться» в
  сравнении с карточкой без продвижения, - и предложение продлить.
- **Повтор каждые `REPEAT_EVERY_DAYS` дня**, пока человек не ответил.
- **Ответил - повторы прекращаются.** Отметку «ответил» ставит
  администратор (или, позже, сам WhatsApp через официальный канал).
- **Продлил - всё начинается заново для нового срока**: отправки и ответ
  помнят срок, о котором шла речь, а новый срок с ним не совпадает.
- **Чтобы не надоедать**: не больше `MAX_MESSAGES` сообщений об одном
  сроке и никаких повторов позже `STOP_AFTER_END_DAYS` дней после конца.

Модуль чистый: ни базы, ни приложения. Его читает тест на старом Python,
поэтому записи типов `str | None` здесь нет.
"""

from datetime import date
from urllib.parse import quote

from . import payments
from .reference import PROMO_PLANS

# Через сколько дней повторять, если человек молчит.
REPEAT_EVERY_DAYS = 3

# Сколько всего сообщений об одном сроке: первое и три повтора.
MAX_MESSAGES = 4

# Сколько дней после конца срока ещё можно повторять.
STOP_AFTER_END_DAYS = 3

FIRST = "first"
REPEAT = "repeat"


def _days(values):
    """Список дат отправки: строки и даты вперемешку - в даты, мусор мимо."""
    result = []
    for value in values or ():
        if isinstance(value, date):
            result.append(value)
            continue
        day = payments.parse_day((value or "")[:10])
        if day:
            result.append(day)
    return sorted(result)


def next_step(until, sent_on, replied, today=None):
    """Что делать сегодня с этой карточкой: FIRST, REPEAT или None.

    `sent_on` - даты, когда писали именно об этом сроке; `replied` - ответил
    ли человек про этот срок.
    """
    today = today or payments.today_local()
    left = payments.days_left(until, today)
    if left is None or replied:
        return None
    sent = _days(sent_on)
    if not sent:
        if -payments.DUE_PAST_DAYS <= left <= payments.DUE_SOON_DAYS:
            return FIRST
        return None
    if len(sent) >= MAX_MESSAGES or left < -STOP_AFTER_END_DAYS:
        return None
    if (today - sent[-1]).days >= REPEAT_EVERY_DAYS:
        return REPEAT
    return None


def next_date(until, sent_on, replied, today=None):
    """Когда будет следующий повтор, если сегодня писать не надо.

    None - повторов больше не будет. Нужна, чтобы в админке было видно
    «следующее напоминание 12.12», а не гадать.
    """
    today = today or payments.today_local()
    left = payments.days_left(until, today)
    sent = _days(sent_on)
    if left is None or replied or not sent or len(sent) >= MAX_MESSAGES:
        return None
    day = date.fromordinal(sent[-1].toordinal() + REPEAT_EVERY_DAYS)
    end = payments.parse_day(until)
    if (day - end).days > STOP_AFTER_END_DAYS:
        return None
    return day


# --- Тексты ------------------------------------------------------------------
#
# Тексты для разных карточек и разных повторов не одинаковые: WhatsApp
# охотнее блокирует номер, который рассылает одно и то же слово в слово.


def plans_line():
    return ", ".join(
        "%s - %s ₸" % (plan["label"], "{:,}".format(plan["price"]).replace(",", " "))
        for plan in PROMO_PLANS
    )


def _status(until, left):
    day = payments.parse_day(until)
    shown = day.strftime("%d.%m") if day else until
    if left is None:
        return ""
    if left > 0:
        return "действует до %s (осталось %d %s)" % (shown, left, payments.plural_days(left))
    if left == 0:
        return "заканчивается сегодня, %s" % shown
    return "закончилось %s, и карточка вернулась в обычный список" % shown


# Во сколько раз число должно быть больше обычного, чтобы сравнение
# попало в текст. Решено владельцем 11.12.2026: «13, обычно 10» клиент
# читает как «продвижение почти ничего не даёт», такое не пишем.
COMPARE_MIN_RATIO = 1.5


def _big_difference(value, usual):
    try:
        usual_number = float(usual)
    except (TypeError, ValueError):
        return False
    value = float(value or 0)
    if usual_number <= 0:
        return False
    return value >= usual_number * COMPARE_MIN_RATIO


def _compare(value, usual):
    """« У карточек без продвижения обычно 3.» или пусто.

    Сравнение пишется, только когда продвижение заметно лучше обычного
    (в COMPARE_MIN_RATIO раз и больше). Иначе человек видит просто число.
    """
    if not _big_difference(value, usual):
        return ""
    return " У карточек без продвижения обычно %s." % usual


def _has_numbers(stats):
    return any(int(stats.get(key) or 0) for key in ("shows", "opens", "clicks"))


def first_text(name, until, stats, today=None, days=30):
    """Первое сообщение: аналитика и предложение продлить.

    `stats` - словарь shows, opens, clicks, opens_usual, clicks_usual за
    последние `days` дней, как на странице «Оплаты». `clicks` = None -
    нажатия за этот срок ещё не посчитаны, строки о них не будет.
    """
    left = payments.days_left(until, today)
    lines = [
        "Здравствуйте! Это erekshe.kz, каталог помощи детям с РАС.",
        "Продвижение карточки «%s» %s." % (name, _status(until, left)),
        "",
    ]
    if _has_numbers(stats):
        lines += [
            "За последние %d дней:" % days,
            "- %s раз ваша карточка стояла в блоке наверху каталога вашего"
            " города. Там показываются только карточки с продвижением."
            % stats.get("shows", 0),
            "- %s раз родители открыли вашу карточку.%s"
            % (stats.get("opens", 0), _compare(stats.get("opens", 0), stats.get("opens_usual"))),
        ]
        # None - нажатия за весь этот срок ещё не посчитаны, о них молчим.
        if stats.get("clicks", 0) is not None:
            lines.append(
                "- %s раз родители нажали «Связаться», чтобы написать или позвонить вам.%s"
                % (stats.get("clicks", 0), _compare(stats.get("clicks", 0), stats.get("clicks_usual")))
            )
        lines.append("")
    else:
        # Чисел пока нет (например, показы ещё не считались) - нули клиенту
        # не показываем, говорим о том, что даёт продвижение.
        lines += [
            "С продвижением карточка стоит наверху каталога в вашем городе,"
            " и родители видят её первой.",
            "",
        ]
    lines += [
        "Продлить можно на %s." % plans_line(),
        "Продлеваем? Если да, пришлю, куда оплатить.",
    ]
    return "\n".join(lines)


REPEAT_OPENERS = (
    "Здравствуйте! Напоминаю про продвижение карточки «%s» на erekshe.kz.",
    "Добрый день! Пишу ещё раз насчёт карточки «%s» на erekshe.kz.",
    "Здравствуйте! Это снова erekshe.kz, про карточку «%s».",
)


def repeat_text(name, until, stats, number, today=None, days=30):
    """Повтор: короче первого, но с теми же числами. `number` - какой это
    повтор по счёту (1, 2, 3); от него зависит первая фраза."""
    left = payments.days_left(until, today)
    opener = REPEAT_OPENERS[(max(1, number) - 1) % len(REPEAT_OPENERS)] % name
    lines = [opener, "Продвижение %s." % _status(until, left)]
    if _has_numbers(stats):
        numbers = "За %d дней: %s показов наверху каталога, %s открытий карточки" % (
            days, stats.get("shows", 0), stats.get("opens", 0)
        )
        if stats.get("clicks", 0) is not None:
            numbers += ", %s нажатий «Связаться»" % stats.get("clicks", 0)
        lines.append(numbers + ".")
    lines.append("Продлить: %s. Подскажите, продлеваем?" % plans_line())
    return "\n".join(lines)


def message(step, name, until, stats, sent_count, today=None, days=30):
    if step == FIRST:
        return first_text(name, until, stats, today, days)
    return repeat_text(name, until, stats, max(1, sent_count), today, days)


def wa_url(number, text):
    """Ссылка wa.me с готовым текстом. Пусто, если номера нет."""
    digits = "".join(ch for ch in (number or "") if ch.isdigit())
    if not digits:
        return ""
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    return "https://wa.me/%s?text=%s" % (digits, quote(text, safe=""))
