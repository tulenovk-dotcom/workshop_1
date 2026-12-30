# На Python 3.9 (компьютер владельца) запись `X | None` без этого не читается.
from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime, timedelta, timezone

from .duplicates import cards_with_phone
from .sources import NOT_ARRIVALS

PROVIDER_FIELDS = (
    "provider_type",
    "name",
    "specialty",
    "city",
    "district",
    "address",
    "phone",
    "whatsapp",
    "website",
    "instagram",
    "age_from",
    "age_to",
    "price_from",
    "price_to",
    "price_month_from",
    "price_month_to",
    "pricing",
    "has_state_funding",
    "description",
    "logo_path",
    "is_test",
    "is_pinned",
    "promo_until",
    "lat",
    "lng",
)

RATING_COLUMNS = """
    (SELECT ROUND(AVG(r.rating), 1) FROM reviews r
       WHERE r.provider_id = p.id AND r.status = 'published') AS rating_avg,
    (SELECT COUNT(*) FROM reviews r
       WHERE r.provider_id = p.id AND r.status = 'published') AS reviews_count,
    EXISTS (SELECT 1 FROM documents d
       WHERE d.provider_id = p.id AND d.status = 'checked'
         AND (d.valid_until = '' OR d.valid_until >= date('now', '+5 hours'))
    ) AS docs_verified
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --- Методы -----------------------------------------------------------------

def list_methods(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM methods ORDER BY sort_order, name"
    ).fetchall()


def get_method(conn: sqlite3.Connection, method_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM methods WHERE id = ?", (method_id,)).fetchone()


METHOD_FIELDS = (
    "code",
    "name",
    "description",
    "name_kk",
    "description_kk",
    "evidence_level",
    "sort_order",
)


def create_method(conn: sqlite3.Connection, data: dict) -> int:
    columns = ", ".join(METHOD_FIELDS)
    placeholders = ", ".join(f":{name}" for name in METHOD_FIELDS)
    cur = conn.execute(
        f"INSERT INTO methods ({columns}) VALUES ({placeholders})",
        {"name_kk": "", "description_kk": "", **data},
    )
    return int(cur.lastrowid)


def update_method(conn: sqlite3.Connection, method_id: int, data: dict) -> None:
    assignments = ", ".join(f"{name} = :{name}" for name in METHOD_FIELDS)
    conn.execute(
        f"UPDATE methods SET {assignments} WHERE id = :id",
        {"name_kk": "", "description_kk": "", **data, "id": method_id},
    )


def delete_method(conn: sqlite3.Connection, method_id: int) -> None:
    conn.execute("DELETE FROM methods WHERE id = ?", (method_id,))


def methods_for_providers(
    conn: sqlite3.Connection, provider_ids: list[int]
) -> dict[int, list[sqlite3.Row]]:
    if not provider_ids:
        return {}
    placeholders = ",".join("?" * len(provider_ids))
    rows = conn.execute(
        f"""SELECT pm.provider_id, m.* FROM provider_methods pm
            JOIN methods m ON m.id = pm.method_id
            WHERE pm.provider_id IN ({placeholders})
            ORDER BY m.sort_order, m.name""",
        provider_ids,
    ).fetchall()
    grouped: dict[int, list[sqlite3.Row]] = {pid: [] for pid in provider_ids}
    for row in rows:
        grouped[row["provider_id"]].append(row)
    return grouped


def provider_method_ids(conn: sqlite3.Connection, provider_id: int) -> set[int]:
    rows = conn.execute(
        "SELECT method_id FROM provider_methods WHERE provider_id = ?", (provider_id,)
    ).fetchall()
    return {row["method_id"] for row in rows}


def set_provider_methods(
    conn: sqlite3.Connection, provider_id: int, method_ids: list[int]
) -> None:
    conn.execute("DELETE FROM provider_methods WHERE provider_id = ?", (provider_id,))
    conn.executemany(
        "INSERT OR IGNORE INTO provider_methods (provider_id, method_id) VALUES (?, ?)",
        [(provider_id, mid) for mid in method_ids],
    )


# --- Провайдеры -------------------------------------------------------------

def cities(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT DISTINCT city FROM providers WHERE city <> '' ORDER BY city"
    ).fetchall()
    return [row["city"] for row in rows]


def city_counts(conn: sqlite3.Connection) -> dict:
    """Сколько карточек в каждом городе. Нужно для порога продвижения."""
    rows = conn.execute(
        "SELECT city, COUNT(*) AS n FROM providers WHERE city <> '' GROUP BY city"
    ).fetchall()
    return {row["city"]: row["n"] for row in rows}


def provider_directions(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Город, специальность и код метода у каждой карточки.

    Одна карточка даёт столько строк, сколько у неё методов, и одну строку
    без кода, если методов нет. Из этого собираются счётчики страниц
    «город + направление»: отдельный запрос на каждую пару города и
    направления - это больше сотни запросов на одну карту сайта.
    """
    return conn.execute(
        "SELECT p.id, p.city, p.specialty, p.is_test, m.code AS method_code"
        " FROM providers p"
        " LEFT JOIN provider_methods pm ON pm.provider_id = p.id"
        " LEFT JOIN methods m ON m.id = pm.method_id"
        " WHERE p.city <> ''"
    ).fetchall()


def specialties_in_use(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT DISTINCT specialty FROM providers"
        " WHERE specialty IS NOT NULL AND specialty <> '' ORDER BY specialty"
    ).fetchall()
    return [row["specialty"] for row in rows]


def search_providers(conn: sqlite3.Connection, f: dict) -> list[sqlite3.Row]:
    sql = [f"SELECT p.*, {RATING_COLUMNS} FROM providers p WHERE 1 = 1"]
    params: list = []

    if f.get("q"):
        sql.append("AND lower_ru(p.name) LIKE ?")
        params.append(f"%{f['q'].lower()}%")
    if f.get("city"):
        sql.append("AND p.city = ?")
        params.append(f["city"])
    if f.get("provider_type"):
        sql.append("AND p.provider_type = ?")
        params.append(f["provider_type"])
    if f.get("specialty"):
        sql.append("AND p.specialty = ?")
        params.append(f["specialty"])
    if f.get("method"):
        sql.append(
            "AND EXISTS (SELECT 1 FROM provider_methods pm JOIN methods m"
            " ON m.id = pm.method_id WHERE pm.provider_id = p.id AND m.code = ?)"
        )
        params.append(f["method"])
    if f.get("age_range"):
        # Провайдер подходит, если его диапазон возрастов пересекается
        # с выбранной возрастной группой.
        low, high = f["age_range"]
        sql.append(
            "AND (p.age_from IS NULL OR p.age_from <= ?)"
            " AND (p.age_to IS NULL OR p.age_to >= ?)"
        )
        params.extend([high, low])
    if f.get("proven_only"):
        # Провайдер работает доказательными методами и не предлагает методы
        # без подтверждённой эффективности.
        sql.append(
            "AND EXISTS (SELECT 1 FROM provider_methods pm JOIN methods m"
            " ON m.id = pm.method_id WHERE pm.provider_id = p.id"
            " AND m.evidence_level = 'proven')"
            " AND NOT EXISTS (SELECT 1 FROM provider_methods pm JOIN methods m"
            " ON m.id = pm.method_id WHERE pm.provider_id = p.id"
            " AND m.evidence_level = 'none')"
        )

    # Закреплённая карточка идёт первой, но только когда выбран город:
    # закрепление действует внутри своего города, а не во всей выдаче.
    # «is_pinned = 0» даёт 0 у закреплённых и 1 у остальных, поэтому
    # по возрастанию закреплённые оказываются сверху.
    if f.get("city"):
        sql.append(
            "ORDER BY p.is_pinned = 0, docs_verified DESC, rating_avg IS NULL, rating_avg DESC, p.name"
        )
    else:
        # Карточки с проверенными документами - выше остальных бесплатных.
        # Платное продвижение показывается отдельным блоком над списком,
        # так что его этот порядок не задевает.
        sql.append(
            "ORDER BY docs_verified DESC, rating_avg IS NULL, rating_avg DESC, p.name"
        )
    return conn.execute(" ".join(sql), params).fetchall()


def providers_with_phone(conn: sqlite3.Connection, *numbers) -> list[sqlite3.Row]:
    """Карточки каталога с таким телефоном или WhatsApp (см. duplicates.py)."""
    rows = conn.execute(
        "SELECT id, name, city, phone, whatsapp FROM providers ORDER BY id"
    ).fetchall()
    return cards_with_phone(rows, *numbers)


def get_provider(conn: sqlite3.Connection, provider_id: int) -> sqlite3.Row | None:
    return conn.execute(
        f"SELECT p.*, {RATING_COLUMNS} FROM providers p WHERE p.id = ?",
        (provider_id,),
    ).fetchone()


def list_providers_admin(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        f"SELECT p.*, {RATING_COLUMNS} FROM providers p ORDER BY p.city, p.name"
    ).fetchall()


def create_provider(conn: sqlite3.Connection, data: dict, method_ids: list[int]) -> int:
    columns = ", ".join(PROVIDER_FIELDS)
    placeholders = ", ".join(f":{name}" for name in PROVIDER_FIELDS)
    cur = conn.execute(
        f"INSERT INTO providers ({columns}, created_at, updated_at)"
        f" VALUES ({placeholders}, :created_at, :created_at)",
        {**data, "created_at": now_iso()},
    )
    provider_id = int(cur.lastrowid)
    set_provider_methods(conn, provider_id, method_ids)
    return provider_id


def update_provider(
    conn: sqlite3.Connection, provider_id: int, data: dict, method_ids: list[int]
) -> None:
    assignments = ", ".join(f"{name} = :{name}" for name in PROVIDER_FIELDS)
    conn.execute(
        f"UPDATE providers SET {assignments}, updated_at = :updated_at"
        " WHERE id = :id",
        {**data, "id": provider_id, "updated_at": now_iso()},
    )
    set_provider_methods(conn, provider_id, method_ids)


def delete_provider(conn: sqlite3.Connection, provider_id: int) -> None:
    conn.execute("DELETE FROM providers WHERE id = ?", (provider_id,))


# --- Отзывы -----------------------------------------------------------------

def last_review_dates(conn: sqlite3.Connection) -> dict[int, str]:
    """Дата самого свежего опубликованного отзыва по каждой карточке.

    Нужна карте сайта: новый отзыв меняет страницу карточки, и поисковику
    стоит её перечитать.
    """
    rows = conn.execute(
        "SELECT provider_id, MAX(created_at) AS last FROM reviews"
        " WHERE status = 'published' GROUP BY provider_id"
    ).fetchall()
    return {row["provider_id"]: row["last"] for row in rows}


def published_reviews(
    conn: sqlite3.Connection, provider_id: int
) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM reviews WHERE provider_id = ? AND status = 'published'"
        " ORDER BY created_at DESC",
        (provider_id,),
    ).fetchall()


def reviews_by_status(conn: sqlite3.Connection, status: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT r.*, p.name AS provider_name FROM reviews r"
        " JOIN providers p ON p.id = r.provider_id"
        " WHERE r.status = ? ORDER BY r.created_at DESC",
        (status,),
    ).fetchall()


def pending_count(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM reviews WHERE status = 'pending'"
    ).fetchone()
    return int(row["n"])


def create_review(conn: sqlite3.Connection, data: dict) -> int:
    cur = conn.execute(
        "INSERT INTO reviews (provider_id, author_name, rating, text, status,"
        " author_ip_hash, created_at)"
        " VALUES (:provider_id, :author_name, :rating, :text, 'pending',"
        " :author_ip_hash, :created_at)",
        {**data, "created_at": now_iso()},
    )
    return int(cur.lastrowid)


