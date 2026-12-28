"""Уменьшенные копии фото и логотипов карточек.

Центры присылают картинки как есть: логотип на полтора мегабайта ради
квадрата в 64 точки. На телефоне это лишнее ожидание и трафик. Здесь по
присланному файлу один раз делается небольшая копия WebP, она ложится в
папку thumbs рядом с оригиналом и дальше отдаётся готовой. Сам оригинал
не меняется.

Если библиотеки Pillow нет или файл не разобрался, копии просто не будет:
вызывающий код отдаёт оригинал, и страница выглядит как прежде.
"""

# На Python 3.9 (компьютер владельца) запись `X | None` без этого не читается.
from __future__ import annotations

import logging
import os
import re
import secrets
from pathlib import Path

try:
    from PIL import Image, ImageOps
except ImportError:  # сайт работает и без уменьшения
    Image = None
    ImageOps = None

log = logging.getLogger(__name__)

# Имя, которое даёт файлу store_image(): 16 шестнадцатеричных знаков и
# расширение. Всё остальное не наше, и к диску с таким именем не идём.
UPLOAD_NAME = re.compile(r"[0-9a-f]{16}\.(?:jpg|png|gif|webp)")
UPLOAD_URL = "/static/uploads/"

# Самое крупное место для логотипа - 124 точки. С запасом на экраны
# двойной и тройной чёткости и на обрезку вытянутых фото до квадрата.
MAX_SIDE = 480
QUALITY = 82
# Больше этого не разворачиваем в память: крошечный файл может объявить
# себя картинкой в сотни мегапикселей и занять всю память сервера.
MAX_PIXELS = 50_000_000


def thumb_url(logo_path: str) -> str:
    """Адрес уменьшенной копии. Для чужих путей - тот же адрес, что был."""
    name = (logo_path or "").removeprefix(UPLOAD_URL)
    if logo_path != UPLOAD_URL + name or not UPLOAD_NAME.fullmatch(name):
        return logo_path
    return f"/thumb/{name}"


def thumb_file(upload_dir: Path, name: str) -> Path:
    return upload_dir / "thumbs" / f"{name}.webp"


def make_thumb(upload_dir: Path, name: str) -> Path | None:
    """Готовая копия или None, если сделать её нельзя."""
    if not UPLOAD_NAME.fullmatch(name):
        return None
    target = thumb_file(upload_dir, name)
    if target.is_file():
        return target
    source = upload_dir / name
    if Image is None or not source.is_file():
        return None
    draft = target.with_name(f".{secrets.token_hex(6)}.tmp")
    try:
        with Image.open(source) as image:
            if image.width * image.height > MAX_PIXELS:
                return None
            profile = image.info.get("icc_profile")
            # Телефон кладёт фото боком и помечает поворот в самом файле.
            picture = ImageOps.exif_transpose(image)
            has_alpha = "A" in picture.getbands() or "transparency" in picture.info
            if picture.mode == "CMYK":
                profile = None
            picture = picture.convert("RGBA" if has_alpha else "RGB")
            picture.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
            target.parent.mkdir(parents=True, exist_ok=True)
            picture.save(draft, "WEBP", quality=QUALITY, icc_profile=profile)
        # Сначала во временный файл, потом переименование: две страницы
        # разом не увидят недописанную картинку.
        os.replace(draft, target)
        return target
    except Exception:
        log.warning("Не удалось уменьшить картинку %s", name, exc_info=True)
        draft.unlink(missing_ok=True)
        return None


def remove_thumb(upload_dir: Path, name: str) -> None:
    if UPLOAD_NAME.fullmatch(name):
        thumb_file(upload_dir, name).unlink(missing_ok=True)
