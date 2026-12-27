import os
import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path

# На хостинге база лежит на подключённом диске, локально - рядом с проектом.
DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "catalog.db"
DB_PATH = Path(os.environ.get("DB_PATH") or DEFAULT_DB_PATH)


def read_or_create_secret(name: str) -> str:
    """Длинная случайная строка, которая переживает перезапуск процесса.

    Файл лежит рядом с базой: там же, где данные, которые он защищает.
    Если переменная окружения задана, этот файл не нужен - вызывающий код
    смотрит переменную первым.
    """
    path = DB_PATH.parent / name
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_hex(32))
    return path.read_text().strip()

SCHEMA = """
CREATE TABLE IF NOT EXISTS methods (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    name_kk TEXT NOT NULL DEFAULT '',
    description_kk TEXT NOT NULL DEFAULT '',
    evidence_level TEXT NOT NULL DEFAULT 'limited',
    sort_order INTEGER NOT NULL DEFAULT 100
);

CREATE TABLE IF NOT EXISTS providers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_type TEXT NOT NULL,
    name TEXT NOT NULL,
    specialty TEXT,
    city TEXT NOT NULL,
    district TEXT,
    address TEXT,
    phone TEXT,
    whatsapp TEXT,
    website TEXT,
    instagram TEXT,
    age_from INTEGER,
    age_to INTEGER,
    price_from INTEGER,
    price_to INTEGER,
    -- Цена абонемента за месяц. Отдельно от цены за занятие: место может
    -- указать одну из них или обе.
    price_month_from INTEGER,
    price_month_to INTEGER,
    pricing TEXT NOT NULL DEFAULT 'paid',
    has_state_funding INTEGER NOT NULL DEFAULT 0,
    description TEXT NOT NULL DEFAULT '',
    logo_path TEXT NOT NULL DEFAULT '',
    is_test INTEGER NOT NULL DEFAULT 0,
    is_pinned INTEGER NOT NULL DEFAULT 0,
    -- До какой даты оплачено продвижение, 'ГГГГ-ММ-ДД'. Пусто - не оплачено.
    promo_until TEXT NOT NULL DEFAULT '',
    -- О каком сроке уже предупредили, что он кончается, и когда.
    -- Хранится сам срок, а не только дата разговора: продлили - значение
    -- перестало совпадать с promo_until, и напоминание вернётся само.
    promo_notified_for TEXT NOT NULL DEFAULT '',
    promo_notified_at TEXT NOT NULL DEFAULT '',
    -- О каком сроке человек ответил на напоминание и когда. Ответил -
    -- повторы о продлении прекращаются (app/renewal.py).
    promo_replied_for TEXT NOT NULL DEFAULT '',
    promo_replied_at TEXT NOT NULL DEFAULT '',
    -- Когда началось нынешнее продвижение (по Гринвичу). Первые три часа
    -- новая платная карточка стоит в блоке первой (app/promo.py).
    promo_started_at TEXT NOT NULL DEFAULT '',
    lat REAL,
    lng REAL,
    created_at TEXT NOT NULL,
    -- Когда карточку последний раз правили в админке. Нужно для lastmod
    -- в карте сайта: поисковик по нему понимает, что карточку пора
    -- перечитать. У записей, заведённых до столбца, пусто.
    updated_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS provider_methods (
    provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
    method_id INTEGER NOT NULL REFERENCES methods(id) ON DELETE CASCADE,
    PRIMARY KEY (provider_id, method_id)
);

CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
    author_name TEXT NOT NULL,
    rating INTEGER NOT NULL,
    text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    author_ip_hash TEXT,
    anonymized_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    applicant_kind TEXT NOT NULL,
    name TEXT NOT NULL,
    provider_type TEXT NOT NULL DEFAULT '',
    specialty TEXT NOT NULL DEFAULT '',
    city TEXT NOT NULL,
    address TEXT NOT NULL DEFAULT '',
    method_codes TEXT NOT NULL DEFAULT '[]',
    -- Человек выбрал платное продвижение в анкете. Сама оплата идёт
    -- мимо сайта, это только отметка для администратора.
    wants_promo INTEGER NOT NULL DEFAULT 0,
    -- Какой срок продвижения выбрал человек: '1m', '6m', '12m' или пусто.
    promo_term TEXT NOT NULL DEFAULT '',
    age_from INTEGER,
    age_to INTEGER,
    price_from INTEGER,
    price_to INTEGER,
    -- Цена абонемента за месяц. Отдельно от цены за занятие: место может
    -- указать одну из них или обе.
    price_month_from INTEGER,
    price_month_to INTEGER,
    pricing TEXT NOT NULL DEFAULT 'paid',
    link TEXT NOT NULL DEFAULT '',
    contact_person TEXT NOT NULL,
    phone TEXT NOT NULL,
    whatsapp TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    comment TEXT NOT NULL DEFAULT '',
    logo_path TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'new',
    admin_note TEXT NOT NULL DEFAULT '',
    -- Заявку заполнил администратор, а не сам специалист. Нужно, чтобы
    -- на странице «Подключения» отличать своих от пришедших со стороны.
    by_admin INTEGER NOT NULL DEFAULT 0,
    provider_id INTEGER REFERENCES providers(id) ON DELETE SET NULL,
    consent_at TEXT NOT NULL,
    author_ip_hash TEXT,
    anonymized_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS consents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject_type TEXT NOT NULL,
    record_id INTEGER NOT NULL,
    purpose TEXT NOT NULL,
    policy_version TEXT NOT NULL,
    consent_text TEXT NOT NULL,
    given_at TEXT NOT NULL,
    ip_hash TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT '',
    revoked_at TEXT
);

CREATE TABLE IF NOT EXISTS data_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT NOT NULL,
    subject_type TEXT NOT NULL,
    record_id INTEGER NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

-- Посещения: сколько раз в день открывали страницы сайта.
--
-- Посетитель никак не помечается - ни в базе, ни в памяти. Одно открытие
-- прибавляет единицу, и всё равно, тот же это человек или новый. Значит,
-- о людях здесь не хранится ничего: нечему утечь и нечего удалять по
-- просьбе человека.
CREATE TABLE IF NOT EXISTS visit_days (
    day TEXT PRIMARY KEY,
    views INTEGER NOT NULL DEFAULT 0
);

-- Журнал посещений: по записи на каждое открытие публичной страницы.
--
-- Здесь, в отличие от visit_days, лежат персональные данные: настоящий
-- IP-адрес посетителя, время, страница и подпись браузера. Поэтому записи
-- живут 30 дней и удаляются сами - срок обещан человеку на странице
-- /privacy. Таблица visit_days остаётся: в ней только числа, она ведёт
-- долгую историю и после чистки журнала не теряет прошлые дни.
CREATE TABLE IF NOT EXISTS visit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ip TEXT NOT NULL,
    created_at TEXT NOT NULL,
    path TEXT NOT NULL,
    user_agent TEXT NOT NULL DEFAULT '',
    device TEXT NOT NULL DEFAULT '',
    -- Роботы не выбрасываются, а помечаются: ошибку в отсеве тогда можно
    -- разобрать и откатить, а не обнаружить по пропавшим записям.
    is_bot INTEGER NOT NULL DEFAULT 0,
    -- Откуда пришли (app/sources.py): google, instagram, direct и т.д.;
    -- internal - переход между страницами самого сайта; пусто - запись
    -- сделана до 20.12.2026, когда источник ещё не записывался.
    source TEXT NOT NULL DEFAULT '',
    -- Имя сайта, с которого перешли (google.com), без остального адреса.
    ref_host TEXT NOT NULL DEFAULT '',
    -- Метки из ссылки, если были: utm_source, utm_medium, utm_campaign.
    utm_source TEXT NOT NULL DEFAULT '',
    utm_medium TEXT NOT NULL DEFAULT '',
    utm_campaign TEXT NOT NULL DEFAULT '',
    -- 1 - адрес из Казахстана, 0 - из другой страны. Нужно счёту открытий
    -- карточек. Пусто - запись до 26.12.2026, она считается как раньше.
    is_kz INTEGER
);

-- Переходы по кнопкам связи: сколько раз из карточки ушли в WhatsApp,
-- на сайт или в Instagram места занятий.
--
-- О человеке здесь не хранится ничего: ни адреса, ни подписи браузера.
-- Запись говорит только «в такое-то время у такого-то места нажали такую-то
-- кнопку». Поэтому записи не стареют и удалять их по просьбе человека
-- нечего - удалять нечего. Роботы, как и в журнале посещений, не
-- выбрасываются, а помечаются: ошибку в отсеве тогда можно откатить.
CREATE TABLE IF NOT EXISTS contact_clicks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
    -- whatsapp, website, instagram - какая кнопка.
    kind TEXT NOT NULL,
    -- card - со страницы места занятий, list - прямо из списка каталога.
    source TEXT NOT NULL DEFAULT 'card',
    created_at TEXT NOT NULL,
    is_bot INTEGER NOT NULL DEFAULT 0,
    -- 1 - нажали из Казахстана, 0 - из другой страны, такие не считаются.
    -- Пусто - запись сделана до 26.12.2026: она остаётся в счёте как была.
    is_kz INTEGER
);

-- Нажатия на рекламный баннер: сколько раз с сайта ушли к рекламодателю.
--
-- Как и в переходах к местам занятий, о человеке не хранится ничего: ни
-- адреса, ни подписи браузера - только время, какой баннер и в каком
-- положении он стоял. Роботы помечаются, а не выбрасываются.
CREATE TABLE IF NOT EXISTS ad_clicks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    -- Какой баннер: ключ из AD_TARGETS в app/main.py, например vitamins.
    ad TEXT NOT NULL,
    -- strip - полоса под шапкой, card - карточка в приветствии главной.
    place TEXT NOT NULL DEFAULT 'strip',
    created_at TEXT NOT NULL,
    is_bot INTEGER NOT NULL DEFAULT 0
);

-- Размещение рекламных баннеров: по строке на баннер.
--
-- У рекламодателя нет карточки в каталоге, и срок показа вешать некуда:
-- у продвижения он лежит в providers.promo_until. Поэтому своя таблица -
-- с какого дня баннер стоит и по какой день оплачен. Правила срока -
-- в app/ads.py, там же месяц по умолчанию.
--
-- Персональных данных здесь нет: это договорённость с организацией.
CREATE TABLE IF NOT EXISTS ad_placements (
    -- Ключ баннера: тот же, что в адресе /ad/<ключ> и в ad_clicks.ad.
    ad TEXT PRIMARY KEY,
    -- С какого дня баннер на сайте и по какой день оплачен, 'ГГГГ-ММ-ДД'.
    -- День окончания входит в срок.
    placed_on TEXT NOT NULL DEFAULT '',
    until TEXT NOT NULL DEFAULT '',
    -- О каком сроке уже писали рекламодателю. Продлили - отметка
    -- перестала совпадать с until, и напоминание вернётся само.
    notified_for TEXT NOT NULL DEFAULT '',
    notified_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT ''
);

-- Оплаты продвижения: по строке на каждую полученную оплату.
--
-- Строки не переписываются: продление добавляет новую, и видно всю
-- историю - сколько раз платили и сколько всего получено. Срок показа
-- лежит отдельно, в providers.promo_until: по нему каталог решает, кого
-- ставить в блок платных мест, и его можно поправить руками.
--
-- Персональных данных посетителей здесь нет: это деньги организаций,
-- которые сами просили о платном размещении. Название места занятий
-- записано рядом с оплатой на память - карточку могут удалить, а запись
-- о полученных деньгах должна остаться.
CREATE TABLE IF NOT EXISTS promo_payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_id INTEGER REFERENCES providers(id) ON DELETE SET NULL,
    provider_name TEXT NOT NULL DEFAULT '',
    -- Код тарифа из PROMO_PLANS: '1m', '6m', '12m'.
    plan TEXT NOT NULL DEFAULT '',
    months INTEGER NOT NULL DEFAULT 1,
    -- Сумма в тенге. Может отличаться от цены тарифа: скидка, часть вперёд.
    amount INTEGER NOT NULL DEFAULT 0,
    -- Когда заплатили и за какой срок показа, 'ГГГГ-ММ-ДД'.
    paid_on TEXT NOT NULL,
    period_from TEXT NOT NULL DEFAULT '',
    period_until TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

-- Показы блока продвижения: сколько раз карточка показалась наверху
-- каталога. По строке на день и место занятий, а не на каждый показ:
-- хранить миллион одинаковых отметок незачем, а число по дням отвечает на
-- тот же вопрос.
--
-- О людях здесь не хранится ничего - только числа, поэтому срока хранения
-- у таблицы нет. Показы роботам не считаются: робот ничего не покупает, и
-- центру незачем платить за то, что его карточку «видел» поисковик.
-- Напоминания о продлении: когда и о каком сроке написали. По строке на
-- сообщение. Срок записан рядом: продлили - у карточки новый срок, и старые
-- отправки к нему уже не относятся (правила - в app/renewal.py).
CREATE TABLE IF NOT EXISTS promo_reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
    promo_until TEXT NOT NULL,
    -- 'first' - первое сообщение с аналитикой, 'repeat' - повтор.
    kind TEXT NOT NULL DEFAULT 'first',
    -- 'manual' - отправил администратор по ссылке, 'api' - ушло само.
    channel TEXT NOT NULL DEFAULT 'manual',
    sent_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS promo_views (
    day TEXT NOT NULL,
    provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
    views INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, provider_id)
);

-- Свод открытий карточек по дням: сколько раз за день открывали страницу
-- каждого места занятий. Считается из журнала посещений раз в сутки, по
-- уже завершённым дням.
--
-- Нужен затем, что сам журнал живёт тридцать дней: в нём настоящие адреса
-- посетителей, и держать их дольше нельзя. А «сколько раз открыли карточку»
-- - это просто число: ни адреса, ни подписи браузера, ни времени с точностью
-- до секунды. Поэтому у свода срока хранения нет, и страница «Переходы»
-- показывает открытия и долю за любой срок, а не только за месяц.
CREATE TABLE IF NOT EXISTS card_views_daily (
    day TEXT NOT NULL,
    provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
    views INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, provider_id)
);

-- Дневные итоги «Откуда пришли»: день, источник, сколько человек и заходов.
-- Нужны по той же причине, что и card_views_daily: журнал посещений живёт
-- тридцать дней, а источники хочется сравнивать за квартал и за год. Здесь
-- только числа, без адресов, поэтому срока хранения нет.
--
-- people и visits - все страны, people_kz и visits_kz - только Казахстан.
-- Пусто в них - ещё не посчитано: справочника мест не было под рукой.
CREATE TABLE IF NOT EXISTS traffic_sources_daily (
    day TEXT NOT NULL,
    source TEXT NOT NULL,
    people INTEGER NOT NULL DEFAULT 0,
    visits INTEGER NOT NULL DEFAULT 0,
    people_kz INTEGER,
    visits_kz INTEGER,
    PRIMARY KEY (day, source)
);

-- То же по ссылкам с метками. Отдельно от источников: там человек считается
-- по первому приходу за день, а здесь - в каждой ссылке, по которой пришёл.
CREATE TABLE IF NOT EXISTS traffic_campaigns_daily (
    day TEXT NOT NULL,
    utm_source TEXT NOT NULL,
    utm_medium TEXT NOT NULL,
    utm_campaign TEXT NOT NULL,
    people INTEGER NOT NULL DEFAULT 0,
    visits INTEGER NOT NULL DEFAULT 0,
    people_kz INTEGER,
    visits_kz INTEGER,
    PRIMARY KEY (day, utm_source, utm_medium, utm_campaign)
);

CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    contact TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new',
    admin_note TEXT NOT NULL DEFAULT '',
    author_ip_hash TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Документы специалистов и центров: диплом, сертификат, лицензия.
-- Сам файл лежит в закрытой папке (DOCS_DIR, не внутри /static) и
-- открывается только из админки. На сайте виден лишь значок
-- «Документы предоставлены», если хоть один документ проверен и не истёк.
-- Присланный с заявкой документ сначала привязан к заявке, а при создании
-- карточки по ней переходит к карточке.
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_id INTEGER REFERENCES providers(id) ON DELETE CASCADE,
    application_id INTEGER REFERENCES applications(id) ON DELETE SET NULL,
    -- diploma, certificate, license, registration, other (app/reference.py)
    kind TEXT NOT NULL DEFAULT 'other',
    title TEXT NOT NULL DEFAULT '',
    issuer TEXT NOT NULL DEFAULT '',
    year TEXT NOT NULL DEFAULT '',
    number TEXT NOT NULL DEFAULT '',
    -- 'ГГГГ-ММ-ДД' или пусто (бессрочно). Истёк - значок не даёт.
    valid_until TEXT NOT NULL DEFAULT '',
    -- Имя файла в DOCS_DIR и как он назывался у человека. Пусто - документ
    -- заведён без файла (например, смотрели оригинал вживую).
    file_name TEXT NOT NULL DEFAULT '',
    original_name TEXT NOT NULL DEFAULT '',
    -- pending - на проверке, checked - проверен.
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Личные ссылки, по которым специалист сам добавляет фото и документы:
-- /files/<код>. Код и есть пропуск, логина у специалистов нет. Правила -
-- в app/card_files.py.
CREATE TABLE IF NOT EXISTS file_links (
    provider_id INTEGER PRIMARY KEY REFERENCES providers(id) ON DELETE CASCADE,
    token TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

-- Файлы, присланные по личной ссылке и ещё не проверенные. Приняли или
-- отклонили - строка уходит: принятое живёт дальше в карточке или в
-- documents. Сам файл до проверки лежит в закрытой папке DOCS_DIR.
CREATE TABLE IF NOT EXISTS card_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
    -- photo или document
    kind TEXT NOT NULL,
    file_name TEXT NOT NULL,
    original_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

-- Устройства администратора, на которые уходят уведомления о новых заявках
-- и отзывах (app/push.py). Данных посетителей здесь нет.
CREATE TABLE IF NOT EXISTS push_subscriptions (
    -- Адрес устройства в службе уведомлений и ключи для шифрования.
    endpoint TEXT PRIMARY KEY,
    p256dh TEXT NOT NULL,
    auth TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""

# Индексы создаются после миграций: на старой базе колонка с хешем адреса
# появляется только там, а индекс по несуществующей колонке не создать.
INDEXES = """
CREATE INDEX IF NOT EXISTS idx_reviews_provider ON reviews(provider_id, status);
CREATE INDEX IF NOT EXISTS idx_reviews_ip ON reviews(provider_id, author_ip_hash, created_at);
CREATE INDEX IF NOT EXISTS idx_applications_status ON applications(status, created_at);
CREATE INDEX IF NOT EXISTS idx_applications_ip ON applications(author_ip_hash, created_at);
CREATE INDEX IF NOT EXISTS idx_consents_record ON consents(subject_type, record_id);
CREATE INDEX IF NOT EXISTS idx_data_actions_record ON data_actions(subject_type, record_id);
CREATE INDEX IF NOT EXISTS idx_requests_status ON requests(status, created_at);
CREATE INDEX IF NOT EXISTS idx_visit_log_time ON visit_log(created_at);
CREATE INDEX IF NOT EXISTS idx_visit_log_ip ON visit_log(ip, created_at);
CREATE INDEX IF NOT EXISTS idx_visit_log_people ON visit_log(is_bot, created_at);
CREATE INDEX IF NOT EXISTS idx_clicks_provider ON contact_clicks(provider_id, is_bot);
CREATE INDEX IF NOT EXISTS idx_clicks_time ON contact_clicks(created_at, is_bot);
CREATE INDEX IF NOT EXISTS idx_ad_clicks_time ON ad_clicks(ad, created_at, is_bot);
CREATE INDEX IF NOT EXISTS idx_promo_payments_provider ON promo_payments(provider_id, paid_on);
CREATE INDEX IF NOT EXISTS idx_promo_payments_day ON promo_payments(paid_on);
CREATE INDEX IF NOT EXISTS idx_promo_reminders_provider ON promo_reminders(provider_id, promo_until);
CREATE INDEX IF NOT EXISTS idx_promo_views_provider ON promo_views(provider_id, day);
CREATE INDEX IF NOT EXISTS idx_card_views_provider ON card_views_daily(provider_id, day);
CREATE INDEX IF NOT EXISTS idx_documents_provider ON documents(provider_id, status);
CREATE INDEX IF NOT EXISTS idx_documents_application ON documents(application_id);
CREATE INDEX IF NOT EXISTS idx_card_files_provider ON card_files(provider_id);
"""


def get_connection() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # Встроенный LOWER() в SQLite понижает регистр только у латиницы,
    # поэтому поиск по названиям использует питоновский str.lower.
    conn.create_function(
        "lower_ru", 1, lambda value: value.lower() if value else value, deterministic=True
    )
    return conn


@contextmanager
def db_session():
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def migrate_ip_columns(conn: sqlite3.Connection) -> None:
    """Открытые адреса в старых базах заменяются хешами - один раз.

    Колонка переименовывается, чтобы по имени было видно, что в ней лежит:
    author_ip хранил сам адрес, author_ip_hash хранит только его отпечаток.
    """
    from .personal_data import hash_ip, looks_like_hash

    for table in ("reviews", "applications"):
        columns = table_columns(conn, table)
        if "author_ip" in columns and "author_ip_hash" not in columns:
            conn.execute(
                f"ALTER TABLE {table} RENAME COLUMN author_ip TO author_ip_hash"
            )
        if "anonymized_at" not in table_columns(conn, table):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN anonymized_at TEXT")

        rows = conn.execute(
            f"SELECT id, author_ip_hash FROM {table}"
            " WHERE author_ip_hash IS NOT NULL AND author_ip_hash <> ''"
        ).fetchall()
        for row in rows:
            if looks_like_hash(row["author_ip_hash"]):
                continue
            conn.execute(
                f"UPDATE {table} SET author_ip_hash = ? WHERE id = ?",
                (hash_ip(row["author_ip_hash"]), row["id"]),
            )


def migrate_traffic_columns(conn: sqlite3.Connection) -> None:
    """Казахстанские числа в дневных итогах «Откуда пришли».

    Таблицы появились 22.12.2026 без них. Сами числа досчитает по журналу
    crud.rollup_traffic: первые дни итогов в нём ещё целы.
    """
    for table in ("traffic_sources_daily", "traffic_campaigns_daily"):
        columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        for name in ("people_kz", "visits_kz"):
            if name not in columns:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} INTEGER")


def migrate_method_translations(conn: sqlite3.Connection) -> None:
    """Казахские поля справочника методов.

    Старым базам добавляются колонки, и туда один раз заливается черновой
    перевод. Заливка идёт только в тот запуск, когда колонки появились:
    иначе стёртый администратором перевод возвращался бы при каждом
    перезапуске сервиса. Дальше справочник живёт своей жизнью и правится
    в админке.
    """
    from .reference import METHOD_TRANSLATIONS_KK

    columns = table_columns(conn, "methods")
    added = [name for name in ("name_kk", "description_kk") if name not in columns]
    for column in added:
        conn.execute(
            f"ALTER TABLE methods ADD COLUMN {column} TEXT NOT NULL DEFAULT ''"
        )
    if not added:
        return

    for code, (name_kk, description_kk) in METHOD_TRANSLATIONS_KK.items():
        conn.execute(
            "UPDATE methods SET name_kk = ? WHERE code = ? AND name_kk = ''",
            (name_kk, code),
        )
        conn.execute(
            "UPDATE methods SET description_kk = ?"
            " WHERE code = ? AND description_kk = ''",
            (description_kk, code),
        )


def migrate_visit_log_columns(conn: sqlite3.Connection) -> None:
    """Пометка робота у записей журнала посещений.

    Старым базам столбца не хватает: `CREATE TABLE IF NOT EXISTS` уже
    существующую таблицу не меняет. Добавляем его сами; записи, сделанные
    раньше, остаются людьми, пока их не пересчитает отдельная команда
    `python -m app.recount_bots`.
    """
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(visit_log)")}
    if "is_bot" not in columns:
        conn.execute(
            "ALTER TABLE visit_log ADD COLUMN is_bot INTEGER NOT NULL DEFAULT 0"
        )
    # Источник посещения (с 20.12.2026). Старые записи остаются с пустым
    # источником: откуда они пришли, уже не узнать, и в таблицу «Откуда
    # пришли» они не попадают.
    for name in ("source", "ref_host", "utm_source", "utm_medium", "utm_campaign"):
        if name not in columns:
            conn.execute(
                f"ALTER TABLE visit_log ADD COLUMN {name} TEXT NOT NULL DEFAULT ''"
            )
    if "is_kz" not in columns:
        conn.execute("ALTER TABLE visit_log ADD COLUMN is_kz INTEGER")


def migrate_click_country(conn: sqlite3.Connection) -> None:
    """Страна у переходов (с 26.12.2026). У старых записей остаётся пустой:
    владелец решил прежний счёт не менять."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(contact_clicks)")}
    if "is_kz" not in columns:
        conn.execute("ALTER TABLE contact_clicks ADD COLUMN is_kz INTEGER")