def set_review_status(conn: sqlite3.Connection, review_id: int, status: str) -> None:
    conn.execute("UPDATE reviews SET status = ? WHERE id = ?", (status, review_id))


def get_review(conn: sqlite3.Connection, review_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT r.*, p.name AS provider_name FROM reviews r"
        " LEFT JOIN providers p ON p.id = r.provider_id WHERE r.id = ?",
        (review_id,),
    ).fetchone()


def has_recent_review_from_ip(
    conn: sqlite3.Connection, provider_id: int, ip_hash: str
) -> bool:
    """Не больше одного отзыва с одного адреса на провайдера в сутки.

    Сам адрес нигде не хранится, сравниваются хеши.
    """
    since = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(
        timespec="seconds"
    )
    row = conn.execute(
        "SELECT 1 FROM reviews WHERE provider_id = ? AND author_ip_hash = ?"
        " AND created_at > ? LIMIT 1",
        (provider_id, ip_hash, since),
    ).fetchone()
    return row is not None


def review_ip_numbers(conn: sqlite3.Connection) -> dict[str, dict]:
    """Нумерует адреса отзывов: одинаковый отпечаток - один номер.

    Самого адреса у отзыва нет, лежит только отпечаток. Сверять хеши
    глазами неудобно, поэтому каждому отпечатку даётся номер по времени
    первого отзыва, а рядом - сколько отзывов с этого адреса пришло.
    """
    rows = conn.execute(
        "SELECT author_ip_hash AS ip_hash, COUNT(*) AS n,"
        " MIN(created_at) AS first_at FROM reviews"
        " WHERE author_ip_hash IS NOT NULL AND author_ip_hash <> ''"
        " GROUP BY author_ip_hash ORDER BY first_at"
    ).fetchall()
    return {
        row["ip_hash"]: {"number": number, "count": int(row["n"])}
        for number, row in enumerate(rows, start=1)
    }


def reviews_from_same_ip(
    conn: sqlite3.Connection, ip_hash: str | None, exclude_id: int
) -> list[sqlite3.Row]:
    """Другие отзывы с того же адреса - по отпечатку, без самого адреса."""
    if not ip_hash:
        return []
    return conn.execute(
        "SELECT r.id, r.author_name, r.status, r.created_at,"
        " p.name AS provider_name FROM reviews r"
        " LEFT JOIN providers p ON p.id = r.provider_id"
        " WHERE r.author_ip_hash = ? AND r.id <> ? ORDER BY r.created_at",
        (ip_hash, exclude_id),
    ).fetchall()


# --- Заявки на размещение ---------------------------------------------------

APPLICATION_FIELDS = (
    "applicant_kind",
    "name",
    "provider_type",
    "specialty",
    "city",
    "address",
    "method_codes",
    "age_from",
    "age_to",
    "price_from",
    "price_to",
    "price_month_from",
    "price_month_to",
    "pricing",
    "link",
    "contact_person",
    "phone",
    "whatsapp",
    "email",
    "comment",
    "logo_path",
    "wants_promo",
    "promo_term",
    "author_ip_hash",
    "by_admin",
)


def create_application(conn: sqlite3.Connection, data: dict) -> int:
    columns = ", ".join(APPLICATION_FIELDS)
    placeholders = ", ".join(f":{name}" for name in APPLICATION_FIELDS)
    now = now_iso()
    cur = conn.execute(
        f"INSERT INTO applications ({columns}, consent_at, created_at, updated_at)"
        f" VALUES ({placeholders}, :consent_at, :created_at, :updated_at)",
        {**data, "consent_at": now, "created_at": now, "updated_at": now},
    )
    return int(cur.lastrowid)


def list_applications(
    conn: sqlite3.Connection, status: str = "", limit: int | None = None
) -> list[sqlite3.Row]:
    sql = [
        "SELECT a.*, p.name AS provider_name FROM applications a"
        " LEFT JOIN providers p ON p.id = a.provider_id"
    ]
    params: list = []
    if status:
        sql.append("WHERE a.status = ?")
        params.append(status)
    sql.append("ORDER BY a.created_at DESC, a.id DESC")
    if limit is not None:
        sql.append("LIMIT ?")
        params.append(limit)
    return conn.execute(" ".join(sql), params).fetchall()


def get_application(
    conn: sqlite3.Connection, application_id: int
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT a.*, p.name AS provider_name FROM applications a"
        " LEFT JOIN providers p ON p.id = a.provider_id WHERE a.id = ?",
        (application_id,),
    ).fetchone()


def update_application(
    conn: sqlite3.Connection, application_id: int, status: str, admin_note: str
) -> None:
    conn.execute(
        "UPDATE applications SET status = ?, admin_note = ?, updated_at = ?"
        " WHERE id = ?",
        (status, admin_note, now_iso(), application_id),
    )


def link_application_to_provider(
    conn: sqlite3.Connection, application_id: int, provider_id: int
) -> None:
    """Заявка одобрена: запоминаем карточку, созданную по ней."""
    conn.execute(
        "UPDATE applications SET status = 'approved', provider_id = ?,"
        " updated_at = ? WHERE id = ?",
        (provider_id, now_iso(), application_id),
    )


def delete_application(conn: sqlite3.Connection, application_id: int) -> None:
    conn.execute("DELETE FROM applications WHERE id = ?", (application_id,))


def new_applications_count(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM applications WHERE status = 'new'"
    ).fetchone()
    return int(row["n"])


def waiting_count(conn: sqlite3.Connection) -> int:
    """Число для кружка на ярлыке админки: новые заявки и отзывы на проверке."""
    return new_applications_count(conn) + pending_count(conn)


# --- Устройства администратора для уведомлений (app/push.py) ----------------

def push_subscriptions(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM push_subscriptions ORDER BY created_at"
    ).fetchall()


def save_push_subscription(
    conn: sqlite3.Connection, endpoint: str, p256dh: str, auth: str
) -> None:
    conn.execute(
        "INSERT INTO push_subscriptions (endpoint, p256dh, auth, created_at)"
        " VALUES (?, ?, ?, ?) ON CONFLICT(endpoint) DO UPDATE"
        " SET p256dh = excluded.p256dh, auth = excluded.auth",
        (endpoint, p256dh, auth, now_iso()),
    )


def delete_push_subscription(conn: sqlite3.Connection, endpoint: str) -> None:
    conn.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint,))


def applications_from_ip_last_hour(conn: sqlite3.Connection, ip_hash: str) -> int:
    since = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(
        timespec="seconds"
    )
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM applications"
        " WHERE author_ip_hash = ? AND created_at > ?",
        (ip_hash, since),
    ).fetchone()
    return int(row["n"])


def pending_reviews(conn: sqlite3.Connection, limit: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT r.*, p.name AS provider_name FROM reviews r"
        " JOIN providers p ON p.id = r.provider_id"
        " WHERE r.status = 'pending' ORDER BY r.created_at DESC LIMIT ?",
        (limit,),
    ).fetchall()


# --- Согласия на обработку данных -------------------------------------------

def create_consent(conn: sqlite3.Connection, data: dict) -> int:
    """Отметка о согласии. Пишется в той же транзакции, что и сама запись:
    данных без согласия в базе быть не должно."""
    cur = conn.execute(
        "INSERT INTO consents (subject_type, record_id, purpose, policy_version,"
        " consent_text, given_at, ip_hash, user_agent)"
        " VALUES (:subject_type, :record_id, :purpose, :policy_version,"
        " :consent_text, :given_at, :ip_hash, :user_agent)",
        {**data, "given_at": now_iso()},
    )
    return int(cur.lastrowid)


def get_consent(
    conn: sqlite3.Connection, subject_type: str, record_id: int
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM consents WHERE subject_type = ? AND record_id = ?"
        " ORDER BY id DESC LIMIT 1",
        (subject_type, record_id),
    ).fetchone()


def revoke_consent(conn: sqlite3.Connection, subject_type: str, record_id: int) -> None:
    conn.execute(
        "UPDATE consents SET revoked_at = ? WHERE subject_type = ? AND record_id = ?"
        " AND revoked_at IS NULL",
        (now_iso(), subject_type, record_id),
    )


# --- Журнал действий с данными ----------------------------------------------

def log_data_action(
    conn: sqlite3.Connection,
    action: str,
    subject_type: str,
    record_id: int,
    reason: str = "",
) -> None:
    conn.execute(
        "INSERT INTO data_actions (action, subject_type, record_id, reason, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (action, subject_type, record_id, reason[:500], now_iso()),
    )


def data_actions_for(
    conn: sqlite3.Connection, subject_type: str, record_id: int
) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM data_actions WHERE subject_type = ? AND record_id = ?"
        " ORDER BY id DESC",
        (subject_type, record_id),
    ).fetchall()


def list_data_actions(conn: sqlite3.Connection, limit: int = 50) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM data_actions ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()


# --- Удаление и обезличивание -----------------------------------------------

# Что остаётся на месте затёртых контактов. Пустая строка не годится:
# по ней не видно, что запись обезличили, а не оставили незаполненной.
ANONYMIZED = "Данные удалены"


def delete_personal_data(
    conn: sqlite3.Connection, subject_type: str, record_id: int, reason: str = ""
) -> bool:
    """Необратимое удаление записи вместе с отметкой о согласии."""
    table = "applications" if subject_type == "application" else "reviews"
    row = conn.execute(
        f"SELECT 1 FROM {table} WHERE id = ?", (record_id,)
    ).fetchone()
    if row is None:
        return False
    conn.execute(f"DELETE FROM {table} WHERE id = ?", (record_id,))
    conn.execute(
        "DELETE FROM consents WHERE subject_type = ? AND record_id = ?",
        (subject_type, record_id),
    )
    # Журнал переживает саму запись: в нём остаётся только её номер.
    log_data_action(conn, "delete", subject_type, record_id, reason)
    return True


def anonymize_personal_data(
    conn: sqlite3.Connection, subject_type: str, record_id: int, reason: str = ""
) -> bool:
    """Контакты затираются, обезличенная часть записи остаётся.

    У заявки это город, вид заявителя, место занятий и даты; у отзыва -
    оценка, место занятий и дата. Отзыв при этом снимается с публикации:
    его текст писал человек, и он тоже мог назвать себя.
    """
    now = now_iso()
    if subject_type == "application":
        changed = conn.execute(
            "UPDATE applications SET name = ?, contact_person = ?, phone = '',"
            " whatsapp = '', email = '', address = '', link = '', comment = '',"
            " logo_path = '', author_ip_hash = NULL, anonymized_at = ?,"
            " updated_at = ? WHERE id = ? AND anonymized_at IS NULL",
            (ANONYMIZED, ANONYMIZED, now, now, record_id),
        ).rowcount
        # Документы заявки, не перешедшие к карточке, отвязываются: без
        # заявки и карточки их удаляет вместе с файлами запуск сайта
        # (crud.drop_orphan_documents) - и при обезличивании по сроку тоже.
        if changed:
            conn.execute(
                "UPDATE documents SET application_id = NULL"
                " WHERE application_id = ? AND provider_id IS NULL",
                (record_id,),
            )
    else:
        changed = conn.execute(
            "UPDATE reviews SET author_name = ?, text = ?, status = 'rejected',"
            " author_ip_hash = NULL, anonymized_at = ?"
            " WHERE id = ? AND anonymized_at IS NULL",
            (ANONYMIZED, "Отзыв обезличен по обращению автора.", now, record_id),
        ).rowcount
    if not changed:
        return False
    revoke_consent(conn, subject_type, record_id)
    log_data_action(conn, "anonymize", subject_type, record_id, reason)
    return True


