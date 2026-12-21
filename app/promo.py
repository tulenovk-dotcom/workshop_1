"""Блок платных мест: кто стоит наверху каталога и когда меняется.

Правила решены с владельцем и записаны здесь в одном месте, чтобы их было
видно целиком:

- в блоке не больше пяти карточек;
- блок показывается при любом числе найденных мест: продвижение продаётся
  во всех городах, даже где карточек пока мало (решение владельца,
  16.11.2026). Раньше был порог в шесть карточек;
- в блок попадают только те, кто подходит под фильтры родителя и у кого
  оплаченный срок ещё не кончился. Реклама отбирается после фильтров, а не
  до: платное место из другого города родителю не нужно, а центру не нужен
  показ не своему покупателю;
- если оплативших пятеро или меньше, в блоке стоят все, но порядок не
  закреплён: раз в три часа карточки меняются местами по кругу, и первое
  место по очереди достаётся каждому;
- если оплативших больше пяти, окно из пяти едет по очереди и сдвигается
  каждый час, плюс ещё на одного в сутки. Без суточной добавки при числе
  оплативших, которое делит сутки нацело (двенадцать, восемь, шесть), за
  каждым навсегда закрепились бы одни и те же часы, и кому-то доставалась
  бы только ночь;
- очередь идёт по номеру записи: кто раньше появился в каталоге, тот ближе
  к началу. Порядок постоянный, поэтому и расписание предсказуемое;
- карточки с проверенными документами без продвижения стоят первыми в
  обычном списке и тоже меняются местами по кругу раз в три часа: иначе
  первой всегда была бы одна и та же (решение владельца, 16.12.2026);
- новая карточка с продвижением первые три часа стоит в блоке первой, а
  потом встаёт в общую очередь (решение владельца, 21.12.2026). «Новая» -
  та, у которой продвижения не было или оно кончилось, а теперь оплачено.
  Продление действующего срока часы не перезапускает. Если новых
  несколько, выше та, что оплачена позже;
- кто сейчас не в блоке, остаётся в обычном списке на своём месте. Из
  списка в блок карточка не копируется, а переносится: дважды на одной
  странице её быть не должно.

Время берётся по Казахстану: иначе блок менялся бы в пять утра, и «сегодня»
на сайте не совпадало бы с «сегодня» у администратора.
"""

from datetime import date, datetime, timedelta, timezone
from math import gcd

from .timeutil import KZ_TIME

# Сколько карточек стоит в блоке. С 19.11.2026 пять: было три, расширено
# по решению владельца, чтобы платных мест хватало на всех оплативших.
BLOCK_SIZE = 5

# Через сколько часов карточки в блоке меняются местами.
SHIFT_HOURS = 3

# Сколько часов новая карточка с продвижением стоит в блоке первой.
FRESH_HOURS = 3


def now_local() -> datetime:
    return datetime.now(KZ_TIME)


def is_paid(row, today: str) -> bool:
    """Оплачен ли показ у этой записи на сегодня."""
    until = ""
    try:
        until = (row["promo_until"] or "").strip()
    except (IndexError, KeyError, TypeError):
        return False
    return bool(until) and until >= today


def started_at(row):
    """Когда у карточки началось продвижение. None - неизвестно."""
    try:
        text = (row["promo_started_at"] or "").strip()
    except (IndexError, KeyError, TypeError):
        return None
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


def is_fresh(row, moment: datetime) -> bool:
    """Продвижение началось меньше трёх часов назад."""
    start = started_at(row)
    if start is None:
        return False
    age = moment - start
    return timedelta(0) <= age < timedelta(hours=FRESH_HOURS)


def order_step(moment: datetime) -> int:
    """Номер трёхчасового окна в сквозной нумерации.

    Внутри окна порядок в блоке не меняется. Сутки сдвигают очередь не
    ровно на восемь окон, а на одиннадцать: восемь делятся и на двоих
    оплативших, и на четверых, и тогда за каждым навсегда закрепились бы
    одни и те же часы - один всегда первый утром, другой всегда первый
    ночью. Одиннадцать не делится ни на два, ни на три, поэтому очередь
    каждый день съезжает.
    """
    windows_per_day = 24 // SHIFT_HOURS
    return (
        moment.date().toordinal() * (windows_per_day + 3)
        + moment.hour // SHIFT_HOURS
    )


def _flag(row, name: str) -> bool:
    """Отметка у записи. Нет такого поля - значит, и отметки нет."""
    try:
        return bool(row[name])
    except (IndexError, KeyError, TypeError):
        return False


def rotate_verified(rows, moment: datetime, keep_pinned: bool = False):
    """Меняет местами проверенные карточки обычного списка.

    Сдвиг по кругу раз в три часа. Проверенные меняются только между
    собой: занятые ими места в списке остаются за ними, остальные
    карточки не двигаются. Оценка внутри этой группы на порядок не
    влияет, очередь идёт по номеру записи.

    keep_pinned - список по одному городу: закреплённая карточка там
    стоит первой, и в очереди она не участвует.
    """
    rows = list(rows)
    places = [
        i for i, r in enumerate(rows)
        if _flag(r, "docs_verified")
        and not (keep_pinned and _flag(r, "is_pinned"))
    ]
    count = len(places)
    if count < 2:
        return rows

    # Сутки сдвигают очередь на число, у которого нет общих делителей с
    # числом карточек. Иначе за кем-то навсегда закрепились бы одни и те
    # же часы, например только ночь.
    windows_per_day = 24 // SHIFT_HOURS
    per_day = windows_per_day + 1
    while gcd(per_day, count) != 1:
        per_day += 1
    start = (
        moment.date().toordinal() * per_day + moment.hour // SHIFT_HOURS
    ) % count

    queue = sorted((rows[i] for i in places), key=lambda r: r["id"])
    for n, place in enumerate(places):
        rows[place] = queue[(start + n) % count]
    return rows