def migrate_application_columns(conn: sqlite3.Connection) -> None:
    """Отметка о выборе платного размещения у заявки.

    Старым базам столбца не хватает, добавляем выключенным: заявки,
    поданные до появления продвижения, считаются бесплатными.
    """
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(applications)")}
    if "wants_promo" not in columns:
        conn.execute(
            "ALTER TABLE applications ADD COLUMN wants_promo INTEGER NOT NULL DEFAULT 0"
        )
    if "promo_term" not in columns:
        conn.execute(
            "ALTER TABLE applications ADD COLUMN promo_term TEXT NOT NULL DEFAULT ''"
        )
    # Кто заполнил заявку. Старым заявкам ставим ноль - «пришла со
    # стороны»: гадать задним числом нельзя, а отметить свои можно руками
    # на странице «Подключения», по отпечатку адреса.
    if "by_admin" not in columns:
        conn.execute(
            "ALTER TABLE applications ADD COLUMN by_admin INTEGER NOT NULL DEFAULT 0"
        )


def migrate_month_price(conn: sqlite3.Connection) -> None:
    """Цена за месяц у карточек и заявок, заведённых до её появления.

    Остаётся пустой: прежняя цена была за занятие, угадывать месячную нельзя.
    """
    for table in ("providers", "applications"):
        columns = table_columns(conn, table)
        for name in ("price_month_from", "price_month_to"):
            if name not in columns:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} INTEGER")