def cleanup_personal_data(conn: sqlite3.Connection) -> int:
    """Сроки хранения: отклонённая заявка обезличивается через полгода,
    отклонённый отзыв - через три месяца. Вызывается при старте."""
    now = datetime.now(timezone.utc)
    applications_before = (now - timedelta(days=183)).isoformat(timespec="seconds")
    reviews_before = (now - timedelta(days=92)).isoformat(timespec="seconds")

    stale_applications = conn.execute(
        "SELECT id FROM applications WHERE status = 'rejected'"
        " AND anonymized_at IS NULL AND updated_at < ?",
        (applications_before,),
    ).fetchall()
    stale_reviews = conn.execute(
        "SELECT id FROM reviews WHERE status = 'rejected'"
        " AND anonymized_at IS NULL AND created_at < ?",
        (reviews_before,),
    ).fetchall()

    done = 0
    for row in stale_applications:
        if anonymize_personal_data(
            conn, "application", row["id"], "истёк срок хранения: 6 месяцев"
        ):
            done += 1
    for row in stale_reviews:
        if anonymize_personal_data(
            conn, "review", row["id"], "истёк срок хранения: 3 месяца"
        ):
            done += 1
    return done


# --- Обращения субъектов данных ---------------------------------------------

def create_request(conn: sqlite3.Connection, data: dict) -> int:
    now = now_iso()
    cur = conn.execute(
        "INSERT INTO requests (name, contact, kind, message, author_ip_hash,"
        " created_at, updated_at)"
        " VALUES (:name, :contact, :kind, :message, :author_ip_hash,"
        " :created_at, :updated_at)",
        {**data, "created_at": now, "updated_at": now},
    )
    return int(cur.lastrowid)


def list_requests(
    conn: sqlite3.Connection, status: str = "", limit: int | None = None
) -> list[sqlite3.Row]:
    sql = ["SELECT * FROM requests"]
    params: list = []
    if status:
        sql.append("WHERE status = ?")
        params.append(status)
    sql.append("ORDER BY created_at DESC, id DESC")
    if limit is not None:
        sql.append("LIMIT ?")
        params.append(limit)
    return conn.execute(" ".join(sql), params).fetchall()


def get_request(conn: sqlite3.Connection, request_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM requests WHERE id = ?", (request_id,)
    ).fetchone()


def update_request(
    conn: sqlite3.Connection, request_id: int, status: str, admin_note: str
) -> None:
    conn.execute(
        "UPDATE requests SET status = ?, admin_note = ?, updated_at = ? WHERE id = ?",
        (status, admin_note, now_iso(), request_id),
    )


def delete_request(conn: sqlite3.Connection, request_id: int) -> None:
    conn.execute("DELETE FROM requests WHERE id = ?", (request_id,))


def new_requests_count(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM requests WHERE status = 'new'"
    ).fetchone()
    return int(row["n"])


def requests_from_ip_last_hour(conn: sqlite3.Connection, ip_hash: str) -> int:
    since = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(
        timespec="seconds"
    )
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM requests WHERE author_ip_hash = ? AND created_at > ?",
        (ip_hash, since),
    ).fetchone()
    return int(row["n"])


# --- Статистика -------------------------------------------------------------

# Названия столбцов и таблиц в SQL подставляются текстом, поэтому берутся
# только из этих перечней. Значение, пришедшее со стороны, сюда не попадёт.
_COUNTABLE_PROVIDER_COLUMNS = ("city", "provider_type")
_COUNTABLE_STATUS_TABLES = ("applications", "requests", "reviews")


def provider_counts_by(conn: sqlite3.Connection, column: str) -> list[sqlite3.Row]:
    """Сколько мест занятий приходится на каждое значение столбца.

    Пустое значение не теряется, а попадает в строку «не указан»: иначе
    сумма по таблице не сходится с общим числом, и это каждый раз
    приходится объяснять.
    """
    if column not in _COUNTABLE_PROVIDER_COLUMNS:
        raise ValueError(f"нельзя считать по столбцу {column!r}")
    return conn.execute(
        f"SELECT COALESCE(NULLIF(TRIM({column}), ''), '') AS value,"
        "       COUNT(*) AS n"
        "  FROM providers"
        " GROUP BY value"
        " ORDER BY n DESC, value"
    ).fetchall()


def application_growth_rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Когда подали каждую заявку, кто её заполнил и стала ли она карточкой.

    Возвращаем сырые строки, а не готовые суммы по дням: день считается по
    времени Казахстана, а в базе время гринвичское, и в SQLite перевести
    его надёжно нечем. Заявок сотни, не миллионы, поэтому группировать их
    в Python дешевле, чем изобретать перевод пояса в запросе.
    """
    return conn.execute(
        "SELECT created_at, by_admin, applicant_kind, provider_id"
        "  FROM applications"
        " WHERE created_at <> ''"
        " ORDER BY created_at"
    ).fetchall()


def applications_from_fingerprint(conn: sqlite3.Connection, ip_hash: str) -> dict:
    """Сколько заявок пришло с одного устройства и сколько из них уже
    отмечено как свои. Нужно для отметки задним числом: до появления
    столбца `by_admin` отличить свои заявки можно только по отпечатку."""
    if not ip_hash:
        return {"total": 0, "marked": 0}
    row = conn.execute(
        "SELECT COUNT(*) AS total, SUM(by_admin) AS marked"
        "  FROM applications WHERE author_ip_hash = ?",
        (ip_hash,),
    ).fetchone()
    return {"total": int(row["total"]), "marked": int(row["marked"] or 0)}


def mark_applications_from_fingerprint(
    conn: sqlite3.Connection, ip_hash: str, by_admin: bool
) -> int:
    """Отметить или снять отметку «заполнил администратор» у всех заявок с
    одного отпечатка. Обратимо: второй кнопкой отметка снимается."""
    if not ip_hash:
        return 0
    cur = conn.execute(
        "UPDATE applications SET by_admin = ? WHERE author_ip_hash = ?",
        (1 if by_admin else 0, ip_hash),
    )
    return int(cur.rowcount)


def provider_counts_by_method(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Сколько мест предлагает каждый метод. Порядок - как в справочнике,
    чтобы страница статистики и фильтр на главной читались одинаково."""
    return conn.execute(
        "SELECT m.id, m.name, m.evidence_level,"
        "       COUNT(pm.provider_id) AS n"
        "  FROM methods m"
        "  LEFT JOIN provider_methods pm ON pm.method_id = m.id"
        " GROUP BY m.id"
        " ORDER BY m.sort_order, m.name"
    ).fetchall()


def providers_without_methods(conn: sqlite3.Connection) -> int:
    """Карточки, у которых не отмечен ни один метод: в фильтре по методу
    они не находятся, поэтому их полезно видеть отдельно."""
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM providers p"
        " WHERE NOT EXISTS (SELECT 1 FROM provider_methods pm"
        "                    WHERE pm.provider_id = p.id)"
    ).fetchone()
    return int(row["n"])


def test_providers_count(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM providers WHERE is_test = 1"
    ).fetchone()
    return int(row["n"])


def counts_by_status(conn: sqlite3.Connection, table: str) -> dict:
    if table not in _COUNTABLE_STATUS_TABLES:
        raise ValueError(f"нельзя считать статусы таблицы {table!r}")
    rows = conn.execute(
        f"SELECT status, COUNT(*) AS n FROM {table} GROUP BY status"
    ).fetchall()
    return {row["status"]: int(row["n"]) for row in rows}


def created_since(conn: sqlite3.Connection, table: str, days: int) -> int:
    """Сколько записей появилось за последние сутки * days."""
    if table not in _COUNTABLE_STATUS_TABLES:
        raise ValueError(f"нельзя считать таблицу {table!r}")
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(
        timespec="seconds"
    )
    row = conn.execute(
        f"SELECT COUNT(*) AS n FROM {table} WHERE created_at > ?", (since,)
    ).fetchone()
    return int(row["n"])


def working_days_ago(days: int) -> datetime:
    """Момент, отстоящий на `days` рабочих дней назад.

    Суббота и воскресенье не считаются. Праздники не учитываются: их
    календарь в проекте не заведён, и ради одной строки статистики заводить
    его незачем. Значит, счёт получается чуть строже обещанного срока,
    а не мягче - в пользу человека, который ждёт ответа.
    """
    moment = datetime.now(timezone.utc)
    left = days
    while left:
        moment -= timedelta(days=1)
        if moment.weekday() < 5:
            left -= 1
    return moment


def requests_waiting_longer_than(conn: sqlite3.Connection, days: int) -> int:
    """Обращения, на которые не ответили дольше обещанного срока.

    Срок обещан человеку на странице «Удалить или изменить свои данные»,
    и обещан в рабочих днях - поэтому и считаем в рабочих.
    Просрочка здесь - не статистика ради статистики, а невыполненное
    обещание конкретному человеку.
    """
    deadline = working_days_ago(days).isoformat(timespec="seconds")
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM requests"
        " WHERE status != 'done' AND created_at < ?",
        (deadline,),
    ).fetchone()
    return int(row["n"])


def review_ratings(conn: sqlite3.Connection) -> dict:
    """Распределение оценок по опубликованным отзывам: оценка -> сколько."""
    rows = conn.execute(
        "SELECT rating, COUNT(*) AS n FROM reviews"
        " WHERE status = 'published' GROUP BY rating"
    ).fetchall()
    return {int(row["rating"]): int(row["n"]) for row in rows}


def average_published_rating(conn: sqlite3.Connection) -> float | None:
    row = conn.execute(
        "SELECT ROUND(AVG(rating), 1) AS avg FROM reviews"
        " WHERE status = 'published'"
    ).fetchone()
    return row["avg"]


# --- Посещения --------------------------------------------------------------

# Сутки для статистики нарезаются по казахстанскому времени, а не по UTC:
# иначе вечерние посещения попадали бы в завтрашний день. Сам пояс - в
# app/timeutil.py, там же объяснено, почему он задан именем, а не числом.
from .timeutil import KZ_TIME  # noqa: E402


def visit_day(moment: datetime | None = None) -> str:
    return (moment or datetime.now(KZ_TIME)).astimezone(KZ_TIME).strftime("%Y-%m-%d")


def record_visit(conn: sqlite3.Connection, day: str) -> None:
    """Прибавить одно открытие страницы к счётчику дня.

    Посетитель не помечается никак: повторное открытие с того же устройства
    считается наравне с первым. Так и задумано - страница отвечает на вопрос
    «сколько раз сайт открывали», а не «сколько разных людей приходило».
    """
    conn.execute(
        "INSERT INTO visit_days (day, views) VALUES (?, 1)"
        " ON CONFLICT(day) DO UPDATE SET views = views + 1",
        (day,),
    )


def visit_series(conn: sqlite3.Connection, days: int) -> list[dict]:
    """Посещения по дням за последние `days` суток, включая сегодня.

    Дни без посещений не пропускаются, а возвращаются с нулями: на графике
    провал должен быть виден как провал, а не как отсутствие столбика.
    """
    today = datetime.now(KZ_TIME)
    rows = {
        row["day"]: int(row["views"])
        for row in conn.execute(
            "SELECT day, views FROM visit_days WHERE day >= ?",
            (visit_day(today - timedelta(days=days - 1)),),
        )
    }
    series = []
    for back in range(days - 1, -1, -1):
        day = visit_day(today - timedelta(days=back))
        series.append({"day": day, "views": rows.get(day, 0)})
    return series


