import json
import logging
import os
import re
import secrets
import time
import zlib
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path
from urllib.parse import quote

from fastapi import Body, FastAPI, Form, HTTPException, Query, Request
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from starlette.middleware.sessions import SessionMiddleware

from . import ads, crud, dashboard, growth, payments, promo, push, renewal, geo, similar, sources
from . import documents as docs
from .direction_facts import early_count, lesson_prices
from .clarity import CLARITY_PROJECT_ID, should_record
from .database import DB_PATH, db_session, init_db, read_or_create_secret
from .notifications import is_configured as telegram_configured, notify_new_application
from .holiday import NEW_YEAR_LAST_DAY, new_year_on
from .i18n import (
    DEFAULT_LANGUAGE,
    LANGUAGES,
    is_supported,
    localized_field,
    translate,
)
from .guard import Surge, key_is_good, make_key
from .ratelimit import CONTACT_DAILY_CARDS, DailyCardLimiter, contact_limiter, network_key
from .robots import robots_txt
from .personal_data import (
    CONSENT_PURPOSES,
    CONSENT_TEXTS,
    POLICY_UPDATED,
    POLICY_VERSION,
    SUBJECT_TYPES,
    hash_ip,
    health_markers,
    mask_contact,
    mask_email,
    mask_phone,
    short_hash,
)
from .reference import (
    ADMIN_PHONE,
    PROMO_PLANS,
    PROMO_PLAN_CODES,
    promo_plan,
    promo_price_ends_soon,
    AGE_RANGE_BOUNDS,
    AGE_RANGES,
    APPLICANT_KINDS,
    APPLICATION_STATUSES,
    APPLICATION_STATUSES_MANUAL,
    CITIES,
    DOCUMENT_KINDS,
    DOCUMENT_STATUSES,
    CITY_BY_SLUG,
    CITY_NAMES,
    CITY_NAMES_KK,
    CITY_OTHER,
    CITY_PAGES,
    CONCERN_CODES,
    CONCERNS,
    DIRECTION_MIN_CARDS,
    DIRECTION_PAGES,
    direction_matches,
    EVIDENCE_LEVELS,
    MEDICAL_SPECIALTIES,
    OFFERED_EVIDENCE_LEVELS,
    ORGANIZATION_TYPES,
    PRICING,
    PROVIDER_TYPES,
    REQUEST_ANSWER_DAYS,
    REQUEST_KINDS,
    REQUEST_KINDS_NEED_DETAILS,
    REQUEST_STATUSES,
    SPECIALTIES,
    TYPES_WITH_SPECIALTY,
    normalize_city,
)
from .seed import seed_if_empty
from .thumbs import UPLOAD_NAME, UPLOAD_URL, make_thumb, remove_thumb, thumb_url
from .timeutil import KZ_TIME, local_date, local_time
from .useragent import device_from_agent, looks_like_bot
from .version import current_commit

log = logging.getLogger("app")

BASE_DIR = Path(__file__).resolve().parent

# На хостинге загруженные файлы лежат на подключённом диске, локально -
# внутри проекта. Адрес в браузере в обоих случаях один: /static/uploads/.
UPLOAD_DIR = Path(os.environ.get("UPLOAD_DIR") or BASE_DIR / "static" / "uploads")

MAX_LOGO_BYTES = 2 * 1024 * 1024
MAX_APPLICATIONS_PER_HOUR = 3

# Пароля по умолчанию нет: без заданных переменных вход в админку закрыт.
ADMIN_LOGIN = os.environ.get("ADMIN_LOGIN", "")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
ADMIN_ENABLED = bool(ADMIN_LOGIN and ADMIN_PASSWORD)

# Перебор пароля к админке: пять неудач с адреса - и он ждёт четверть часа.
LOGIN_MAX_ATTEMPTS = 5
LOGIN_WINDOW_SECONDS = 15 * 60
LOGIN_BLOCK_SECONDS = 15 * 60

SHOW_TEST_BANNER = os.environ.get("SHOW_TEST_BANNER") == "1"

# Уведомление о тестовом режиме: тонкая полоса над шапкой и окно при первом
# визите. С 15.10.2026 выключено по умолчанию: сайт работает в обычном режиме.
# Вернуть уведомление можно без правки кода - задать TEST_NOTICE=1 в настройках
# сервера.
TEST_NOTICE = os.environ.get("TEST_NOTICE") == "1"
NOINDEX = os.environ.get("NOINDEX") == "1"

# На закрытом от поисковиков адресе (тестовый стенд) Clarity выключен:
# иначе проверки правок попадают в записи вперемешку с посетителями.
CLARITY_ID = "" if NOINDEX else CLARITY_PROJECT_ID

# Оповещения о новых заявках уходят владельцу в Телеграм. Без переменных
# TELEGRAM_BOT_TOKEN и TELEGRAM_CHAT_ID заявки принимаются как раньше,
# просто сообщение не отправляется. Молча такое оставлять нельзя: со
# стороны «оповещения не настроены» и «оповещения сломались» выглядят
# одинаково, поэтому при запуске это видно в журнале.
if not telegram_configured():
    log.warning(
        "Оповещения в Телеграм выключены: не заданы TELEGRAM_BOT_TOKEN"
        " и TELEGRAM_CHAT_ID. Новые заявки будут приходить только в админку."
    )

# Демонстрационные записи наливаются в пустую базу только по явной просьбе.
# На боевом сервере переменной нет, и каталог начинается с чистого листа.
# Исключение - тестовый стенд: Render сам сообщает приложению адрес сервиса
# в RENDER_EXTERNAL_HOSTNAME, и только на адресе стенда записи наливаются
# без переменной. Сравнение по полному адресу: на боевом сервере (не Render)
# этой переменной нет, и выдуманные центры туда попасть не могут.
TEST_STAND_HOST = "erekshe-test.onrender.com"
IS_TEST_STAND = os.environ.get("RENDER_EXTERNAL_HOSTNAME", "") == TEST_STAND_HOST
SEED_DEMO = os.environ.get("SEED_DEMO") == "1" or IS_TEST_STAND

# Дневной предел номеров с одного адреса. На стенде всего 22 карточки, до
# тридцати там не дойти, поэтому предел меньше: иначе сообщение о нём
# нельзя было бы увидеть до живого сайта.
daily_cards = DailyCardLimiter(10 if IS_TEST_STAND else CONTACT_DAILY_CARDS)

# Замечает наплыв: контакты открывает больше разных адресов, чем бывает людей.
contact_surge = Surge()

# Cookie администратора уходит только по HTTPS, когда сайт за TLS.
# Локально по http флаг выключен, иначе вход не работал бы.
COOKIE_SECURE = os.environ.get("COOKIE_SECURE") == "1"

# Адрес сайта: нужен для ссылок в sitemap.xml и для Open Graph, где
# относительные адреса не годятся.
SITE_URL = (os.environ.get("SITE_URL") or "https://erekshe.kz").rstrip("/")

MAX_REQUESTS_PER_HOUR = 3


# Стоит ли верить заголовку X-Forwarded-For.
#
# За nginx или балансировщиком адрес подключения у всех посетителей один -
# настоящий лежит в заголовке. Напрямую заголовку верить нельзя: его
# подделает кто угодно и обойдёт счётчики заявок, отзывов и блокировку
# перебора пароля. Поэтому доверие включается только вручную, и включать
# его можно, лишь когда до приложения действительно нельзя достучаться
# мимо прокси. Раньше оно включалось само по переменной RENDER - для
# своего сервера такой подсказки нет, и угадывать мы не беремся.
TRUST_PROXY_HEADERS = os.environ.get("TRUST_PROXY_HEADERS") == "1"

REDIRECT = 303


def load_secret_key() -> str:
    """Ключ подписи cookie администратора.

    Хранится между запусками, иначе каждая перезагрузка процесса обнуляет
    сессию. Без переменной окружения ключ лежит в файле рядом с базой; на
    хостинге без постоянного диска такой файл исчезает при перезапуске
    сервиса, поэтому в логах об этом сказано.
    """
    if key := os.environ.get("SECRET_KEY"):
        return key
    log.warning(
        "SECRET_KEY не задан: ключ взят из файла %s рядом с базой."
        " Задайте переменную SECRET_KEY, иначе после перезапуска сервиса"
        " администратору придётся входить заново.",
        DB_PATH.parent / ".secret_key",
    )
    return read_or_create_secret(".secret_key")


SECRET_KEY = load_secret_key()

# Схема API и страницы /docs, /redoc выключены: публичному каталогу они
# не нужны, а показывать посторонним список админских адресов незачем.
app = FastAPI(
    title="Каталог помощи детям с РАС в Казахстане",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
app.add_middleware(
    SessionMiddleware, secret_key=SECRET_KEY, https_only=COOKIE_SECURE
)
# Папка загрузок монтируется первой: иначе её перехватит общий /static,
# который смотрит только внутрь проекта.
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

templates = Jinja2Templates(directory=BASE_DIR / "templates")


@app.get("/thumb/{name}")
def upload_thumb(name: str):
    """Уменьшенная копия фото или логотипа карточки (см. app/thumbs.py).
    Не вышло уменьшить - отправляем за оригиналом, картинка не пропадает."""
    if not UPLOAD_NAME.fullmatch(name) or not (UPLOAD_DIR / name).is_file():
        raise HTTPException(status_code=404, detail="Картинка не найдена")
    path = make_thumb(UPLOAD_DIR, name)
    if path is None:
        return RedirectResponse(UPLOAD_URL + name, status_code=302)
    return FileResponse(
        path, media_type="image/webp",
        headers={"Cache-Control": "public, max-age=2592000"},
    )


def format_price(value) -> str:
    if value is None:
        return ""
    return f"{int(value):,}".replace(",", " ")


def wa_link(value: str | None) -> str:
    digits = re.sub(r"\D", "", value or "")
    return f"https://wa.me/{digits}" if digits else ""


def site_link(value: str | None) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    return value if value.startswith(("http://", "https://")) else f"https://{value}"


def instagram_link(value: str | None) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    if value.startswith(("http://", "https://")):
        return value
    return f"https://instagram.com/{value.lstrip('@')}"


def request_ip(request: Request) -> str:
    """Адрес посетителя - для счётчиков отзывов, заявок и попыток входа.

    За балансировщиком берём первый адрес из X-Forwarded-For: там стоит тот,
    кто обратился к сайту, дальше идут промежуточные узлы.
    """
    if TRUST_PROXY_HEADERS:
        forwarded = request.headers.get("x-forwarded-for", "")
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    return request.client.host if request.client else "unknown"


def request_ip_hash(request: Request) -> str:
    """Хеш адреса: только он попадает в базу и в счётчики частоты."""
    return hash_ip(request_ip(request))


def user_agent(request: Request) -> str:
    return request.headers.get("user-agent", "")[:300]


# --- Счётчик посещений ------------------------------------------------------

# Считаются открытия страниц, а не посетители: посетитель не помечается ни
# в базе, ни в памяти, и второе открытие с того же устройства идёт наравне
# с первым. Отличить одного человека от другого сайт при этом не может -
# и не должен.

# Админка - это администратор, а не посетитель, и в счёт не идёт.
UNCOUNTED_PREFIXES = (
    "/static", "/thumb/", "/admin", "/favicon", "/robots.txt", "/sitemap.xml",
    "/site.webmanifest",
)

# День, в который журнал посещений чистили в последний раз.
_visit_cleanup_day = ""


@app.middleware("http")
async def language_prefix(request: Request, call_next):
    """Срезает «/kk» с начала адреса и помечает запрос как казахский.

    Делается до выбора маршрута, поэтому все обработчики остаются прежними:
    они видят адрес без префикса и не знают про языки вовсе.
    """
    path = request.scope["path"]

    # Адреса прежнего сайта на этом домене. Поисковик их помнит и ходит
    # проверять; отвечаем «удалено навсегда», чтобы он забыл их насовсем.
    if path in GONE_PATHS or path.startswith(GONE_PREFIXES):
        return PlainTextResponse("Страница удалена", status_code=410)

    # Русской версии с префиксом /ru не бывает: русская живёт без префикса.
    # Ссылки на /ru/ где-то встречаются, поэтому уводим на настоящий адрес.
    if path == RU_PREFIX or path.startswith(RU_PREFIX + "/"):
        target = path[len(RU_PREFIX):] or "/"
        if request.url.query:
            target += "?" + request.url.query
        return RedirectResponse(target, status_code=301)

    # Старый способ выбора языка - параметр ?lang=kk. Он успел побывать на
    # боевом сайте, поэтому уводим с него постоянным редиректом, а не просто
    # перестаём понимать: ссылки могли куда-то попасть.
    if request.query_params.get("lang"):
        rest = [
            f"{key}={value}"
            for key, value in request.query_params.multi_items()
            if key != "lang"
        ]
        target = path
        if request.query_params.get("lang") != DEFAULT_LANGUAGE:
            target = f"{KK_PREFIX}/" if path == "/" else KK_PREFIX + path
        if rest:
            target += "?" + "&".join(rest)
        return RedirectResponse(target, status_code=301)

    if path == KK_PREFIX:
        return RedirectResponse(KK_PREFIX + "/", status_code=301)

    if path.startswith(KK_PREFIX + "/"):
        rest = path[len(KK_PREFIX):]
        # Админки, статики и служебных файлов на казахском не бывает: они
        # одни на весь сайт. Иначе у каждой страницы появился бы двойник.
        if rest.startswith(NO_PREFIX_PATHS):
            return PlainTextResponse("Страница не найдена", status_code=404)
        request.scope["path"] = rest
        request.scope["lang_prefix"] = KK_PREFIX

    return await call_next(request)


@app.middleware("http")
async def count_visit(request: Request, call_next):
    """Считает открытия страниц сайта по дням.

    Считаются только успешно открытые страницы: не картинки, не формы,
    не перенаправления и не ошибки.
    """
    response = await call_next(request)
    if request.method != "GET" or response.status_code != 200:
        return response
    if request.url.path.startswith(UNCOUNTED_PREFIXES):
        return response
    if not response.headers.get("content-type", "").startswith("text/html"):
        return response
    global _visit_cleanup_day
    agent = user_agent(request)
    ip = request_ip(request)
    # Робот - не только тот, кто честно подписался. Заходы с адресов,
    # принадлежащих хостингам и облакам, - это чьи-то программы: из
    # дата-центра человек в интернет не выходит. Подпись браузера при этом
    # бывает самой обычной, поэтому одной её мало.
    is_bot = looks_like_bot(agent) or geo.hosting(ip)
    day = crud.visit_day()
    try:
        with db_session() as conn:
            # Счётчик по дням - только люди: по нему строится график.
            if not is_bot:
                crud.record_visit(conn, day)
            # В журнал попадают все, но робот помечен. Так ошибку в отсеве
            # видно и можно откатить, а не обнаружить по пропаже записей.
            crud.record_page_view(
                conn,
                ip,
                request.url.path,
                agent,
                device_from_agent(agent),
                is_bot,
                sources.detect(
                    request.headers.get("referer", ""),
                    dict(request.query_params),
                    agent,
                    request.headers.get("host", ""),
                ),
                from_kazakhstan(ip),
            )
            # Адрес обходит карточки подряд - это программа, даже если она
            # назвалась обычным браузером. Метим и то, что успело записаться.
            if not is_bot and "/providers/" in request.url.path:
                crud.mark_card_sweep(conn, ip)
                # Тот же обход, но разложенный на сотни адресов.
                crud.mark_wave_now(conn)
            # Чистка журнала - раз в сутки, при первом посещении нового дня.
            # Отдельного планировщика в проекте нет, а привязка к запуску
            # сайта срок хранения не выдержит: сервер работает неделями.
            if day != _visit_cleanup_day:
                _visit_cleanup_day = day
                # Сначала свод открытий по вчерашний день включительно,
                # потом чистка: иначе удалённые записи унесли бы с собой
                # дни, которых в своде ещё нет.
                rolled = crud.rollup_card_views(conn, day)
                crud.rollup_traffic(conn, day, kazakhstan_check())
                if rolled:
                    log.info("Дней в своде открытий прибавилось: %s", rolled)
                removed = crud.cleanup_visit_log(conn)
                if removed:
                    log.info("Удалено записей журнала посещений: %s", removed)
    except Exception:
        # Счётчик не должен ронять страницу: лучше потерять одну запись,
        # чем показать человеку ошибку вместо каталога.
        log.warning("Не удалось записать посещение", exc_info=True)
    return response


def record_click(conn, request: Request, provider_id: int, kind: str, src: str) -> None:
    """Записать нажатие кнопки связи с пометками «робот» и «из Казахстана».

    Мерка та же, что у открытий карточек: подпись браузера, владелец адреса,
    обход карточек подряд и страна. Иначе переходы и открытия считались бы
    по-разному, и доля получалась бы кривой.
    """
    ip = request_ip(request)
    is_bot = (
        looks_like_bot(user_agent(request))
        or geo.hosting(ip)
        or crud.card_sweep(conn, ip)
    )
    crud.record_contact_click(
        conn, provider_id, kind, src, is_bot, from_kazakhstan(ip)
    )


def from_kazakhstan(ip: str) -> bool:
    """Считать ли адрес казахстанским. Без справочника мест - да: иначе
    счётчики молча встали бы на нуле."""
    in_kz = kazakhstan_check()
    return in_kz is None or in_kz(ip)


def count_promo_views(conn, request: Request, promoted) -> None:
    """Отметить, что блок продвижения показался этому человеку.

    Считаются только живые люди: робот ничего не покупает, и платить за
    его «просмотр» центру не за что. Мерка та же, что у счётчика
    посещений, - подпись браузера плюс владелец адреса.

    Счётчик не должен ронять каталог: если запись не удалась, человек всё
    равно видит страницу, а в журнал уходит предупреждение.
    """
    if not promoted:
        return
    agent = user_agent(request)
    if looks_like_bot(agent) or geo.hosting(request_ip(request)):
        return
    try:
        crud.record_promo_views(conn, [p["id"] for p in promoted], crud.visit_day())
    except Exception:
        log.warning("Не удалось записать показ блока продвижения", exc_info=True)


def consent_data(subject_type: str, record_id: int, request: Request) -> dict:
    """Отметка о согласии: что человек видел, когда и с какой страницы."""
    return {
        "subject_type": subject_type,
        "record_id": record_id,
        "purpose": CONSENT_PURPOSES[subject_type],
        "policy_version": POLICY_VERSION,
        "consent_text": CONSENT_TEXTS[subject_type],
        "ip_hash": request_ip_hash(request),
        "user_agent": user_agent(request),
    }


# Счётчик живёт в памяти процесса: отдельная таблица тут лишняя, а при
# перезапуске блокировки и так пора забывать. На нескольких процессах
# каждый будет считать своё - для стенда этого достаточно.
_login_failures: dict[str, list[float]] = {}
_login_blocked_until: dict[str, float] = {}


def login_block_seconds_left(ip: str) -> int:
    """Сколько секунд осталось ждать этому адресу. 0 - можно пробовать."""
    until = _login_blocked_until.get(ip, 0.0)
    left = until - time.time()
    if left <= 0:
        _login_blocked_until.pop(ip, None)
        return 0
    return int(left) + 1


def register_login_failure(ip: str) -> None:
    now = time.time()
    # Старые неудачи забываем, иначе они копятся месяцами.
    attempts = [t for t in _login_failures.get(ip, []) if now - t < LOGIN_WINDOW_SECONDS]
    attempts.append(now)
    _login_failures[ip] = attempts
    if len(attempts) >= LOGIN_MAX_ATTEMPTS:
        _login_blocked_until[ip] = now + LOGIN_BLOCK_SECONDS
        _login_failures.pop(ip, None)

    # Подчищаем адреса, о которых давно ничего не слышно.
    for old_ip, times in list(_login_failures.items()):
        if not times or now - times[-1] > LOGIN_WINDOW_SECONDS:
            _login_failures.pop(old_ip, None)


def forget_login_failures(ip: str) -> None:
    _login_failures.pop(ip, None)
    _login_blocked_until.pop(ip, None)


def minutes_word(minutes: int) -> str:
    if minutes % 10 == 1 and minutes % 100 != 11:
        return "минуту"
    if minutes % 10 in (2, 3, 4) and minutes % 100 not in (12, 13, 14):
        return "минуты"
    return "минут"


def normalize_phone(value: str) -> str | None:
    """Номер к виду «+7 707 123 45 67».

    В форме слева от поля стоит статичный «+7», и человек вводит десять
    цифр. Но вставить номер целиком тоже никто не мешает, поэтому здесь
    принимаются и «+7 707...», и «8 707...», и «87071234567»: лишние
    символы отбрасываются, код страны отрезается. Остаться должны ровно
    десять цифр, иначе номер не принимается.
    """
    digits = re.sub(r"\D", "", value or "")
    if len(digits) == 11 and digits[0] in "78":
        digits = digits[1:]
    if len(digits) != 10:
        return None
    return f"+7 {digits[:3]} {digits[3:6]} {digits[6:8]} {digits[8:]}"


def phone_national(value: str) -> str:
    """Те самые десять цифр - чтобы вернуть их в поле, где «+7» уже нарисован
    слева. Номер в базе хранится целиком, а поле ждёт только остаток."""
    digits = re.sub(r"\D", "", value or "")
    if len(digits) == 11 and digits[0] in "78":
        digits = digits[1:]
    if len(digits) != 10:
        return value or ""
    return f"{digits[:3]} {digits[3:6]} {digits[6:8]} {digits[8:]}"


def normalize_phone_or_raw(value: str) -> str:
    """Для админки: приводим номер к общему виду, а непонятную запись
    оставляем как есть - лучше странный номер, чем потерянный."""
    value = (value or "").strip()
    return normalize_phone(value) or value


def looks_like_email(value: str) -> bool:
    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value))


def initials(name: str) -> str:
    parts = [part for part in re.split(r"\W+", name or "", flags=re.UNICODE) if part]
    return "".join(part[0].upper() for part in parts[:2]) or "?"


def name_hue(name: str) -> int:
    """Стабильный оттенок для плашки с инициалами, когда фото не загружено."""
    return zlib.crc32((name or "").encode("utf-8")) % 360