def migrate_request_columns(conn: sqlite3.Connection) -> None:
    """Выбор «что нужно сделать» у обращения по персональным данным.

    Старым базам столбца не хватает: раньше просьба была только внутри
    текста обращения. Там он остаётся пустым, и админка показывает такие
    обращения как «не указано» - текст никуда не делся, его видно в карточке.
    """
    if "kind" not in table_columns(conn, "requests"):
        conn.execute("ALTER TABLE requests ADD COLUMN kind TEXT NOT NULL DEFAULT ''")


def migrate_provider_columns(conn: sqlite3.Connection) -> None:
    """Точка на карте, закрепление в выдаче, срок продвижения и отметка о нём.

    Старым базам столбцов не хватает, добавляем пустыми. Пока точка не
    заполнена в админке, место просто не показывается на карте - в списке
    каталога оно остаётся как было. Закрепление по умолчанию выключено,
    так что порядок выдачи у существующих баз не меняется. Срок
    продвижения пустой: платных мест у существующих записей нет.
    """
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(providers)")}
    for name in ("lat", "lng"):
        if name not in columns:
            conn.execute(f"ALTER TABLE providers ADD COLUMN {name} REAL")
    if "is_pinned" not in columns:
        conn.execute(
            "ALTER TABLE providers ADD COLUMN is_pinned INTEGER NOT NULL DEFAULT 0"
        )
    if "promo_until" not in columns:
        conn.execute(
            "ALTER TABLE providers ADD COLUMN promo_until TEXT NOT NULL DEFAULT ''"
        )
    # Отметка «предупредил о продлении». Пустая у существующих записей:
    # значит, о сроке ещё не говорили, и напоминание покажется.
    for name in ("promo_notified_for", "promo_notified_at",
                 "promo_replied_for", "promo_replied_at", "promo_started_at"):
        if name not in columns:
            conn.execute(
                f"ALTER TABLE providers ADD COLUMN {name} TEXT NOT NULL DEFAULT ''"
            )
    # Дата последней правки карточки - для lastmod в карте сайта. У старых
    # записей пустая: тогда карта берёт дату создания.
    if "updated_at" not in columns:
        conn.execute(
            "ALTER TABLE providers ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''"
        )