# --- Журнал посещений -------------------------------------------------------

# Сколько держим записи журнала. Срок обещан человеку на странице /privacy,
# поэтому менять его здесь и там нужно вместе.
VISIT_LOG_DAYS = 30

# Перерыв, после которого считаем, что человек пришёл заново. Полчаса -
# обычная мера: короткая пауза на чтение страницы визитом не считается.
VISIT_GAP_MINUTES = 30


def record_page_view(
    conn: sqlite3.Connection,
    ip: str,
    path: str,
    agent: str,
    device: str,
    is_bot: bool = False,
    origin: dict | None = None,
    is_kz: bool = True,
) -> None:
    """Запись в журнал посещений: адрес, время, страница, браузер.

    `origin` - откуда пришли, словарь из `sources.detect`: источник, имя
    сайта, с которого перешли, и метки из ссылки.

    Роботы тоже записываются, но с пометкой `is_bot`. Выбрасывать их сразу
    было бы хуже: ошибку в отсеве тогда не разобрать и не откатить - живой
    посетитель, принятый за робота, просто исчезнет без следа.

    В отличие от счётчика по дням, здесь лежат персональные данные. Записи
    удаляются через VISIT_LOG_DAYS дней - см. cleanup_visit_log.
    """
    origin = origin or {}
    conn.execute(
        "INSERT INTO visit_log (ip, created_at, path, user_agent, device, is_bot,"
        " source, ref_host, utm_source, utm_medium, utm_campaign, is_kz)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            ip[:64],
            now_iso(),
            path[:300],
            agent[:300],
            device[:20],
            int(is_bot),
            origin.get("source", "")[:60],
            origin.get("ref_host", "")[:100],
            origin.get("utm_source", "")[:60],
            origin.get("utm_medium", "")[:60],
            origin.get("utm_campaign", "")[:60],
            int(is_kz),
        ),
    )


# Источники, которые приходом не считаются, - готовым куском запроса.
_NOT_ARRIVALS_SQL = ", ".join("?" for _ in NOT_ARRIVALS)


def _country_filter(conn: sqlite3.Connection, in_kz) -> str:
    """Условие «только Казахстан» для запроса по журналу или пустая строка.

    Страны в журнале нет, её знает справочник (app/geo.py), поэтому проверка
    адреса `in_kz` отдаётся базе как функция. Ответы запоминаются: адресов
    в журнале в разы меньше, чем записей.
    """
    if in_kz is None:
        return ""
    known: dict[str, int] = {}

    def check(ip: str) -> int:
        if ip not in known:
            known[ip] = int(in_kz(ip))
        return known[ip]

    conn.create_function("in_kz", 1, check)
    return " AND in_kz(ip) = 1"


def traffic_sources(
    conn: sqlite3.Connection, bounds: tuple[str, str], in_kz=None
) -> list[dict]:
    """Откуда пришли люди за период: по строке на источник, по журналу.

    «Человек» - адрес, а источником человека считается его первый приход
    за период: пришёл из Google, а назавтра из закладки - он в строке
    Google. «Заходов» - все приходы с этого источника, включая повторные.
    Переходы по страницам самого сайта приходом не считаются, роботы -
    тоже. Записи до 20.12.2026 без источника в таблицу не попадают.
    С `in_kz` считаются только казахстанские адреса.
    """
    country = _country_filter(conn, in_kz)
    entries = (
        "SELECT ip, source, created_at FROM visit_log"
        f" WHERE is_bot = 0 AND source NOT IN ({_NOT_ARRIVALS_SQL})"
        f" AND created_at >= ? AND created_at < ?{country}"
    )
    args = (*NOT_ARRIVALS, *bounds)
    people = {
        row["source"]: row["n"]
        for row in conn.execute(
            # У SQLite столбец рядом с MIN() берётся из той же строки, где
            # минимум, - то есть источник самого первого прихода.
            f"SELECT source, COUNT(*) AS n FROM ("
            f" SELECT ip, source, MIN(created_at) FROM ({entries}) GROUP BY ip"
            f") GROUP BY source",
            args,
        )
    }
    visits = {
        row["source"]: row["n"]
        for row in conn.execute(
            f"SELECT source, COUNT(*) AS n FROM ({entries}) GROUP BY source",
            args,
        )
    }
    return [
        {"source": source, "people": people.get(source, 0), "visits": n}
        for source, n in visits.items()
    ]


def traffic_campaigns(
    conn: sqlite3.Connection, bounds: tuple[str, str], in_kz=None
) -> list[dict]:
    """Приходы по ссылкам с метками: какая именно ссылка сработала."""
    country = _country_filter(conn, in_kz)
    rows = conn.execute(
        "SELECT utm_source, utm_medium, utm_campaign,"
        " COUNT(DISTINCT ip) AS people, COUNT(*) AS visits"
        " FROM visit_log"
        " WHERE is_bot = 0 AND utm_source != '' AND source != 'internal'"
        f" AND created_at >= ? AND created_at < ?{country}"
        " GROUP BY utm_source, utm_medium, utm_campaign",
        bounds,
    )
    return [dict(row) for row in rows]


def rollup_traffic(
    conn: sqlite3.Connection, today: str | None = None, in_kz=None
) -> int:
    """Записать итоги «Откуда пришли» по завершённым дням.

    Правила те же, что у rollup_card_views: сегодня не берём, уже
    записанные дни не трогаем, вызывать до чистки журнала. Возвращает,
    сколько строк добавлено.

    Числа по Казахстану требуют справочника мест (`in_kz`). Нет его - они
    остаются пустыми и досчитаются в следующий раз, пока день в журнале.
    """
    today = today or visit_day()
    sources_added = conn.execute(
        f"""
        INSERT INTO traffic_sources_daily (day, source, people, visits)
        WITH entries AS (
          SELECT substr(datetime(created_at, '+5 hours'), 1, 10) AS day,
                 ip, source, created_at
            FROM visit_log
           WHERE is_bot = 0 AND source NOT IN ({_NOT_ARRIVALS_SQL})
        ),
        arrivals AS (
          SELECT day, ip, source, MIN(created_at)
            FROM entries GROUP BY day, ip
        ),
        people AS (
          SELECT day, source, COUNT(*) AS n FROM arrivals GROUP BY day, source
        )
        SELECT e.day, e.source, COALESCE(MAX(p.n), 0), COUNT(*)
          FROM entries e
          LEFT JOIN people p ON p.day = e.day AND p.source = e.source
         WHERE e.day < ?
         GROUP BY e.day, e.source
        ON CONFLICT(day, source) DO NOTHING
        """,
        (*NOT_ARRIVALS, today),
    ).rowcount
    campaigns_added = conn.execute(
        """
        INSERT INTO traffic_campaigns_daily
               (day, utm_source, utm_medium, utm_campaign, people, visits)
        SELECT substr(datetime(created_at, '+5 hours'), 1, 10) AS day,
               utm_source, utm_medium, utm_campaign,
               COUNT(DISTINCT ip), COUNT(*)
          FROM visit_log
         WHERE is_bot = 0 AND utm_source != '' AND source != 'internal'
         GROUP BY day, utm_source, utm_medium, utm_campaign
        HAVING day < ?
        ON CONFLICT(day, utm_source, utm_medium, utm_campaign) DO NOTHING
        """,
        (today,),
    ).rowcount
    if in_kz is not None:
        _fill_traffic_kz(conn, date.fromisoformat(today), in_kz)
    return max(sources_added, 0) + max(campaigns_added, 0)


def _fill_traffic_kz(conn: sqlite3.Connection, today: date, in_kz) -> None:
    """Дописать числа по Казахстану в те дневные итоги, где их ещё нет."""
    oldest = (today - timedelta(days=VISIT_LOG_DAYS - 1)).isoformat()
    for table, keys, count in (
        ("traffic_sources_daily", ("source",), traffic_sources),
        ("traffic_campaigns_daily",
         ("utm_source", "utm_medium", "utm_campaign"), traffic_campaigns),
    ):
        days = conn.execute(
            f"SELECT DISTINCT day FROM {table}"
            " WHERE people_kz IS NULL AND day >= ?", (oldest,)
        ).fetchall()
        match = " AND ".join(f"{name} = ?" for name in keys)
        for (day,) in days:
            moment = date.fromisoformat(day)
            for row in count(conn, days_range(moment, moment), in_kz):
                conn.execute(
                    f"UPDATE {table} SET people_kz = ?, visits_kz = ?"
                    f" WHERE day = ? AND {match}",
                    (row["people"], row["visits"], day,
                     *(row[name] for name in keys)),
                )
            # Источник был, но из Казахстана с него никто не пришёл.
            conn.execute(
                f"UPDATE {table} SET people_kz = 0, visits_kz = 0"
                " WHERE day = ? AND people_kz IS NULL", (day,)
            )


def traffic_started(conn: sqlite3.Connection) -> date | None:
    """Первый день, за который известны источники. None - таких ещё нет."""
    row = conn.execute(
        "SELECT MIN(day) AS day FROM ("
        " SELECT MIN(day) AS day FROM traffic_sources_daily"
        " UNION ALL"
        " SELECT substr(datetime(MIN(created_at), '+5 hours'), 1, 10)"
        " FROM visit_log WHERE source != '')"
    ).fetchone()
    return date.fromisoformat(row["day"]) if row["day"] else None


def days_range(first: date, last: date) -> tuple[str, str]:
    """Границы для журнала: с полуночи `first` до конца суток `last`."""
    return visit_log_range(1, first)[0], visit_log_range(1, last)[1]


def traffic_report(
    conn: sqlite3.Connection, first: date, last: date, today: date, in_kz=None
) -> dict:
    """«Откуда пришли» за любые дни, с `first` по `last` включительно.

    Пока период помещается в журнал, считаем по журналу: там один человек
    за весь период считается один раз. Если период длиннее, складываем
    дневные итоги, и тогда человек, приходивший в разные дни, посчитан в
    каждом из них, - `by_days` говорит странице предупредить об этом.
    С `in_kz` считается только Казахстан.
    """
    started = traffic_started(conn)
    # До начала учёта данных нет - из-за пустых дней точный счёт не бросаем.
    begin = max(first, started) if started else first
    by_days = begin < today - timedelta(days=VISIT_LOG_DAYS - 1)
    if not by_days:
        source_rows = traffic_sources(conn, days_range(begin, last), in_kz)
        campaign_rows = traffic_campaigns(conn, days_range(begin, last), in_kz)
    else:
        span = (begin.isoformat(), last.isoformat())
        # Казахстанские числа пусты, только если справочника мест не было
        # весь месяц, пока день лежал в журнале. Тогда лучше общее число.
        numbers = "people, visits" if in_kz is None else (
            "COALESCE(people_kz, people) AS people,"
            " COALESCE(visits_kz, visits) AS visits"
        )
        source_rows = [
            dict(row) for row in conn.execute(
                f"SELECT source, {numbers} FROM traffic_sources_daily"
                " WHERE day >= ? AND day <= ?", span)
        ]
        campaign_rows = [
            dict(row) for row in conn.execute(
                f"SELECT utm_source, utm_medium, utm_campaign, {numbers}"
                " FROM traffic_campaigns_daily WHERE day >= ? AND day <= ?", span)
        ]
        # Итогов за сегодня ещё нет, а сразу после полуночи может не быть и
        # за вчера: дни после последнего записанного берём из журнала.
        row = conn.execute(
            "SELECT MAX(day) AS day FROM traffic_sources_daily"
        ).fetchone()
        fresh = begin
        if row["day"]:
            fresh = max(begin, date.fromisoformat(row["day"]) + timedelta(days=1))
        while fresh <= last:
            source_rows += traffic_sources(conn, days_range(fresh, fresh), in_kz)
            campaign_rows += traffic_campaigns(conn, days_range(fresh, fresh), in_kz)
            fresh += timedelta(days=1)
    return {
        "started": started,
        "first": begin,
        "by_days": by_days,
        # В дневных итогах есть и источники, с которых из Казахстана не
        # пришёл никто: строка с нулями ничего не говорит.
        "sources": _sum_traffic(source_rows, ("source",)),
        "campaigns": _sum_traffic(
            campaign_rows, ("utm_source", "utm_medium", "utm_campaign")
        ),
    }