def split(rows, moment: datetime = None, keep_pinned: bool = False):
    """Делит найденные карточки на блок платных мест и обычный список.

    Возвращает пару: карточки блока и всё остальное. В остальном порядок
    прежний, только проверенные карточки меняются местами между собой.
    Пустой блок означает, что показывать его не надо совсем.
    """
    moment = moment or now_local()
    today = moment.date().isoformat()
    rows = list(rows)

    paid = [r for r in rows if is_paid(r, today)]
    if not paid:
        return [], rotate_verified(rows, moment, keep_pinned)

    # Новые с продвижением - первыми, свежие выше. Остальные места блока
    # делятся по обычной очереди среди прочих оплативших.
    fresh = sorted(
        (r for r in paid if is_fresh(r, moment)),
        key=lambda r: (started_at(r), r["id"]),
        reverse=True,
    )[:BLOCK_SIZE]
    fresh_ids = {r["id"] for r in fresh}
    paid = [r for r in paid if r["id"] not in fresh_ids]
    room = BLOCK_SIZE - len(fresh)

    if not paid or room == 0:
        block = list(fresh)
    elif len(paid) <= room:
        # Все оплатившие помещаются в блок, и выбирать не из кого. Но
        # первое место в блоке видно лучше остальных, поэтому порядок
        # сдвигается по кругу раз в три часа: иначе один купивший стоял
        # бы первым всегда, а другой - никогда.
        paid = sorted(paid, key=lambda r: r["id"])
        start = order_step(moment) % len(paid)
        block = fresh + [paid[(start + i) % len(paid)] for i in range(len(paid))]
    else:
        paid = sorted(paid, key=lambda r: r["id"])
        # Час даёт сдвиг на одного, сутки - ещё на одного сверх часов.
        step = moment.date().toordinal() * 25 + moment.hour
        start = step % len(paid)
        block = fresh + [paid[(start + i) % len(paid)] for i in range(room)]

    chosen = {r["id"] for r in block}
    rest = [r for r in rows if r["id"] not in chosen]
    return block, rotate_verified(rest, moment, keep_pinned)


def promo_allowed(city) -> bool:
    """Можно ли предложить продвижение в этом городе.

    С 16.11.2026 продвижение предлагается во всех городах, в том числе
    вписанных вручную через «Другой город». Нужен только сам город.
    """
    return bool((city or "").strip())


# --- Сравнение с обычной карточкой ------------------------------------------
#
# Само по себе «три открытия» ничего не говорит: много это или мало, видно
# только рядом с обычной карточкой. Но складывать всё подряд нельзя -
# оплатившие появились на сайте позже остальных, и у тех, кто висит месяц,
# открытий больше просто потому, что они дольше на виду. Поэтому счёт идёт
# на день: сколько получает карточка за один день, а потом это умножается
# на возраст той строки, с которой сравниваем.


def days_online(born: str, window_start: date, today: date) -> int:
    """Сколько дней карточка была на сайте внутри окна.

    Окно - тот срок, за который вообще известны числа (журнал посещений
    живёт 30 дней). Карточка, заведённая позже начала окна, считается со
    дня своего появления, иначе её средние занижаются в разы.

    Непонятная дата появления - значит, карточка была тут всё окно: так
    среднее занижается, а не завышается, и обычная карточка не выглядит
    лучше, чем есть.
    """
    first = window_start
    try:
        born_day = date.fromisoformat((born or "")[:10])
    except ValueError:
        born_day = None
    if born_day and born_day > window_start:
        first = born_day
    if first > today:
        return 1
    return max(1, (today - first).days + 1)


def usual_per_day(ids, counts, born_by_id, window_start: date, today: date) -> float:
    """Сколько в среднем получает за день карточка без продвижения.

    Среднее берётся из дневных долей каждой карточки, а не делением общей
    суммы на общее число дней: иначе одна старая и популярная карточка
    перевесила бы десяток обычных.
    """
    ids = [pid for pid in ids]
    if not ids:
        return 0.0
    total = 0.0
    for pid in ids:
        days = days_online(born_by_id.get(pid, ""), window_start, today)
        total += counts.get(pid, 0) / float(days)
    return total / len(ids)


def usual_for_days(rate: float, days: int) -> float:
    """Сколько обычная карточка набрала бы за столько же дней."""
    return max(0.0, rate) * max(0, days)


def usual_text(value: float) -> str:
    """Число для подписи «обычно ...».

    Доли тут не нужны: администратору важно «примерно столько же» или
    «заметно больше», а не второй знак после запятой. Всё, что меньше
    половины, честнее назвать словами, чем округлить до нуля: ноль читался
    бы как «обычная карточка не получает ничего».
    """
    if value <= 0:
        return "0"
    if value < 0.5:
        return "меньше 1"
    return str(int(round(value)))