def ensure_ad_placement(conn: sqlite3.Connection) -> None:
    """Срок размещения баннера в каталоге, если его ещё нет.

    Баннер виден, пока идёт оплаченный срок, - значит, без строки в
    таблице его не было бы видно совсем. Поэтому при первом запуске
    строка заводится сама: размещение со дня запуска на месяц
    (`ads.DEFAULT_MONTHS`). Даты потом правятся на странице «Оплаты».

    Это единственная запись, которую создаёт запуск. Уже существующую
    строку не трогаем ни при каких условиях: там стоит то, о чём
    договорились с рекламодателем, и перезатирать это выкатом нельзя.
    """
    from datetime import datetime, timezone

    from .ads import CATALOG_AD, default_term

    row = conn.execute(
        "SELECT ad FROM ad_placements WHERE ad = ?", (CATALOG_AD,)
    ).fetchone()
    if row:
        return
    placed_on, until = default_term()
    conn.execute(
        "INSERT INTO ad_placements (ad, placed_on, until, created_at)"
        " VALUES (?, ?, ?, ?)",
        (
            CATALOG_AD,
            placed_on,
            until,
            datetime.now(timezone.utc).isoformat(timespec="seconds"),
        ),
    )


def init_db() -> None:
    from .reference import (
        DEFAULT_METHODS,
        METHOD_TRANSLATIONS_KK,
        PROVIDER_TYPE_MIGRATION,
        SPECIALTY_MIGRATION,
    )

    with db_session() as conn:
        conn.executescript(SCHEMA)
        migrate_ip_columns(conn)
        # Столбцы добавляются ДО индексов: индекс строится по столбцу, и на
        # уже существующей базе без него создание индекса падает, а вместе
        # с ним и запуск сайта. На новой базе столбец приходит из SCHEMA,
        # поэтому на стенде, где база каждый раз новая, этого не видно.
        migrate_visit_log_columns(conn)
        migrate_traffic_columns(conn)
        migrate_click_country(conn)
        migrate_provider_columns(conn)
        migrate_application_columns(conn)
        migrate_month_price(conn)
        migrate_request_columns(conn)
        conn.executescript(INDEXES)
        ensure_ad_placement(conn)
        migrate_method_translations(conn)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(providers)")}
        if "logo_path" not in columns:
            conn.execute(
                "ALTER TABLE providers ADD COLUMN logo_path TEXT NOT NULL DEFAULT ''"
            )
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(applications)")}
        if "logo_path" not in columns:
            conn.execute(
                "ALTER TABLE applications ADD COLUMN logo_path TEXT NOT NULL DEFAULT ''"
            )

        # Справочники мест занятий и специальностей обновились — приводим
        # уже сохранённые записи к новым значениям.
        for old_code, new_code in PROVIDER_TYPE_MIGRATION.items():
            conn.execute(
                "UPDATE providers SET provider_type = ? WHERE provider_type = ?",
                (new_code, old_code),
            )
        for old_name, new_name in SPECIALTY_MIGRATION.items():
            conn.execute(
                "UPDATE providers SET specialty = ? WHERE specialty = ?",
                (new_name, old_name),
            )

        # Тексты сайта набираются с обычным дефисом. В справочнике методов
        # остались длинные тире от прежних версий - заменяем только сам
        # знак, остальное содержимое не трогаем. Отзывы и заявки не правим:
        # это чужой текст, а не наш.
        conn.execute(
            "UPDATE methods SET name = REPLACE(name, char(8212), '-'),"
            " description = REPLACE(description, char(8212), '-')"
            " WHERE name LIKE '%' || char(8212) || '%'"
            " OR description LIKE '%' || char(8212) || '%'"
        )

        # Методы, добавленные в справочник после создания базы. Названия
        # уже существующих методов не трогаем: их могли изменить в админке.
        known = {row["code"] for row in conn.execute("SELECT code FROM methods")}
        if known:
            next_order = conn.execute(
                "SELECT COALESCE(MAX(sort_order), 0) AS n FROM methods"
            ).fetchone()["n"]
            for code, name, level, description in DEFAULT_METHODS:
                if code in known:
                    continue
                next_order += 1
                name_kk, description_kk = METHOD_TRANSLATIONS_KK.get(code, ("", ""))
                conn.execute(
                    "INSERT INTO methods (code, name, description, name_kk,"
                    " description_kk, evidence_level, sort_order)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (code, name, description, name_kk, description_kk,
                     level, next_order),
                )