def _sum_traffic(rows: list[dict], keys: tuple[str, ...]) -> list[dict]:
    """Сложить строки с одинаковым ключом, самые людные сверху."""
    totals: dict[tuple, dict] = {}
    for row in rows:
        key = tuple(row[name] for name in keys)
        total = totals.setdefault(
            key, {**dict(zip(keys, key)), "people": 0, "visits": 0}
        )
        total["people"] += row["people"]
        total["visits"] += row["visits"]
    return sorted(
        (row for row in totals.values() if row["visits"]),
        key=lambda row: (-row["people"], -row["visits"],
                         *(row[name] for name in keys)),
    )


def cleanup_visit_log(conn: sqlite3.Connection) -> int:
    """Удалить записи старше срока хранения. Возвращает сколько удалено."""
    limit = (
        datetime.now(timezone.utc) - timedelta(days=VISIT_LOG_DAYS)
    ).isoformat(timespec="seconds")
    cursor = conn.execute("DELETE FROM visit_log WHERE created_at < ?", (limit,))
    return cursor.rowcount or 0


def visit_log_since(days: int) -> str:
    """Начало периода: «сегодня» - это с полуночи по времени Казахстана,
    «7 дней» и «30 дней» - столько полных суток назад."""
    now = datetime.now(KZ_TIME)
    if days <= 1:
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    else:
        start = (now - timedelta(days=days - 1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
    return start.astimezone(timezone.utc).isoformat(timespec="seconds")


def visit_log_range(days: int, day: date | None = None) -> tuple[str, str]:
    """Границы выборки журнала: (с какого момента, до какого момента).

    Если задан `day`, берутся ровно одни сутки этой даты по времени
    Казахстана - с полуночи до полуночи. Иначе - период «сегодня / 7 / 30
    дней» до текущего момента с запасом вперёд.
    """
    if day is not None:
        start = datetime(day.year, day.month, day.day, tzinfo=KZ_TIME)
        end = start + timedelta(days=1)
        return (
            start.astimezone(timezone.utc).isoformat(timespec="seconds"),
            end.astimezone(timezone.utc).isoformat(timespec="seconds"),
        )
    # Верхняя граница с запасом: всё, что записано к этой секунде, попадает.
    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(
        timespec="seconds"
    )
    return visit_log_since(days), future


def visitors(
    conn: sqlite3.Connection,
    days: int,
    day: date | None = None,
    with_bots: bool = False,
) -> list[sqlite3.Row]:
    """Уникальные посетители за период: по строке на адрес.

    Визит и просмотр - разные вещи. Просмотр - одно открытие страницы.
    Визит - непрерывный заход: если между открытиями прошло больше
    VISIT_GAP_MINUTES, считаем, что человек пришёл заново.

    По умолчанию роботов в выборке нет. `with_bots=True` возвращает их
    тоже, со столбцом `is_bot`: администратору нужно иногда посмотреть,
    кого именно отсеяли, - отсев без возможности проверить его глазами
    доверия не вызывает.
    """
    bots_filter = "" if with_bots else " AND is_bot = 0"
    return conn.execute(
        """
        WITH steps AS (
          SELECT ip, created_at, device, is_bot,
                 LAG(created_at) OVER (PARTITION BY ip ORDER BY created_at) AS prev
            FROM visit_log
           WHERE created_at >= ? AND created_at < ?"""
        + bots_filter
        + """
        )
        SELECT ip,
               COUNT(*) AS views,
               MIN(created_at) AS first_seen,
               MAX(created_at) AS last_seen,
               MAX(is_bot) AS is_bot,
               SUM(CASE WHEN prev IS NULL
                          OR (julianday(created_at) - julianday(prev)) * 1440 > ?
                        THEN 1 ELSE 0 END) AS visits,
               GROUP_CONCAT(DISTINCT device) AS devices
          FROM steps
         GROUP BY ip
         ORDER BY last_seen DESC
        """,
        (*visit_log_range(days, day), VISIT_GAP_MINUTES),
    ).fetchall()


def visitor_ips(
    conn: sqlite3.Connection, days: int, day: date | None = None
) -> list[str]:
    """Адреса людей за период, без роботов."""
    rows = conn.execute(
        "SELECT DISTINCT ip FROM visit_log"
        " WHERE created_at >= ? AND created_at < ? AND is_bot = 0",
        visit_log_range(days, day),
    )
    return [row["ip"] for row in rows]


def bots_count(
    conn: sqlite3.Connection, days: int, day: date | None = None
) -> int:
    """Сколько адресов за период помечено роботами.

    Нужен один счёт на странице: показать, что отсев работает и сколько
    именно заходов он убрал из таблицы.
    """
    row = conn.execute(
        "SELECT COUNT(DISTINCT ip) AS n FROM visit_log"
        " WHERE created_at >= ? AND created_at < ? AND is_bot != 0",
        visit_log_range(days, day),
    ).fetchone()
    return int(row["n"])


def visitor_pages(
    conn: sqlite3.Connection,
    ip: str,
    days: int,
    limit: int = 300,
    day: date | None = None,
    with_bots: bool = False,
) -> list[sqlite3.Row]:
    """Что смотрел один посетитель: страницы по времени, новые сверху.

    `with_bots=True` показывает и записи, помеченные роботами: иначе на
    странице робота было бы пусто, и непонятно, за что его отсеяли.
    """
    bots_filter = "" if with_bots else " AND is_bot = 0"
    return conn.execute(
        "SELECT created_at, path, device, user_agent, is_bot FROM visit_log"
        " WHERE ip = ? AND created_at >= ? AND created_at < ?"
        + bots_filter
        + " ORDER BY created_at DESC LIMIT ?",
        (ip, *visit_log_range(days, day), limit),
    ).fetchall()


def visit_ips_near(
    conn: sqlite3.Connection, path: str, moment: str, seconds: int = 20
) -> list[str]:
    """Настоящие адреса из журнала посещений рядом по времени.

    У отзыва хранится только отпечаток адреса. Но сразу после отправки
    формы браузер открывает ту же страницу заново, и этот заход попадает
    в журнал посещений уже с настоящим адресом. По совпадению времени
    адрес автора и находится - пока запись в журнале жива, то есть
    VISIT_LOG_DAYS дней.

    Это сопоставление, а не запись: в ту же секунду ту же страницу мог
    открыть кто-то другой. Поэтому возвращаются все подходящие адреса,
    а не один, и на странице это названо совпадением по времени.
    """
    try:
        at = datetime.fromisoformat(moment)
    except (TypeError, ValueError):
        return []
    window = timedelta(seconds=seconds)
    rows = conn.execute(
        "SELECT DISTINCT ip FROM visit_log WHERE path = ? AND is_bot = 0"
        " AND created_at >= ? AND created_at <= ?",
        (
            path,
            (at - window).isoformat(timespec="seconds"),
            (at + window).isoformat(timespec="seconds"),
        ),
    ).fetchall()
    return [row["ip"] for row in rows]


# --- Переходы по кнопкам связи ----------------------------------------------

# Откуда нажали. Со страницы места занятий - 'card', прямо из списка
# каталога - 'list'. Различие нужно, чтобы доля переходов к открытиям
# карточки была объяснима: часть людей пишет, не открыв карточку вовсе.
CLICK_SOURCES = ("card", "list")

# Обход каталога: столько разных карточек с одного адреса за столько секунд
# человек не открывает, это программа.
SWEEP_CARDS = 12
SWEEP_SECONDS = 60


def kz_count_from(conn: sqlite3.Connection) -> str:
    """День по Казахстану, с которого счёт идёт без других стран. Пусто -
    ни одной новой записи ещё нет."""
    row = conn.execute(
        "SELECT substr(datetime(MIN(at), '+5 hours'), 1, 10) AS day FROM ("
        " SELECT MIN(created_at) AS at FROM contact_clicks WHERE is_kz IS NOT NULL"
        " UNION ALL"
        " SELECT MIN(created_at) FROM visit_log WHERE is_kz IS NOT NULL)"
    ).fetchone()
    return row["day"] or ""


def card_sweep(conn: sqlite3.Connection, ip: str) -> bool:
    """Обходит ли этот адрес карточки подряд прямо сейчас.

    Уже помеченные роботом записи тоже в счёте: иначе пометка сбрасывала бы
    обход на ноль, и следующие карточки снова сошли бы за людей.
    """
    row = conn.execute(
        "SELECT COUNT(DISTINCT REPLACE(path, '/kk/', '/')) AS n FROM visit_log"
        " WHERE ip = ? AND created_at >= ?"
        " AND (path LIKE '/providers/%' OR path LIKE '/kk/providers/%')",
        (ip[:64], _sweep_since()),
    ).fetchone()
    return row["n"] >= SWEEP_CARDS


def mark_card_sweep(conn: sqlite3.Connection, ip: str) -> int:
    """Пометить роботом записи обхода. Возвращает, сколько помечено.

    Берутся только записи этого адреса за последнюю минуту, раньше они
    успели лечь в журнал как открытия человека.
    Записи до 26.12.2026 (страны нет) не трогаем: прежний счёт не меняется.
    """
    if not card_sweep(conn, ip):
        return 0
    return conn.execute(
        "UPDATE visit_log SET is_bot = 1"
        " WHERE ip = ? AND created_at >= ? AND is_bot = 0"
        " AND is_kz IS NOT NULL",
        (ip[:64], _sweep_since()),
    ).rowcount


# Обход через много адресов. 30.12.2026 программа открыла почти все карточки,
# меняя адрес каждые одну-три страницы: отдельно каждый адрес выглядел обычным
# человеком. Вместе их выдаёт одно: за десять минут пришло много новых
# посетителей без источника, и почти каждый начал со своей карточки. Когда
# одну ссылку переслали в чат, карточка у всех одна, и это не обход.
WAVE = 2  # значение is_bot: так эту пометку можно снять отдельно от прочих
WAVE_VISITORS = 15
WAVE_SECONDS = 600
WAVE_CARDS_SHARE = 0.6
# Насколько назад смотреть при каждом открытии карточки.
WAVE_LOOKBACK_SECONDS = 45 * 60
_CARD_PATH = re.compile(r"^(?:/kk)?/providers/(\d+)$")


def find_wave(conn: sqlite3.Connection, start: str, end: str) -> list[dict]:
    """Посетители обхода за срок: список {ids, cards, first, last}.

    Посетитель здесь - адрес вместе с подписью браузера: за одним адресом
    мобильного оператора сидят и люди, их записи трогать нельзя.
    """
    visitors: dict[tuple, dict] = {}
    for row in conn.execute(
        "SELECT id, ip, user_agent, created_at, path, source FROM visit_log"
        " WHERE created_at >= ? AND created_at < ? AND is_kz = 1"
        " AND is_bot IN (0, ?) ORDER BY created_at, id",
        (start, end, WAVE),
    ):
        card = _CARD_PATH.match(row["path"])
        one = visitors.setdefault((row["ip"], row["user_agent"]), {
            "ids": [], "cards": [], "entry": card.group(1) if card else "",
            "direct": True, "first": row["created_at"],
        })
        one["ids"].append(row["id"])
        one["last"] = row["created_at"]
        if card:
            one["cards"].append((int(card.group(1)), row["created_at"]))
        if row["source"] not in ("direct", *NOT_ARRIVALS):
            one["direct"] = False
    fresh = [one for one in visitors.values() if one["entry"] and one["direct"]]
    times = [datetime.fromisoformat(one["first"]) for one in fresh]
    found: set[int] = set()
    left = 0
    for right in range(len(fresh)):
        while (times[right] - times[left]).total_seconds() > WAVE_SECONDS:
            left += 1
        size = right - left + 1
        if size < WAVE_VISITORS:
            continue
        entries = {fresh[i]["entry"] for i in range(left, right + 1)}
        if len(entries) >= size * WAVE_CARDS_SHARE:
            found.update(range(left, right + 1))
    return [fresh[i] for i in sorted(found)]


def _mark_wave(conn: sqlite3.Connection, start: str, end: str) -> list[dict]:
    """Пометить записи обхода и вычесть их из счётчика по дням."""
    wave = find_wave(conn, start, end)
    for one in wave:
        marks = ", ".join("?" for _ in one["ids"])
        for row in conn.execute(
            f"SELECT id, created_at FROM visit_log WHERE id IN ({marks})"
            " AND is_bot = 0", one["ids"],
        ).fetchall():
            conn.execute("UPDATE visit_log SET is_bot = ? WHERE id = ?", (WAVE, row["id"]))
            _shift_day(conn, row["created_at"], -1)
    return wave


def _shift_day(conn: sqlite3.Connection, moment: str, step: int) -> None:
    conn.execute(
        "UPDATE visit_days SET views = MAX(0, views + ?) WHERE day = ?",
        (step, visit_day(datetime.fromisoformat(moment))),
    )


def mark_wave_now(conn: sqlite3.Connection) -> None:
    """Проверить последние минуты. Зовётся при каждом открытии карточки."""
    now = datetime.now(timezone.utc)
    since = now - timedelta(seconds=WAVE_LOOKBACK_SECONDS)
    _mark_wave(
        conn, since.isoformat(timespec="seconds"),
        (now + timedelta(seconds=5)).isoformat(timespec="seconds"),
    )


def wave_summary(conn: sqlite3.Connection, day: date) -> dict:
    """Обход за день для страницы «Посетители»: сколько ещё в счёте и сколько
    уже убрано."""
    bounds = visit_log_range(1, day)
    row = conn.execute(
        "SELECT COUNT(DISTINCT ip) AS n FROM visit_log"
        " WHERE created_at >= ? AND created_at < ? AND is_bot = ?",
        (*bounds, WAVE),
    ).fetchone()
    ids = [i for one in find_wave(conn, *bounds) for i in one["ids"]]
    marks = ", ".join("?" for _ in ids)
    counted = conn.execute(
        f"SELECT COUNT(DISTINCT ip) AS n FROM visit_log WHERE id IN ({marks})"
        " AND is_bot = 0", ids,
    ).fetchone()
    return {"counted": int(counted["n"]), "hidden": int(row["n"])}


def hide_wave(conn: sqlite3.Connection, day: date) -> None:
    """Убрать обход за день из счёта: и открытия, и нажатия «Связаться».

    У нажатия нет адреса, поэтому судим по карточке: если за полчаса до него
    её открывал кто-то не из обхода, нажатие остаётся человеку.
    """
    bounds = visit_log_range(1, day)
    wave = _mark_wave(conn, *bounds)
    if not wave:
        return
    begin = datetime.fromisoformat(min(one["first"] for one in wave))
    finish = datetime.fromisoformat(max(one["last"] for one in wave)) + timedelta(minutes=2)
    human: dict[int, list[datetime]] = {}
    for row in conn.execute(
        "SELECT path, created_at FROM visit_log"
        " WHERE created_at >= ? AND created_at < ? AND is_bot = 0",
        bounds,
    ):
        if card := _CARD_PATH.match(row["path"]):
            human.setdefault(int(card.group(1)), []).append(
                datetime.fromisoformat(row["created_at"])
            )
    for row in conn.execute(
        "SELECT id, provider_id, created_at FROM contact_clicks"
        " WHERE created_at >= ? AND created_at <= ? AND is_bot = 0",
        (begin.isoformat(timespec="seconds"), finish.isoformat(timespec="seconds")),
    ).fetchall():
        at = datetime.fromisoformat(row["created_at"])
        if not any(
            timedelta(0) <= at - seen <= timedelta(minutes=30)
            for seen in human.get(row["provider_id"], ())
        ):
            conn.execute(
                "UPDATE contact_clicks SET is_bot = ? WHERE id = ?", (WAVE, row["id"])
            )


def restore_wave(conn: sqlite3.Connection, day: date) -> None:
    """Вернуть обход за день в счёт: снять то, что поставил hide_wave."""
    bounds = visit_log_range(1, day)
    for row in conn.execute(
        "SELECT created_at FROM visit_log"
        " WHERE created_at >= ? AND created_at < ? AND is_bot = ?",
        (*bounds, WAVE),
    ).fetchall():
        _shift_day(conn, row["created_at"], 1)
    for table in ("visit_log", "contact_clicks"):
        conn.execute(
            f"UPDATE {table} SET is_bot = 0"
            " WHERE created_at >= ? AND created_at < ? AND is_bot = ?",
            (*bounds, WAVE),
        )


def reroll_day(conn: sqlite3.Connection, day: date, in_kz=None) -> None:
    """Пересчитать дневные своды за день, у которого поменялись пометки."""
    for table in ("card_views_daily", "traffic_sources_daily", "traffic_campaigns_daily"):
        conn.execute(f"DELETE FROM {table} WHERE day = ?", (day.isoformat(),))
    rollup_card_views(conn)
    rollup_traffic(conn, in_kz=in_kz)


def known_visitor(conn: sqlite3.Connection, ip: str) -> bool:
    """Знаком ли сайту этот адрес: пришёл из соцсети, поиска или по нашей
    ссылке либо бывал здесь больше часа назад."""
    marks = ", ".join("?" for _ in NOT_ARRIVALS)
    hour_ago = datetime.now(timezone.utc) - timedelta(hours=1)
    return conn.execute(
        "SELECT 1 FROM visit_log WHERE ip = ? AND is_bot = 0 AND ("
        f" created_at < ? OR source NOT IN ('direct', {marks})) LIMIT 1",
        (ip[:64], hour_ago.isoformat(timespec="seconds"), *NOT_ARRIVALS),
    ).fetchone() is not None


def _sweep_since() -> str:
    return (
        datetime.now(timezone.utc) - timedelta(seconds=SWEEP_SECONDS)
    ).isoformat(timespec="seconds")


def record_contact_click(
    conn: sqlite3.Connection,
    provider_id: int,
    kind: str,
    source: str = "card",
    is_bot: bool = False,
    is_kz: bool = True,
) -> None:
    """Отметить переход по кнопке связи.

    Персональных данных не пишем совсем: ни адреса, ни подписи браузера -
    только время, место занятий, вид кнопки, откуда нажали и из Казахстана
    ли. Нажатия из других стран записываются, но в счёт не идут.
    """
    conn.execute(
        "INSERT INTO contact_clicks"
        " (provider_id, kind, source, created_at, is_bot, is_kz)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            provider_id,
            kind,
            source if source in CLICK_SOURCES else "card",
            now_iso(),
            int(is_bot),
            int(is_kz),
        ),
    )


AD_PLACES = ("strip", "card", "list")


def record_ad_click(
    conn: sqlite3.Connection, ad: str, place: str = "strip", is_bot: bool = False
) -> None:
    """Отметить нажатие на рекламный баннер.

    Как и у переходов к местам занятий, персональных данных нет: только
    время, баннер и положение, в котором он стоял.
    """
    conn.execute(
        "INSERT INTO ad_clicks (ad, place, created_at, is_bot) VALUES (?, ?, ?, ?)",
        (ad, place if place in AD_PLACES else "strip", now_iso(), int(is_bot)),
    )


def ad_clicks_summary(conn: sqlite3.Connection, ad: str) -> dict:
    """Нажатия на баннер: за сегодня, 7 и 30 дней, всего, и по положениям
    за 30 дней. Роботы не считаются. `since` - день первого нажатия.

    С 06.12.2026 её снова зовёт страница «Оплаты» - для баннера Home Tutors.
    """
    def count(days: int | None, place: str | None = None) -> int:
        sql = "SELECT COUNT(*) AS n FROM ad_clicks WHERE ad = ? AND is_bot = 0"
        args: list = [ad]
        if days is not None:
            sql += " AND created_at >= ?"
            args.append(visit_log_since(days))
        if place is not None:
            sql += " AND place = ?"
            args.append(place)
        return int(conn.execute(sql, args).fetchone()["n"])

    first = conn.execute(
        "SELECT MIN(created_at) AS t FROM ad_clicks WHERE ad = ? AND is_bot = 0",
        (ad,),
    ).fetchone()
    return {
        "today": count(1),
        "week": count(7),
        "month": count(30),
        "total": count(None),
        "month_strip": count(30, "strip"),
        "month_card": count(30, "card"),
        "month_list": count(30, "list"),
        "since": (first["t"] or "") if first else "",
    }


# --- Размещение баннеров ----------------------------------------------------
#
# Сколько баннер стоит и до какого дня. Правила срока - в app/ads.py,
# сама строка заводится при первом запуске (database.ensure_ad_placement).


def ad_placement(conn: sqlite3.Connection, ad: str) -> sqlite3.Row | None:
    """Размещение баннера: даты и отметка «предупредил». Нет строки - None."""
    return conn.execute(
        "SELECT * FROM ad_placements WHERE ad = ?", (ad,)
    ).fetchone()


def ad_placed_until(conn: sqlite3.Connection, ad: str) -> str:
    """По какой день баннер оплачен. Пусто - срока нет, показывать нечего."""
    row = conn.execute(
        "SELECT until FROM ad_placements WHERE ad = ?", (ad,)
    ).fetchone()
    return (row["until"] or "") if row else ""


def set_ad_placement(
    conn: sqlite3.Connection, ad: str, placed_on: str, until: str
) -> None:
    """Поставить баннеру даты размещения.

    Отметка «предупредил» снимается: срок стал другим, и напоминание о
    нём ещё не отправляли. Иначе продление молча прятало бы напоминание.
    """
    existing = ad_placement(conn, ad)
    if existing is None:
        conn.execute(
            "INSERT INTO ad_placements (ad, placed_on, until, created_at)"
            " VALUES (?, ?, ?, ?)",
            (ad, placed_on, until, now_iso()),
        )
        return
    conn.execute(
        "UPDATE ad_placements SET placed_on = ?, until = ?,"
        " notified_for = '', notified_at = '' WHERE ad = ?",
        (placed_on, until, ad),
    )


def mark_ad_notified(conn: sqlite3.Connection, ad: str) -> None:
    """Отметить, что о нынешнем сроке рекламодателю уже написали."""
    conn.execute(
        "UPDATE ad_placements SET notified_for = until, notified_at = ?"
        " WHERE ad = ?",
        (now_iso(), ad),
    )


def clear_ad_notified(conn: sqlite3.Connection, ad: str) -> None:
    """Снять отметку «предупредил» - если нажали зря."""
    conn.execute(
        "UPDATE ad_placements SET notified_for = '', notified_at = ''"
        " WHERE ad = ?",
        (ad,),
    )


def contact_clicks_by_provider(
    conn: sqlite3.Connection, days: int | None
) -> list[sqlite3.Row]:
    """Переходы за период, по строке на каждое место занятий.

    В выборку попадают и те, к кому не перешли ни разу: нулевая строка -
    такой же ответ, как и большая. Роботы и другие страны не считаются;
    записи до 26.12.2026, где страны нет, остаются в счёте как были.

    Рядом с числами идёт срок продвижения и сколько раз за него платили:
    по ним страница отбирает тех, кто покупал платное место. Отбор
    делается по карточке, а не по самому переходу - переход не знает, в
    блоке его сделали или в обычном списке.

    `days = None` - за всё время. Порог тогда пустая строка: любая дата
    больше неё, и условие пропускает все записи. Так запрос остаётся
    одним на оба случая.
    """
    return conn.execute(
        """
        SELECT p.id, p.name, p.city, p.is_test, p.promo_until,
               (SELECT COUNT(*) FROM promo_payments pay
                  WHERE pay.provider_id = p.id) AS promo_payments,
               SUM(CASE WHEN c.kind = 'phone' THEN 1 ELSE 0 END) AS phone,
               SUM(CASE WHEN c.kind = 'whatsapp' THEN 1 ELSE 0 END) AS whatsapp,
               SUM(CASE WHEN c.kind = 'website' THEN 1 ELSE 0 END) AS website,
               SUM(CASE WHEN c.kind = 'instagram' THEN 1 ELSE 0 END) AS instagram,
               SUM(CASE WHEN c.source = 'list' THEN 1 ELSE 0 END) AS from_list,
               COUNT(c.id) AS total,
               (SELECT COUNT(*) FROM contact_clicks a
                  WHERE a.provider_id = p.id AND a.is_bot = 0
                    AND COALESCE(a.is_kz, 1) = 1) AS all_time
          FROM providers p
          LEFT JOIN contact_clicks c
                 ON c.provider_id = p.id AND c.is_bot = 0
                AND COALESCE(c.is_kz, 1) = 1 AND c.created_at >= ?
         GROUP BY p.id
         ORDER BY total DESC, p.name
        """,
        ("" if days is None else visit_log_since(days),),
    ).fetchall()


def provider_start_days(conn: sqlite3.Connection) -> dict[int, str]:
    """День появления каждой карточки, «ГГГГ-ММ-ДД».

    Нужен сравнению на странице оплат: карточка, заведённая вчера, не
    могла набрать столько же, сколько висящая месяц, и делить её числа
    надо на её собственный возраст.
    """
    rows = conn.execute(
        "SELECT id, substr(created_at, 1, 10) AS day FROM providers"
    ).fetchall()
    return {int(row["id"]): (row["day"] or "") for row in rows}


def contact_clicks_counts(conn: sqlite3.Connection, days: int) -> dict[int, int]:
    """Сколько раз за последние дни нажали кнопку связи у каждой карточки."""
    rows = conn.execute(
        "SELECT provider_id, COUNT(*) AS n FROM contact_clicks"
        " WHERE is_bot = 0 AND COALESCE(is_kz, 1) = 1"
        " AND created_at >= ? GROUP BY provider_id",
        (visit_log_since(days),),
    ).fetchall()
    return {int(row["provider_id"]): int(row["n"]) for row in rows}


def provider_card_views(conn: sqlite3.Connection, days: int) -> dict[int, int]:
    """Сколько раз открывали карточку каждого места занятий.

    Считается по журналу посещений, а он живёт VISIT_LOG_DAYS дней - за
    больший срок открытий просто не знаем. Казахская версия страницы идёт
    в тот же счёт: это одна карточка, а не две. Открытия из других стран не
    считаются, а записи до 26.12.2026, где страны нет, считаются как раньше.
    """
    rows = conn.execute(
        """
        SELECT CAST(
                 REPLACE(REPLACE(path, '/kk/providers/', ''), '/providers/', '')
                 AS INTEGER
               ) AS provider_id,
               COUNT(*) AS views
          FROM visit_log
         WHERE is_bot = 0 AND COALESCE(is_kz, 1) = 1 AND created_at >= ?
           AND (path LIKE '/providers/%' OR path LIKE '/kk/providers/%')
         GROUP BY provider_id
        """,
        (visit_log_since(days),),
    ).fetchall()
    return {int(row["provider_id"]): int(row["views"]) for row in rows if row["provider_id"]}


# --- Свод открытий карточек по дням -----------------------------------------
#
# Журнал посещений живёт VISIT_LOG_DAYS дней: в нём настоящие адреса, и
# держать их дольше нельзя. А «сколько раз открыли карточку» - это просто
# число, и хранить его можно сколько угодно. Поэтому завершённые дни раз в
# сутки сворачиваются в card_views_daily, и страница «Переходы» показывает
# открытия и долю за любой срок, а не только за последний месяц.


def period_first_day(days: int) -> str:
    """Первый день периода по времени Казахстана, «ГГГГ-ММ-ДД».

    Отсчёт тот же, что у visit_log_since: «7 дней» - это сегодня и шесть
    предыдущих суток. Брать первые десять знаков у самой visit_log_since
    нельзя: там время по Гринвичу, а полночь в Казахстане приходится ещё
    на вчерашний гринвичский день - период вышел бы на сутки длиннее.
    """
    now = datetime.now(KZ_TIME)
    start = now if days <= 1 else now - timedelta(days=days - 1)
    return start.strftime("%Y-%m-%d")


def rollup_card_views(conn: sqlite3.Connection, today: str | None = None) -> int:
    """Досчитать свод открытий по завершённым дням. Сколько строк добавлено.

    Сегодняшний день не берём: он ещё идёт, и число к вечеру поменяется.
    Дни, которые в своде уже есть, не трогаем - поэтому запуск дважды
    подряд ничего не удваивает и не портит.

    Сдвиг «+5 часов» - это пояс Казахстана (KZ_TIME): в журнале время по
    Гринвичу, а день считается по местному, иначе вечерние открытия
    уезжали бы в предыдущие сутки.

    Карточки, которых уже нет, пропускаем: иначе запись упёрлась бы во
    внешний ключ и свод не досчитался бы целиком.
    """
    cursor = conn.execute(
        """
        INSERT INTO card_views_daily (day, provider_id, views)
        SELECT substr(datetime(v.created_at, '+5 hours'), 1, 10) AS day,
               CAST(REPLACE(REPLACE(v.path, '/kk/providers/', ''),
                            '/providers/', '') AS INTEGER) AS provider_id,
               COUNT(*) AS views
          FROM visit_log v
         WHERE v.is_bot = 0 AND COALESCE(v.is_kz, 1) = 1
           AND (v.path LIKE '/providers/%' OR v.path LIKE '/kk/providers/%')
         GROUP BY day, provider_id
        HAVING day < ?
           AND provider_id IN (SELECT id FROM providers)
        ON CONFLICT(day, provider_id) DO NOTHING
        """,
        (today or visit_day(),),
    )
    return cursor.rowcount or 0


def card_views_first_day(conn: sqlite3.Connection) -> str:
    """Первый день, за который есть свод. Пусто - свода ещё нет.

    Нужен подписи под таблицей: за более ранние дни открытий не знает
    никто, и без этой даты числа выглядели бы заниженными без объяснения.
    """
    row = conn.execute("SELECT MIN(day) AS day FROM card_views_daily").fetchone()
    return (row["day"] or "") if row else ""


def card_views_rolled(conn: sqlite3.Connection, days: int | None) -> dict[int, int]:
    """Открытия карточек за период: свод по дням плюс сегодняшний день.

    Свод знает только завершённые дни, поэтому сегодня досчитывается по
    журналу посещений - за сегодня он есть всегда. `days = None` - за всё
    время, сколько есть в своде.
    """
    sql = "SELECT provider_id, SUM(views) AS views FROM card_views_daily WHERE day < ?"
    args: list = [visit_day()]
    if days is not None:
        sql += " AND day >= ?"
        args.append(period_first_day(days))
    sql += " GROUP BY provider_id"
    totals = {
        int(row["provider_id"]): int(row["views"] or 0)
        for row in conn.execute(sql, args)
    }
    for provider_id, views in provider_card_views(conn, 1).items():
        totals[provider_id] = totals.get(provider_id, 0) + views
    return totals


def record_promo_views(conn: sqlite3.Connection, provider_ids, day: str) -> None:
    """Отметить, что эти карточки показались в блоке продвижения.

    По строке на день и место занятий: при повторном показе прибавляется
    единица, новая строка не заводится.
    """
    conn.executemany(
        "INSERT INTO promo_views (day, provider_id, views) VALUES (?, ?, 1)"
        " ON CONFLICT(day, provider_id) DO UPDATE SET views = views + 1",
        [(day, int(pid)) for pid in provider_ids],
    )


def promo_views_by_provider(conn: sqlite3.Connection, days: int) -> dict[int, int]:
    """Сколько раз каждая карточка показалась в блоке за последние дни."""
    rows = conn.execute(
        "SELECT provider_id, SUM(views) AS views FROM promo_views"
        " WHERE day >= ? GROUP BY provider_id",
        (visit_log_since(days)[:10],),
    ).fetchall()
    return {int(row["provider_id"]): int(row["views"] or 0) for row in rows}


def promo_views_first_day(conn: sqlite3.Connection) -> str:
    """Первый день, за который есть показы. Пусто - показов ещё не было.

    Нужен подписи под таблицей: показы считаются не с начала работы сайта,
    а с того дня, когда счётчик появился, и без этой даты числа выглядят
    заниженными.
    """
    row = conn.execute("SELECT MIN(day) AS day FROM promo_views").fetchone()
    return (row["day"] or "") if row else ""


def contact_clicks_total(conn: sqlite3.Connection, days: int | None = None) -> int:
    """Все переходы: за период или за всё время, если период не задан."""
    if days is None:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM contact_clicks"
            " WHERE is_bot = 0 AND COALESCE(is_kz, 1) = 1"
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM contact_clicks"
            " WHERE is_bot = 0 AND COALESCE(is_kz, 1) = 1"
            " AND created_at >= ?",
            (visit_log_since(days),),
        ).fetchone()
    return int(row["n"])


