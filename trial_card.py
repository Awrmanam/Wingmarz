"""Private QR trial cards. Rendering failures never interfere with provisioning.

A customer can only receive a card in their own private Telegram chat.
The owner supplies a background Telegram photo via the admin-only editor.
"""
from __future__ import annotations

import asyncio
from io import BytesIO
import logging
from datetime import datetime, timezone

from aiogram.types import BufferedInputFile
from database import db

logger = logging.getLogger(__name__)
BACKGROUND_SETTING = "trial_card_background_file_id"
MAX_BACKGROUND_BYTES = 8 * 1024 * 1024
MAX_QR_BYTES = 2048


def _card_png(background: bytes | None, data: str, *,
              service: str = "Free Trial", username: str = "",
              traffic: str = "", expire_at: int = 0) -> bytes:
    """Draw readable English technical labels and QR, without an external font.

    Keep all connection secrets out of loggers, filenames and disk caches.
    """
    from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError
    import qrcode

    if len(data.encode("utf-8")) > MAX_QR_BYTES:
        raise ValueError("QR payload too long")
    size = (1100, 660)
    if background:
        if len(background) > MAX_BACKGROUND_BYTES:
            raise ValueError("background too large")
        with Image.open(BytesIO(background)) as src:
            if src.width * src.height > 14_000_000:
                raise ValueError("background dimensions too large")
            picture = ImageOps.fit(ImageOps.exif_transpose(src).convert("RGB"), size)
    else:
        picture = Image.new("RGB", size, (17, 25, 44))
    picture = picture.convert("RGBA")
    overlay = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    draw.rounded_rectangle((35, 38, 1065, 620), radius=33, fill=(8, 15, 31, 205))
    draw.rounded_rectangle((650, 112, 1030, 500), radius=24, fill=(255, 255, 255, 255))
    # QR uses full error correction; a white quiet-zone survives resized images.
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_H,
                       box_size=8, border=4)
    qr.add_data(data)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    qr_img.thumbnail((346, 346), Image.Resampling.NEAREST)
    picture = Image.alpha_composite(picture, overlay)
    picture.paste(qr_img, (840 - qr_img.width // 2, 307 - qr_img.height // 2))
    draw = ImageDraw.Draw(picture)
    font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    try:
        heading = ImageFont.truetype(font_path, 39)
        medium = ImageFont.truetype(font_path, 25)
        small = ImageFont.truetype(font_path, 20)
    except OSError:
        heading = medium = small = ImageFont.load_default()
    # Avoid rendered Persian shaping dependence: the full Persian copy is in
    # the Telegram caption and button labels beneath the card.
    def clean(value, limit=32):
        return "".join(c for c in str(value or "") if c.isprintable())[:limit]
    draw.text((83, 108), "ARMAN STORE", font=heading, fill="white")
    draw.text((83, 185), clean(service, 34), font=medium, fill=(135, 205, 255))
    draw.text((83, 252), "USERNAME", font=small, fill=(170, 182, 200))
    draw.text((83, 287), clean(username, 32), font=medium, fill="white")
    draw.text((83, 358), "TRAFFIC", font=small, fill=(170, 182, 200))
    draw.text((83, 392), clean(traffic, 25), font=medium, fill="white")
    draw.text((83, 462), "EXPIRES (UTC)", font=small, fill=(170, 182, 200))
    date = datetime.fromtimestamp(int(expire_at), tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
    draw.text((83, 496), date, font=medium, fill="white")
    draw.text((714, 535), "SCAN TO CONNECT", font=small, fill="white")
    final = picture.convert("RGB")
    out = BytesIO()
    final.save(out, format="PNG", optimize=True)
    return out.getvalue()


async def _background(bot) -> bytes | None:
    file_id = await db.get_setting(BACKGROUND_SETTING)
    if not file_id:
        return None
    item = await bot.get_file(file_id)
    if item.file_size and item.file_size > MAX_BACKGROUND_BYTES:
        raise ValueError("background too large")
    stream = BytesIO()
    await bot.download(item, destination=stream)
    return stream.getvalue()


async def render_for_bot(bot, result: dict, data: str, traffic: str) -> BufferedInputFile:
    """Load only the owner-configured Telegram image, or fall back to a dark card."""
    try:
        background = await _background(bot)
    except Exception:
        # An invalid or outdated file_id must not block delivery.
        logger.warning("Trial background unavailable; using a plain background")
        background = None
    image = await asyncio.to_thread(
        _card_png, background, data,
        service=str(result.get("service_name") or result.get("plan_name") or "Free Trial"),
        username=str(result.get("username") or ""),
        traffic=traffic,
        expire_at=int(result["expire_at"]),
    )
    return BufferedInputFile(image, filename="trial.png")
