"""Файлы документов: диплом, сертификат, лицензия.

В отличие от логотипов, эти файлы не публичные: в них ФИО, номера
документов, иногда ИИН. Поэтому они лежат не в /static/uploads, а в
отдельной папке рядом с базой (переменная DOCS_DIR), и отдаются только
через админку. В браузер посетителя путь к ним не попадает никогда.
"""

import os
import secrets
from pathlib import Path

from .database import DB_PATH

DOCS_DIR = Path(os.environ.get("DOCS_DIR") or DB_PATH.parent / "documents")

MAX_DOCUMENT_BYTES = 8 * 1024 * 1024
# Сколько файлов принимаем с одной заявкой: диплом и пара сертификатов.
MAX_DOCUMENTS_PER_APPLICATION = 5

MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


def document_extension(data: bytes) -> str | None:
    """Расширение по сигнатуре файла: имени и content-type верить нельзя."""
    if data.startswith(b"%PDF-"):
        return ".pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def is_sent(upload) -> bool:
    return upload is not None and bool(getattr(upload, "filename", ""))


async def read_document(upload) -> tuple[bytes, str, str] | None:
    """Прочитать и проверить файл, ничего не записывая.
    Возвращает (содержимое, расширение, исходное имя) или None."""
    if not is_sent(upload):
        return None
    data = await upload.read(MAX_DOCUMENT_BYTES + 1)
    extension = document_extension(data)
    if extension is None or len(data) > MAX_DOCUMENT_BYTES:
        return None
    original = Path(upload.filename).name[:120]
    return data, extension, original


def store_document(data: bytes, extension: str) -> str:
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{secrets.token_hex(12)}{extension}"
    (DOCS_DIR / name).write_bytes(data)
    return name


def document_path(file_name: str) -> Path | None:
    """Путь к файлу на диске. Имя проверяется: только то, что сделал
    store_document, без каталогов и точек в начале."""
    if not file_name or "/" in file_name or "\\" in file_name or file_name.startswith("."):
        return None
    path = DOCS_DIR / file_name
    return path if path.is_file() else None


def remove_document_files(names) -> None:
    for name in names:
        path = document_path(name)
        if path is not None:
            path.unlink(missing_ok=True)