# --- Оплаты продвижения -----------------------------------------------------
#
# Правила сроков и напоминаний - в app/payments.py. Здесь только чтение и
# запись: какие строки взять из базы и куда положить новую оплату.

PROMO_PAYMENT_FIELDS = (
    "provider_id",
    "provider_name",
    "plan",
    "months",
    "amount",
    "paid_on",
    "period_from",
    "period_until",
    "note",
)


def create_promo_payment(conn: sqlite3.Connection, data: dict) -> int:
    """Записать полученную оплату. Срок в карточке ставит вызывающий код."""
    columns = ", ".join(PROMO_PAYMENT_FIELDS)
    marks = ", ".join("?" for _ in PROMO_PAYMENT_FIELDS)
    cursor = conn.execute(
        f"INSERT INTO promo_payments ({columns}, created_at) VALUES ({marks}, ?)",
        tuple(data[name] for name in PROMO_PAYMENT_FIELDS) + (now_iso(),),
    )
    return int(cursor.lastrowid)


def get_promo_payment(conn: sqlite3.Connection, payment_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM promo_payments WHERE id = ?", (payment_id,)
    ).fetchone()


def delete_promo_payment(conn: sqlite3.Connection, payment_id: int) -> None:
    """Убрать ошибочно записанную оплату. Срок в карточке не трогается:
    откатить его вслепую нельзя - его могли поправить и руками."""
    conn.execute("DELETE FROM promo_payments WHERE id = ?", (payment_id,))