def image_extension(data: bytes) -> str | None:
    """Расширение по сигнатуре файла: имени и content-type из браузера верить нельзя."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


async def read_image(upload) -> tuple[bytes, str] | None:
    """Прочитать и проверить картинку, ничего не записывая на диск.
    None означает «файла нет или он не подошёл»."""
    if upload is None or not getattr(upload, "filename", ""):
        return None
    data = await upload.read(MAX_LOGO_BYTES + 1)
    extension = image_extension(data)
    if extension is None or len(data) > MAX_LOGO_BYTES:
        return None
    return data, extension


def store_image(data: bytes, extension: str) -> str:
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{secrets.token_hex(8)}{extension}"
    (UPLOAD_DIR / name).write_bytes(data)
    return f"/static/uploads/{name}"


async def save_logo(upload, current: str) -> str:
    image = await read_image(upload)
    return store_image(*image) if image else current


templates.env.filters["local_time"] = local_time
templates.env.filters["local_date"] = local_date
templates.env.filters["price"] = format_price
templates.env.filters["initials"] = initials
templates.env.filters["hue"] = name_hue
templates.env.filters["thumb"] = thumb_url
templates.env.filters["wa_link"] = wa_link
templates.env.filters["site_link"] = site_link
templates.env.filters["instagram_link"] = instagram_link
# Контакты в списках показываются замаскированными, поэтому маскирование -
# такой же фильтр шаблона, как и остальное форматирование.
templates.env.filters["mask_phone"] = mask_phone
templates.env.filters["phone_national"] = phone_national
templates.env.filters["mask_email"] = mask_email
templates.env.filters["mask_contact"] = mask_contact
templates.env.filters["short_hash"] = short_hash


# Браузер держит style.css в кеше, и после правки стилей он может выдать
# старый файл к новой разметке - страница рассыпается. Метка версии в адресе
# считается от содержимого файла: пока файл не менялся, адрес прежний и кеш
# работает; поменялся - адрес другой, и файл скачивается заново.
_static_versions: dict[str, str] = {}


def static_version(name: str) -> str:
    if name not in _static_versions:
        try:
            data = (BASE_DIR / "static" / name).read_bytes()
            _static_versions[name] = format(zlib.crc32(data), "x")
        except OSError:
            _static_versions[name] = "0"
    return _static_versions[name]


def static_url(name: str) -> str:
    return f"/static/{name}?v={static_version(name)}"


def manifest_url() -> str:
    """Адрес манифеста. Файл лежит в статике, но отдаём его своим маршрутом
    (см. `webmanifest`), поэтому и адрес у него не из `/static`. Метка
    версии при этом считается от того же файла, что и у остальной статики."""
    return f"/site.webmanifest?v={static_version(MANIFEST_NAME)}"


def waiting_count() -> int:
    """Число для кружка на ярлыке админки (см. app/push.py)."""
    with db_session() as conn:
        return crud.waiting_count(conn)


def moderation_counts() -> dict:
    """Сколько всего ждёт проверки. Меню админки показывает счётчик на
    каждой странице, поэтому считаем здесь, а не в каждом обработчике."""
    with db_session() as conn:
        reviews = crud.pending_count(conn)
        applications = crud.new_applications_count(conn)
        requests = crud.new_requests_count(conn)
    return {
        "reviews": reviews,
        "applications": applications,
        "requests": requests,
        "total": reviews + applications + requests,
    }


def promo_due_count() -> int:
    """Скольким местам пора написать о продлении. Меню админки показывает
    число на каждой странице, чтобы о сроке не надо было помнить самому."""
    today = payments.today_local()
    with db_session() as conn:
        rows = crud.promo_terms(conn)
        sends = crud.promo_reminder_days(conn)
    return sum(
        1 for row in rows
        if reminder_state(row, sends.get(row["id"], []), today)["step"]
    )


def ad_due_count() -> int:
    """Скольким рекламодателям пора написать о продлении размещения.

    Считается отдельно от продвижения, а складывается только в меню: в
    самой админке реклама и продвижение живут разными разделами, и
    смешивать их числа было бы непонятно.
    """
    today = payments.today_local()
    with db_session() as conn:
        row = crud.ad_placement(conn, ads.CATALOG_AD)
    if row is None:
        return 0
    return int(ads.needs_message(row["until"], row["notified_for"], today))


templates.env.globals.update(
    ADMIN_PHONE=ADMIN_PHONE,
    # Ключ нажатия для кнопки WhatsApp, см. app/guard.py.
    go_key=lambda provider_id: make_key(SECRET_KEY, provider_id),
    PROMO_PLANS=PROMO_PLANS,
    # Вызывается при каждом показе страницы: сайт работает без перезапуска
    # неделями, и посчитанное при старте осталось бы на странице навсегда.
    promo_price_ends_soon=lambda: promo_price_ends_soon(payments.today_local()),
    PROVIDER_TYPES=PROVIDER_TYPES,
    CITIES=CITIES,
    CITY_NAMES=CITY_NAMES,
    CITY_OTHER=CITY_OTHER,
    EVIDENCE_LEVELS=EVIDENCE_LEVELS,
    PRICING=PRICING,
    SPECIALTIES=SPECIALTIES,
    MEDICAL_SPECIALTIES=MEDICAL_SPECIALTIES,
    TYPES_WITH_SPECIALTY=TYPES_WITH_SPECIALTY,
    SHOW_TEST_BANNER=SHOW_TEST_BANNER,
    TEST_NOTICE=TEST_NOTICE,
    NOINDEX=NOINDEX,
    CLARITY_PROJECT_ID=CLARITY_ID,
    SITE_URL=SITE_URL,
    ADMIN_ENABLED=ADMIN_ENABLED,
    APP_COMMIT=current_commit(),
    APPLICANT_KINDS=APPLICANT_KINDS,
    APPLICATION_STATUSES=APPLICATION_STATUSES,
    APPLICATION_STATUSES_MANUAL=APPLICATION_STATUSES_MANUAL,
    ORGANIZATION_TYPES=ORGANIZATION_TYPES,
    DOCUMENT_KINDS=DOCUMENT_KINDS,
    DOCUMENT_STATUSES=DOCUMENT_STATUSES,
    REQUEST_STATUSES=REQUEST_STATUSES,
    REQUEST_KINDS=REQUEST_KINDS,
    REQUEST_ANSWER_DAYS=REQUEST_ANSWER_DAYS,
    SUBJECT_TYPES=SUBJECT_TYPES,
    POLICY_VERSION=POLICY_VERSION,
    POLICY_UPDATED=POLICY_UPDATED,
    moderation_counts=moderation_counts,
    promo_due_count=promo_due_count,
    ad_due_count=ad_due_count,
    health_markers=health_markers,
    static_url=static_url,
    # Считается при каждом показе: оформление само уходит в полночь, без
    # перезапуска сайта (см. app/holiday.py).
    new_year_on=new_year_on,
    NEW_YEAR=NEW_YEAR_LAST_DAY.year,
    manifest_url=manifest_url,
    waiting_count=waiting_count,
    push_key=push.public_key,
)


@app.on_event("startup")
def on_startup() -> None:
    init_db()
    seed_if_empty(with_demo=SEED_DEMO)
    # Сроки хранения проверяются при запуске: отдельного планировщика в
    # проекте нет, а сервис на хостинге и так перезапускается регулярно.
    with db_session() as conn:
        cleaned = crud.cleanup_personal_data(conn)
        # Документы заявок, которые удалили по сроку хранения и которые
        # так и не перешли к карточке: файлы с ФИО и номерами не держим.
        docs.remove_document_files(crud.drop_orphan_documents(conn))
        # Свод открытий считается до чистки: журнал сейчас поредеет, а свод
        # должен успеть забрать из него завершённые дни.
        rolled = crud.rollup_card_views(conn)
        crud.rollup_traffic(conn, in_kz=kazakhstan_check())
        # Журнал посещений чистится и при запуске, и раз в сутки из счётчика:
        # если сайт долго не перезапускали, срок хранения всё равно соблюдён.
        removed = crud.cleanup_visit_log(conn)
    if cleaned:
        log.info("Обезличено записей по истечении срока хранения: %s", cleaned)
    if removed:
        log.info("Удалено записей журнала посещений: %s", removed)
    if rolled:
        log.info("Дней в своде открытий прибавилось: %s", rolled)
    # Справочник местоположений сайт обновляет сам, в фоне: см. geo_update.
    from . import geo_update

    if geo_update.start_background():
        log.info("Фоновая проверка справочника мест: первая через %s мин",
                 geo_update.AUTO_FIRST_DELAY // 60)


def parse_int(value: str | None) -> int | None:
    if value is None:
        return None
    cleaned = value.strip().replace(" ", "")
    if not cleaned:
        return None
    try:
        return int(cleaned)
    except ValueError:
        return None


def offered_methods(methods) -> list:
    """Методы, которые предлагаем в анкете и в фильтре и показываем в
    карточках. Методы без доказательств при РАС остаются в справочнике и на
    странице «Методы помощи», но выбирать и рекламировать их незачем."""
    return [m for m in methods if m["evidence_level"] in OFFERED_EVIDENCE_LEVELS]


def specialty_from_form(form, kind: str) -> str:
    """Специальность из той ветки анкеты, которую человек заполнял.

    У частного специалиста и у врача списки разные, поэтому и поля разные:
    иначе браузер отправил бы оба, и сервер не понял бы, какое из них
    настоящее.
    """
    if kind == "specialist":
        value = form.get("specialty", "")
        return value if value in SPECIALTIES else ""
    if kind == "doctor":
        value = form.get("doctor_specialty", "")
        return value if value in MEDICAL_SPECIALTIES else ""
    return ""


def city_from_form(form) -> str:
    """Город из пары полей: выпадающий список и «Другой город».

    В списке выбран город - берём его. Выбран последний пункт (или список
    вообще не пришёл, например из старой закладки) - берём текстовое поле.
    """
    choice = form.get("city_choice", "")
    raw = form.get("city_other", "") if choice in ("", CITY_OTHER) else choice
    return normalize_city(raw)


# Префикс казахской версии. Русская версия живёт без префикса, казахская -
# с ним: erekshe.kz/methods и erekshe.kz/kk/methods. Язык определяется только
# по адресу, cookie и язык браузера на выбор не влияют - иначе поисковик
# видел бы одну версию вместо двух, а посетитель по ссылке попадал бы не на
# тот язык, на который ему дали ссылку.
KK_PREFIX = "/kk"
RU_PREFIX = "/ru"

# Адреса, которые остались от прежнего сайта на домене erekshe.kz (вход,
# личный кабинет, сделки, курсы валют). У каталога таких страниц нет и не
# будет, поэтому на них отвечаем 410 «удалено навсегда», а не 404.
GONE_PATHS = frozenset((
    "/login.html", "/forgot-password.html", "/settings.html", "/settings",
    "/dashboard", "/dashboard.html", "/offer.html", "/trades",
))
GONE_PREFIXES = ("/api/", "/settings/", "/dashboard/", "/trades/")

# Что под префиксом не живёт: админка, статика и служебные файлы. Они одни
# на весь сайт, и второй их копии на казахском быть не должно.
NO_PREFIX_PATHS = (
    "/admin", "/static", "/thumb/", "/robots.txt", "/sitemap.xml", "/favicon.ico",
    "/site.webmanifest", "/lang",
)


def lang_prefix(request: Request) -> str:
    """«/kk» для казахской версии, пустая строка для русской."""
    return request.scope.get("lang_prefix", "")


def request_lang(request: Request) -> str:
    """Язык страницы. Решает только адрес."""
    return "kk" if lang_prefix(request) else DEFAULT_LANGUAGE


def local_path(request: Request, path: str) -> str:
    """Внутренний адрес в текущей языковой версии.

    На казахской странице все ссылки должны вести на казахские страницы,
    иначе посетитель вываливается в русскую версию с первого же перехода.
    """
    prefix = lang_prefix(request)
    if not prefix:
        return path
    return f"{prefix}/" if path == "/" else prefix + path


def local_redirect(request: Request, path: str) -> RedirectResponse:
    return RedirectResponse(local_path(request, path), status_code=REDIRECT)


def language_urls(path: str) -> dict:
    """Адреса этой же страницы на обоих языках - для canonical и hreflang.

    На вход идёт адрес без префикса, тот, что видит маршрут.
    """
    kk = f"{KK_PREFIX}/" if path == "/" else KK_PREFIX + path
    return {"ru": SITE_URL + path, "kk": SITE_URL + kk}


def language_links(request: Request) -> dict:
    """Куда ведёт переключатель языка: та же страница в другой версии.

    Параметры фильтров сохраняем - человек переключает язык, а не сбрасывает
    поиск.
    """
    path = request.url.path
    query = f"?{request.url.query}" if request.url.query else ""
    kk = f"{KK_PREFIX}/" if path == "/" else KK_PREFIX + path
    return {"ru": path + query, "kk": kk + query}


def render(request: Request, template: str, context: dict) -> HTMLResponse:
    lang = request_lang(request)
    # Адрес страницы без параметров: для canonical и og:url. Параметры
    # фильтров в них не нужны - это одна и та же страница каталога.
    # canonical указывает сам на себя: русская и казахская версии -
    # разные страницы. Параметры фильтров в адрес не попадают: каталог
    # с фильтрами и без них это одна страница.
    page_url = SITE_URL + local_path(request, request.url.path)
    context = {
        **context,
        "lang": lang,
        "page_url": page_url,
        # Готовый текст для ссылки «Написать нам» в подвале: WhatsApp
        # подставит его в поле ввода. Собирается здесь, а не в шаблоне,
        # потому что в нём перенос строки, а в шаблоне его не записать.
        "admin_chat_text": translate(
            "Здравствуйте! У меня вопрос по сайту erekshe.kz.\nСтраница: %s", lang
        )
        % page_url,
        # Адреса обеих версий - для тегов hreflang в шапке страницы.
        "alt_urls": language_urls(request.url.path),
        # Внутренняя ссылка в текущей языковой версии.
        "url": lambda path: local_path(request, path),
        # Куда ведёт переключатель языка.
        "lang_links": language_links(request),
        # Функция перевода привязана к языку запроса и поэтому не может
        # быть глобальной: у каждого посетителя свой язык.
        "t": lambda text: translate(text, lang),
        # Название и описание метода лежат в базе двумя парами колонок,
        # поэтому берутся не из словаря переводов, а из самой записи.
        "method_text": lambda row, field="name": localized_field(row, field, lang),
        # Города берутся из справочника, у них тоже пара колонок name/name_kk.
        "city_text": lambda row: localized_field(row, "name", lang),
        "city_title": lambda name: city_title(name, lang),
        "LANGUAGES": LANGUAGES,
    }
    # Уведомление о тестовом режиме показывается только посетителям: в
    # админке оно ни к чему. На странице «Для специалистов» остаётся одна
    # полоса, без окна, - там форма, и закрывать её нечем нельзя.
    public = not request.url.path.startswith("/admin")
    context["notice_strip"] = TEST_NOTICE and public
    context["notice_modal"] = (
        context["notice_strip"] and request.url.path != "/dlya-specialistov"
    )
    context["clarity_record"] = bool(CLARITY_ID) and should_record(
        template,
        request.method,
        request.query_params.get("q", ""),
        bool(request.session.get("admin")),
    )
    # Cookie Clarity связывает страницы одного человека в одну запись.
    # Только для Казахстана: в Европе на неё нужно отдельное согласие,
    # поэтому остальным (и когда страна неизвестна) она не ставится.
    context["clarity_cookies"] = context["clarity_record"] and geo.in_kazakhstan(
        request_ip(request)
    )
    return templates.TemplateResponse(request, template, context)


@app.get("/lang/{code}")
def set_language(request: Request, code: str, next: str = "/"):
    """Старый переключатель языка. Остался ради ссылок, которые уже где-то
    сохранены: теперь он просто отправляет на нужную версию адреса.

    Адрес возврата принимаем только свой: «//чужой-сайт» - это тоже
    относительный на вид адрес, но уводит он наружу.
    """
    if not is_supported(code):
        raise HTTPException(status_code=404, detail="Неизвестный язык")
    back = next if next.startswith("/") and not next.startswith("//") else "/"
    if back.startswith(KK_PREFIX + "/") or back == KK_PREFIX:
        back = back[len(KK_PREFIX):] or "/"
    if code != DEFAULT_LANGUAGE:
        back = f"{KK_PREFIX}/" if back == "/" else KK_PREFIX + back
    return RedirectResponse(back, status_code=301)


# --- Публичная часть --------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def index(
    request: Request,
    q: str = "",
    city: str = "",
    provider_type: str = "",
    method: str = "",
    specialty: str = "",
    age: str = "",
    proven_only: str = "",
):
    # Пустое значение любого фильтра означает «показать все результаты».
    age_range = AGE_RANGE_BOUNDS.get(age)
    filters = {
        "q": q.strip(),
        "city": city,
        "provider_type": provider_type,
        "method": method,
        "specialty": specialty,
        "age_range": age_range,
        "proven_only": bool(proven_only),
    }
    with db_session() as conn:
        found = crud.search_providers(conn, filters)
        # Блок платных мест отбирается уже из найденного: сначала честная
        # выдача по фильтрам, и только потом реклама среди неё.
        promoted, providers = promo.split(found, keep_pinned=bool(city))
        count_promo_views(conn, request, promoted)
        # Рекламный баннер стоит, пока идёт оплаченный срок размещения.
        # Срок кончился - место пустеет само, без правки шаблона.
        ad_until = crud.ad_placed_until(conn, ads.CATALOG_AD)
        methods_map = {
            pid: offered_methods(rows)
            for pid, rows in crud.methods_for_providers(
                conn, [p["id"] for p in found]
            ).items()
        }
        context = {
            "providers": providers,
            "promoted": promoted,
            "show_ad": ads.is_active(ad_until),
            # Счётчик «Найдено» считает все подходящие записи, вместе с теми,
            # что уехали в блок: иначе число разойдётся с тем, что на экране.
            "found_count": len(found),
            "total_text": total_places_text(len(found)),
            "methods_map": methods_map,
            # В фильтре весь справочник, кроме методов без доказательств:
            # искать место занятий по ним незачем, а прочитать о них можно
            # на странице «Методы помощи».
            "filter_methods": offered_methods(crud.list_methods(conn)),
            "age_ranges": AGE_RANGES,
            "cities": crud.cities(conn),
            "specialties": crud.specialties_in_use(conn),
            "filters": filters,
            "raw": {
                "q": q,
                "city": city,
                "provider_type": provider_type,
                "method": method,
                "specialty": specialty,
                "age": age if age_range else "",
                "proven_only": bool(proven_only),
            },
        }
    context["structured_data"] = site_ld(request)
    return render(request, "index.html", context)


# Сколько мест помещается в сохранённый список и в ссылку на него. Столько же
# в saved.js. Предел нужен, чтобы одной ссылкой нельзя было выгрузить каталог.
SAVED_LIMIT = 20


@app.get("/saved", response_class=HTMLResponse)
def saved_page(request: Request):
    """Сохранённые места. Список хранится в браузере посетителя, поэтому
    страница пустая, а строки запрашивает скрипт. Поисковику она не нужна."""
    response = render(request, "saved.html", {})
    response.headers["X-Robots-Tag"] = "noindex"
    return response


@app.post("/saved/list", response_class=HTMLResponse)
def saved_list(request: Request, ids: str = Form("")):
    """Строки для страницы /saved по номерам карточек («203-55-187»).

    Номера приходят в теле запроса, а не в адресе: так список посетителя не
    остаётся в журналах. Телефонов в ответе нет.
    """
    wanted = list(dict.fromkeys(re.findall(r"[0-9]{1,9}", ids[:400])))[:SAVED_LIMIT]
    with db_session() as conn:
        places = [crud.get_provider(conn, int(number)) for number in wanted]
    return render(request, "_saved_list.html", {"places": [p for p in places if p]})


@app.get("/podbor", response_class=HTMLResponse)
def podbor(
    request: Request,
    city: str = "",
    age: str = "",
    concern: list[str] = Query(default=[]),
    go: str = "",
):
    """Помощник «Помогите выбрать».

    Три вопроса: город, возраст и что беспокоит. Пока человек не нажал
    «Показать подходящие» (go=1), страница показывает только вопросы.
    После - подходящие места: сначала те, что закрывают больше выбранных
    пунктов. Место подходит к пункту, если у него есть хоть один метод,
    специальность или вид места из справочника CONCERNS.
    """
    age_range = AGE_RANGE_BOUNDS.get(age)
    chosen = [c for c in CONCERNS if c["code"] in set(concern) & set(CONCERN_CODES)]
    # «Не знаю, с чего начать» ни с чем не сравнивается: по нему места не
    # отбираются, а показывается подсказка про первые шаги.
    scored_concerns = [c for c in chosen if c["code"] != "start"]
    context = {
        "concerns": CONCERNS,
        "age_ranges": AGE_RANGES,
        "raw": {"city": city, "age": age if age_range else "",
                "concern": [c["code"] for c in chosen]},
        "chosen": chosen,
        "show_results": bool(go),
        "results": [],
        "methods_map": {},
    }
    with db_session() as conn:
        context["cities"] = crud.cities(conn)
        if go:
            providers = crud.search_providers(
                conn, {"city": city, "age_range": age_range}
            )
            methods_map = {
                pid: offered_methods(rows)
                for pid, rows in crud.methods_for_providers(
                    conn, [p["id"] for p in providers]
                ).items()
            }
            results = []
            for p in providers:
                codes = {m["code"] for m in methods_map.get(p["id"], [])}
                matched = [
                    c for c in scored_concerns
                    if codes & set(c["methods"])
                    or p["specialty"] in c["specialties"]
                    or p["provider_type"] in c["types"]
                ]
                if scored_concerns and not matched:
                    continue
                results.append({"provider": p, "matched": matched})
            # Сортировка устойчивая: при равном числе совпадений остаётся
            # порядок каталога - по рейтингу, потом по названию.
            results.sort(key=lambda r: -len(r["matched"]))
            context["results"] = results
            context["methods_map"] = methods_map
    return render(request, "podbor.html", context)


# --- Разметка schema.org ------------------------------------------------------
#
# Сведения для поисковика в формате JSON-LD: что это за место, где оно и как
# устроена навигация. Посетитель её не видит, поисковик по ней строит
# расширенный сниппет: хлебные крошки, адрес, звёзды отзывов.


def json_ld(data: dict) -> Markup:
    """JSON-LD для вставки в <script>.

    «</» экранируем, чтобы текст из базы (название, описание) не мог
    закрыть тег script раньше времени.
    """
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return Markup(text.replace("</", "<\\/"))


def breadcrumbs_ld(items: list[tuple[str, str]]) -> dict:
    """Хлебные крошки: список пар (название, полный адрес)."""
    return {
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": n, "name": name, "item": link}
            for n, (name, link) in enumerate(items, start=1)
        ],
    }


def site_ld(request: Request) -> Markup:
    """Главная: сайт и тот, кто его ведёт."""
    lang = request_lang(request)
    home = SITE_URL + local_path(request, "/")
    return json_ld({
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "WebSite",
                "@id": f"{SITE_URL}/#website",
                "url": home,
                "name": "Erekshe",
                "inLanguage": "kk" if lang == "kk" else "ru",
                # Та же строка, что в описании главной: перевод уже есть.
                "description": translate(
                    "Каталог мест, где помогают детям с аутизмом (РАС)"
                    " в Казахстане: центры, клиники, специалисты, сады и"
                    " школы. Поиск по городу, методу и возрасту.", lang,
                ),
            },
            {
                "@type": "Organization",
                "@id": f"{SITE_URL}/#organization",
                "name": "Erekshe",
                "url": SITE_URL + "/",
                "logo": SITE_URL + static_url("logo.webp"),
            },
        ],
    })


def city_ld(request: Request, label: str) -> Markup:
    lang = request_lang(request)
    return json_ld({
        "@context": "https://schema.org",
        **breadcrumbs_ld([
            (translate("Каталог", lang), SITE_URL + local_path(request, "/")),
            (label, SITE_URL + local_path(request, request.url.path)),
        ]),
    })


def direction_ld(
    request: Request, city_label: str, city_slug: str, label: str
) -> Markup:
    """Страница направления: крошки «Каталог › город › направление».

    Те же три уровня, что видны на самой странице: разметка и страница
    должны говорить одно и то же.
    """
    lang = request_lang(request)
    return json_ld({
        "@context": "https://schema.org",
        **breadcrumbs_ld([
            (translate("Каталог", lang), SITE_URL + local_path(request, "/")),
            (city_label, SITE_URL + local_path(request, f"/{city_slug}")),
            (label, SITE_URL + local_path(request, request.url.path)),
        ]),
    })


def provider_ld(request: Request, provider, city_slug: str | None) -> Markup:
    """Карточка: место занятий как LocalBusiness и путь к нему.

    Телефон в разметку не кладём: на странице он открывается по кнопке,
    и выкладывать его роботам целиком было бы против этого решения.
    """
    lang = request_lang(request)
    page = SITE_URL + local_path(request, request.url.path)
    city_label = city_title(provider["city"], lang)
    place: dict = {
        "@type": "LocalBusiness",
        "@id": page + "#place",
        "name": provider["name"],
        "url": page,
        "address": {
            "@type": "PostalAddress",
            "addressLocality": city_label,
            "addressCountry": "KZ",
        },
    }
    if provider["address"]:
        place["address"]["streetAddress"] = provider["address"]
    if provider["description"]:
        place["description"] = provider["description"]
    if provider["logo_path"]:
        place["image"] = SITE_URL + provider["logo_path"]
    if provider["lat"] is not None and provider["lng"] is not None:
        place["geo"] = {
            "@type": "GeoCoordinates",
            "latitude": provider["lat"],
            "longitude": provider["lng"],
        }
    links = [provider["website"], provider["instagram"]]
    same_as = [
        link for link in links
        if link and link.startswith(("http://", "https://"))
    ]
    if same_as:
        place["sameAs"] = same_as
    if provider["reviews_count"]:
        place["aggregateRating"] = {
            "@type": "AggregateRating",
            "ratingValue": provider["rating_avg"],
            "reviewCount": provider["reviews_count"],
            "bestRating": 5,
            "worstRating": 1,
        }
    crumbs = [(translate("Каталог", lang), SITE_URL + local_path(request, "/"))]
    if city_slug:
        crumbs.append((city_label, SITE_URL + local_path(request, f"/{city_slug}")))
    crumbs.append((provider["name"], page))
    return json_ld({
        "@context": "https://schema.org",
        "@graph": [place, breadcrumbs_ld(crumbs)],
    })


def provider_context(conn, request: Request, provider, review: str = "") -> dict:
    """Всё, что нужно странице карточки. Одно на обычное открытие и на
    ответ с номером телефона без скриптов: страница должна быть той же."""
    in_city = crud.search_providers(
        conn, {"city": provider["city"], "age_range": similar.age_range(provider)}
    ) if provider["city"] else []
    methods_map = crud.methods_for_providers(
        conn, list({provider["id"], *(row["id"] for row in in_city)})
    )
    methods_map = {pid: offered_methods(rows) for pid, rows in methods_map.items()}
    page = CITY_PAGES.get(provider["city"], {})
    return {
        "provider": provider,
        "methods": methods_map[provider["id"]],
        "reviews": crud.published_reviews(conn, provider["id"]),
        "review_status": review,
        # Город в карточке ведёт на страницу города, если она есть.
        "city_slug": page.get("slug"),
        "city_in": page.get("in_kk" if request_lang(request) == "kk" else "in_ru"),
        "similar_places": similar.pick(
            provider, in_city, methods_map, promo.now_local().date().isoformat()
        ),
    }


@app.get("/providers/{provider_id}", response_class=HTMLResponse)
def provider_detail(request: Request, provider_id: int, review: str = ""):
    with db_session() as conn:
        provider = crud.get_provider(conn, provider_id)
        if provider is None:
            raise HTTPException(status_code=404, detail="Запись не найдена")
        context = provider_context(conn, request, provider, review)
        context["structured_data"] = provider_ld(
            request, provider, context["city_slug"]
        )
    return render(request, "provider.html", context)


def phone_link(phone: str) -> str:
    """Номер для ссылки tel: - только цифры и плюс в начале."""
    digits = re.sub(r"[^\d+]", "", phone or "")
    return digits


def contact_refusal(request: Request, provider_id: int) -> str:
    """Почему сейчас не отдаём контакт карточки. Пустая строка - отдаём.

    Предел защищает каталог от сборщиков, но человек важнее: администратора
    он не касается, а при любой ошибке в подсчёте контакт отдаётся.
    """
    try:
        if request.session.get("admin"):
            return ""
        if daily_cards.allow(request_ip(request), provider_id):
            return ""
    except Exception:
        log.warning("Не сработал дневной предел номеров", exc_info=True)
        return ""
    return translate(
        "На сегодня вы открыли много номеров. Попробуйте завтра или напишите нам: %s",
        request_lang(request),
    ) % ADMIN_PHONE.replace(" ", "\u00a0")  # номер не рвётся на две строки


def must_confirm(request: Request) -> bool:
    """Просить ли этого посетителя подтвердить, что он не робот.

    Только во время наплыва и только незнакомых: кто пришёл из соцсети или
    поиска либо бывал на сайте раньше, проверки не увидит. При любой ошибке
    контакт отдаётся: человек важнее защиты.
    """
    try:
        if not contact_surge.active() or request.session.get("admin"):
            return False
        with db_session() as conn:
            return not crud.known_visitor(conn, request_ip(request))
    except Exception:
        log.warning("Не сработала проверка при наплыве", exc_info=True)
        return False


def note_contact(request: Request) -> None:
    """Учесть открытый контакт в счёте наплыва и предупредить о его начале."""
    if request.session.get("admin"):
        return
    if contact_surge.hit(network_key(request_ip(request))):
        log.warning("Наплыв нажатий на кнопки связи: включена проверка")
        push.notify("surge", SITE_URL)


def confirm_page(conn, request: Request, provider, kind: str, src: str):
    """Та же карточка с одной кнопкой подтверждения вместо номера."""
    lang = request_lang(request)
    if kind == "phone":
        action, label = f"/providers/{provider['id']}/phone", "Я не робот, показать номер"
    else:
        action, label = f"/go/whatsapp/{provider['id']}", "Я не робот, открыть WhatsApp"
    context = provider_context(conn, request, provider)
    context["confirm_action"] = local_path(request, action) + (
        "?src=list" if src == "list" else ""
    )
    context["confirm_label"] = translate(label, lang)
    response = render(request, "provider.html", context)
    # Не 200: страница с просьбой подтвердить - не открытие карточки.
    response.status_code = 403
    return response


@app.post("/providers/{provider_id}/phone")
def show_phone(
    request: Request, provider_id: int, src: str = "card", k: str = Form("")
):
    """Отдать номер телефона по нажатию кнопки.

    Номер не пишется в страницу заранее: так его не соберёт программа,
    которая просто читает страницы подряд. Человек нажимает кнопку и
    получает номер сразу.

    Со скриптом (обычный случай) кнопка спрашивает номер здесь и получает
    короткий ответ JSON: на телефоне сразу начинается звонок, на компьютере
    номер появляется вместо кнопки. Без скрипта форма отправляется обычным
    способом, и сайт показывает ту же карточку уже с номером.
    """
    wants_json = "application/json" in request.headers.get("accept", "")
    refusal = ""
    if not contact_limiter.allow(request_ip(request)):
        refusal = translate(
            "Слишком много запросов. Попробуйте через минуту.", request_lang(request)
        )
    with db_session() as conn:
        provider = crud.get_provider(conn, provider_id)
        if provider is None or not provider["phone"]:
            raise HTTPException(status_code=404, detail="Номер не найден")
        refusal = refusal or contact_refusal(request, provider_id)
        if (
            not refusal
            and not key_is_good(SECRET_KEY, provider_id, k)
            and must_confirm(request)
        ):
            if wants_json:
                # Скрипт отправит форму обычным способом, и человек увидит
                # карточку с кнопкой подтверждения.
                return JSONResponse({"confirm": True}, status_code=403)
            return confirm_page(conn, request, provider, "phone", src)
        if not refusal:
            note_contact(request)
            # Нажатие на кнопку телефона идёт в тот же счётчик, что и
            # WhatsApp, видом 'phone'. Как и там, ошибка записи не мешает
            # человеку получить номер.
            try:
                record_click(conn, request, provider_id, "phone", src)
            except Exception:
                log.warning("Не удалось записать нажатие телефона", exc_info=True)
        if wants_json:
            if refusal:
                return JSONResponse({"error": refusal}, status_code=429)
            return JSONResponse(
                {"phone": provider["phone"], "tel": phone_link(provider["phone"])},
                headers={"Cache-Control": "no-store"},
            )
        context = provider_context(conn, request, provider)
        context["show_phone"] = not refusal
        context["contact_refusal"] = refusal
    response = render(request, "provider.html", context)
    if refusal:
        response.status_code = 429
    return response


@app.post("/providers/{provider_id}/reviews")
def add_review(
    request: Request,
    provider_id: int,
    author_name: str = Form(""),
    rating: str = Form(""),
    text: str = Form(""),
    consent: str = Form(""),
):
    author_name = author_name.strip()
    text = text.strip()
    rating_value = parse_int(rating)
    ip_hash = request_ip_hash(request)

    if not author_name or not text or rating_value not in (1, 2, 3, 4, 5):
        return RedirectResponse(
            f"/providers/{provider_id}?review=invalid#reviews", status_code=REDIRECT
        )
    if not consent:
        # Без согласия отзыв не сохраняется - ни текст, ни имя автора.
        return RedirectResponse(
            f"/providers/{provider_id}?review=consent#reviews", status_code=REDIRECT
        )

    with db_session() as conn:
        if crud.get_provider(conn, provider_id) is None:
            raise HTTPException(status_code=404, detail="Запись не найдена")
        if crud.has_recent_review_from_ip(conn, provider_id, ip_hash):
            return RedirectResponse(
                f"/providers/{provider_id}?review=limit#reviews", status_code=REDIRECT
            )
        review_id = crud.create_review(
            conn,
            {
                "provider_id": provider_id,
                "author_name": author_name[:80],
                "rating": rating_value,
                "text": text[:2000],
                "author_ip_hash": ip_hash,
            },
        )
        crud.create_consent(conn, consent_data("review", review_id, request))
    push.notify("review", SITE_URL)
    return local_redirect(request, f"/providers/{provider_id}?review=ok#reviews")


# Какие кнопки считаем и как собрать из записи настоящий адрес: вид кнопки
# из адреса /go/<вид>/<номер> -> (столбец записи, как превратить в ссылку).
#
# Телефона здесь нет: ссылка «Позвонить» ведёт не на страницу, а в приложение
# звонков (tel:), и перенаправление туда разные браузеры понимают по-разному.
# Ломать кнопку звонка ради счётчика нельзя, поэтому звонки не считаются.
CLICK_TARGETS = {
    "whatsapp": ("whatsapp", wa_link),
    "website": ("website", site_link),
    "instagram": ("instagram", instagram_link),
}


# Готовый текст первого сообщения в WhatsApp. Человек видит его в поле ввода
# и отправляет сам (может поправить или стереть): так центр или специалист
# сразу понимает, что клиент пришёл с erekshe.kz.
WHATSAPP_GREETING = (
    "Здравствуйте! Пишу вам с сайта erekshe.kz. "
    "Хочу узнать подробнее о занятиях для ребёнка."
)


@app.get("/go/{kind}/{provider_id}")
def go_to_contact(
    request: Request, kind: str, provider_id: int, src: str = "card", k: str = ""
):
    """Отметить переход по кнопке связи и отправить человека дальше.

    Кнопка в карточке ведёт не прямо в WhatsApp, а сюда: сайт прибавляет
    единицу к счётчику и тут же перенаправляет. Для посетителя ничего не
    меняется - он попадает туда же, куда и раньше.

    Счётчик не должен мешать переходу: если запись не удалась, человек всё
    равно уходит по ссылке. Лучше потерять одну отметку, чем кнопку.

    Номер WhatsApp отдаётся только с ключом `k`: его добавляет скрипт go.js
    при настоящем нажатии. Без ключа, а при наплыве и незнакомому посетителю
    с ключом, показывается карточка с кнопкой подтверждения.
    """
    return open_contact(request, kind, provider_id, src, k, confirmed=False)


@app.post("/go/whatsapp/{provider_id}")
def confirm_whatsapp(
    request: Request, provider_id: int, src: str = "card", k: str = Form("")
):
    """Подтверждение «я не робот»: та же дорога, но нажата кнопка формы."""
    return open_contact(request, "whatsapp", provider_id, src, k, confirmed=True)


def open_contact(
    request: Request, kind: str, provider_id: int, src: str, k: str, confirmed: bool
):
    if not contact_limiter.allow(request_ip(request)):
        # Человек столько не нажимает: это программа-сборщик.
        return PlainTextResponse(
            translate("Слишком много запросов. Попробуйте через минуту.", request_lang(request)),
            status_code=429,
        )
    target = ""
    if kind in CLICK_TARGETS:
        field, as_link = CLICK_TARGETS[kind]
        with db_session() as conn:
            provider = crud.get_provider(conn, provider_id)
            if provider is None:
                raise HTTPException(status_code=404, detail="Запись не найдена")
            target = as_link(provider[field])
            if target and kind == "whatsapp":
                refusal = contact_refusal(request, provider_id)
                if refusal:
                    # Та же карточка с пояснением: голая строка текста в новой
                    # вкладке выглядела бы поломкой.
                    context = provider_context(conn, request, provider)
                    context["contact_refusal"] = refusal
                    response = render(request, "provider.html", context)
                    response.status_code = 429
                    return response
                if not key_is_good(SECRET_KEY, provider_id, k) or (
                    not confirmed and must_confirm(request)
                ):
                    return confirm_page(conn, request, provider, kind, src)
                note_contact(request)
                greeting = translate(WHATSAPP_GREETING, request_lang(request))
                target = f"{target}?text={quote(greeting)}"
            if target:
                try:
                    record_click(conn, request, provider_id, kind, src)
                except Exception:
                    log.warning("Не удалось записать переход", exc_info=True)
    if not target:
        raise HTTPException(status_code=404, detail="Ссылка не найдена")
    # 303: после формы подтверждения браузер открывает WhatsApp обычным GET.
    return RedirectResponse(target, status_code=303 if confirmed else 302)


# Рекламные баннеры: ключ из адреса /ad/<ключ> -> чей WhatsApp открыть и
# готовый текст письма. Новый баннер - новая строка здесь и ссылка на
# /ad/<ключ> в его макросе.
#
# vitamins: баннера на сайте нет с 24.11.2026, адрес оставлен рабочим, чтобы
# старые ссылки вели в WhatsApp администратора.
# hometutors: Home Tutors (подбор нянь-тьюторов), с 06.12.2026 карточкой
# в каталоге главной. Номер - их собственный, из профиля Instagram
# home_tutors_kz. Нажатия видны на /admin/payments, их отдаём рекламодателю.
AD_TARGETS = {
    "vitamins": {
        "phone": ADMIN_PHONE,
        "text": "Здравствуйте! Пишу с сайта erekshe.kz. Хочу узнать про витамины и добавки.",
    },
    "hometutors": {
        "phone": "77088112980",
        "text": "Здравствуйте! Пишу с сайта erekshe.kz. Хочу подобрать няню для ребёнка.",
    },
}


@app.get("/ad/{ad}")
def go_to_ad(request: Request, ad: str, place: str = "strip"):
    """Отметить нажатие на рекламный баннер и отправить человека дальше.

    Устроено как /go у кнопок связи: единица в счётчик и сразу
    перенаправление. Если запись не удалась, человек всё равно уходит.
    """
    if not contact_limiter.allow(request_ip(request)):
        return PlainTextResponse(
            translate("Слишком много запросов. Попробуйте через минуту.", request_lang(request)),
            status_code=429,
        )
    ad_target = AD_TARGETS.get(ad) or {}
    text = ad_target.get("text", "")
    target = wa_link(ad_target.get("phone")) if text else ""
    if not target:
        raise HTTPException(status_code=404, detail="Ссылка не найдена")
    try:
        is_bot = looks_like_bot(user_agent(request)) or geo.hosting(request_ip(request))
        with db_session() as conn:
            crud.record_ad_click(conn, ad, place, is_bot)
    except Exception:
        log.warning("Не удалось записать нажатие на баннер", exc_info=True)
    return RedirectResponse(
        f"{target}?text={quote(translate(text, request_lang(request)))}", status_code=302
    )


@app.get("/methods", response_class=HTMLResponse)
def methods_page(request: Request):
    with db_session() as conn:
        methods = crud.list_methods(conn)
    grouped = {
        level: [m for m in methods if m["evidence_level"] == level]
        for level in EVIDENCE_LEVELS
    }
    return render(request, "methods.html", {"grouped": grouped})


@app.get("/early-signs", response_class=HTMLResponse)
def early_signs(request: Request):
    """Ранние признаки: список наблюдений, без форм и без подсчётов."""
    return render(request, "early_signs.html", {})


@app.get("/o-nas", response_class=HTMLResponse)
def about(request: Request):
    """Кто делает каталог: родители особенного ребёнка, год и телефон."""
    return render(request, "about.html", {})


@app.get("/free-help", response_class=HTMLResponse)
def free_help(request: Request):
    return render(request, "free_help.html", {})


@app.get("/safety", response_class=HTMLResponse)
def safety(request: Request):
    """Советы безопасности: как проверить центр или специалиста.

    Ссылки собираются здесь, а не в шаблоне: они стоят внутри
    предложения, а в казахском переводе порядок слов другой. Склейка из
    кусков («напишите на» + ссылка) на втором языке рассыпается, поэтому
    в строке перевода стоит подстановка, а готовая ссылка приходит
    сюда целиком. Номер берётся из справочника - тот же, что на странице
    «О нас» и на кнопке связи.
    """
    context = {
        "elicense": '<a href="https://elicense.kz" target="_blank"'
                    ' rel="nofollow noopener">elicense.kz</a>',
        "mail_link": '<a href="mailto:info@erekshe.kz">info@erekshe.kz</a>',
        "phone_link": f'<a href="tel:{phone_link(ADMIN_PHONE)}">{ADMIN_PHONE}</a>',
    }
    return render(request, "safety.html", context)


@app.get("/privacy", response_class=HTMLResponse)
def privacy(request: Request):
    return render(request, "privacy.html", {})


# --- Обращения по персональным данным ---------------------------------------

def clean_request(form: dict) -> tuple[dict, list[str]]:
    """Разбор формы обращения.

    Обязательны имя, контакт и выбор просьбы: без контакта ответить некуда,
    без выбора непонятно, что человек просит. Текст обязателен только там,
    где сам выбор ничего не объясняет - «исправить неточность» и «другое».
    Для «удалить», «отозвать согласие» и «узнать, какие данные есть» просьба
    ясна из выбора, и требовать текст не за что.
    """
    errors: list[str] = []

    name = form.get("name", "").strip()
    if not name:
        errors.append("Укажите, как к вам обращаться.")

    contact = form.get("contact", "").strip()
    if not contact:
        errors.append("Укажите телефон или электронную почту для ответа.")

    kind = form.get("kind", "").strip()
    if kind not in REQUEST_KINDS:
        errors.append("Выберите, что нужно сделать с вашими данными.")
        kind = ""

    message = form.get("message", "").strip()
    if kind in REQUEST_KINDS_NEED_DETAILS and not message:
        errors.append("Напишите подробнее, что именно нужно сделать.")

    data = {
        "name": name[:120],
        "contact": contact[:160],
        "kind": kind,
        "message": message[:2000],
    }
    return data, errors


@app.get("/privacy/request", response_class=HTMLResponse)
def privacy_request_form(request: Request):
    return render(request, "privacy_request.html", {"form": {}, "errors": []})


@app.post("/privacy/request", response_class=HTMLResponse)
async def privacy_request_create(request: Request):
    form = {key: str(value) for key, value in (await request.form()).items()}
    ip_hash = request_ip_hash(request)

    # Та же ловушка для ботов, что и в заявке на размещение.
    if form.get("company_site", "").strip():
        return local_redirect(request, "/privacy/request/sent")

    data, errors = clean_request(form)
    with db_session() as conn:
        if not errors and (
            crud.requests_from_ip_last_hour(conn, ip_hash) >= MAX_REQUESTS_PER_HOUR
        ):
            errors.append(
                "С одного устройства принимаем не больше трёх обращений в час."
                " Попробуйте позже."
            )
        if errors:
            return render(
                request, "privacy_request.html", {"form": form, "errors": errors}
            )
        data["author_ip_hash"] = ip_hash
        crud.create_request(conn, data)
    return local_redirect(request, "/privacy/request/sent")


@app.get("/privacy/request/sent", response_class=HTMLResponse)
def privacy_request_sent(request: Request):
    return render(request, "privacy_request_sent.html", {})


FAVICON_PATH = BASE_DIR / "static" / "favicon" / "favicon.ico"
MANIFEST_NAME = "favicon/site.webmanifest"


@app.get("/site.webmanifest", include_in_schema=False)
def webmanifest() -> FileResponse:
    """Манифест приложения - с правильным типом содержимого.

    Файл лежит в статике, но на боевом сервере папку `/static` раздаёт
    nginx мимо приложения, а расширения `.webmanifest` он не знает и отдаёт
    файл потоком байтов. Поэтому манифест идёт отдельным адресом: тип
    проставляет приложение, и он одинаков на стенде и на живом сайте.
    """
    return FileResponse(
        BASE_DIR / "static" / MANIFEST_NAME,
        media_type="application/manifest+json",
    )


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> FileResponse:
    """Значок сайта по корневому адресу.

    В разметке он указан через /static, но браузер всё равно просит его
    и по корню - не разбирая страницу, а иногда и вовсе без неё: так он
    ходит за значком для закладки или для вкладки с robots.txt. Отдаём тот
    же файл, чтобы в журнале не копились 404.
    """
    return FileResponse(FAVICON_PATH, media_type="image/x-icon")


@app.get("/robots.txt", response_class=PlainTextResponse)
def robots() -> str:
    """Тестовый стенд закрыт от поисковиков той же переменной, что и
    мета-тег noindex: включили NOINDEX=1 - закрыт и файл, и страницы.
    Карту сайта показываем только открытому сайту: закрытому она ни к чему."""
    return robots_txt(SITE_URL, closed=NOINDEX)


# Страницы, которые есть всегда и не зависят от содержимого базы.
# «Помощь бесплатно» в карту не входит: страница пустая, и звать на неё
# поисковик - значит самим показать ему пустышку. Вернуть, когда наполнится.
SITEMAP_PAGES = (
    "/",
    "/methods",
    "/early-signs",
    "/o-nas",
    "/safety",
    "/dlya-specialistov",
    "/privacy",
)


@app.get("/sitemap.xml")
def sitemap() -> Response:
    """Карта сайта: постоянные страницы и карточки мест занятий.

    Тестовые записи в карту не попадают - в поиске им делать нечего.
    Закрытый от поисковиков сайт отдаёт пустую карту: так ответ остаётся
    валидным XML, а приглашать робота на закрытые страницы незачем.
    """
    paths = []
    lastmod: dict[str, str] = {}
    if not NOINDEX:
        paths = list(SITEMAP_PAGES)
        with db_session() as conn:
            # Карточки берём из базы на каждый запрос: завели новое место -
            # оно появилось в карте само, без правки кода.
            real = [
                row for row in crud.list_providers_admin(conn)
                if not row["is_test"]
            ]
            reviewed = crud.last_review_dates(conn)
            # Дата для lastmod: последняя правка карточки или последний
            # опубликованный отзыв, что свежее. У постоянных страниц даты
            # нет - честной даты их правки сайт не знает, а выдумывать
            # её незачем: поисковик тогда перестаёт верить всем датам.
            for row in real:
                stamps = [
                    row["updated_at"] or row["created_at"],
                    reviewed.get(row["id"], ""),
                ]
                day = max(stamps)[:10]
                lastmod[f"/providers/{row['id']}"] = day
                city_path = CITY_PAGES.get(row["city"], {}).get("slug")
                if city_path:
                    key = f"/{city_path}"
                    lastmod[key] = max(lastmod.get(key, ""), day)
            # Страницы городов - только там, где есть настоящие карточки:
            # пустую страницу города поисковику не показываем.
            paths += [
                f"/{CITY_PAGES[name]['slug']}"
                for name in sorted({row["city"] for row in real})
                if name in CITY_PAGES
            ]
            # Страницы «город + направление» - только там, где настоящих
            # карточек хватает на страницу. Список собирается из базы, и
            # новая карточка добавляет адрес в карту сама.
            paths += [
                f"/{CITY_PAGES[city]['slug']}/{slug}"
                for (city, slug), n in sorted(
                    direction_counts(conn, with_test=False).items()
                )
                if n >= DIRECTION_MIN_CARDS
            ]
            paths += [f"/providers/{row['id']}" for row in real]

    body = []
    for path in paths:
        alt = language_urls(path)
        # У каждой страницы два адреса - по одному на язык, - и в каждой
        # записи перечислены оба. Так положено: ссылки должны быть взаимными,
        # иначе поисковик связку не признает.
        links = "".join(
            f'<xhtml:link rel="alternate" hreflang="{code}" href="{escape(url)}"/>'
            for code, url in (("ru", alt["ru"]), ("kk", alt["kk"]))
        )
        links += (
            '<xhtml:link rel="alternate" hreflang="x-default"'
            f' href="{escape(alt["ru"])}"/>'
        )
        stamp = (
            f"<lastmod>{lastmod[path]}</lastmod>" if lastmod.get(path) else ""
        )
        for url in (alt["ru"], alt["kk"]):
            body.append(f"<url><loc>{escape(url)}</loc>{stamp}{links}</url>")

    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'
        ' xmlns:xhtml="http://www.w3.org/1999/xhtml">'
        f'{"".join(body)}</urlset>'
    )
    return Response(content=xml, media_type="application/xml")


# --- Заявки на размещение ---------------------------------------------------

def application_form_context(conn, form: dict, errors: list[str],
                             repeat_cards=()) -> dict:
    return {
        "repeat_cards": repeat_cards,
        "methods": offered_methods(crud.list_methods(conn)),
        # Город приходит парой полей (список и «Другой город»), а шаблон ждёт
        # одно. Без этого после ошибки город приходилось выбирать заново.
        "form": {**form, "city": city_from_form(form)},
        "errors": errors,
        "selected_methods": set(form.get("methods", [])),
    }


def clean_application(form: dict, known_codes: set[str]) -> tuple[dict, list[str]]:
    """Разбор и проверка формы заявки. Возвращает данные и список ошибок."""
    errors: list[str] = []
    kind = form.get("applicant_kind", "")
    if kind not in APPLICANT_KINDS:
        errors.append(
            "Выберите, кто вы: организация, частный специалист"
            " или медицинский работник."
        )
        kind = ""

    name = form.get("org_name" if kind == "organization" else "person_name", "").strip()
    if kind and not name:
        errors.append(
            "Укажите название организации."
            if kind == "organization"
            else "Укажите фамилию, имя и отчество."
        )
    if len(name) > 160:
        errors.append("Название или ФИО не длиннее 160 символов.")

    city = city_from_form(form)
    if not city:
        errors.append("Укажите город.")
    if len(city) > 80:
        errors.append("Название города не длиннее 80 символов.")

    contact_person = form.get("contact_person", "").strip()
    if not contact_person:
        errors.append("Укажите контактное лицо.")
    if len(contact_person) > 120:
        errors.append("Имя контактного лица не длиннее 120 символов.")

    phone = normalize_phone(form.get("phone", ""))
    if phone is None:
        errors.append("Введите 10 цифр номера после +7.")

    whatsapp_raw = form.get("whatsapp", "").strip()
    whatsapp = normalize_phone(whatsapp_raw) if whatsapp_raw else ""
    if whatsapp_raw and whatsapp is None:
        errors.append("В WhatsApp введите 10 цифр номера после +7 или оставьте поле пустым.")
        whatsapp = ""

    email = form.get("email", "").strip()
    if email and not looks_like_email(email):
        errors.append("Проверьте адрес электронной почты.")
    if len(email) > 120:
        errors.append("Адрес почты не длиннее 120 символов.")

    comment = form.get("comment", "").strip()
    if len(comment) > 2000:
        errors.append("Комментарий не длиннее 2000 символов.")

    if not form.get("consent"):
        errors.append("Без согласия на обработку персональных данных заявку принять нельзя.")

    age_from = parse_int(form.get("age_from", ""))
    age_to = parse_int(form.get("age_to", ""))
    if age_from is not None and age_to is not None and age_from > age_to:
        errors.append("Возраст «от» больше, чем «до».")

    pricing = "free" if form.get("pricing_free") else "paid"
    price_from = None if pricing == "free" else parse_int(form.get("price_from", ""))
    price_to = None if pricing == "free" else parse_int(form.get("price_to", ""))
    if price_from is not None and price_to is not None and price_from > price_to:
        errors.append("Цена «от» больше, чем «до».")

    # Помесячно платят за занятия, а не за приём: врачу этих полей не
    # показываем, и присланное не принимаем.
    by_month = pricing != "free" and kind != "doctor"
    month_from = parse_int(form.get("price_month_from", "")) if by_month else None
    month_to = parse_int(form.get("price_month_to", "")) if by_month else None
    if month_from is not None and month_to is not None and month_from > month_to:
        errors.append("Цена за месяц «от» больше, чем «до».")

    # Врач ведёт приём и диагностику, а не занятия по методикам: блок
    # методов ему не показывается, и присланные коды не принимаем.
    codes = (
        []
        if kind == "doctor"
        else [code for code in form.get("methods", []) if code in known_codes]
    )

    data = {
        "applicant_kind": kind,
        "name": name[:160],
        "provider_type": (
            form.get("provider_type", "") if kind == "organization" else ""
        ),
        "specialty": specialty_from_form(form, kind),
        "city": city[:80],
        "address": form.get("address", "").strip()[:200],
        "method_codes": json.dumps(codes, ensure_ascii=False),
        "age_from": age_from,
        "age_to": age_to,
        "price_from": price_from,
        "price_to": price_to,
        "price_month_from": month_from,
        "price_month_to": month_to,
        "pricing": pricing,
        "link": form.get("link", "").strip()[:200],
        "contact_person": contact_person[:120],
        "phone": phone or "",
        "whatsapp": whatsapp or "",
        "email": email[:120],
        "comment": comment[:2000],
    }
    if data["provider_type"] and data["provider_type"] not in ORGANIZATION_TYPES:
        data["provider_type"] = ""
    if data["specialty"] and data["specialty"] not in SPECIALTIES:
        data["specialty"] = ""
    return data, errors


@app.get("/dlya-specialistov", response_class=HTMLResponse)
def application_form(request: Request):
    with db_session() as conn:
        context = application_form_context(conn, {"applicant_kind": ""}, [])
    return render(request, "application_form.html", context)


@app.post("/dlya-specialistov/phone-check")
def application_phone_check(request: Request, phone: str = Form(""),
                            whatsapp: str = Form("")):
    """Есть ли в каталоге карточка с таким номером. Спрашивает анкета,
    пока человек её заполняет.

    Отдаём только то, что и так видно в каталоге: название, город и
    ссылку. Частота ограничена, как у кнопки телефона, чтобы перебором
    номеров каталог не собирали.
    """
    if not contact_limiter.allow(request_ip(request)):
        return JSONResponse({"cards": []}, status_code=429)
    prefix = "/kk" if request_lang(request) == "kk" else ""
    with db_session() as conn:
        cards = crud.providers_with_phone(conn, phone, whatsapp)
    return JSONResponse(
        {"cards": [
            {"name": card["name"],
             "city": city_title(card["city"], request_lang(request)),
             "url": f"{prefix}/providers/{card['id']}"}
            for card in cards
        ]},
        headers={"Cache-Control": "no-store"},
    )


@app.post("/dlya-specialistov", response_class=HTMLResponse)
async def application_create(request: Request):
    raw = await request.form()
    form = {
        key: str(value)
        for key, value in raw.items()
        if key not in ("methods", "logo", "documents")
    }
    form["methods"] = raw.getlist("methods")
    ip_hash = request_ip_hash(request)

    # Honeypot: поле спрятано от людей, его заполняют только боты.
    if form.get("company_site", "").strip():
        return local_redirect(request, "/dlya-specialistov/sent")

    upload = raw.get("logo")
    sent_file = upload is not None and getattr(upload, "filename", "")
    # Картинку проверяем сразу, а записываем на диск только если заявку
    # приняли: иначе каждая неудачная отправка оставляла бы мусорный файл.
    image = await read_image(upload)

    # Документы (диплом, сертификат) - по желанию. Проверяем все сразу,
    # а записываем, как и фото, только если заявку приняли.
    sent_docs = [item for item in raw.getlist("documents") if docs.is_sent(item)]
    doc_files = [await docs.read_document(item) for item in sent_docs]

    with db_session() as conn:
        known_codes = {row["code"] for row in offered_methods(crud.list_methods(conn))}
        data, errors = clean_application(form, known_codes)
        if sent_file and image is None:
            errors.append(
                "Фото не принято: нужен PNG, JPEG, WebP или GIF размером до 2 МБ."
            )
        if len(sent_docs) > docs.MAX_DOCUMENTS_PER_APPLICATION:
            errors.append("Документов можно приложить не больше пяти.")
        elif any(item is None for item in doc_files):
            errors.append(
                "Документ не принят: нужно фото (JPEG, PNG) или PDF размером до 8 МБ."
            )
        if not errors and (
            crud.applications_from_ip_last_hour(conn, ip_hash)
            >= MAX_APPLICATIONS_PER_HOUR
        ):
            errors.append(
                "С одного устройства принимаем не больше трёх заявок в час."
                " Попробуйте позже или напишите нам другим способом."
            )
        # Номер уже стоит в карточке каталога - скорее всего, это повтор.
        # Не запрещаем: у филиала номер бывает общий, для этого галочка.
        repeat_cards = crud.providers_with_phone(
            conn, data["phone"], data["whatsapp"]
        )
        if repeat_cards and not form.get("repeat_ok"):
            errors.append(
                "Этот номер уже есть в каталоге. Посмотрите карточку ниже,"
                " под номером телефона."
            )
        if errors:
            context = application_form_context(conn, form, errors, repeat_cards)
            return render(request, "application_form.html", context)

        data["logo_path"] = store_image(*image) if image else ""
        data["author_ip_hash"] = ip_hash
        # Заявку заполняет то сам специалист, то администратор - по
        # телефону или со слов организации. Отмечаем это сразу: задним
        # числом отличить одно от другого нечем, кроме отпечатка адреса.
        data["by_admin"] = 1 if request.session.get("admin") else 0
        # Выбор платного размещения проверяется заново: в браузере человек
        # мог отметить продвижение, а потом сменить город на тот, где его
        # не предлагают. Полагаться на то, что скрипт отработал, нельзя.
        wants_promo = form.get("plan", "") == "promo" and promo.promo_allowed(
            data.get("city")
        )
        data["wants_promo"] = 1 if wants_promo else 0
        # Срок - намерение, а не обязательство: человек ещё ничего не платил
        # и может передумать. Неизвестный код считаем невыбранным.
        term = form.get("promo_term", "")
        data["promo_term"] = term if wants_promo and term in PROMO_PLAN_CODES else ""
        application_id = crud.create_application(conn, data)
        crud.create_consent(conn, consent_data("application", application_id, request))
        for data_bytes, extension, original in doc_files:
            crud.create_document(conn, {
                "application_id": application_id,
                "file_name": docs.store_document(data_bytes, extension),
                "original_name": original,
            })
        application = crud.get_application(conn, application_id)

    try:
        notify_new_application(application)
    except Exception:
        # Оповещение не должно мешать приёму заявки.
        pass
    push.notify("application", SITE_URL)

    sent = "/dlya-specialistov/sent"
    if wants_promo:
        sent += "?promo=1" + (f"&term={data['promo_term']}" if data["promo_term"] else "")
    return local_redirect(request, sent)


@app.get("/dlya-specialistov/sent", response_class=HTMLResponse)
def application_sent(request: Request, promo: str = "", term: str = ""):
    # Реквизиты показываем только тому, кто выбрал платное размещение.
    # Остальным про деньги на этом экране ни слова. Срок выбран - показываем
    # одну сумму вместо трёх: меньше шансов перевести не ту.
    return render(
        request,
        "application_sent.html",
        {"wants_promo": bool(promo), "plan": promo_plan(term)},
    )


# --- Админка ----------------------------------------------------------------

def require_admin(request: Request) -> RedirectResponse | None:
    if not request.session.get("admin"):
        return RedirectResponse("/admin/login", status_code=REDIRECT)
    return None


@app.get("/admin/login", response_class=HTMLResponse)
def admin_login_form(request: Request, error: str = ""):
    client_ip = request_ip(request)
    seconds_left = login_block_seconds_left(client_ip)
    minutes_left = (seconds_left + 59) // 60
    return render(
        request,
        "admin/login.html",
        {
            "error": error,
            "blocked": seconds_left > 0,
            "minutes_left": minutes_left,
            "minutes_word": minutes_word(minutes_left),
            "max_attempts": LOGIN_MAX_ATTEMPTS,
        },
    )


@app.post("/admin/login")
def admin_login(request: Request, login: str = Form(""), password: str = Form("")):
    if not ADMIN_ENABLED:
        # Без заданных ADMIN_LOGIN и ADMIN_PASSWORD входить некуда.
        return RedirectResponse("/admin/login", status_code=REDIRECT)

    client_ip = request_ip(request)
    if login_block_seconds_left(client_ip):
        return RedirectResponse("/admin/login", status_code=REDIRECT)

    login_ok = secrets.compare_digest(login.strip(), ADMIN_LOGIN)
    password_ok = secrets.compare_digest(password, ADMIN_PASSWORD)
    if login_ok and password_ok:
        forget_login_failures(client_ip)
        request.session["admin"] = True
        return RedirectResponse("/admin", status_code=REDIRECT)

    register_login_failure(client_ip)
    return RedirectResponse("/admin/login?error=1", status_code=REDIRECT)


@app.get("/admin/logout")
def admin_logout(request: Request):
    # Вышли из админки - уведомления на это устройство больше не идут.
    if endpoint := request.session.get("push"):
        with db_session() as conn:
            crud.delete_push_subscription(conn, endpoint)
    request.session.clear()
    return RedirectResponse("/", status_code=REDIRECT)


# --- Ярлык админки: кружок с числом и уведомления (app/push.py) --------------

@app.get("/admin/app.webmanifest", include_in_schema=False)
def admin_manifest() -> JSONResponse:
    """Манифест ярлыка админки. Отличается от общего именем и тем, что
    открывает сразу админку: в ярлыке нет адресной строки, и с главной
    страницы до входа было бы не добраться."""
    manifest = json.loads(
        (BASE_DIR / "static" / MANIFEST_NAME).read_text(encoding="utf-8")
    )
    manifest.update(
        id="/admin", start_url="/admin", scope="/",
        name="Erekshe админка", short_name="Erekshe админка",
    )
    return JSONResponse(manifest, media_type="application/manifest+json")


@app.get("/admin/push/sw.js", include_in_schema=False)
def admin_push_worker() -> FileResponse:
    # Адрес глубже, чем /admin, поэтому область действия разрешается явно.
    return FileResponse(
        BASE_DIR / "static" / "admin-sw.js",
        media_type="text/javascript",
        headers={"Service-Worker-Allowed": "/admin", "Cache-Control": "no-cache"},
    )


def require_admin_json(request: Request) -> None:
    if not request.session.get("admin"):
        raise HTTPException(status_code=401, detail="Нужен вход в админку")


@app.get("/admin/push/count")
def admin_push_count(request: Request) -> JSONResponse:
    require_admin_json(request)
    return JSONResponse({"count": waiting_count()}, headers={"Cache-Control": "no-store"})


@app.post("/admin/push/on")
def admin_push_on(request: Request, data: dict = Body(...)):
    require_admin_json(request)
    keys = data.get("keys")
    keys = keys if isinstance(keys, dict) else {}
    endpoint, p256dh, auth = data.get("endpoint"), keys.get("p256dh"), keys.get("auth")
    if not push.is_available() or not push.valid_subscription(endpoint, p256dh, auth):
        raise HTTPException(status_code=400, detail="Устройство не подошло")
    with db_session() as conn:
        crud.save_push_subscription(conn, endpoint, p256dh, auth)
    request.session["push"] = endpoint
    return {"ok": True}


@app.post("/admin/push/off")
def admin_push_off(request: Request, data: dict = Body(...)):
    require_admin_json(request)
    with db_session() as conn:
        crud.delete_push_subscription(conn, str(data.get("endpoint") or ""))
    request.session.pop("push", None)
    return {"ok": True}


@app.post("/admin/push/test")
def admin_push_test(request: Request):
    require_admin_json(request)
    return {"accepted": push.send_all("test", SITE_URL, only=request.session.get("push", ""))}


@app.get("/admin", response_class=HTMLResponse)
def admin_dashboard(request: Request):
    if guard := require_admin(request):
        return guard
    with db_session() as conn:
        context = {
            "providers": crud.list_providers_admin(conn),
            "methods_count": len(crud.list_methods(conn)),
            "new_applications": crud.list_applications(conn, "new", limit=5),
            "pending_reviews": crud.pending_reviews(conn, 5),
            "new_requests": crud.list_requests(conn, "new", limit=5),
        }
    return render(request, "admin/providers.html", context)


# --- График посещений -------------------------------------------------------

MONTHS_SHORT = ("янв", "фев", "мар", "апр", "мая", "июн",
                "июл", "авг", "сен", "окт", "ноя", "дек")
MONTHS_FULL = ("января", "февраля", "марта", "апреля", "мая", "июня",
               "июля", "августа", "сентября", "октября", "ноября", "декабря")

# За какие сроки можно посмотреть график.
VISIT_PERIODS = (7, 30, 90)

# Размеры картинки. Она тянется по ширине страницы, но считается в этих
# числах: так столбики остаются одинаковой толщины и не плывут.
CHART_WIDTH = 720
CHART_TOP = 16
CHART_PLOT = 130
CHART_BASE = CHART_TOP + CHART_PLOT
# Под столбиками - строка с числами месяца, слева - полоса под подписи шкалы.
# На телефоне картинка сжимается, а шрифт в ней задаётся крупнее, поэтому
# места заложено с запасом: иначе «100» обрезается, а дни налезают на столбики.
CHART_LABEL_Y = CHART_BASE + 20
CHART_HEIGHT = CHART_BASE + 34
CHART_GUTTER = 60
# Поле справа: подпись последнего дня стоит по центру столбика и выступает
# за его край, иначе у неё срезается хвост.
CHART_RIGHT = 28
CHART_GAP = 2
# Предел толщины столбика на графике подключений: в разбивке по
# месяцам их бывает два-три на всю ширину.
CHART_BAR_MAX = 56


def plural_views(count: int) -> str:
    """«1 открытие», «2 открытия», «5 открытий»."""
    if 11 <= count % 100 <= 14:
        return "открытий"
    tail = count % 10
    if tail == 1:
        return "открытие"
    if tail in (2, 3, 4):
        return "открытия"
    return "открытий"


def total_places_text(count: int) -> str:
    """Число мест во всём каталоге, пока фильтр пуст: «194 места по Казахстану».

    Возвращает ключ перевода с %s: по-казахски слово от числа не меняется.
    """
    if 11 <= count % 100 <= 14:
        return "%s мест по Казахстану"
    tail = count % 10
    if tail == 1:
        return "%s место по Казахстану"
    if tail in (2, 3, 4):
        return "%s места по Казахстану"
    return "%s мест по Казахстану"


def day_parts(day: str) -> tuple[int, int]:
    """«2026-10-04» -> (4, 9): число и номер месяца с нуля."""
    _, month, number = day.split("-")
    return int(number), int(month) - 1


def nice_ceiling(value: int) -> int:
    """Круглая величина сверху для шкалы: 34 -> 50, 7 -> 10, 0 -> 5.

    Без этого верхняя подпись шкалы была бы вроде «34», и глазу не на что
    опереться при сравнении соседних дней.
    """
    if value <= 5:
        return 5
    step = 10 ** (len(str(value)) - 1)
    for factor in (1, 2, 5):
        if value <= step * factor:
            return step * factor
    return step * 10


def visits_chart(series: list[dict]) -> dict:
    """Готовая геометрия столбчатого графика: считать её в шаблоне неудобно.

    Один ряд данных - один цвет у всех столбиков: высота уже говорит о
    величине, красить её вторично незачем. Подписаны не все дни, а самый
    высокий и последний: число у каждого столбика превращает график в кашу,
    а точные числа и так есть в таблице под ним.
    """
    count = len(series)
    top = nice_ceiling(max((point["views"] for point in series), default=0))
    bar_width = (CHART_WIDTH - CHART_GAP * (count - 1)) / count
    step = max(1, count // 6)

    bars = []
    for index, point in enumerate(series):
        height = point["views"] / top * CHART_PLOT
        number, month = day_parts(point["day"])
        bars.append({
            "x": round(index * (bar_width + CHART_GAP), 2),
            "width": round(bar_width, 2),
            "y": round(CHART_BASE - height, 2),
            "height": round(height, 2),
            "radius": round(min(3, bar_width / 2), 2),
            "views": point["views"],
            "middle": round(index * (bar_width + CHART_GAP) + bar_width / 2, 2),
            "label": f"{number} {MONTHS_SHORT[month]}",
            "show_label": index % step == 0 or index == count - 1,
            "title": (
                f"{number} {MONTHS_FULL[month]} - "
                f"{point['views']} {plural_views(point['views'])}"
            ),
        })

    # Подписываем самый высокий день и последний. Если это один и тот же
    # столбик, подпись остаётся одна.
    best = max(range(count), key=lambda i: series[i]["views"])
    marked = {best, count - 1}
    for index in marked:
        if bars[index]["views"]:
            bars[index]["value_label"] = True

    return {
        "width": CHART_WIDTH,
        "height": CHART_HEIGHT,
        "base": CHART_BASE,
        "label_y": CHART_LABEL_Y,
        "gutter": CHART_GUTTER,
        "right": CHART_RIGHT,
        "top": top,
        "bars": bars,
        "lines": [
            {"y": round(CHART_BASE - part * CHART_PLOT, 2), "value": round(top * part)}
            for part in (0, 0.5, 1)
        ],
    }


def growth_chart(series: list[dict]) -> dict:
    """Геометрия графика подключений. Столбик собран из двух частей.

    Внизу тёмным - заявки, которые заполнил сам специалист, сверху светлым
    - заведённые администратором. Вопрос владельца звучит «сколько
    специалистов разместили свои карточки», и ответ на него должен
    читаться с графика, а не только из таблицы. Части рисуются одна поверх
    другой - сначала весь столбик светлым, потом нижняя часть тёмным. Так
    скругление остаётся у всего столбика разом, а не у каждого куска.
    """
    count = len(series)
    top = nice_ceiling(max((point["total"] for point in series), default=0))
    # Каждому столбику своё место равной ширины, сам столбик стоит в нём по
    # центру. Толщина ограничена: в разбивке по месяцам столбиков бывает
    # два-три, и без предела они растягивались бы в плиты во всю страницу.
    slot = CHART_WIDTH / count
    bar_width = min(slot - CHART_GAP, CHART_BAR_MAX)
    step = max(1, count // 6)

    bars = []
    for index, point in enumerate(series):
        whole = point["total"] / top * CHART_PLOT
        lower = point["own"] / top * CHART_PLOT
        left = index * slot + (slot - bar_width) / 2
        bars.append({
            "x": round(left, 2),
            "width": round(bar_width, 2),
            "y": round(CHART_BASE - whole, 2),
            "height": round(whole, 2),
            "own_y": round(CHART_BASE - lower, 2),
            "own_height": round(lower, 2),
            "radius": round(min(3, bar_width / 2), 2),
            "total": point["total"],
            "middle": round(left + bar_width / 2, 2),
            "label": point["label"],
            "show_label": index % step == 0 or index == count - 1,
            "title": point["title"],
        })

    # Подписываем самый урожайный столбик и последний. Числа у каждого
    # превратили бы график в кашу, а точные значения есть в таблице.
    best = max(range(count), key=lambda i: series[i]["total"]) if count else 0
    for index in {best, count - 1} if count else ():
        if bars[index]["total"]:
            bars[index]["value_label"] = True

    return {
        "width": CHART_WIDTH,
        "height": CHART_HEIGHT,
        "base": CHART_BASE,
        "label_y": CHART_LABEL_Y,
        "gutter": CHART_GUTTER,
        "right": CHART_RIGHT,
        "top": top,
        "bars": bars,
        "lines": [
            {"y": round(CHART_BASE - part * CHART_PLOT, 2), "value": round(top * part)}
            for part in (0, 0.5, 1)
        ],
    }


# --- Сводка -----------------------------------------------------------------

# Размеры картинок графика: для планшета, для телефона и для компьютера, где
# вся сводка стоит в один экран и график занимает среднюю колонку. Сжимать одну под
# телефон нельзя - тридцать столбиков превращаются в полоску, а подписи
# налезают друг на друга.
PEOPLE_CHARTS = (
    {"kind": "wide", "width": 720, "plot": 130, "gutter": 34, "gap": 3, "font": 11,
     "ticks": 5},
    {"kind": "phone", "width": 340, "plot": 155, "gutter": 28, "gap": 2, "font": 12,
     "ticks": 4},
    {"kind": "desk", "width": 560, "plot": 138, "gutter": 30, "gap": 3, "font": 11.5,
     "ticks": 5},
)

# Сколько источников стоит отдельной строкой. Остальные складываются в
# «Другие»: на компьютере сводка должна умещаться в экран без прокрутки.
SUMMARY_SOURCES = 7


def plural(count: int, one: str, few: str, many: str) -> str:
    """Слово к числу: 1 заявка, 2 заявки, 5 заявок."""
    if 11 <= count % 100 <= 14:
        return many
    return {1: one, 2: few, 3: few, 4: few}.get(count % 10, many)


# Толще столбики не растут: за два-три дня они превратились бы в плиты.
SUMMARY_BAR_MAX = 44


def people_chart(series: list[dict], size: dict, now: datetime) -> dict:
    """Геометрия графика «Сколько людей заходило»: по дням или по часам.

    Столбик, который ещё не кончился (сегодня или нынешний час), светлее:
    он не значит спада."""
    count = len(series)
    hourly = series[0]["hour"] is not None
    most = max(point["people"] for point in series)
    # Верх шкалы подобран так, чтобы и половина была целой: «37,5 человека»
    # не бывает. Сразу до 200 не прыгаем - треть картинки осталась бы пустой.
    top = 10 ** max(1, len(str(most)) - 1)
    top = next(top * n // 10 for n in (10, 20, 30, 40, 60, 80, 100) if top * n // 10 >= most)
    head = 24
    base = head + size["plot"]
    slot = (size["width"] - size["gutter"] - 6) / count
    width = min(slot - size["gap"], SUMMARY_BAR_MAX)
    best = max(range(count), key=lambda i: series[i]["people"])
    # Подписи идут от последнего дня назад, по часам - каждые шесть часов.
    step = 6 if hourly else max(1, -(-(count - 1) // (size["ticks"] - 1)))
    bars = []
    for index, point in enumerate(series):
        height = point["people"] / top * size["plot"]
        left = size["gutter"] + 4 + index * slot + (slot - width) / 2
        day, hour, last = point["day"], point["hour"], index == count - 1
        today = day == now.date()
        if hourly:
            label = f"{hour}:00"
            when = f"{hour}:00-{hour + 1}:00"
            unfinished = today and hour == now.hour
        else:
            label = "сегодня" if today else f"{day.day} {MONTHS_SHORT[day.month - 1]}"
            when = f"{day.day} {MONTHS_FULL[day.month - 1]}"
            unfinished = today
        bars.append({
            "x": round(left, 2),
            "y": round(base - height, 2),
            "width": round(width, 2),
            "height": round(height, 2),
            "middle": round(left + width / 2, 2),
            "people": point["people"],
            "unfinished": unfinished,
            "label": label,
            # Подпись последнего узкого столбика прижата к краю картинки.
            "label_end": last and not hourly and slot < 60,
            "show_label": (index if hourly else count - 1 - index) % step == 0,
            "show_value": bool(point["people"]) and (
                index == best or count <= 7 or (last and not hourly)
            ),
            "title": (
                f"{when}: {point['people']} "
                + plural(point["people"], "человек", "человека", "человек")
            ),
        })
    return {
        **size,
        "height": base + 30,
        "base": base,
        "bars": bars,
        "lines": [
            {"y": round(base - part * size["plot"], 2), "value": f"{top * part:g}"}
            for part in (0, 0.5, 1)
        ],
    }


def days_text(first: date, last: date) -> str:
    """Срок словами: «29 декабря», «23-29 декабря», «30 ноября - 29 декабря»."""
    end = f"{last.day} {MONTHS_FULL[last.month - 1]}"
    if first == last:
        return end
    if first.month == last.month:
        return f"{first.day}-{end}"
    return f"{first.day} {MONTHS_FULL[first.month - 1]} - {end}"


@app.get("/admin/dashboard", response_class=HTMLResponse)
def admin_summary(request: Request, period: str = "", first: str = "", last: str = ""):
    """Сводка: что ждёт администратора и главные числа сайта за срок.

    Срок - готовый (`period`) или свои даты (`first` и `last`), по умолчанию
    сегодня. Подробности - на прежних страницах, ссылка на нужную стоит у
    каждого блока. Адресов посетителей здесь нет, только числа.
    """
    if guard := require_admin(request):
        return guard
    now = datetime.now(KZ_TIME)
    today = now.date()
    if period not in dict(dashboard.PERIODS):
        period = dashboard.DEFAULT_PERIOD
    begin, end = dashboard.period_days(period, today)
    date_error = ""
    if first or last:
        if span := dashboard.custom_days(first, last, today):
            begin, end = span
            period = "custom"
        else:
            date_error = (
                f"Даты можно выбрать с {dashboard.oldest_day(today):%d.%m.%Y} по"
                f" {today:%d.%m.%Y}, первая не позже второй. Показан сегодняшний день."
            )
            period = dashboard.DEFAULT_PERIOD
            begin, end = dashboard.period_days(period, today)
    length = (end - begin).days + 1
    in_kz = kazakhstan_check()
    with db_session() as conn:
        people = dashboard.people(conn, begin, end, today, in_kz)
        report = crud.traffic_report(conn, begin, end, today, in_kz)
        terms = [
            {"id": row["id"], "name": row["name"],
             "left": payments.days_left(row["promo_until"], today)}
            for row in crud.promo_providers(conn)
        ]
        context = {
            "people": people,
            "contacts": dashboard.contacts(conn, begin, end),
            "applied": dashboard.applications(conn, begin, end),
            "reviewed": dashboard.reviews(conn, begin, end),
            "money": dashboard.money(conn, begin, end, today),
            "in_progress": crud.counts_by_status(conn, "applications").get("in_progress", 0),
            "providers_total": sum(
                row["n"] for row in crud.provider_counts_by(conn, "provider_type")
            ),
            "reviews_total": crud.counts_by_status(conn, "reviews").get("published", 0),
        }
    active = [row for row in terms if row["left"] is not None and row["left"] >= 0]
    traffic = [
        {"label": sources.label(row["source"]), "people": row["people"]}
        for row in report["sources"] if row["people"]
    ]
    if len(traffic) > SUMMARY_SOURCES + 1:
        rest = sum(row["people"] for row in traffic[SUMMARY_SOURCES:])
        traffic = traffic[:SUMMARY_SOURCES] + [{"label": "Другие", "people": rest}]
    # С чем сравнение: «вчера» понятнее, чем «1 день до этого».
    before_label = {"today": "вчера за весь день", "yesterday": "позавчера"}.get(
        period,
        "днём раньше" if length == 1
        else f"{length} {payments.plural_days(length)} до этого",
    )
    # Подробные страницы знают только 7 и 30 дней либо одну дату.
    if period == "today":
        visitors_query = "days=1"
    elif length == 1:
        visitors_query = f"date={begin.isoformat()}"
    else:
        visitors_query = "days=7" if period == "7" else "days=30"
    source_query = visitors_query
    if period == "custom" and length > 1:
        source_query += f"&src_from={begin.isoformat()}&src_to={end.isoformat()}"
    since = report["started"]
    context.update({
        "now": now,
        "today_text": f"{today.day} {MONTHS_FULL[today.month - 1]}",
        "only_kz": in_kz is not None,
        "periods": dashboard.PERIODS,
        "period": period,
        "period_text": days_text(begin, end),
        "hourly": length == 1,
        "first_day": begin.isoformat() if period == "custom" else "",
        "last_day": end.isoformat() if period == "custom" else "",
        "date_min": dashboard.oldest_day(today).isoformat(),
        "date_max": today.isoformat(),
        "date_error": date_error,
        "before_label": before_label,
        "visitors_query": visitors_query,
        "source_query": source_query,
        "clicks_days": 30 if (today - begin).days >= 7 else 7,
        "sources_since": days_text(since, since) if since and since > begin else "",
        "charts": [people_chart(people["series"], size, now) for size in PEOPLE_CHARTS],
        "traffic": traffic,
        "traffic_max": max((row["people"] for row in traffic), default=0),
        "top_max": max((row["people"] for row in people["top"]), default=0),
        "ending": sorted(
            (row for row in active if row["left"] <= payments.DUE_SOON_DAYS),
            key=lambda row: row["left"],
        ),
        "left_text": payments.left_text,
        "active_count": len(active),
        "month_in": MONTHS_IN[today.month - 1],
        "days_text": days_text,
        "plural": plural,
    })
    return render(request, "admin/dashboard.html", context)


@app.get("/admin/growth", response_class=HTMLResponse)
def admin_growth(request: Request, step: str = "day", days: int = 30,
                 marked: str = "", changed: int = 0):
    """Динамика подключений: кто и когда просился в каталог.

    Считаются заявки по дате подачи, а не карточки по дате появления:
    карточка появляется, когда заявку одобрили, а одобряют их пачками, и
    график показывал бы ритм администратора вместо ритма людей.

    Персональных данных здесь нет - только даты, вид заявителя и отметка о
    том, кто заполнил заявку. Ни имён, ни телефонов, ни адресов.
    """
    if guard := require_admin(request):
        return guard
    if step not in growth.STEPS:
        step = "day"
    if days not in growth.DAY_PERIODS:
        days = 30
    fingerprint = request_ip_hash(request)
    with db_session() as conn:
        rows = crud.application_growth_rows(conn)
        providers_total = sum(
            row["n"] for row in crud.provider_counts_by(conn, "provider_type")
        )
        from_here = crud.applications_from_fingerprint(conn, fingerprint)
    points = growth.series(rows, step=step, days=days)
    period_total = sum(point["total"] for point in points)
    period_own = sum(point["own"] for point in points)

    context = {
        "step": step,
        "days": days,
        "day_periods": growth.DAY_PERIODS,
        "points": list(reversed(points)),
        "chart": growth_chart(points),
        "providers_total": providers_total,
        "applications_total": len(rows),
        "period_total": period_total,
        "period_own": period_own,
        "period_by_admin": period_total - period_own,
        "period_cards": sum(point["cards"] for point in points),
        "period_specialists": sum(point["specialists"] for point in points),
        "period_months": len(points),
        "from_here": from_here,
        "marked": marked,
        "changed": changed,
    }
    # «В среднем» считается от показанного срока: за неделю в разбивке по
    # дням и за месяц в разбивке по месяцам. Делить месяцы на недели незачем -
    # в месяцах и смотрят на месяцы.
    if step == "month":
        context["average"] = round(period_total / max(1, len(points)), 1)
        context["average_label"] = "в среднем за месяц"
    else:
        context["average"] = round(period_total / days * 7, 1)
        context["average_label"] = "в среднем за неделю"
    return render(request, "admin/growth.html", context)


@app.post("/admin/growth/fingerprint")
async def admin_growth_fingerprint(request: Request):
    """Отметить заявки, поданные с нынешнего адреса, как свои - или снять
    отметку.

    До появления столбца `by_admin` заявки не различались, и отличить
    заведённые администратором можно только по отпечатку адреса: сам адрес
    из него не восстановить, но видно, что записи сделаны с одного
    устройства. Администратор нажимает кнопку с того адреса, с которого
    заводил заявки; сетей может быть несколько, и тогда нажатий тоже.

    Действие обратимо: вторая кнопка снимает отметку с того же отпечатка.
    """
    if guard := require_admin(request):
        return guard
    form = await request.form()
    mark = form.get("mark", "") == "1"
    fingerprint = request_ip_hash(request)
    with db_session() as conn:
        changed = crud.mark_applications_from_fingerprint(conn, fingerprint, mark)
    return RedirectResponse(
        f"/admin/growth?marked={'1' if mark else '0'}&changed={changed}",
        status_code=REDIRECT,
    )


@app.get("/admin/stats", response_class=HTMLResponse)
def admin_stats(request: Request, days: int = 30):
    """Числа по каталогу, заявкам, отзывам и обращениям.

    Страница закрытая: на ней видно, сколько обращений просрочено и сколько
    отзывов ждёт проверки, а это внутренняя кухня. Персональных данных здесь
    нет - только счётчики, ни одного имени и ни одного телефона.
    """
    if guard := require_admin(request):
        return guard
    if days not in VISIT_PERIODS:
        days = 30
    with db_session() as conn:
        visits = crud.visit_series(conn, days)
        by_type = crud.provider_counts_by(conn, "provider_type")
        by_city = crud.provider_counts_by(conn, "city")
        methods = crud.provider_counts_by_method(conn)
        applications = crud.counts_by_status(conn, "applications")
        reviews = crud.counts_by_status(conn, "reviews")
        requests = crud.counts_by_status(conn, "requests")
        ratings = crud.review_ratings(conn)
        context = {
            "providers_total": sum(row["n"] for row in by_type),
            "providers_test": crud.test_providers_count(conn),
            "providers_without_methods": crud.providers_without_methods(conn),
            "by_type": by_type,
            "by_city": by_city,
            "methods": methods,
            "applications": applications,
            "applications_total": sum(applications.values()),
            "applications_month": crud.created_since(conn, "applications", 30),
            "reviews": reviews,
            "reviews_total": sum(reviews.values()),
            "reviews_month": crud.created_since(conn, "reviews", 30),
            "rating_avg": crud.average_published_rating(conn),
            "ratings": ratings,
            "requests": requests,
            "requests_total": sum(requests.values()),
            "requests_overdue": crud.requests_waiting_longer_than(
                conn, REQUEST_ANSWER_DAYS
            ),
        }
    views = [point["views"] for point in visits]
    context["visits"] = list(reversed(visits))
    context["visits_days"] = days
    context["visits_periods"] = VISIT_PERIODS
    context["visits_total"] = sum(views)
    context["visits_per_day"] = round(sum(views) / days, 1)
    context["visits_chart"] = visits_chart(visits)
    # Длина полосок считается от самого большого значения в своей таблице:
    # иначе короткие ряды выглядят одинаково, а длинные упираются в край.
    context["max_type"] = max((row["n"] for row in by_type), default=0)
    context["max_city"] = max((row["n"] for row in by_city), default=0)
    context["max_method"] = max((row["n"] for row in methods), default=0)
    context["max_rating"] = max(ratings.values(), default=0)
    return render(request, "admin/stats.html", context)


@app.get("/admin/sources")
def admin_sources(days: int = 7):
    """Прежний адрес таблицы «Откуда пришли»: теперь она на «Посетителях»."""
    days = days if days in {period for period, _ in VISITOR_PERIODS} else 7
    return RedirectResponse(f"/admin/visitors?days={days}#sources", status_code=REDIRECT)


# Сроки, за которые можно смотреть посетителей. Дольше журнала не бывает:
# записи старше VISIT_LOG_DAYS удаляются.
VISITOR_PERIODS = ((1, "Сегодня"), (7, "7 дней"), (30, "30 дней"))

# Длинные сроки только для таблицы «Откуда пришли»: её дневные итоги
# хранятся без адресов и не удаляются (crud.rollup_traffic).
SOURCE_PERIODS = ((90, "90 дней"), (365, "Год"))


def kazakhstan_check():
    """Проверка «адрес из Казахстана» или None, если справочника мест нет."""
    return geo.in_kazakhstan if geo.database_available() else None


@app.get("/admin/visitors", response_class=HTMLResponse)
def admin_visitors(
    request: Request,
    days: int = 7,
    ip: str = "",
    date: str = "",
    bots: int = 0,
    world: int = 0,
    src: int = 0,
    src_from: str = "",
    src_to: str = "",
):
    """Уникальные посетители за период или за конкретную дату, по адресам.

    Дата (`?date=2026-10-10`) берётся по времени Казахстана: с полуночи до
    полуночи. Дальше срока хранения журнала выбирать нет смысла - тех
    записей уже нет, поэтому поле ограничено этим сроком.

    По умолчанию считается только Казахстан: из других стран идут в
    основном программы под видом обычных браузеров. `world=1` - все страны.
    Нет справочника мест - страны не различить, и показываются все.

    У таблицы «Откуда пришли» может быть свой, более длинный срок: `src`
    (90 или 365 дней) либо свои даты `src_from` и `src_to`. Без них она
    показывает то же, что вся страница.

    Здесь видны персональные данные, поэтому страница закрытая, как и вся
    админка. Записи старше срока хранения сюда не попадают - их уже нет.
    """
    if guard := require_admin(request):
        return guard
    if days not in {period for period, _ in VISITOR_PERIODS}:
        days = 7
    today = datetime.now(KZ_TIME).date()
    oldest = today - timedelta(days=crud.VISIT_LOG_DAYS - 1)
    day = parse_visit_day(date, oldest, today)
    date_error = ""
    if date and day is None:
        date_error = (
            f"Дату можно выбрать с {oldest:%d.%m.%Y} по {today:%d.%m.%Y}:"
            " более старые записи журнал уже удалил."
        )
    in_kz = None if world else kazakhstan_check()
    with db_session() as conn:
        context = {
            "days": days,
            "periods": VISITOR_PERIODS,
            "retention_days": crud.VISIT_LOG_DAYS,
            "gap_minutes": crud.VISIT_GAP_MINUTES,
            "ip": ip,
            "day": day,
            "date_min": oldest.isoformat(),
            "date_max": today.isoformat(),
            "date_error": date_error,
            # Хвост адреса, чтобы переход к посетителю и обратно не терял
            # выбранную дату, период и показ роботов.
            "scope_query": (f"date={day.isoformat()}" if day else f"days={days}")
            + ("&world=1" if world else "")
            + ("&bots=1" if bots else ""),
            "world": bool(world),
            "only_kz": in_kz is not None,
            # Показывать ли роботов в таблице. По умолчанию нет: страница
            # про людей. Но проверить отсев глазами надо, иначе он
            # превращается в «сайт сам решил, а я поверь».
            "show_bots": bool(bots),
        }
        if ip:
            context["pages"] = crud.visitor_pages(
                conn, ip, days, day=day, with_bots=True
            )
            context["place"] = geo.locate(ip)
            context["org"] = geo.org(ip)
        else:
            rows = crud.visitors(conn, days, day, with_bots=bool(bots))
            # Место ищется при показе, а не при записи: так оно есть и у
            # старых записей журнала, а схема базы не меняется.
            places = geo.locate_many(row["ip"] for row in rows)
            context["places"] = places
            if in_kz:
                rows = [
                    row for row in rows
                    if places[row["ip"]]["iso"] == geo.KAZAKHSTAN_ISO
                ]
            context["rows"] = rows
            люди = [row for row in rows if not row["is_bot"]]
            # Люди считаются отдельно от строк таблицы: с показом роботов
            # адрес, где были и человек, и робот, помечен там роботом.
            ips = crud.visitor_ips(conn, days, day)
            context["unique_count"] = (
                sum(1 for one in ips if in_kz(one)) if in_kz else len(ips)
            )
            # Сколько адресов осталось за рамками: без этой строки падение
            # чисел после включения отбора выглядело бы потерей.
            context["abroad_count"] = len(ips) - context["unique_count"]
            context["views_total"] = sum(int(row["views"]) for row in люди)
            context["visits_total"] = sum(int(row["visits"]) for row in люди)
            # Владелец адреса - рядом с местом: «США, North Bergen» мало
            # что говорит, «DigitalOcean» объясняет сразу.
            context["orgs"] = geo.org_many(row["ip"] for row in rows)
            context["geo"] = geo.summary(places[row["ip"]] for row in люди)
            # Сколько адресов отсеяно как роботы. Без этой строки непонятно,
            # куда делись заходы, которые видно в журнале сервера.
            context["bots_count"] = crud.bots_count(conn, days, day)
            # Обход каталога через сотни адресов: смотрим один день.
            wave_day = day or (today if days == 1 else None)
            if wave_day:
                context["wave_day"] = wave_day
                context["wave"] = crud.wave_summary(conn, wave_day)
            # Откуда пришли: поисковики, соцсети, ссылки с метками.
            if src not in {period for period, _ in SOURCE_PERIODS}:
                src = 0
            span, src_error = parse_source_span(src_from, src_to, today)
            if span:
                src = 0
                first, last = span
            elif src:
                first, last = today - timedelta(days=src - 1), today
            elif day:
                first, last = day, day
            else:
                first, last = today - timedelta(days=days - 1), today
            report = crud.traffic_report(conn, first, last, today, in_kz)
            for row in report["sources"]:
                row["label"] = sources.label(row["source"])
            context["traffic"] = report
            context["sources_max"] = max(
                (r["people"] for r in report["sources"]), default=0
            )
            context["source_label"] = sources.label
            context["source_periods"] = SOURCE_PERIODS
            context["src"] = src
            context["src_span"] = span
            context["src_last"] = last
            context["src_error"] = src_error
            context["page_label"] = (
                f"{day:%d.%m.%Y}" if day else dict(VISITOR_PERIODS)[days]
            )
    context["geo_status"] = geo.status()
    context["geo_available"] = context["geo_status"] == "ok"
    age = geo.database_age_days()
    context["geo_stale_days"] = age if age is not None and age > geo.STALE_DAYS else None
    context["geo_attribution"] = geo.ATTRIBUTION_URL
    return render(request, "admin/visitors.html", context)


@app.post("/admin/visitors/wave")
def admin_visitors_wave(
    request: Request, day: str = Form(""), action: str = Form("")
):
    """Не считать обход каталога за один день - или вернуть его в счёт.

    Записи не удаляются, у них меняется пометка, поэтому действие обратимо.
    Делает это только человек по кнопке, при запуске сайта ничего не правится.
    """
    if guard := require_admin(request):
        return guard
    today = datetime.now(KZ_TIME).date()
    picked = parse_visit_day(day, today - timedelta(days=crud.VISIT_LOG_DAYS - 1), today)
    if picked is None or action not in ("hide", "restore"):
        raise HTTPException(status_code=400, detail="Неизвестный день или действие")
    with db_session() as conn:
        if action == "hide":
            crud.hide_wave(conn, picked)
        else:
            crud.restore_wave(conn, picked)
        if picked < today:
            crud.reroll_day(conn, picked, kazakhstan_check())
    return RedirectResponse(
        f"/admin/visitors?date={picked.isoformat()}", status_code=REDIRECT
    )


def parse_visit_day(value: str, oldest: date, newest: date) -> date | None:
    """Дата из адреса: «2026-10-10». Мусор и даты вне срока хранения - None."""
    if not value:
        return None
    try:
        day = date.fromisoformat(value.strip())
    except ValueError:
        return None
    return day if oldest <= day <= newest else None


def parse_source_span(
    first: str, last: str, today: date
) -> tuple[tuple[date, date] | None, str]:
    """Свои даты таблицы «Откуда пришли»: (с какого по какой день, ошибка).

    Нижней границы нет: за дни до начала учёта таблица просто пуста, и
    подпись под ней говорит, с какого дня есть данные.
    """
    if not first and not last:
        return None, ""
    try:
        begin = date.fromisoformat(first.strip())
        end = min(date.fromisoformat(last.strip()), today)
    except ValueError:
        return None, "Укажите обе даты: с какого и по какой день."
    if begin > end:
        return None, "Первая дата должна быть не позже второй и не позже сегодня."
    return (begin, end), ""


# Сроки, за которые можно смотреть переходы. Сами переходы не стареют,
# поэтому сроки любые, вплоть до «всё время» (это 0 в адресе страницы).
# А вот открытия карточек берутся из журнала посещений, а он живёт
# VISIT_LOG_DAYS дней: за больший срок в колонках «Карточку открыли» и
# «Доля» стоит прочерк - не ноль, потому что это «не знаем», а не «ни
# разу».
CLICK_PERIODS = (
    (7, "7 дней"),
    (30, "30 дней"),
    (90, "90 дней"),
    (365, "год"),
    (0, "всё время"),
)

# По каким колонкам таблицы переходов можно сортировать. По умолчанию -
# по возрастанию «Всего за период»: сверху те, к кому почти не переходят.
CLICK_SORT_KEYS = (
    "name", "views", "phone", "whatsapp", "website",
    "instagram", "total", "share", "all_time",
)

# Отбор по продвижению. Вопрос, ради которого он нужен: как дела с
# переходами у тех, кто платил за платное место. Отбор идёт по карточке:
# 'now' - срок показа ещё не кончился, 'ended' - кончился, но срок или
# оплата были. Сам переход о продвижении ничего не знает, и пометки на нём
# нет: он не помнит, в блоке его сделали или в обычном списке.
CLICK_PROMO_FILTERS = (
    ("all", "Все"),
    ("now", "Продвижение идёт"),
    ("ended", "Срок кончился"),
)


def click_promo_state(row, today) -> str:
    """Что у этой карточки с продвижением: 'now', 'ended' или пусто.

    Платившим считается и тот, у кого срок поставлен руками без записанной
    оплаты: подаренный месяц - такое же платное место, и выпадать из
    отбора ему незачем. Так же считает страница «Оплаты».
    """
    left = payments.days_left(row["promo_until"], today)
    if left is not None and left >= 0:
        return "now"
    was_promoted = bool((row["promo_until"] or "").strip()) or int(
        row["promo_payments"] or 0
    )
    return "ended" if was_promoted else ""


@app.get("/admin/clicks", response_class=HTMLResponse)
def admin_clicks(
    request: Request,
    days: int = 30,
    sort: str = "total",
    order: str = "asc",
    promo: str = "all",
):
    """Переходы по кнопкам связи - по строке на место занятий.

    Персональных данных здесь нет: счётчик переходов не знает, кто нажал.
    Открытия карточек берутся из журнала посещений, уже без роботов.
    """
    if guard := require_admin(request):
        return guard
    if days not in {period for period, _ in CLICK_PERIODS}:
        days = 30
    if promo not in {code for code, _ in CLICK_PROMO_FILTERS}:
        promo = "all"
    # 0 в адресе - «всё время»: запросу это передаётся как None.
    period = None if days == 0 else days
    # Короткие сроки считаются прямо по журналу посещений - он точен, но
    # живёт VISIT_LOG_DAYS дней. Длинные берутся из дневного свода, где
    # лежат только числа. Пока свод пуст (первый день после его появления),
    # показываем прочерк: ноль читался бы как «карточку не открывали», а на
    # деле открытий этих дней уже никто не знает.
    short_period = period is not None and period <= crud.VISIT_LOG_DAYS
    with db_session() as conn:
        views_from = "" if short_period else crud.card_views_first_day(conn)
        views_known = short_period or bool(views_from)
        if short_period:
            views = crud.provider_card_views(conn, period)
        elif views_known:
            views = crud.card_views_rolled(conn, period)
        else:
            views = {}
        rows = []
        today = payments.today_local()
        for row in crud.contact_clicks_by_provider(conn, period):
            seen = views.get(int(row["id"]), 0) if views_known else None
            total = int(row["total"])
            state = click_promo_state(row, today)
            if promo != "all" and state != promo:
                continue
            rows.append({
                **dict(row),
                "promo_state": state,
                "promo_left_text": payments.left_text(
                    payments.days_left(row["promo_until"], today)
                ),
                "views": seen,
                # Доля считается от открытий карточки, но в числителе все
                # переходы, в том числе сделанные прямо из списка каталога.
                # Поэтому доля может выйти и больше ста процентов - под
                # таблицей об этом сказано словами.
                "share": round(total / seen * 100) if seen else None,
            })
        if sort not in CLICK_SORT_KEYS:
            sort = "total"
        if order not in {"asc", "desc"}:
            order = "asc"

        def sort_value(row):
            value = row[sort]
            if sort == "name":
                return (str(value or "").casefold(),)
            # Прочерк в «Доле» (карточку не открывали) - всегда в конце.
            if value is None:
                return (1, 0)
            return (0, value)

        # Внутри одинаковых значений - по названию, стабильно.
        rows.sort(key=lambda row: str(row["name"] or "").casefold())
        rows.sort(key=sort_value, reverse=(order == "desc"))
        if sort == "share" and order == "desc":
            rows.sort(key=lambda row: row["share"] is None)
        context = {
            "sort": sort,
            "order": order,
            "days": days,
            "period_label": dict(CLICK_PERIODS)[days],
            "periods": CLICK_PERIODS,
            "promo": promo,
            "promo_filters": CLICK_PROMO_FILTERS,
            "promo_label": dict(CLICK_PROMO_FILTERS)[promo],
            "views_known": views_known,
            "views_from": views_from,
            "kz_from": crud.kz_count_from(conn),
            "retention_days": crud.VISIT_LOG_DAYS,
            "rows": rows,
            "clicks_total": sum(int(row["total"]) for row in rows),
            "whatsapp_total": sum(int(row["whatsapp"]) for row in rows),
            "phone_total": sum(int(row["phone"]) for row in rows),
            "from_list_total": sum(int(row["from_list"]) for row in rows),
            "views_total": (
                sum(int(row["views"]) for row in rows) if views_known else None
            ),
            # При отборе итог за всё время складывается из отобранных
            # строк: общее число сайта рядом с частью таблицы читалось бы
            # как её итог.
            "all_time_total": (
                crud.contact_clicks_total(conn)
                if promo == "all"
                else sum(int(row["all_time"]) for row in rows)
            ),
        }
    return render(request, "admin/clicks.html", context)


# --- Оплаты продвижения -----------------------------------------------------
#
# Одна страница на всё, что связано с деньгами: итоги, кому пора написать,
# у кого какой срок и журнал оплат. Правила сроков - в app/payments.py.

MONTHS_IN = ("январе", "феврале", "марте", "апреле", "мае", "июне",
             "июле", "августе", "сентябре", "октябре", "ноябре", "декабре")


def reminder_state(row, sent_at, today) -> dict:
    """Где карточка в цепочке напоминаний о продлении (app/renewal.py).

    `sent_at` - времена отправок о нынешнем сроке. Если их нет, но стоит
    прежняя отметка «предупредил» об этом же сроке (её ставили руками до
    появления напоминаний), она засчитывается как первое сообщение: иначе
    тем, кому уже написали, агент написал бы «первое» ещё раз.
    """
    until = (row["promo_until"] or "").strip()
    sent = [local_day(value) for value in sent_at]
    notified_for = (row["promo_notified_for"] or "").strip()
    if not sent and until and notified_for == until and row["promo_notified_at"]:
        sent = [local_day(row["promo_notified_at"])]
    replied = bool(until) and (row["promo_replied_for"] or "").strip() == until
    step = renewal.next_step(until, sent, replied, today)
    next_on = None if step else renewal.next_date(until, sent, replied, today)
    return {
        "step": step,
        "sent_count": len(sent),
        "last_sent": sent[-1].isoformat() if sent else "",
        "next_on": next_on.isoformat() if next_on else "",
        "replied": replied,
    }


def local_day(value: str):
    """Дата события по Казахстану: в базе время по Гринвичу."""
    return payments.parse_day(local_date(value)) or payments.parse_day((value or "")[:10])


def promo_row(row, today, sent_at=()) -> dict:
    """Строка таблицы сроков с посчитанным остатком и состоянием."""
    left = payments.days_left(row["promo_until"], today)
    notified_for = (row["promo_notified_for"] or "").strip()
    reminder = reminder_state(row, list(sent_at), today)
    return {
        **dict(row),
        "left": left,
        "left_text": payments.left_text(left),
        "active": left is not None and left >= 0,
        "due": bool(reminder["step"]),
        "reminder": reminder,
        # Отметка относится только к нынешнему сроку. После продления она
        # остаётся в базе, но к новому сроку уже не подходит.
        "notified": bool(notified_for) and notified_for == row["promo_until"],
    }


def ad_placement_view(row, today) -> dict:
    """Размещение баннера для страницы «Оплаты»: даты, остаток, состояние.

    Строку заводит запуск (`database.ensure_ad_placement`), но страница
    должна открываться и без неё - иначе ошибка в одной таблице уронила
    бы весь раздел оплат.
    """
    placed_on = (row["placed_on"] or "") if row else ""
    until = (row["until"] or "") if row else ""
    notified_for = ((row["notified_for"] or "").strip()) if row else ""
    left = ads.days_left(until, today)
    return {
        "key": ads.CATALOG_AD,
        "name": ads.ad_name(ads.CATALOG_AD),
        "placed_on": placed_on,
        "until": until,
        "left": left,
        "left_text": ads.left_text(until, today),
        "active": left is not None and left >= 0,
        "due": ads.needs_message(until, notified_for, today),
        "notified": bool(notified_for) and notified_for == until,
        "notified_at": (row["notified_at"] or "") if row else "",
        "months": ads.DEFAULT_MONTHS,
    }


@app.get("/admin/payments", response_class=HTMLResponse)
def admin_payments(request: Request, saved: int = 0, removed: int = 0,
                   error: str = "", error_until: str = "", error_amount: str = "",
                   provider: int = 0, ad_saved: int = 0, ad_error: str = ""):
    if guard := require_admin(request):
        return guard
    today = payments.today_local()
    with db_session() as conn:
        money = crud.promo_money(conn, today.strftime("%Y-%m"))
        sends = crud.promo_reminder_days(conn)
        rows = [promo_row(row, today, sends.get(row["id"], []))
                for row in crud.promo_providers(conn)]
        journal = crud.list_promo_payments(conn)
        choices = crud.provider_choices(conn)
        saved_payment = crud.get_promo_payment(conn, saved) if saved else None
        # Отдача продвижения. Срок один на все три числа - тот, за который
        # известны открытия карточек: журнал посещений живёт 30 дней.
        payoff_days = crud.VISIT_LOG_DAYS
        shows = crud.promo_views_by_provider(conn, payoff_days)
        opens = crud.provider_card_views(conn, payoff_days)
        clicks = crud.contact_clicks_counts(conn, payoff_days)
        shows_from = crud.promo_views_first_day(conn)
        starts = crud.provider_start_days(conn)
        # Нажатия на баннер Home Tutors: эти числа обещаны рекламодателю.
        ad_stats = crud.ad_clicks_summary(conn, ads.CATALOG_AD)
        ad_row = crud.ad_placement(conn, ads.CATALOG_AD)

    # Идущие сроки - по близости конца, кончившиеся - свежие сверху, без
    # срока (оплаты есть, срок стёрли руками) - в самом конце.
    active = sorted((r for r in rows if r["active"]), key=lambda r: r["left"])
    ended = sorted((r for r in rows if r["left"] is not None and not r["active"]),
                   key=lambda r: r["left"], reverse=True)
    undated = [r for r in rows if r["left"] is None]
    due = sorted((r for r in rows if r["due"]), key=lambda r: r["left"])

    # С чем сравнивать: обычная карточка, за которую не платили. Счёт идёт
    # на день - иначе оплатившие, появившиеся на сайте неделю назад, рядом
    # с висящими месяц выглядели бы провалом из-за одного возраста.
    window_start = today - timedelta(days=payoff_days - 1)
    paid_rows = active + ended + undated
    paid_ids = {r["id"] for r in paid_rows}
    free_ids = [pid for pid in starts if pid not in paid_ids]
    opens_rate = promo.usual_per_day(free_ids, opens, starts, window_start, today)
    clicks_rate = promo.usual_per_day(free_ids, clicks, starts, window_start, today)

    payoff = []
    for r in paid_rows:
        days = promo.days_online(starts.get(r["id"], ""), window_start, today)
        payoff.append({
            "id": r["id"],
            "name": r["name"],
            "city": r["city"],
            "is_test": r["is_test"],
            "active": r["active"],
            "shows": shows.get(r["id"], 0),
            "opens": opens.get(r["id"], 0),
            "clicks": clicks.get(r["id"], 0),
            "days": days,
            "opens_usual": promo.usual_text(promo.usual_for_days(opens_rate, days)),
            "clicks_usual": promo.usual_text(promo.usual_for_days(clicks_rate, days)),
        })

    # Готовый текст напоминания для каждого, кому пора написать: те же
    # числа, что в таблице «Что дало продвижение».
    payoff_by_id = {item["id"]: item for item in payoff}
    for r in due:
        stats = payoff_by_id.get(r["id"], {})
        r["message"] = renewal.message(
            r["reminder"]["step"], r["name"], r["promo_until"], stats,
            r["reminder"]["sent_count"], today, payoff_days,
        )
        r["wa_url"] = renewal.wa_url(r["whatsapp"], r["message"])

    context = {
        "money": money,
        "month_in": MONTHS_IN[today.month - 1],
        "active_count": len(active),
        "active_label": payments.active_cards_text(len(active)),
        "due": due,
        "rows": active + ended + undated,
        "journal": journal,
        "choices": choices,
        "chosen_provider": provider,
        "today": today.isoformat(),
        "saved_payment": saved_payment,
        "removed": removed,
        "error": error,
        "error_until": error_until,
        "error_amount": error_amount,
        "payments_word": payments.plural_payments(money["payments"]),
        "due_soon_days": payments.DUE_SOON_DAYS,
        "due_past_days": payments.DUE_PAST_DAYS,
        "repeat_days": renewal.REPEAT_EVERY_DAYS,
        "max_messages": renewal.MAX_MESSAGES,
        "payoff": payoff,
        "payoff_days": payoff_days,
        "ad_stats": ad_stats,
        "ad": ad_placement_view(ad_row, today),
        "ad_saved": ad_saved,
        "ad_error": ad_error,
        "shows_from": shows_from,
        "usual_cards": len(free_ids),
    }
    return render(request, "admin/payments.html", context)


def record_promo_payment(
    conn, provider, plan, paid_on: str, amount: int, note: str, exact_until: str = ""
) -> tuple[int, str]:
    """Записать оплату в журнал и продлить срок в карточке.

    Общая часть для формы на странице «Оплаты» и для карточки, созданной
    по заявке с продвижением. Возвращает номер оплаты и новый срок.
    """
    # Непонятное значение в карточке за срок не считаем: иначе оно
    # при сравнении строк «победило» бы настоящую дату.
    current = (provider["promo_until"] or "").strip()
    if not payments.parse_day(current):
        current = ""
    if exact_until:
        period_from, period_until = paid_on, exact_until
    else:
        period_from, period_until = payments.term(current, paid_on, plan["months"])
    payment_id = crud.create_promo_payment(conn, {
        "provider_id": provider["id"],
        "provider_name": provider["name"],
        "plan": plan["code"],
        "months": plan["months"],
        "amount": amount,
        "paid_on": paid_on,
        "period_from": period_from,
        "period_until": period_until,
        "note": note,
    })
    until = max(current, period_until)
    crud.set_promo_until(conn, provider["id"], until)
    if promo_starts(current, until):
        crud.mark_promo_started(conn, provider["id"])
    return payment_id, until


def promo_starts(old_until, new_until) -> bool:
    """Начинается ли продвижение заново, а не продлевается.

    Новое - когда раньше срока не было или он уже кончился, а новый ещё
    идёт. Тогда карточка три часа стоит в блоке первой.
    """
    today = payments.today_local()
    old_day = payments.parse_day((old_until or "").strip())
    new_day = payments.parse_day((new_until or "").strip())
    if new_day is None or new_day < today:
        return False
    return old_day is None or old_day < today


def record_manual_promo(conn, provider_id: int, old_until, new_until: str,
                        start: date, amount: int) -> int:
    """Оплата за срок, поставленный в карточке руками.

    Срок уже стоит в карточке, поэтому в журнал идёт ровно он, без
    повторного продления. Возвращает номер оплаты.
    """
    until = payments.parse_day(new_until)
    plan = manual_promo_plan(start, until)
    old_day = payments.parse_day((old_until or "").strip())
    note = "срок поставлен в карточке"
    if promo_starts(old_until, new_until):
        crud.mark_promo_started(conn, provider_id)
    if old_day:
        note += " (было до %s)" % old_day.strftime("%d.%m.%Y")
    return crud.create_promo_payment(conn, {
        "provider_id": provider_id,
        "provider_name": crud.get_provider(conn, provider_id)["name"],
        "plan": plan["code"],
        "months": plan["months"],
        "amount": amount,
        "paid_on": payments.today_iso(),
        "period_from": start.isoformat(),
        "period_until": until.isoformat(),
        "note": note,
    })


@app.post("/admin/payments/new")
async def admin_payment_create(request: Request):
    """Записать оплату и продлить срок в карточке.

    Срок в карточке после оплаты никогда не становится короче прежнего:
    запись старой оплаты задним числом не должна отнять у человека дни,
    которые ему уже поставили. Укоротить срок можно только в карточке.
    """
    if guard := require_admin(request):
        return guard
    form = _form_defaults(await request.form())
    provider_id = parse_int(form["provider_id"])
    plan = promo_plan(form["plan"])
    paid_on = payments.parse_day(form["paid_on"])
    exact_until = payments.parse_day(form["until"])
    amount = parse_amount(form["amount"])
    # Ручную дату, которую не удалось разобрать, молча пропускать нельзя:
    # срок посчитался бы сам и мог продлиться второй раз.
    if form["until"].strip() and not exact_until:
        return RedirectResponse(
            f"/admin/payments?error_until=1&provider={provider_id or 0}#pay-form",
            status_code=REDIRECT,
        )
    if not provider_id or not plan or not paid_on:
        return RedirectResponse(
            f"/admin/payments?error=1&provider={provider_id or 0}#pay-form",
            status_code=REDIRECT,
        )
    # Сумму вписывают руками всегда. Раньше пустое поле означало «по цене
    # срока», и оплата могла уйти в журнал с суммой, которую никто не
    # проверял. 0 - можно: так записывается продвижение в подарок.
    if amount is None:
        return RedirectResponse(
            f"/admin/payments?error_amount=1&provider={provider_id}#pay-form",
            status_code=REDIRECT,
        )
    with db_session() as conn:
        provider = crud.get_provider(conn, provider_id)
        if provider is None:
            return RedirectResponse(
                "/admin/payments?error=1#pay-form", status_code=REDIRECT
            )
        payment_id, _ = record_promo_payment(
            conn,
            provider,
            plan,
            paid_on.isoformat(),
            # Сумма - как ввели: полная цена, скидка, часть вперёд, подарок.
            amount,
            form["note"].strip()[:300],
            exact_until.isoformat() if exact_until else "",
        )
    return RedirectResponse(f"/admin/payments?saved={payment_id}", status_code=REDIRECT)


@app.post("/admin/payments/{payment_id}/delete")
def admin_payment_delete(request: Request, payment_id: int):
    if guard := require_admin(request):
        return guard
    with db_session() as conn:
        crud.delete_promo_payment(conn, payment_id)
    return RedirectResponse("/admin/payments?removed=1#journal", status_code=REDIRECT)


@app.post("/admin/payments/notified/{provider_id}")
async def admin_payment_notified(request: Request, provider_id: int):
    """Отметка «предупредил о продлении» - или её снятие, если нажали зря."""
    if guard := require_admin(request):
        return guard
    form = _form_defaults(await request.form())
    with db_session() as conn:
        if form["undo"]:
            crud.clear_promo_notified(conn, provider_id)
        else:
            crud.mark_promo_notified(conn, provider_id)
    return RedirectResponse("/admin/payments#terms", status_code=REDIRECT)


@app.post("/admin/payments/reminder/{provider_id}")
async def admin_payment_reminder(request: Request, provider_id: int):
    """Кнопки напоминаний о продлении: «Отправил», «Ответил» и их отмена."""
    if guard := require_admin(request):
        return guard
    form = await request.form()
    action = form.get("action", "")
    today = payments.today_local()
    with db_session() as conn:
        if action == "sent":
            row = next((r for r in crud.promo_providers(conn) if r["id"] == provider_id), None)
            if row is not None:
                sends = crud.promo_reminder_days(conn).get(provider_id, [])
                step = reminder_state(row, sends, today)["step"] or renewal.REPEAT
                crud.add_promo_reminder(conn, provider_id, step)
        elif action == "undo_sent":
            crud.undo_last_promo_reminder(conn, provider_id)
        elif action == "replied":
            crud.mark_promo_replied(conn, provider_id)
        elif action == "unreplied":
            crud.mark_promo_replied(conn, provider_id, undo=True)
    return RedirectResponse("/admin/payments#due", status_code=REDIRECT)


@app.post("/admin/payments/ad")
async def admin_ad_placement(request: Request):
    """Срок размещения баннера: поставить даты или продлить на месяц.

    Две кнопки одной формы. «Продлить на месяц» считает срок сам - от
    прежнего, если он ещё идёт; «Сохранить» берёт то, что вписали. Пустое
    «до» при сохранении значит месяц от дня размещения: срок по
    умолчанию, и считать его в уме не надо.
    """
    if guard := require_admin(request):
        return guard
    form = _form_defaults(await request.form())
    key = ads.CATALOG_AD
    with db_session() as conn:
        row = crud.ad_placement(conn, key)
        placed_now = (row["placed_on"] if row else "") or ""
        until_now = (row["until"] if row else "") or ""

        if form["extend"]:
            placed_on = placed_now or payments.today_iso()
            until = ads.extended(until_now)
            crud.set_ad_placement(conn, key, placed_on, until)
            return RedirectResponse("/admin/payments?ad_saved=1#ads", status_code=REDIRECT)

        placed = payments.parse_day(form["placed_on"])
        if placed is None:
            return RedirectResponse(
                "/admin/payments?ad_error=placed#ads", status_code=REDIRECT
            )
        if (form["until"] or "").strip():
            until_day = payments.parse_day(form["until"])
            if until_day is None:
                return RedirectResponse(
                    "/admin/payments?ad_error=until#ads", status_code=REDIRECT
                )
            until = until_day.isoformat()
        else:
            _, until = ads.default_term(placed.isoformat())
        crud.set_ad_placement(conn, key, placed.isoformat(), until)
    return RedirectResponse("/admin/payments?ad_saved=1#ads", status_code=REDIRECT)


@app.post("/admin/payments/ad/notified")
async def admin_ad_notified(request: Request):
    """Отметка «написал рекламодателю» - или её снятие, если нажали зря."""
    if guard := require_admin(request):
        return guard
    form = _form_defaults(await request.form())
    with db_session() as conn:
        if form["undo"]:
            crud.clear_ad_notified(conn, ads.CATALOG_AD)
        else:
            crud.mark_ad_notified(conn, ads.CATALOG_AD)
    return RedirectResponse("/admin/payments#ads", status_code=REDIRECT)


def application_methods(conn, application) -> list:
    """Методы заявки: в базе они лежат списком кодов."""
    try:
        codes = json.loads(application["method_codes"] or "[]")
    except ValueError:
        codes = []
    by_code = {row["code"]: row for row in crud.list_methods(conn)}
    return [by_code[code] for code in codes if code in by_code]


def application_promo_plan(application):
    """Тариф продвижения, выбранный в заявке, - если по ней ещё не
    создавали карточку. Повторно оплата не записывается: у заявки с
    карточкой кнопки «Создать карточку» уже нет, но адрес формы можно
    открыть и руками."""
    if application is None or application["provider_id"]:
        return None
    if not application["wants_promo"]:
        return None
    return promo_plan(application["promo_term"])


def provider_prefill(conn, application) -> tuple[dict, set[int]]:
    """Заготовка карточки по заявке. Сама карточка создаётся только после
    того, как администратор нажмёт «Сохранить» в форме."""
    kind = application["applicant_kind"]
    data = {
        # Отдельного места занятий «врач» в справочнике нет - и не было:
        # код doctor когда-то убрали, а записи перенесли в specialist.
        # Врач из анкеты попадает туда же, а что он врач, видно по его
        # специальности и по самой заявке.
        "provider_type": application["provider_type"] or (
            "specialist" if kind in ("specialist", "doctor") else "center"
        ),
        "name": application["name"],
        "specialty": application["specialty"],
        "city": application["city"],
        "district": "",
        "address": application["address"],
        "phone": application["phone"],
        "whatsapp": application["whatsapp"],
        "website": application["link"],
        "instagram": "",
        "age_from": application["age_from"],
        "age_to": application["age_to"],
        "price_from": application["price_from"],
        "price_to": application["price_to"],
        "price_month_from": application["price_month_from"],
        "price_month_to": application["price_month_to"],
        "pricing": application["pricing"],
        "has_state_funding": 0,
        "description": application["comment"],
        "logo_path": application["logo_path"],
        "is_test": 0,
        "is_pinned": 0,
        "promo_until": "",
        "lat": None,
        "lng": None,
    }
    method_ids = {row["id"] for row in application_methods(conn, application)}
    return data, method_ids


# Казахстан целиком с запасом: точка вне рамки - почти наверняка перепутаны
# широта и долгота или вставлено что-то не то.
KZ_LAT = (40.0, 56.5)
KZ_LNG = (46.0, 88.0)


def parse_amount(value) -> int | None:
    """Сумма оплаты из формы админки. Пусто - None: сумму надо вписать.

    Пробелы и «₸» допускаются: «1 999 ₸» - это 1999. Ноль - настоящая
    сумма (продвижение в подарок), а не «не указано».
    """
    digits = re.sub(r"\D", "", value or "")
    return int(digits) if digits else None


def manual_promo_need(old_until, new_until: str):
    """Ставят ли в карточке руками новый или более длинный срок продвижения.

    Возвращает день, с которого считается новый срок, или None, если оплату
    записывать не нужно: срок убрали, укоротили, оставили прежним или
    поставили уже прошедшей датой.
    """
    new_day = payments.parse_day(new_until)
    if new_day is None:
        return None
    today = payments.today_local()
    if new_day < today:
        return None
    old_day = payments.parse_day((old_until or "").strip())
    if old_day is not None and new_day <= old_day:
        return None
    return max(today, old_day) if old_day else today


def manual_promo_plan(start: date, until: date) -> dict:
    """Тариф для оплаты, срок которой поставили в карточке руками.

    Срок считается по датам и округляется до месяцев. Совпал с тарифом -
    берём тариф, нет - в журнале будет просто «N мес.».
    """
    months = max(1, round((until - start).days / 30.44))
    for plan in PROMO_PLANS:
        if plan["months"] == months:
            return plan
    return {"code": "", "months": months}


def clean_promo_until(value) -> str:
    """Дата окончания продвижения из формы админки.

    Пустое поле означает, что продвижение не оплачено. Любая строка, не
    похожая на дату, тоже считается пустой: лучше не показать платное
    место, чем показывать его вечно из-за опечатки.
    """
    text = (value or "").strip()
    if not text:
        return ""
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return ""
    return text


def parse_point(text: str) -> tuple[float | None, float | None]:
    """Точка на карте из строки «широта, долгота» - так её копируют из
    Google Карт и 2ГИС. Пусто или непонятно - точки нет."""
    numbers = re.findall(r"-?\d+(?:\.\d+)?", text or "")
    if len(numbers) != 2:
        return None, None
    lat, lng = float(numbers[0]), float(numbers[1])
    if not (KZ_LAT[0] <= lat <= KZ_LAT[1] and KZ_LNG[0] <= lng <= KZ_LNG[1]):
        # Частая путаница: сначала долгота. Если наоборот всё сходится -
        # меняем местами.
        if KZ_LAT[0] <= lng <= KZ_LAT[1] and KZ_LNG[0] <= lat <= KZ_LNG[1]:
            lat, lng = lng, lat
        else:
            return None, None
    return round(lat, 6), round(lng, 6)


def provider_form_data(
    form, method_codes: list[str], logo_path: str
) -> tuple[dict, list[int]]:
    data = {
        "provider_type": form["provider_type"],
        "name": form["name"].strip(),
        "specialty": form["specialty"].strip(),
        "city": city_from_form(form),
        "district": form["district"].strip(),
        "address": form["address"].strip(),
        "phone": normalize_phone_or_raw(form["phone"]),
        "whatsapp": normalize_phone_or_raw(form["whatsapp"]),
        "website": form["website"].strip(),
        "instagram": form["instagram"].strip(),
        "age_from": parse_int(form["age_from"]),
        "age_to": parse_int(form["age_to"]),
        "price_from": parse_int(form["price_from"]),
        "price_to": parse_int(form["price_to"]),
        "price_month_from": parse_int(form["price_month_from"]),
        "price_month_to": parse_int(form["price_month_to"]),
        "pricing": form["pricing"] if form["pricing"] in PRICING else "paid",
        "has_state_funding": 1 if form["has_state_funding"] else 0,
        "description": form["description"].strip(),
        "logo_path": logo_path,
        "is_test": 1 if form["is_test"] else 0,
        "is_pinned": 1 if form["is_pinned"] else 0,
        # Срок продвижения: дата «ГГГГ-ММ-ДД» или пусто. Проверяем формат,
        # чтобы опечатка не превратилась в вечное платное место.
        "promo_until": clean_promo_until(form["promo_until"]),
    }
    data["lat"], data["lng"] = parse_point(form["coords"])
    method_ids = [int(code) for code in method_codes if code.isdigit()]
    return data, method_ids


@app.get("/admin/providers/new", response_class=HTMLResponse)
def admin_provider_new(request: Request, from_application: str = "",
                       error_amount: str = "", doc_error: str = ""):
    if guard := require_admin(request):
        return guard
    application_id = parse_int(from_application)
    prefill: dict | None = None
    selected: set[int] = set()
    paid_plan = None
    app_documents = []
    with db_session() as conn:
        methods = crud.list_methods(conn)
        if application_id is not None:
            application = crud.get_application(conn, application_id)
            if application is None:
                raise HTTPException(status_code=404, detail="Заявка не найдена")
            prefill, selected = provider_prefill(conn, application)
            app_documents = crud.list_application_documents(conn, application_id)
            paid_plan = application_promo_plan(application)
    paid_until = (
        payments.add_months(payments.today_local(), paid_plan["months"]).isoformat()
        if paid_plan else ""
    )
    return render(
        request,
        "admin/provider_form.html",
        {
            "provider": None,
            "prefill": prefill,
            "from_application": application_id,
            "paid_plan": paid_plan,
            "paid_until": paid_until,
            "methods": methods,
            "selected_methods": selected,
            "error_amount": bool(error_amount),
            "app_documents": app_documents,
            "doc_error": bool(doc_error),
            "title": "Новое место занятий",
        },
    )


@app.post("/admin/providers/new")
async def admin_provider_create(request: Request):
    if guard := require_admin(request):
        return guard
    form = await request.form()
    application_id = parse_int(form.get("from_application", ""))

    # Карточка по заявке наследует присланное фото, пока администратор
    # не выберет в форме другой файл.
    base_logo = ""
    application = None
    if application_id is not None:
        with db_session() as conn:
            application = crud.get_application(conn, application_id)
        base_logo = application["logo_path"] if application else ""
    # Карточку по заявке с продвижением создают, когда оплата уже взята.
    # Значит, оплата пишется в журнал сама, а срок в форме не вводится.
    paid_plan = application_promo_plan(application)

    # Без суммы карточку с оплаченным сроком не сохраняем: ни по заявке с
    # продвижением, ни со сроком, поставленным руками. Проверка стоит до
    # сохранения фото, чтобы отказ ничего за собой не оставлял.
    amount = parse_amount(form.get("promo_amount", ""))
    manual_start = None
    if not paid_plan:
        manual_start = manual_promo_need("", clean_promo_until(form.get("promo_until", "")))
    if (paid_plan or manual_start) and amount is None:
        back = "/admin/providers/new?error_amount=1"
        if application_id is not None:
            back += f"&from_application={application_id}"
        return RedirectResponse(back, status_code=REDIRECT)

    # Документ, заведённый прямо в форме новой карточки (по желанию).
    doc_upload = form.get("doc_file")
    doc_file = await docs.read_document(doc_upload)
    if docs.is_sent(doc_upload) and doc_file is None:
        back = "/admin/providers/new?doc_error=1"
        if application_id is not None:
            back += f"&from_application={application_id}"
        return RedirectResponse(back + "#documents", status_code=REDIRECT)
    doc_fields = {
        key[4:]: form.get(key, "")
        for key in ("doc_kind", "doc_title", "doc_issuer", "doc_year",
                    "doc_number", "doc_valid_until", "doc_status")
    }
    # Документ вручную - только файл и галочка «Проверен».
    wants_doc = bool(doc_file)

    logo_path = await save_logo(form.get("logo"), base_logo)
    data, method_ids = provider_form_data(
        _form_defaults(form), form.getlist("methods"), logo_path
    )
    if not data["name"] or not data["city"]:
        back = "/admin/providers/new?error=1"
        if application_id is not None:
            back += f"&from_application={application_id}"
        return RedirectResponse(back, status_code=REDIRECT)
    if paid_plan:
        data["promo_until"] = ""
    with db_session() as conn:
        provider_id = crud.create_provider(conn, data, method_ids)
        if wants_doc:
            doc = document_form_data(doc_fields)
            doc["provider_id"] = provider_id
            if doc_file:
                data_bytes, extension, original = doc_file
                doc["file_name"] = docs.store_document(data_bytes, extension)
                doc["original_name"] = original
            crud.create_document(conn, doc)
        if manual_start:
            record_manual_promo(conn, provider_id, "", data["promo_until"],
                                manual_start, amount)
        if application_id is not None and crud.get_application(conn, application_id):
            crud.link_application_to_provider(conn, application_id, provider_id)
            crud.move_application_documents(conn, application_id, provider_id)
            # Галочки «Проверен» у документов из заявки.
            for value in form.getlist("verify_doc"):
                doc_id = parse_int(str(value))
                if doc_id is not None:
                    crud.mark_document_checked(conn, doc_id, provider_id)
            back = f"/admin/applications/{application_id}?saved=1"
            if paid_plan:
                payment_id, _ = record_promo_payment(
                    conn,
                    crud.get_provider(conn, provider_id),
                    paid_plan,
                    payments.today_iso(),
                    amount,
                    f"по заявке № {application_id}",
                )
                back += f"&paid={payment_id}"
            return RedirectResponse(back, status_code=REDIRECT)
    return RedirectResponse("/admin", status_code=REDIRECT)


@app.get("/admin/providers/{provider_id}/edit", response_class=HTMLResponse)
def admin_provider_edit(request: Request, provider_id: int, error_amount: str = "",
                        doc_error: str = ""):
    if guard := require_admin(request):
        return guard
    with db_session() as conn:
        provider = crud.get_provider(conn, provider_id)
        if provider is None:
            raise HTTPException(status_code=404, detail="Запись не найдена")
        context = {
            "provider": provider,
            "methods": crud.list_methods(conn),
            "prefill": None,
            "from_application": None,
            "selected_methods": crud.provider_method_ids(conn, provider_id),
            "error_amount": bool(error_amount),
            "documents": crud.list_documents(conn, provider_id),
            "doc_error": doc_error,
            "today_iso": payments.today_iso(),
            "title": "Редактирование места занятий",
        }
    return render(request, "admin/provider_form.html", context)


@app.post("/admin/providers/{provider_id}/edit")
async def admin_provider_update(request: Request, provider_id: int):
    if guard := require_admin(request):
        return guard
    form = await request.form()
    with db_session() as conn:
        existing = crud.get_provider(conn, provider_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Запись не найдена")

    # Новый или более длинный срок продвижения без суммы не сохраняем:
    # иначе срок стоит, а в «Оплатах» ноль. Проверка до сохранения фото.
    amount = parse_amount(form.get("promo_amount", ""))
    manual_start = manual_promo_need(
        existing["promo_until"], clean_promo_until(form.get("promo_until", ""))
    )
    if manual_start and amount is None:
        return RedirectResponse(
            f"/admin/providers/{provider_id}/edit?error_amount=1#promo_until",
            status_code=REDIRECT,
        )

    logo_path = (
        "" if form.get("remove_logo")
        else await save_logo(form.get("logo"), existing["logo_path"] or "")
    )
    data, method_ids = provider_form_data(
        _form_defaults(form), form.getlist("methods"), logo_path
    )
    if not data["name"] or not data["city"]:
        return RedirectResponse(
            f"/admin/providers/{provider_id}/edit?error=1", status_code=REDIRECT
        )
    with db_session() as conn:
        crud.update_provider(conn, provider_id, data, method_ids)
        if manual_start:
            record_manual_promo(conn, provider_id, existing["promo_until"],
                                data["promo_until"], manual_start, amount)
    return RedirectResponse("/admin", status_code=REDIRECT)


@app.post("/admin/providers/{provider_id}/delete")
def admin_provider_delete(request: Request, provider_id: int):
    if guard := require_admin(request):
        return guard
    with db_session() as conn:
        files = crud.provider_document_files(conn, provider_id)
        crud.delete_provider(conn, provider_id)
    docs.remove_document_files(files)
    return RedirectResponse("/admin", status_code=REDIRECT)


# --- Документы карточки (диплом, сертификат, лицензия) ----------------------

def document_form_data(form) -> dict:
    kind = str(form.get("kind", ""))
    status = str(form.get("status", ""))
    year = re.sub(r"\D", "", str(form.get("year", "")))[:4]
    return {
        "kind": kind if kind in DOCUMENT_KINDS else "other",
        "title": str(form.get("title", "")).strip()[:200],
        "issuer": str(form.get("issuer", "")).strip()[:200],
        "year": year,
        "number": str(form.get("number", "")).strip()[:80],
        "valid_until": clean_promo_until(str(form.get("valid_until", ""))),
        "status": status if status in DOCUMENT_STATUSES else "pending",
    }


@app.post("/admin/providers/{provider_id}/documents")
async def admin_document_create(request: Request, provider_id: int):
    if guard := require_admin(request):
        return guard
    form = await request.form()
    back = f"/admin/providers/{provider_id}/edit"
    upload = form.get("file")
    sent = docs.is_sent(upload)
    file = await docs.read_document(upload)
    if sent and file is None:
        return RedirectResponse(back + "?doc_error=1#documents", status_code=REDIRECT)
    with db_session() as conn:
        if crud.get_provider(conn, provider_id) is None:
            raise HTTPException(status_code=404, detail="Запись не найдена")
        data = document_form_data(form)
        data["provider_id"] = provider_id
        if file:
            data_bytes, extension, original = file
            data["file_name"] = docs.store_document(data_bytes, extension)
            data["original_name"] = original
        crud.create_document(conn, data)
    return RedirectResponse(back + "#documents", status_code=REDIRECT)


@app.post("/admin/documents/{document_id}")
async def admin_document_update(request: Request, document_id: int):
    if guard := require_admin(request):
        return guard
    form = await request.form()
    with db_session() as conn:
        document = crud.get_document(conn, document_id)
        if document is None:
            raise HTTPException(status_code=404, detail="Документ не найден")
        # В админке у документа меняется только статус: остальные поля
        # заполнять вручную не нужно (решение владельца 12.12.2026).
        status = str(form.get("status", ""))
        crud.set_document_status(
            conn, document_id, status if status in DOCUMENT_STATUSES else "pending"
        )
    back = form.get("next", "")
    back = back if isinstance(back, str) and back.startswith("/admin") else "/admin"
    return RedirectResponse(back + "#documents", status_code=REDIRECT)


@app.post("/admin/documents/{document_id}/delete")
async def admin_document_delete(request: Request, document_id: int):
    if guard := require_admin(request):
        return guard
    form = await request.form()
    with db_session() as conn:
        document = crud.get_document(conn, document_id)
        if document is None:
            raise HTTPException(status_code=404, detail="Документ не найден")
        crud.delete_document(conn, document_id)
    docs.remove_document_files([document["file_name"]])
    back = form.get("next", "")
    back = back if isinstance(back, str) and back.startswith("/admin") else "/admin"
    return RedirectResponse(back + "#documents", status_code=REDIRECT)


@app.get("/admin/documents/{document_id}/file")
def admin_document_file(request: Request, document_id: int):
    """Файл документа - только администратору. Ссылки на него нет нигде,
    кроме админки, а без входа этот адрес отправляет на страницу входа."""
    if guard := require_admin(request):
        return guard
    with db_session() as conn:
        document = crud.get_document(conn, document_id)
    path = docs.document_path(document["file_name"]) if document else None
    if path is None:
        raise HTTPException(status_code=404, detail="Файл не найден")
    return FileResponse(
        path,
        media_type=docs.MEDIA_TYPES.get(path.suffix, "application/octet-stream"),
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline",
        },
    )


@app.get("/admin/applications", response_class=HTMLResponse)
def admin_applications(request: Request):
    if guard := require_admin(request):
        return guard
    status = request.query_params.get("status", "")
    if status not in APPLICATION_STATUSES:
        status = ""
    with db_session() as conn:
        context = {
            "applications": crud.list_applications(conn, status),
            "status": status,
        }
    return render(request, "admin/applications.html", context)


@app.get("/admin/applications/{application_id}", response_class=HTMLResponse)
def admin_application_detail(request: Request, application_id: int, paid: str = ""):
    if guard := require_admin(request):
        return guard
    with db_session() as conn:
        application = crud.get_application(conn, application_id)
        if application is None:
            raise HTTPException(status_code=404, detail="Заявка не найдена")
        # Оплата, записанная только что вместе с карточкой: показать, что
        # она легла в журнал и до какого числа теперь продвижение.
        payment_id = parse_int(paid)
        context = {
            "application": application,
            "paid": crud.get_promo_payment(conn, payment_id) if payment_id else None,
            "methods": application_methods(conn, application),
            "consent": crud.get_consent(conn, "application", application_id),
            "documents": crud.list_application_documents(conn, application_id),
            # Карточка, созданная по этой же заявке, повтором не считается.
            "repeat_cards": [
                card for card in crud.providers_with_phone(
                    conn, application["phone"], application["whatsapp"]
                )
                if card["id"] != application["provider_id"]
            ],
            "actions": crud.data_actions_for(conn, "application", application_id),
            "markers": health_markers(
                application["name"], application["comment"], application["address"]
            ),
        }
    return render(request, "admin/application.html", context)


@app.post("/admin/applications/{application_id}")
async def admin_application_update(request: Request, application_id: int):
    if guard := require_admin(request):
        return guard
    form = _form_defaults(await request.form())
    status = form["status"]
    if status not in APPLICATION_STATUSES:
        status = "new"
    with db_session() as conn:
        application = crud.get_application(conn, application_id)
        if application is None:
            raise HTTPException(status_code=404, detail="Заявка не найдена")
        # «Одобрена» ставит только создание карточки: статус без карточки
        # выглядит разобранной заявкой, а места в каталоге нет. Заявкам,
        # одобренным до этого правила, статус оставляем как есть.
        if status == "approved" and not application["provider_id"]:
            status = application["status"]
        crud.update_application(
            conn, application_id, status, form["admin_note"].strip()[:2000]
        )
    return RedirectResponse(
        f"/admin/applications/{application_id}?saved=1", status_code=REDIRECT
    )


def unused_upload(conn, logo_path: str) -> bool:
    """Файл можно стирать, только если на него не ссылается карточка
    каталога: карточка по заявке наследует то же самое фото."""
    if not logo_path.startswith("/static/uploads/"):
        return False
    row = conn.execute(
        "SELECT 1 FROM providers WHERE logo_path = ? LIMIT 1", (logo_path,)
    ).fetchone()
    return row is None


def remove_upload(logo_path: str) -> None:
    name = logo_path.rsplit("/", 1)[-1]
    if name:
        (UPLOAD_DIR / name).unlink(missing_ok=True)
        remove_thumb(UPLOAD_DIR, name)


@app.post("/admin/data/{subject_type}/{record_id}/{action}")
async def admin_personal_data_action(
    request: Request, subject_type: str, record_id: int, action: str
):
    """Удаление и обезличивание - одним обработчиком для заявок и отзывов:
    правила у них общие, различия спрятаны внутри crud."""
    if guard := require_admin(request):
        return guard
    if subject_type not in SUBJECT_TYPES or action not in ("delete", "anonymize"):
        raise HTTPException(status_code=404, detail="Неизвестное действие")

    form = _form_defaults(await request.form())
    reason = form["reason"].strip()
    back = form["next"] if form["next"].startswith("/admin") else "/admin"

    with db_session() as conn:
        logo_path = ""
        if subject_type == "application":
            application = crud.get_application(conn, record_id)
            if application is None:
                raise HTTPException(status_code=404, detail="Заявка не найдена")
            logo_path = application["logo_path"] or ""
        elif crud.get_review(conn, record_id) is None:
            raise HTTPException(status_code=404, detail="Отзыв не найден")

        doc_files: list[str] = []
        if subject_type == "application":
            # Документы, не перешедшие к карточке, - те же персональные
            # данные заявителя: уходят вместе с заявкой.
            doc_files = crud.drop_unlinked_application_documents(conn, record_id)
        if action == "delete":
            crud.delete_personal_data(conn, subject_type, record_id, reason)
        else:
            crud.anonymize_personal_data(conn, subject_type, record_id, reason)
        # Присланное фото - тоже персональные данные, и в обоих случаях
        # запись на него больше не ссылается.
        drop_file = bool(logo_path) and unused_upload(conn, logo_path)

    if drop_file:
        remove_upload(logo_path)
    docs.remove_document_files(doc_files)
    return RedirectResponse(back, status_code=REDIRECT)


@app.post("/admin/applications/{application_id}/delete")
def admin_application_delete(request: Request, application_id: int):
    if guard := require_admin(request):
        return guard
    with db_session() as conn:
        doc_files = crud.drop_unlinked_application_documents(conn, application_id)
        crud.delete_application(conn, application_id)
    docs.remove_document_files(doc_files)
    return RedirectResponse("/admin/applications", status_code=REDIRECT)


@app.get("/admin/reviews", response_class=HTMLResponse)
def admin_reviews(request: Request):
    if guard := require_admin(request):
        return guard
    with db_session() as conn:
        ip_numbers = crud.review_ip_numbers(conn)
        context = {
            "pending": crud.reviews_by_status(conn, "pending"),
            "published": crud.reviews_by_status(conn, "published"),
            "rejected": crud.reviews_by_status(conn, "rejected"),
            "ip_numbers": ip_numbers,
            "ip_repeats": [m for m in ip_numbers.values() if m["count"] > 1],
        }
    return render(request, "admin/reviews.html", context)


@app.get("/admin/reviews/{review_id}", response_class=HTMLResponse)
def admin_review_detail(request: Request, review_id: int):
    if guard := require_admin(request):
        return guard
    with db_session() as conn:
        review = crud.get_review(conn, review_id)
        if review is None:
            raise HTTPException(status_code=404, detail="Отзыв не найден")
        visit_ips = []
        if review["provider_id"]:
            # Отзыв хранит отпечаток адреса, а журнал посещений - сам адрес.
            # Связывает их время: отправив отзыв, браузер открывает карточку
            # заново, и этот заход попадает в журнал.
            visit_ips = crud.visit_ips_near(
                conn, f"/providers/{review['provider_id']}", review["created_at"]
            )
        context = {
            "review": review,
            "consent": crud.get_consent(conn, "review", review_id),
            "actions": crud.data_actions_for(conn, "review", review_id),
            "markers": health_markers(review["author_name"], review["text"]),
            "ip_numbers": crud.review_ip_numbers(conn),
            "same_ip": crud.reviews_from_same_ip(
                conn, review["author_ip_hash"], review_id
            ),
            "visit_ips": visit_ips,
            "visit_log_days": crud.VISIT_LOG_DAYS,
        }
    return render(request, "admin/review.html", context)


@app.post("/admin/reviews/{review_id}/{action}")
async def admin_review_action(request: Request, review_id: int, action: str):
    if guard := require_admin(request):
        return guard
    statuses = {"approve": "published", "reject": "rejected"}
    if action not in statuses:
        raise HTTPException(status_code=404, detail="Неизвестное действие")
    form = _form_defaults(await request.form())
    # Отзыв модерируется и со страницы отзывов, и из блока на главной админки.
    back = form["next"] if form["next"].startswith("/admin") else "/admin/reviews"
    with db_session() as conn:
        crud.set_review_status(conn, review_id, statuses[action])
    return RedirectResponse(back, status_code=REDIRECT)


@app.get("/admin/requests", response_class=HTMLResponse)
def admin_requests(request: Request):
    if guard := require_admin(request):
        return guard
    status = request.query_params.get("status", "")
    if status not in REQUEST_STATUSES:
        status = ""
    with db_session() as conn:
        context = {"requests": crud.list_requests(conn, status), "status": status}
    return render(request, "admin/requests.html", context)


@app.get("/admin/requests/{request_id}", response_class=HTMLResponse)
def admin_request_detail(request: Request, request_id: int):
    if guard := require_admin(request):
        return guard
    with db_session() as conn:
        item = crud.get_request(conn, request_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Обращение не найдено")
        context = {"item": item}
    return render(request, "admin/request.html", context)


@app.post("/admin/requests/{request_id}")
async def admin_request_update(request: Request, request_id: int):
    if guard := require_admin(request):
        return guard
    form = _form_defaults(await request.form())
    status = form["status"] if form["status"] in REQUEST_STATUSES else "new"
    with db_session() as conn:
        if crud.get_request(conn, request_id) is None:
            raise HTTPException(status_code=404, detail="Обращение не найдено")
        crud.update_request(
            conn, request_id, status, form["admin_note"].strip()[:2000]
        )
    return RedirectResponse(
        f"/admin/requests/{request_id}?saved=1", status_code=REDIRECT
    )


@app.post("/admin/requests/{request_id}/delete")
def admin_request_delete(request: Request, request_id: int):
    if guard := require_admin(request):
        return guard
    with db_session() as conn:
        crud.delete_request(conn, request_id)
    return RedirectResponse("/admin/requests", status_code=REDIRECT)


@app.get("/admin/methods", response_class=HTMLResponse)
def admin_methods(request: Request, error: str = ""):
    if guard := require_admin(request):
        return guard
    with db_session() as conn:
        context = {
            "methods": crud.list_methods(conn),
            "method": None,
            "error": bool(error),
        }
    return render(request, "admin/methods.html", context)


@app.get("/admin/methods/{method_id}/edit", response_class=HTMLResponse)
def admin_method_edit(request: Request, method_id: int, error: str = ""):
    if guard := require_admin(request):
        return guard
    with db_session() as conn:
        method = crud.get_method(conn, method_id)
        if method is None:
            raise HTTPException(status_code=404, detail="Метод не найден")
        context = {
            "methods": crud.list_methods(conn),
            "method": method,
            "error": bool(error),
        }
    return render(request, "admin/methods.html", context)


def method_form_data(form) -> dict:
    level = form["evidence_level"]
    return {
        "code": form["code"].strip(),
        "name": form["name"].strip(),
        "description": form["description"].strip(),
        "name_kk": form["name_kk"].strip(),
        "description_kk": form["description_kk"].strip(),
        "evidence_level": level if level in EVIDENCE_LEVELS else "limited",
        "sort_order": parse_int(form["sort_order"]) or 100,
    }


@app.post("/admin/methods/new")
async def admin_method_create(request: Request):
    if guard := require_admin(request):
        return guard
    data = method_form_data(_form_defaults(await request.form()))
    if not data["code"] or not data["name"]:
        return RedirectResponse(
            "/admin/methods?error=1#method-form", status_code=REDIRECT
        )
    with db_session() as conn:
        method_id = crud.create_method(conn, data)
    # Возврат к самой записи, а не к началу списка: в справочнике два
    # десятка строк, и без якоря непонятно, что изменилось.
    return RedirectResponse(f"/admin/methods#method-{method_id}", status_code=REDIRECT)


@app.post("/admin/methods/{method_id}/edit")
async def admin_method_update(request: Request, method_id: int):
    if guard := require_admin(request):
        return guard
    data = method_form_data(_form_defaults(await request.form()))
    if not data["code"] or not data["name"]:
        return RedirectResponse(
            f"/admin/methods/{method_id}/edit?error=1#method-form",
            status_code=REDIRECT,
        )
    with db_session() as conn:
        crud.update_method(conn, method_id, data)
    return RedirectResponse(f"/admin/methods#method-{method_id}", status_code=REDIRECT)


@app.post("/admin/methods/{method_id}/delete")
def admin_method_delete(request: Request, method_id: int):
    if guard := require_admin(request):
        return guard
    with db_session() as conn:
        crud.delete_method(conn, method_id)
    return RedirectResponse("/admin/methods", status_code=REDIRECT)


class _FormDefaults(dict):
    def __missing__(self, key):
        return ""


def _form_defaults(form) -> _FormDefaults:
    return _FormDefaults({key: str(value) for key, value in form.items()})


# --- Страницы городов --------------------------------------------------------

def places_count(count: int, lang: str) -> str:
    """«1 место», «3 места», «10 мест»; по-казахски «10 орын»."""
    if lang == "kk":
        return f"{count} орын"
    if count % 10 == 1 and count % 100 != 11:
        word = "место"
    elif count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        word = "места"
    else:
        word = "мест"
    return f"{count} {word}"


def city_title(name: str, lang: str) -> str:
    return CITY_NAMES_KK.get(name, name) if lang == "kk" else name


# Маршрут объявлен последним: адрес из одного слова совпал бы с любой
# страницей, а так сначала проверяются все остальные. Незнакомое слово -
# не город, отдаём «не найдено».
@app.get("/{city_slug}", response_class=HTMLResponse)
def city_page(request: Request, city_slug: str):
    name = CITY_BY_SLUG.get(city_slug)
    if name is None:
        raise HTTPException(status_code=404, detail="Страница не найдена")
    lang = request_lang(request)
    with db_session() as conn:
        found = crud.search_providers(conn, {"city": name})
        # Город без единой карточки - пустая страница. Её не показываем:
        # человеку нечего на ней делать, а поисковику не нужно её видеть.
        if not found:
            raise HTTPException(status_code=404, detail="Страница не найдена")
        promoted, providers = promo.split(found, keep_pinned=True)
        count_promo_views(conn, request, promoted)
        methods_map = {
            pid: offered_methods(rows)
            for pid, rows in crud.methods_for_providers(
                conn, [p["id"] for p in found]
            ).items()
        }
        counts = crud.city_counts(conn)
        by_direction = direction_counts(conn)
    page = CITY_PAGES[name]
    others = sorted(
        (
            {
                "name": city_title(other, lang),
                "slug": CITY_PAGES[other]["slug"],
                "count": n,
            }
            for other, n in counts.items()
            if other != name and other in CITY_PAGES
        ),
        key=lambda c: (-c["count"], c["name"]),
    )
    context = {
        "city_name": name,
        "city_label": city_title(name, lang),
        "city_slug": city_slug,
        "city_in": page["in_kk"] if lang == "kk" else page["in_ru"],
        "count_text": places_count(len(found), lang),
        "providers": providers,
        "promoted": promoted,
        "methods_map": methods_map,
        "other_cities": others,
        "structured_data": city_ld(request, city_title(name, lang)),
        "directions": city_directions(by_direction, name, lang),
    }
    return render(request, "city.html", context)


# --- Страницы «город + направление» ------------------------------------------

def specialists_count(count: int, lang: str) -> str:
    """«3 специалиста и центра», «7 специалистов и центров»;
    по-казахски «7 маман және орталық»."""
    if lang == "kk":
        return f"{count} маман және орталық"
    if count % 10 == 1 and count % 100 != 11:
        words = "специалист и центр"
    elif count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        words = "специалиста и центра"
    else:
        words = "специалистов и центров"
    return f"{count} {words}"


def direction_word(slug: str, lang: str, form: str = "label") -> str:
    """Название направления в нужной форме.

    Формы описаны у DIRECTION_PAGES: `label` - подпись ссылки и крошка,
    `phrase` - форма внутри фразы после города, `one` - единственное число
    для title. По-русски label и phrase совпадают.
    """
    page = DIRECTION_PAGES[slug]
    if lang == "kk":
        return page[f"{form}_kk"]
    return page["one_ru"] if form == "one" else page["label_ru"]


def direction_counts(conn, with_test: bool = True) -> dict:
    """Сколько карточек на каждой странице «город + направление».

    Ключ - пара «название города, адрес направления». Карточка, у которой
    подошли и специальность, и метод, считается один раз. Города не из
    CITY_PAGES пропускаются: без страницы города адреса у направления нет.
    """
    found: dict = {}
    for row in crud.provider_directions(conn):
        if not with_test and row["is_test"]:
            continue
        city = row["city"]
        if city not in CITY_PAGES:
            continue
        code = row["method_code"] or ""
        for slug, page in DIRECTION_PAGES.items():
            if direction_matches(page, row["specialty"] or "", (code,)):
                found.setdefault((city, slug), set()).add(row["id"])
    return {key: len(ids) for key, ids in found.items()}


def city_directions(counts: dict, city: str, lang: str, skip: str = "") -> list:
    """Направления этого города, у которых хватает карточек на страницу.

    Порядок - по убыванию числа карточек: сверху то, где выбор больше.
    """
    return sorted(
        (
            {
                "slug": slug,
                "name": direction_word(slug, lang),
                "count": counts[(city, slug)],
            }
            for slug in DIRECTION_PAGES
            if slug != skip
            and counts.get((city, slug), 0) >= DIRECTION_MIN_CARDS
        ),
        key=lambda d: (-d["count"], d["name"]),
    )


# Маршрут объявлен последним по той же причине, что и страница города: два
# слова в адресе не должны перехватить чужую страницу. Незнакомый город или
# направление - «не найдено».
@app.get("/{city_slug}/{direction_slug}", response_class=HTMLResponse)
def direction_page(request: Request, city_slug: str, direction_slug: str):
    name = CITY_BY_SLUG.get(city_slug)
    page = DIRECTION_PAGES.get(direction_slug)
    if name is None or page is None:
        raise HTTPException(status_code=404, detail="Страница не найдена")
    lang = request_lang(request)
    with db_session() as conn:
        in_city = crud.search_providers(conn, {"city": name})
        # Методы берём все, без отбора по доказательности: по ним ищем
        # совпадение с направлением. В карточке показывается отобранный
        # набор - тот же, что и в остальном каталоге.
        all_methods = crud.methods_for_providers(
            conn, [p["id"] for p in in_city]
        )
        found = [
            p for p in in_city
            if direction_matches(
                page,
                p["specialty"] or "",
                {m["code"] for m in all_methods.get(p["id"], [])},
            )
        ]
        # Мало карточек - страницы нет совсем: см. DIRECTION_MIN_CARDS.
        if len(found) < DIRECTION_MIN_CARDS:
            raise HTTPException(status_code=404, detail="Страница не найдена")
        promoted, providers = promo.split(found, keep_pinned=True)
        count_promo_views(conn, request, promoted)
        methods_map = {
            p["id"]: offered_methods(all_methods.get(p["id"], []))
            for p in found
        }
        counts = direction_counts(conn)
    city = CITY_PAGES[name]
    others = sorted(
        (
            {
                "name": city_title(other, lang),
                "slug": CITY_PAGES[other]["slug"],
                "count": n,
            }
            for (other, slug), n in counts.items()
            if slug == direction_slug
            and other != name
            and n >= DIRECTION_MIN_CARDS
        ),
        key=lambda c: (-c["count"], c["name"]),
    )
    context = {
        "city_name": name,
        "city_label": city_title(name, lang),
        "city_slug": city_slug,
        "direction_slug": direction_slug,
        "city_in": city["in_kk"] if lang == "kk" else city["in_ru"],
        "direction_label": direction_word(direction_slug, lang),
        "structured_data": direction_ld(
            request,
            city_title(name, lang),
            city_slug,
            direction_word(direction_slug, lang),
        ),
        "direction_phrase": direction_word(direction_slug, lang, "phrase"),
        "direction_one": direction_word(direction_slug, lang, "one"),
        "short_title": page.get("short_title", False),
        "lesson_prices": lesson_prices(found),
        "early_count": early_count(found),
        "defect_count": sum(
            direction_matches(
                DIRECTION_PAGES["defektolog"],
                p["specialty"] or "",
                {m["code"] for m in all_methods.get(p["id"], [])},
            )
            for p in found
        ),
        "total_count": len(found),
        "has_defect_page": (
            counts.get((name, "defektolog"), 0) >= DIRECTION_MIN_CARDS
        ),
        "count_text": places_count(len(found), lang),
        "count_specialists": specialists_count(len(found), lang),
        "providers": providers,
        "promoted": promoted,
        "methods_map": methods_map,
        "other_cities": others,
        "other_directions": city_directions(
            counts, name, lang, skip=direction_slug
        ),
    }
    return render(request, "direction.html", context)