def list_promo_payments(conn: sqlite3.Connection, limit: int = 500) -> list[sqlite3.Row]:
    """Журнал оплат, свежие сверху. Название берётся из карточки, а если
    карточку удалили - из записи, сделанной в день оплаты."""
    return conn.execute(
        """
        SELECT pay.*,
               COALESCE(p.name, pay.provider_name) AS name,
               p.city AS city,
               COALESCE(p.is_test, 0) AS is_test,
               p.id IS NULL AS is_gone
          FROM promo_payments pay
          LEFT JOIN providers p ON p.id = pay.provider_id
         ORDER BY pay.paid_on DESC, pay.id DESC
         LIMIT ?
        """,
        (limit,),
    ).fetchall()


def promo_money(conn: sqlite3.Connection, month_prefix: str) -> dict:
    """Сколько получено всего и за месяц. Месяц - начало даты, «ГГГГ-ММ»."""
    row = conn.execute(
        """
        SELECT COALESCE(SUM(amount), 0) AS total,
               COALESCE(SUM(CASE WHEN paid_on LIKE ? || '-%' THEN amount END), 0)
                 AS month,
               COUNT(*) AS payments
          FROM promo_payments
        """,
        (month_prefix,),
    ).fetchone()
    return {
        "total": int(row["total"]),
        "month": int(row["month"]),
        "payments": int(row["payments"]),
    }


def promo_providers(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Места занятий, у которых есть срок продвижения или хоть одна оплата.

    К каждому - сколько раз платили, сколько всего и когда в последний раз.
    Те, у кого срок поставлен руками без записанной оплаты, тоже здесь:
    иначе подаренный месяц выпал бы из виду, и о нём забыли бы напомнить.
    """
    return conn.execute(
        """
        SELECT p.id, p.name, p.city, p.is_test, p.phone, p.whatsapp,
               p.promo_until, p.promo_notified_for, p.promo_notified_at,
               p.promo_replied_for, p.promo_replied_at,
               COUNT(pay.id) AS payments,
               COALESCE(SUM(pay.amount), 0) AS paid_total,
               MAX(pay.paid_on) AS last_paid_on
          FROM providers p
          LEFT JOIN promo_payments pay ON pay.provider_id = p.id
         WHERE TRIM(p.promo_until) <> '' OR pay.id IS NOT NULL
         GROUP BY p.id
         ORDER BY p.promo_until, p.name
        """
    ).fetchall()


def provider_choices(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Короткий список мест для выбора в форме оплаты: имя, город, срок."""
    return conn.execute(
        "SELECT id, name, city, is_test, promo_until FROM providers"
        " ORDER BY is_test, lower_ru(name)"
    ).fetchall()


def set_promo_until(conn: sqlite3.Connection, provider_id: int, until: str) -> None:
    conn.execute(
        "UPDATE providers SET promo_until = ? WHERE id = ?", (until, provider_id)
    )


def mark_promo_started(conn: sqlite3.Connection, provider_id: int) -> None:
    """Отметить, что у карточки только что началось продвижение."""
    conn.execute(
        "UPDATE providers SET promo_started_at = ? WHERE id = ?",
        (now_iso(), provider_id),
    )


def mark_promo_notified(conn: sqlite3.Connection, provider_id: int) -> None:
    """Отметить, что о нынешнем сроке предупредили. Запоминается сам срок:
    после продления отметка перестаёт совпадать и напоминание вернётся."""
    conn.execute(
        "UPDATE providers SET promo_notified_for = promo_until,"
        " promo_notified_at = ? WHERE id = ?",
        (now_iso(), provider_id),
    )


def clear_promo_notified(conn: sqlite3.Connection, provider_id: int) -> None:
    """Снять отметку, если нажали по ошибке."""
    conn.execute(
        "UPDATE providers SET promo_notified_for = '', promo_notified_at = ''"
        " WHERE id = ?",
        (provider_id,),
    )


def promo_reminder_days(conn: sqlite3.Connection) -> dict[int, list[str]]:
    """Когда писали о продлении: место занятий -> даты отправок о его
    нынешнем сроке (по Гринвичу, как в базе), по порядку.

    Отправки о прошлых сроках сюда не попадают: продлили - и счёт
    повторов начинается заново.
    """
    rows = conn.execute(
        """
        SELECT r.provider_id, r.sent_at
          FROM promo_reminders r
          JOIN providers p ON p.id = r.provider_id
         WHERE r.promo_until = p.promo_until
         ORDER BY r.sent_at
        """
    ).fetchall()
    result: dict[int, list[str]] = {}
    for row in rows:
        result.setdefault(row["provider_id"], []).append(row["sent_at"])
    return result


def add_promo_reminder(
    conn: sqlite3.Connection, provider_id: int, kind: str, channel: str = "manual"
) -> None:
    """Записать, что о нынешнем сроке написали. Заодно ставится прежняя
    отметка «предупредил», чтобы таблица сроков показывала то же самое."""
    row = conn.execute(
        "SELECT promo_until FROM providers WHERE id = ?", (provider_id,)
    ).fetchone()
    if row is None or not (row["promo_until"] or "").strip():
        return
    conn.execute(
        "INSERT INTO promo_reminders (provider_id, promo_until, kind, channel, sent_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (provider_id, row["promo_until"], kind, channel, now_iso()),
    )
    mark_promo_notified(conn, provider_id)


def undo_last_promo_reminder(conn: sqlite3.Connection, provider_id: int) -> None:
    """Убрать последнюю отметку об отправке - если нажали по ошибке."""
    conn.execute(
        """
        DELETE FROM promo_reminders WHERE id = (
            SELECT r.id FROM promo_reminders r
              JOIN providers p ON p.id = r.provider_id
             WHERE r.provider_id = ? AND r.promo_until = p.promo_until
             ORDER BY r.sent_at DESC, r.id DESC LIMIT 1)
        """,
        (provider_id,),
    )
    left = conn.execute(
        "SELECT COUNT(*) FROM promo_reminders r JOIN providers p ON p.id = r.provider_id"
        " WHERE r.provider_id = ? AND r.promo_until = p.promo_until",
        (provider_id,),
    ).fetchone()[0]
    if not left:
        clear_promo_notified(conn, provider_id)


def mark_promo_replied(conn: sqlite3.Connection, provider_id: int, undo: bool = False) -> None:
    """Человек ответил на напоминание - повторы о нынешнем сроке прекращаются.
    Запоминается сам срок: после продления отметка к новому сроку не подходит."""
    if undo:
        conn.execute(
            "UPDATE providers SET promo_replied_for = '', promo_replied_at = ''"
            " WHERE id = ?",
            (provider_id,),
        )
        return
    conn.execute(
        "UPDATE providers SET promo_replied_for = promo_until,"
        " promo_replied_at = ? WHERE id = ?",
        (now_iso(), provider_id),
    )


def promo_terms(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Только сроки и отметки - для счётчика в меню админки, на каждой странице."""
    return conn.execute(
        "SELECT id, promo_until, promo_notified_for, promo_notified_at,"
        " promo_replied_for FROM providers"
        " WHERE TRIM(promo_until) <> ''"
    ).fetchall()


# --- Документы (диплом, сертификат, лицензия) ---------------------------------

DOCUMENT_FIELDS = ("kind", "title", "issuer", "year", "number", "valid_until", "status")


def list_documents(conn: sqlite3.Connection, provider_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM documents WHERE provider_id = ? ORDER BY id", (provider_id,)
    ).fetchall()


def list_application_documents(
    conn: sqlite3.Connection, application_id: int
) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM documents WHERE application_id = ? ORDER BY id",
        (application_id,),
    ).fetchall()


def get_document(conn: sqlite3.Connection, document_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM documents WHERE id = ?", (document_id,)
    ).fetchone()


def create_document(conn: sqlite3.Connection, data: dict) -> int:
    now = now_iso()
    row = {name: data.get(name, "") for name in DOCUMENT_FIELDS}
    row["kind"] = row["kind"] or "other"
    row["status"] = row["status"] or "pending"
    cur = conn.execute(
        "INSERT INTO documents (provider_id, application_id, kind, title, issuer,"
        " year, number, valid_until, status, file_name, original_name,"
        " created_at, updated_at) VALUES (:provider_id, :application_id, :kind,"
        " :title, :issuer, :year, :number, :valid_until, :status, :file_name,"
        " :original_name, :now, :now)",
        {
            **row,
            "provider_id": data.get("provider_id"),
            "application_id": data.get("application_id"),
            "file_name": data.get("file_name", ""),
            "original_name": data.get("original_name", ""),
            "now": now,
        },
    )
    return cur.lastrowid


def update_document(conn: sqlite3.Connection, document_id: int, data: dict) -> None:
    sets = ", ".join(f"{name} = :{name}" for name in DOCUMENT_FIELDS)
    conn.execute(
        f"UPDATE documents SET {sets}, updated_at = :now WHERE id = :id",
        {**{name: data.get(name, "") for name in DOCUMENT_FIELDS},
         "now": now_iso(), "id": document_id},
    )


def delete_document(conn: sqlite3.Connection, document_id: int) -> None:
    conn.execute("DELETE FROM documents WHERE id = ?", (document_id,))


def move_application_documents(
    conn: sqlite3.Connection, application_id: int, provider_id: int
) -> None:
    """Документы из заявки переходят к созданной по ней карточке."""
    conn.execute(
        "UPDATE documents SET provider_id = ?, updated_at = ?"
        " WHERE application_id = ? AND provider_id IS NULL",
        (provider_id, now_iso(), application_id),
    )


def drop_unlinked_application_documents(
    conn: sqlite3.Connection, application_id: int
) -> list[str]:
    """Удалить документы заявки, которые не перешли к карточке.
    Возвращает имена файлов, которые теперь надо стереть с диска."""
    rows = conn.execute(
        "SELECT id, file_name FROM documents"
        " WHERE application_id = ? AND provider_id IS NULL",
        (application_id,),
    ).fetchall()
    conn.execute(
        "DELETE FROM documents WHERE application_id = ? AND provider_id IS NULL",
        (application_id,),
    )
    return [row["file_name"] for row in rows if row["file_name"]]


def provider_document_files(conn: sqlite3.Connection, provider_id: int) -> list[str]:
    rows = conn.execute(
        "SELECT file_name FROM documents WHERE provider_id = ? AND file_name <> ''",
        (provider_id,),
    ).fetchall()
    return [row["file_name"] for row in rows]


def drop_orphan_documents(conn: sqlite3.Connection) -> list[str]:
    """Документы без карточки и без заявки (заявку удалили по сроку
    хранения). Удаляются; возвращаются имена файлов для стирания."""
    rows = conn.execute(
        "SELECT file_name FROM documents"
        " WHERE provider_id IS NULL AND application_id IS NULL"
    ).fetchall()
    conn.execute(
        "DELETE FROM documents WHERE provider_id IS NULL AND application_id IS NULL"
    )
    return [row["file_name"] for row in rows if row["file_name"]]


def mark_document_checked(
    conn: sqlite3.Connection, document_id: int, provider_id: int
) -> None:
    """Отметить документ карточки проверенным (галочка при создании)."""
    conn.execute(
        "UPDATE documents SET status = 'checked', updated_at = ?"
        " WHERE id = ? AND provider_id = ?",
        (now_iso(), document_id, provider_id),
    )


def set_document_status(conn: sqlite3.Connection, document_id: int, status: str) -> None:
    conn.execute(
        "UPDATE documents SET status = ?, updated_at = ? WHERE id = ?",
        (status, now_iso(), document_id),
    )
