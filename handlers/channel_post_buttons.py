"""Owner-only inline button editor for existing Telegram channel posts.

Changes reply_markup only: text, media, formatting and financial workflows are untouched.
"""
from __future__ import annotations

import logging
import re
from html import escape
from urllib.parse import urlparse

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message,
    MessageOriginChannel,
)

from authorization import is_staff
from database import db
from style_engine import style_engine

logger = logging.getLogger(__name__)
post_buttons_router = Router(name="post_buttons")
MAX_BUTTONS = 100
CUSTOM_LINK_PREFIX = "customer_deeplink_v1_"
CUSTOM_SLUG = re.compile(r"[a-z][a-z0-9_]{1,31}")
CUSTOM_TARGET = re.compile(r"(?:service|plan|trialcfg|trialpanel)_[1-9]\d*")
PUBLIC_POST = re.compile(r"https?://(?:www\.)?t\.me/([A-Za-z][A-Za-z0-9_]{4,31})/([1-9]\d*)(?:\?.*)?/?$")
PRIVATE_POST = re.compile(r"https?://(?:www\.)?t\.me/c/([1-9]\d*)/([1-9]\d*)(?:\?.*)?/?$")


class PostButtonStates(StatesGroup):
    target = State()
    title = State()
    url = State()
    support = State()


def _owner(event) -> bool:
    # Channel post editor is restricted to the same staff authority as other
    # Wingmarz administrative operations, never to anonymous channel users.
    msg = getattr(event, 'message', event)
    chat = getattr(msg, 'chat', None)
    private = str(getattr(chat, 'type', '')).lower().split('.')[-1] == 'private'
    return bool(private and event.from_user and is_staff(int(event.from_user.id)))


def _kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _btn(label, data, style=None):
    return InlineKeyboardButton(text=label, callback_data=data, style=style)


def _validate_url(url: str) -> str:
    value = (url or "").strip()
    if not 8 <= len(value) <= 2000 or any(c.isspace() for c in value):
        raise ValueError("لینک باید معتبر و بدون فاصله باشد.")
    parsed = urlparse(value)
    if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("فقط لینک‌های http یا https پذیرفته می‌شوند.")
    return value


def _parse_post(message: Message):
    origin = message.forward_origin
    if isinstance(origin, MessageOriginChannel):
        return origin.chat.id, origin.message_id, True

    raw = (message.text or "").strip()
    match = PRIVATE_POST.fullmatch(raw)
    if match:
        # Telegram /c/ links omit the -100 prefix from the internal chat ID.
        return int("-100" + match.group(1)), int(match.group(2)), False
    match = PUBLIC_POST.fullmatch(raw)
    if match:
        return "@" + match.group(1), int(match.group(2)), False
    raise ValueError("پست کانال را فوروارد کن یا لینک مستقیم همان پست را بفرست.")


async def _check_channel(bot, chat_id):
    chat = await bot.get_chat(chat_id)
    if str(chat.type).lower().split(".")[-1] != "channel":
        raise ValueError("لینک باید مربوط به پست کانال باشد.")
    me = await bot.get_me()
    member = await bot.get_chat_member(chat.id, me.id)
    if str(member.status).lower().split(".")[-1] == "creator":
        return chat.id
    if str(member.status).lower().split(".")[-1] != "administrator" or not getattr(member, "can_edit_messages", False):
        raise ValueError("ربات باید ادمین کانال و دارای مجوز ویرایش پیام‌ها باشد.")
    return chat.id


def _keyboard_for_post(buttons, username, columns=1):
    rows = []
    current = []
    for item in buttons:
        url = item["url"]
        if url == "reseller":
            url = f"https://t.me/{username}?start=buy_reseller"
        elif url == "fastly":
            url = f"https://t.me/{username}?start=buy_fastly"
        elif url == "trial":
            url = f"https://t.me/{username}?start=free_trial"
        elif re.fullmatch(r"(?:trialcfg|trialpanel)_[1-9]\d*", str(url)):
            url = f"https://t.me/{username}?start={url}"
        icon_id = item.get("emoji_id")
        fallback = item.get("emoji_fallback") or ""
        title = item["title"]
        extra = {}
        if icon_id and style_engine.inline_button_supports_custom_icon():
            extra["icon_custom_emoji_id"] = style_engine.validate_custom_emoji_id(icon_id)
        elif fallback:
            title = f"{fallback} {title}"
        current.append(InlineKeyboardButton(
            text=title, url=url, style=item.get("style") or None, **extra
        ))
        if len(current) == columns:
            rows.append(current)
            current = []
    if current:
        rows.append(current)
    return _kb(rows)


async def _default_buttons():
    support = (await db.get_setting("post_buttons_support_url") or "").strip()
    if not support:
        support = "https://t.me/armanstore2_support"
    try:
        support = _validate_url(support)
    except ValueError:
        support = "https://t.me/armanstore2_support"
    return [
        {"title": "🧪 دریافت تست رایگان", "url": "trial", "style": "primary"},
        {"title": "🛒 خرید پنل نمایندگی", "url": "reseller", "style": "success"},
        {"title": "🌐 خرید اکانت Fastly", "url": "fastly", "style": "primary"},
        {"title": "🎧 پشتیبانی", "url": support, "style": None},
    ]


async def _editor(message: Message, state: FSMContext, *, edit=False):
    data = await state.get_data()
    buttons = data.get("buttons", [])
    columns = int(data.get("columns", 1))
    lines = ["🔗 مدیریت دکمه‌های پست", "", f"تعداد: {len(buttons)} | چیدمان: {columns} در هر ردیف"]
    for idx, item in enumerate(buttons, 1):
        dest = {"reseller": "خرید نمایندگی", "fastly": "خرید Fastly", "trial": "تست رایگان"}.get(item["url"], "لینک")
        if str(item["url"]).startswith(("trialcfg_", "trialpanel_")):
            dest = "تست پنل مشخص"
        emoji_hint = f" {item.get('emoji_fallback') or '✨'}" if item.get("emoji_id") else ""
        lines.append(f"{idx}. {escape(item['title'])}{emoji_hint} — {dest}")
    if not buttons:
        lines.append("هنوز دکمه‌ای اضافه نشده.")
    if not data.get("markup_known"):
        lines.append("\n⚠️ دکمه‌های قبلی این پست قابل بازیابی نیستند. ثبت نهایی کل دکمه‌های فعلی را جایگزین می‌کند؛ برای حفظ دکمه میرزا، عنوان و لینک آن را هم اضافه کن.")
    rows = [
        [_btn("➕ افزودن دکمه", "pb:add", "primary")],
        [_btn("✨ دکمه‌های آماده فروشگاه", "pb:presets", "success")],
        [_btn("⚙️ تنظیم لینک پشتیبانی", "pb:support")],
        [_btn("↶ حذف آخرین دکمه", "pb:pop"), _btn(f"چیدمان {2 if columns == 1 else 1} ستونه", "pb:columns")],
        [_btn("✅ پیش‌نمایش و ثبت", "pb:confirm", "success")],
        [_btn("🔙 بازگشت", "pb:cancel")],
    ]
    if edit:
        await message.edit_text("\n".join(lines), reply_markup=_kb(rows))
    else:
        await message.answer("\n".join(lines), reply_markup=_kb(rows))


async def _begin(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(PostButtonStates.target)
    await message.answer(
        "🔗 افزودن دکمه به پست کانال\n\n"
        "۱. پست کانال را اینجا فوروارد کن، یا لینک همان پست را بفرست.\n"
        "۲. عنوان و مقصد دکمه‌ها را یکی‌یکی انتخاب کن.\n"
        "۳. پیش‌نمایش را تأیید کن تا فقط دکمه‌های پست ویرایش شوند.\n\n"
        "ربات باید در کانال ادمین با مجوز ویرایش پیام‌ها باشد.",
        reply_markup=_kb([[_btn("❌ لغو", "pb:cancel")]])
    )


@post_buttons_router.message(Command(commands=["postbuttons", "buttons"]), F.chat.type == "private")
async def post_buttons_command(message: Message, state: FSMContext):
    if not _owner(message):
        return await message.answer("دسترسی به این بخش مخصوص مدیر ربات است.")
    await _begin(message, state)


@post_buttons_router.callback_query(F.data == "pb:home")
async def post_buttons_home(callback: CallbackQuery, state: FSMContext):
    if not _owner(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    await _begin(callback.message, state)
    await callback.answer()


@post_buttons_router.message(PostButtonStates.target, F.chat.type == "private")
async def post_target(message: Message, state: FSMContext):
    if not _owner(message):
        return
    try:
        chat_id, post_id, forwarded = _parse_post(message)
        chat_id = await _check_channel(message.bot, chat_id)
    except Exception as exc:
        await message.answer(f"⚠️ {escape(str(exc))}")
        return
    previous = []
    # Telegram forwards URL-only button markup in some cases, but cannot
    # expose an arbitrary channel message's full existing keyboard by link.
    # Import URL buttons only; callback buttons from a different bot cannot
    # be moved safely to this bot.
    async def import_url_buttons(markup):
        if not markup:
            return []
        found = []
        for row in markup.inline_keyboard:
            for button in row:
                if button.url:
                    try:
                        found.append({"title": button.text, "url": _validate_url(button.url),
                                      "style": button.style,
                                      "emoji_id": getattr(button, "icon_custom_emoji_id", None)})
                    except ValueError:
                        continue
        return found

    if forwarded:
        previous = await import_url_buttons(message.reply_markup)
    if not previous:
        # A channel link may be all the operator has. Ask Telegram for a
        # temporary forward; URL-only markup may survive the forwarding step.
        # Always delete the temporary copy so it does not clutter their chat.
        temporary = None
        try:
            temporary = await message.bot.forward_message(
                chat_id=message.from_user.id,
                from_chat_id=chat_id, message_id=post_id,
                disable_notification=True,
            )
            previous = await import_url_buttons(temporary.reply_markup)
        except Exception:
            logger.info("Original post markup could not be imported safely")
        finally:
            if temporary is not None:
                try:
                    await message.bot.delete_message(
                        chat_id=message.from_user.id, message_id=temporary.message_id
                    )
                except Exception:
                    pass
    await state.update_data(
        chat_id=chat_id, message_id=post_id, buttons=previous or await _default_buttons(),
        columns=1, markup_known=bool(previous),
    )
    await state.set_state(None)
    await _editor(message, state)


@post_buttons_router.callback_query(F.data == "pb:presets")
async def post_presets(callback: CallbackQuery, state: FSMContext):
    if not _owner(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    data = await state.get_data()
    if not data.get("chat_id"):
        return await callback.answer("ابتدا پست کانال را انتخاب کن.", show_alert=True)
    buttons = list(data.get("buttons", []))
    known = {str(item["url"]) for item in buttons}
    for button in await _default_buttons():
        if button["url"] not in known and len(buttons) < MAX_BUTTONS:
            buttons.append(button)
            known.add(button["url"])
    await state.update_data(buttons=buttons)
    await _editor(callback.message, state, edit=True)
    await callback.answer("دکمه‌های آماده اضافه شدند")


@post_buttons_router.callback_query(F.data == "pb:support")
async def post_support_start(callback: CallbackQuery, state: FSMContext):
    if not _owner(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    await state.set_state(PostButtonStates.support)
    await callback.message.answer(
        "آیدی یا لینک پشتیبانی را بفرست. مثال: @armanstore2_support\n"
        "از این مقدار برای دکمه‌های آماده بعدی استفاده می‌شود.",
        reply_markup=_kb([[_btn("🔙 بازگشت", "pb:editor")]]),
    )
    await callback.answer()


@post_buttons_router.message(PostButtonStates.support, F.chat.type == "private")
async def post_support_value(message: Message, state: FSMContext):
    if not _owner(message):
        return
    raw = (message.text or "").strip()
    if raw.startswith("@") and re.fullmatch(r"@[a-zA-Z][a-zA-Z0-9_]{4,31}", raw):
        raw = f"https://t.me/{raw[1:]}"
    try:
        url = _validate_url(raw)
    except ValueError as exc:
        return await message.answer(str(exc))
    previous_support = await db.get_setting("post_buttons_support_url") or "https://t.me/armanstore2_support"
    if not await db.set_setting("post_buttons_support_url", url):
        return await message.answer("ثبت لینک پشتیبانی انجام نشد.")
    data = await state.get_data()
    buttons = list(data.get("buttons", []))
    # Replace the old support shortcut if it was one of the default buttons.
    # Never overwrite arbitrary external/Mirza links.
    old = previous_support
    for item in buttons:
        if item.get("title") == "🎧 پشتیبانی" and item.get("url") == old:
            item["url"] = url
    await state.update_data(buttons=buttons)
    await state.set_state(None)
    await message.answer("✅ لینک پشتیبانی ذخیره شد.")
    if data.get("chat_id"):
        await _editor(message, state)


@post_buttons_router.callback_query(F.data == "pb:add")
async def post_add(callback: CallbackQuery, state: FSMContext):
    if not _owner(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    data = await state.get_data()
    if not data.get("chat_id"):
        await callback.answer("ابتدا پست را انتخاب کن.", show_alert=True)
        return
    if len(data.get("buttons", [])) >= MAX_BUTTONS:
        return await callback.answer("سقف ۱۰۰ دکمه برای هر پست.", show_alert=True)
    await state.set_state(PostButtonStates.title)
    await callback.message.answer("متن دکمه جدید را بفرست (حداکثر ۶۴ کاراکتر).",
                                  reply_markup=_kb([[_btn("🔙 بازگشت", "pb:editor")]]))
    await callback.answer()


@post_buttons_router.message(PostButtonStates.title, F.chat.type == "private")
async def post_title(message: Message, state: FSMContext):
    if not _owner(message):
        return
    title = (message.text or "").strip()
    if title.startswith("/") or not 1 <= len(title) <= 64:
        return await message.answer("عنوان دکمه باید بین ۱ تا ۶۴ کاراکتر باشد.")
    await state.update_data(pending_title=title)
    await state.set_state(None)
    await message.answer(
        "دکمه به کجا هدایت کند؟",
        reply_markup=_kb([
            [_btn("🛒 خرید نمایندگی", "pb:destination:reseller", "primary")],
            [_btn("🌐 خرید اکانت Fastly", "pb:destination:fastly", "primary")],
            [_btn("🧪 دریافت تست رایگان", "pb:destination:trial", "primary")],
            [_btn("🧪 تست کانفیگ یک پنل", "pb:destination:trialcfg", "primary")],
            [_btn("🧩 تست نمایندگی یک پنل", "pb:destination:trialpanel", "primary")],
            [_btn("🔗 لینک دلخواه / میرزا", "pb:destination:external")],
            [_btn("🔙 بازگشت", "pb:editor")],
        ])
    )


@post_buttons_router.callback_query(F.data.startswith("pb:destination:"))
async def post_destination(callback: CallbackQuery, state: FSMContext):
    if not _owner(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    data = await state.get_data()
    if not data.get("pending_title"):
        return await callback.answer("اول عنوان را انتخاب کن.", show_alert=True)
    destination = callback.data.rsplit(":", 1)[-1]
    if destination in {"trialcfg", "trialpanel"}:
        await _trial_links_picker(
            callback.message, "config" if destination == "trialcfg" else "panel",
            editor=True,
        )
    elif destination == "external":
        await state.set_state(PostButtonStates.url)
        await callback.message.answer(
            "لینک کامل دکمه را بفرست، مثلا https://t.me/your_bot",
            reply_markup=_kb([[_btn("🔙 بازگشت", "pb:editor")]])
        )
    else:
        if destination not in ("reseller", "fastly", "trial"):
            return await callback.answer("مسیر نامعتبر است.", show_alert=True)
        await state.update_data(pending_url=destination)
        await _style_prompt(callback.message)
    await callback.answer()


@post_buttons_router.callback_query(F.data.startswith("pb:trialpick:"))
async def post_trial_pick(callback: CallbackQuery, state: FSMContext):
    if not _owner(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    data = await state.get_data()
    if not data.get("pending_title"):
        return await callback.answer("ابتدا عنوان دکمه را انتخاب کن.", show_alert=True)
    parts = str(callback.data or "").split(":")
    if len(parts) != 4 or parts[2] not in {"config", "panel"}:
        return await callback.answer("نوع تست نامعتبر است.", show_alert=True)
    try:
        catalog_id = int(parts[3])
    except ValueError:
        return await callback.answer("پنل نامعتبر است.", show_alert=True)
    if not await _trial_target(catalog_id, parts[2]):
        return await callback.answer("تست این پنل دیگر فعال نیست.", show_alert=True)
    slug = f"trialcfg_{catalog_id}" if parts[2]=="config" else f"trialpanel_{catalog_id}"
    await state.update_data(pending_url=slug)
    await _style_prompt(callback.message)
    await callback.answer()


@post_buttons_router.message(PostButtonStates.url, F.chat.type == "private")
async def post_url(message: Message, state: FSMContext):
    if not _owner(message):
        return
    try:
        url = _validate_url(message.text or "")
    except ValueError as exc:
        return await message.answer(str(exc))
    await state.update_data(pending_url=url)
    await state.set_state(None)
    await _style_prompt(message)


async def _style_prompt(message: Message):
    await message.answer(
        "رنگ دکمه را انتخاب کن:",
        reply_markup=_kb([
            [_btn("🔵 آبی", "pb:style:primary", "primary"),
             _btn("🟢 سبز", "pb:style:success", "success")],
            [_btn("⚪ عادی", "pb:style:default"),
             _btn("🔙 بازگشت", "pb:editor")],
        ])
    )


async def _finish_post_button(state: FSMContext, message: Message, emoji=None) -> None:
    data = await state.get_data()
    buttons = list(data.get("buttons", []))
    if len(buttons) >= MAX_BUTTONS:
        return await message.answer("سقف ۱۰۰ دکمه پر شده است.")
    if not data.get("pending_title") or not data.get("pending_url"):
        return await message.answer("پیش‌نویس دکمه ناقص است.")
    item = {
        "title": data["pending_title"],
        "url": data["pending_url"],
        "style": data.get("pending_style"),
    }
    if emoji is not None:
        item["emoji_id"] = style_engine.validate_custom_emoji_id(emoji.custom_emoji_id)
        item["emoji_fallback"] = emoji.fallback_unicode
        item["emoji_key"] = emoji.key
    buttons.append(item)
    await state.update_data(
        buttons=buttons, pending_title=None, pending_url=None,
        pending_style=None,
    )
    await state.set_state(None)
    await _editor(message, state)


async def _premium_button_picker(message: Message, state: FSMContext, page: int = 0):
    """Show only the owner's enabled registered Premium Emoji library."""
    emojis = [item for item in await style_engine.list_emojis() if item.enabled]
    if not emojis:
        await _finish_post_button(state, message)
        return
    page_size = 8
    pages = max(1, (len(emojis) + page_size - 1) // page_size)
    page = max(0, min(page, pages - 1))
    rows = []
    for item in emojis[page * page_size:(page + 1) * page_size]:
        rows.append([
            await style_engine.styled_button(
                item.key[:28], icon_key=item.key,
                fallback=item.fallback_unicode,
                callback_data=f"pb:emoji:pick:{item.id}",
            )
        ])
    nav = []
    if page:
        nav.append(_btn("⬅️ قبلی", f"pb:emoji:page:{page-1}"))
    if page + 1 < pages:
        nav.append(_btn("بعدی ➡️", f"pb:emoji:page:{page+1}"))
    if nav:
        rows.append(nav)
    rows.append([_btn("⚪ بدون ایموجی پرمیوم", "pb:emoji:skip")])
    rows.append([_btn("↩️ بازگشت", "pb:editor")])
    await message.answer(
        "✨ <b>ایموجی پرمیوم دکمه</b>\n\n"
        "یکی از ایموجی‌های ثبت‌شده در کتابخانه ربات را انتخاب کن، "
        "یا بدون ایموجی ادامه بده.\n"
        f"صفحه {page+1} از {pages}",
        reply_markup=_kb(rows),
    )


@post_buttons_router.callback_query(F.data.startswith("pb:style:"))
async def post_style(callback: CallbackQuery, state: FSMContext):
    if not _owner(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    data = await state.get_data()
    if not data.get("pending_title") or not data.get("pending_url"):
        return await callback.answer("ابتدا متن و مقصد دکمه را وارد کن.", show_alert=True)
    style = callback.data.rsplit(":", 1)[-1]
    if style not in ("primary", "success", "default"):
        return await callback.answer("رنگ نامعتبر.", show_alert=True)
    if len(data.get("buttons", [])) >= MAX_BUTTONS:
        return await callback.answer("تعداد دکمه‌ها به سقف رسید.", show_alert=True)
    await state.update_data(pending_style=None if style == "default" else style)
    await _premium_button_picker(callback.message, state)
    await callback.answer()


@post_buttons_router.callback_query(F.data.startswith("pb:emoji:page:"))
async def post_premium_emoji_page(callback: CallbackQuery, state: FSMContext):
    if not _owner(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    data = await state.get_data()
    if not data.get("pending_title") or not data.get("pending_url"):
        return await callback.answer("پیش‌نویس دکمه وجود ندارد.", show_alert=True)
    try:
        page = int(str(callback.data).rsplit(":", 1)[-1])
    except ValueError:
        return await callback.answer("صفحه نامعتبر است.", show_alert=True)
    await _premium_button_picker(callback.message, state, page)
    await callback.answer()


@post_buttons_router.callback_query(F.data.startswith("pb:emoji:pick:"))
async def post_premium_emoji_pick(callback: CallbackQuery, state: FSMContext):
    if not _owner(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    try:
        emoji_id = int(str(callback.data).rsplit(":", 1)[-1])
    except ValueError:
        return await callback.answer("ایموجی نامعتبر است.", show_alert=True)
    item = await style_engine.get_emoji_by_id(emoji_id)
    if item is None or not item.enabled:
        return await callback.answer("این ایموجی در کتابخانه غیرفعال است.", show_alert=True)
    await _finish_post_button(state, callback.message, emoji=item)
    await callback.answer()


@post_buttons_router.callback_query(F.data == "pb:emoji:skip")
async def post_premium_emoji_skip(callback: CallbackQuery, state: FSMContext):
    if not _owner(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    await _finish_post_button(state, callback.message)
    await callback.answer()


@post_buttons_router.callback_query(F.data == "pb:editor")
async def post_editor(callback: CallbackQuery, state: FSMContext):
    if not _owner(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    await state.set_state(None)
    await state.update_data(pending_title=None, pending_url=None)
    await _editor(callback.message, state)
    await callback.answer()


@post_buttons_router.callback_query(F.data == "pb:pop")
async def post_pop(callback: CallbackQuery, state: FSMContext):
    if not _owner(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    buttons = list((await state.get_data()).get("buttons", []))
    if buttons:
        buttons.pop()
        await state.update_data(buttons=buttons)
    await _editor(callback.message, state, edit=True)
    await callback.answer()


@post_buttons_router.callback_query(F.data == "pb:columns")
async def post_columns(callback: CallbackQuery, state: FSMContext):
    if not _owner(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    data = await state.get_data()
    await state.update_data(columns=2 if int(data.get("columns", 1)) == 1 else 1)
    await _editor(callback.message, state, edit=True)
    await callback.answer()


@post_buttons_router.callback_query(F.data == "pb:confirm")
async def post_confirm(callback: CallbackQuery, state: FSMContext):
    if not _owner(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    data = await state.get_data()
    buttons = data.get("buttons", [])
    if not data.get("chat_id") or not buttons:
        return await callback.answer("حداقل یک دکمه اضافه کن.", show_alert=True)
    me = await callback.bot.get_me()
    keyboard = _keyboard_for_post(buttons, me.username, int(data.get("columns", 1)))
    warning = ("⚠️ دکمه‌های فعلی پست با این مجموعه جایگزین می‌شوند. "
               "اگر دکمه میرزا را نگذاشتی، ابتدا بازگرد و آن را اضافه کن.\n\n")
    await callback.message.answer(
        warning + "پیش‌نمایش دکمه‌های نهایی:",
        reply_markup=keyboard,
    )
    await callback.message.answer(
        "با تأیید، فقط دکمه‌های همان پست کانال ویرایش می‌شوند.",
        reply_markup=_kb([
            [_btn("✅ ثبت دکمه‌ها روی پست", "pb:apply", "success")],
            [_btn("🔙 بازگشت و اصلاح", "pb:editor")],
        ]),
    )
    await callback.answer()


@post_buttons_router.callback_query(F.data == "pb:apply")
async def post_apply(callback: CallbackQuery, state: FSMContext):
    if not _owner(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    data = await state.get_data()
    if not data.get("chat_id") or not data.get("message_id") or not data.get("buttons"):
        return await callback.answer("پیش‌نویس کامل نیست.", show_alert=True)
    try:
        chat_id = await _check_channel(callback.bot, data["chat_id"])
        me = await callback.bot.get_me()
        keyboard = _keyboard_for_post(data["buttons"], me.username, int(data.get("columns", 1)))
        await callback.bot.edit_message_reply_markup(
            chat_id=chat_id, message_id=int(data["message_id"]), reply_markup=keyboard
        )
    except Exception as exc:
        logger.warning("post button edit failed for chat=%s message=%s: %s",
                       data.get("chat_id"), data.get("message_id"), type(exc).__name__)
        return await callback.answer("ویرایش انجام نشد. مجوز ویرایش و شناسه پست را بررسی کن.", show_alert=True)
    await state.clear()
    await callback.message.answer("✅ دکمه‌های پست با موفقیت ثبت شدند.")
    await callback.answer()


@post_buttons_router.callback_query(F.data == "pb:cancel")
async def post_cancel(callback: CallbackQuery, state: FSMContext):
    if not _owner(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    await state.clear()
    await callback.message.answer("ویرایش پست لغو شد؛ چیزی در کانال تغییر نکرد.")
    await callback.answer()


def _custom_slug(value: str) -> str:
    slug = str(value or "").strip().lower()
    if not CUSTOM_SLUG.fullmatch(slug):
        raise ValueError("شناسه کوتاه باید ۲ تا ۳۲ کاراکتر انگلیسی، عدد یا _ و با حرف شروع شود.")
    return slug


def _link_url(username: str, payload: str) -> str:
    """Canonical clickable Telegram link, independent of fixed product names."""
    if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{4,31}", username):
        raise ValueError("نام کاربری ربات معتبر نیست.")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", payload):
        raise ValueError("مقصد لینک نامعتبر است.")
    return f"https://t.me/{username}?start={payload}"


async def _bot_username(message: Message) -> str:
    me = await message.bot.get_me()
    return str(me.username or "")


def _allowed_destination(value: str) -> bool:
    """Never allow arbitrary callback_data/admin functions as public deep links."""
    return value in {
        "buy_reseller", "buy_fastly", "free_trial", "promax", "support",
    } or bool(CUSTOM_TARGET.fullmatch(value))


async def _validate_destination_for_sale(value: str) -> str:
    """Disallow aliases to inactive/non-sellable items at creation time."""
    raw = str(value or "").strip()
    if raw.startswith(("https://", "http://")):
        return _validate_url(raw)
    if not _allowed_destination(raw):
        raise ValueError(
            "مقصد باید service_ID، plan_ID، buy_reseller، buy_fastly، "
            "free_trial، support، trialcfg_ID، trialpanel_ID یا لینک کامل https باشد."
        )
    if raw.startswith(("service_", "plan_", "trialcfg_", "trialpanel_")):
        import config
        if str(config.PANEL_PROVIDER or "").lower() != "rebecca":
            raise ValueError("لینک مستقیم پلن/سرویس فقط در Rebecca فعال است.")
        from product_catalog import product_catalog
        if raw.startswith(("trialcfg_", "trialpanel_")):
            trial_type = "config" if raw.startswith("trialcfg_") else "panel"
            catalog_id = int(raw.split("_", 1)[1])
            record = await _trial_target(catalog_id, trial_type)
            if record is None:
                raise ValueError("تست این پنل فعال نیست یا در دسترس نیست.")
        elif raw.startswith("service_"):
            category_id = int(raw[8:])
            categories = await product_catalog.categories(
                active_only=True, sellable_only=True,
            )
            if not any(int(item.id) == category_id for item in categories):
                raise ValueError("سرویس فعال و قابل فروش پیدا نشد.")
        else:
            from database import db
            plan_id = int(raw[5:])
            plan = await db.get_plan_by_id(plan_id)
            if not plan or not plan.is_active:
                raise ValueError("پلن فعال پیدا نشد.")
            category = await product_catalog.category_for_plan(
                plan_id, active_only=True,
            )
            if not category or not category.provider_enabled:
                raise ValueError("این پلن به سرویس فعال برای فروش متصل نیست.")
    return raw


async def _trial_target(catalog_id: int, trial_type: str):
    """Use only the central Rebecca trial catalog and enabled trial switches."""
    import config
    from product_catalog import product_catalog
    from service_marketplace_service import service_marketplace_service

    if trial_type not in {"config", "panel"}:
        return None
    if str(config.PANEL_PROVIDER or "").lower() != "rebecca":
        return None
    service = next(
        (item for item in await service_marketplace_service.trial_services(trial_type)
         if int(item.id) == int(catalog_id)),
        None,
    )
    if service is None:
        return None
    category = await product_catalog.get_category_by_service(service.rebecca_service_id)
    if not category or not category.is_active or not category.provider_enabled:
        return None
    if trial_type == "panel":
        from trial_experience_service import trial_experience_service
        settings = await trial_experience_service.get_panel_trial_settings()
    else:
        from operations_service import operations_service
        settings = await operations_service.get_trial_settings()
    if not settings.get("enabled"):
        return None
    return service, category


async def _open_direct_trial_deeplink(message: Message, payload: str) -> None:
    """Open scoped trial confirmation, never issue from /start automatically."""
    trial_type = "config" if payload.startswith("trialcfg_") else "panel"
    try:
        catalog_id = int(payload.split("_",1)[1])
    except (ValueError, TypeError, IndexError):
        return await message.answer("لینک تست نامعتبر است.")
    target = await _trial_target(catalog_id, trial_type)
    from handlers.home_navigation import has_admin_account
    home = ("back_to_admin_main" if await has_admin_account(int(message.from_user.id))
            else "public_back_main")
    if target is None:
        return await message.answer(
            "⛔ تست این پنل فعلاً فعال نیست یا پنل از دسترس خارج شده.",
            reply_markup=_kb([[_btn("🧪 انتخاب سایر تست‌ها", "trialv2:root")]]),
        )
    service, category = target
    callback = (f"trialv2:cfg:{catalog_id}" if trial_type == "config"
                else f"trialv2:panel:{catalog_id}")
    title = "کانفیگ رایگان" if trial_type == "config" else "نمایندگی آزمایشی"
    await message.answer(
        f"🧪 <b>{title}</b>\n\n"
        f"سرویس: <b>{escape(category.name)}</b>\n\n"
        "برای ادامه، دکمه زیر را انتخاب کن. محدودیت‌های تست و "
        "زمان انتظار قبلی همچنان اعمال می‌شوند.",
        reply_markup=_kb([
            [_btn(f"✅ ادامه تست {title}", callback, "success")],
            [_btn("⬅️ صفحه اصلی", home)],
        ]),
    )


@post_buttons_router.message(Command("linkadd"), F.chat.type == "private")
async def custom_link_add(message: Message):
    """Owner creates a stable campaign alias, e.g. /linkadd winter plan_42."""
    if not _owner(message):
        return await message.answer("دسترسی مخصوص مدیریت است.")
    parts = str(message.text or "").split(maxsplit=2)
    if len(parts) != 3:
        return await message.answer(
            "🔗 فرمت ساخت لینک:\n<code>/linkadd winter plan_42</code>\n\n"
            "مقصد می‌تواند service_ID، plan_ID، buy_reseller، buy_fastly، "
            "free_trial، support، trialcfg_ID، trialpanel_ID یا آدرس کامل https باشد."
        )
    try:
        slug = _custom_slug(parts[1])
        target = await _validate_destination_for_sale(parts[2])
        username = await _bot_username(message)
        link = _link_url(username, f"go_{slug}")
    except ValueError as exc:
        return await message.answer(f"❌ {escape(str(exc))}")
    if not await db.set_setting(f"{CUSTOM_LINK_PREFIX}{slug}", target):
        return await message.answer("❌ لینک ذخیره نشد.")
    await message.answer(
        f"✅ <b>لینک دلخواه ساخته شد</b>\n\n"
        f"مقصد: <code>{escape(target)}</code>\n"
        f"<code>{escape(link)}</code>\n\n"
        f"برای تغییر مقصد همین دستور را با مقصد جدید بفرست.\n"
        f"برای غیرفعال‌سازی: <code>/linkdelete {escape(slug)}</code>",
    )


@post_buttons_router.message(Command("linkdelete"), F.chat.type == "private")
async def custom_link_delete(message: Message):
    if not _owner(message):
        return await message.answer("دسترسی مخصوص مدیریت است.")
    parts = str(message.text or "").split(maxsplit=1)
    if len(parts) != 2:
        return await message.answer("فرمت: <code>/linkdelete winter</code>")
    try:
        slug = _custom_slug(parts[1])
    except ValueError as exc:
        return await message.answer(f"❌ {escape(str(exc))}")
    if not await db.set_setting(f"{CUSTOM_LINK_PREFIX}{slug}", ""):
        return await message.answer("❌ غیرفعال‌سازی انجام نشد.")
    await message.answer(f"✅ لینک <code>go_{slug}</code> غیرفعال شد.")


@post_buttons_router.message(Command("links"), F.chat.type == "private")
async def custom_links_menu(message: Message):
    if not _owner(message):
        return await message.answer("دسترسی مخصوص مدیریت است.")
    username = await _bot_username(message)
    await message.answer(
        "🔗 <b>لینک‌ساز Wingmarz</b>\n\n"
        "هر مقصد یک لینک مستقیم داخل ربات دارد. "
        "سرویس یا پلن را از دکمه‌های زیر انتخاب کن.\n\n"
        "🛒 خرید: <code>" + escape(_link_url(username, "buy_reseller")) + "</code>\n"
        "🌐 Fastly: <code>" + escape(_link_url(username, "buy_fastly")) + "</code>\n"
        "🧪 تست: <code>" + escape(_link_url(username, "free_trial")) + "</code>\n"
        "🎧 پشتیبانی: <code>" + escape(_link_url(username, "support")) + "</code>\n\n"
        "برای لینک با نام دلخواه:\n"
        "<code>/linkadd summer plan_42</code>",
        reply_markup=_kb([
            [_btn("🔌 انتخاب سرویس", "dl:cats")],
            [_btn("📦 انتخاب پلن مشخص", "dl:plans")],
            [_btn("🧪 لینک تست کانفیگ هر پنل", "dl:trial:config")],
            [_btn("🧩 لینک تست نمایندگی هر پنل", "dl:trial:panel")],
        ]),
    )


async def _link_admin_categories(message: Message, *, selecting_plan: bool) -> None:
    from product_catalog import product_catalog
    categories = await product_catalog.categories(active_only=True, sellable_only=True)
    if not categories:
        return await message.edit_text("سرویس قابل فروشی موجود نیست.")
    rows = [
        [_btn(f"🔌 {item.name[:38]}",
              f"dl:category:{'plans' if selecting_plan else 'link'}:{int(item.id)}")]
        for item in categories[:35]
    ]
    rows.append([_btn("⬅️ بازگشت", "dl:home")])
    await message.edit_text(
        "📦 یک سرویس را انتخاب کن تا "
        + ("پلن‌هایش را ببینی." if selecting_plan else "لینک مستقیمش را دریافت کنی."),
        reply_markup=_kb(rows),
    )


@post_buttons_router.callback_query(F.data.in_({"dl:home", "dl:cats", "dl:plans"}))
async def deep_link_admin_menu(callback: CallbackQuery):
    if not _owner(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    if callback.data == "dl:home":
        await callback.message.answer(
            "🔗 لینک‌ها: <code>/links</code>\n"
            "ساخت آدرس اختصاصی: <code>/linkadd name plan_42</code>"
        )
    else:
        await _link_admin_categories(
            callback.message, selecting_plan=callback.data == "dl:plans",
        )
    await callback.answer()


async def _trial_links_picker(message: Message, trial_type: str, *, editor: bool = False):
    from service_marketplace_service import service_marketplace_service
    from product_catalog import product_catalog
    import config
    if str(config.PANEL_PROVIDER or "").lower() != "rebecca":
        return await message.edit_text("این بخش فقط برای پنل Rebecca در دسترس است.")
    from product_catalog import product_catalog
    if trial_type == "panel":
        from trial_experience_service import trial_experience_service
        settings = await trial_experience_service.get_panel_trial_settings()
    else:
        from operations_service import operations_service
        settings = await operations_service.get_trial_settings()
    services = (await service_marketplace_service.trial_services(trial_type)
                if settings.get("enabled") else [])
    rows = []
    for service in services:
        category = await product_catalog.get_category_by_service(service.rebecca_service_id)
        if not category or not category.is_active or not category.provider_enabled:
            continue
        cb = (f"pb:trialpick:{trial_type}:{int(service.id)}" if editor else
              f"dl:triallink:{trial_type}:{int(service.id)}")
        rows.append([_btn(f"🧪 {category.name[:36]}", cb)])
        if len(rows) >= 45:
            break
    back = "pb:editor" if editor else "dl:home"
    rows.append([_btn("⬅️ بازگشت", back)])
    await message.edit_text(
        ("🧪 تست کانفیگ" if trial_type == "config" else "🧩 تست نمایندگی")
        + "\n\nپنل دارای تست فعال را انتخاب کن:"
        + ("\n\nپنل واجد شرایطی پیدا نشد." if len(rows) == 1 else ""),
        reply_markup=_kb(rows),
    )


@post_buttons_router.callback_query(F.data.startswith("dl:trial:"))
async def deep_link_trial_picker(callback: CallbackQuery):
    if not _owner(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    trial_type = str(callback.data or "").split(":")[-1]
    if trial_type not in {"config", "panel"}:
        return await callback.answer("نوع تست نامعتبر است.", show_alert=True)
    await _trial_links_picker(callback.message, trial_type)
    await callback.answer()


@post_buttons_router.callback_query(F.data.startswith("dl:triallink:"))
async def deep_link_trial_service(callback: CallbackQuery):
    if not _owner(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    parts = str(callback.data or "").split(":")
    if len(parts) != 4 or parts[2] not in {"config", "panel"}:
        return await callback.answer("تست نامعتبر است.", show_alert=True)
    try:
        catalog_id = int(parts[3])
    except ValueError:
        return await callback.answer("پنل نامعتبر است.", show_alert=True)
    target = await _trial_target(catalog_id, parts[2])
    if not target:
        return await callback.answer("تست این پنل فعلاً فعال نیست.", show_alert=True)
    username = await _bot_username(callback.message)
    slug = f"trialcfg_{catalog_id}" if parts[2] == "config" else f"trialpanel_{catalog_id}"
    url = _link_url(username, slug)
    await callback.message.edit_text(
        f"🧪 <b>{escape(target[1].name)}</b>\n"
        f"لینک تست {'کانفیگ' if parts[2]=='config' else 'نمایندگی'}:\n\n"
        f"<code>{escape(url)}</code>\n\n"
        f"نام دلخواه برای لینک:\n<code>/linkadd mytrial {slug}</code>",
        reply_markup=_kb([[_btn("⬅️ پنل‌های تست", f"dl:trial:{parts[2]}")]]),
    )
    await callback.answer()


@post_buttons_router.callback_query(F.data.startswith("dl:category:"))
async def deep_link_admin_category(callback: CallbackQuery):
    if not _owner(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    from product_catalog import product_catalog
    parts = str(callback.data or "").split(":")
    if len(parts) != 4 or parts[2] not in {"link", "plans"}:
        return await callback.answer("گزینه نامعتبر است.", show_alert=True)
    try:
        category_id = int(parts[3])
    except ValueError:
        return await callback.answer("شناسه نامعتبر است.", show_alert=True)
    categories = await product_catalog.categories(active_only=True, sellable_only=True)
    category = next((x for x in categories if int(x.id) == category_id), None)
    if category is None:
        return await callback.answer("سرویس قابل فروش نیست.", show_alert=True)
    if parts[2] == "link":
        username = await _bot_username(callback.message)
        await callback.message.edit_text(
            f"🔌 <b>{escape(category.name)}</b>\n\n"
            f"لینک مستقیم انتخاب پلن‌ها:\n"
            f"<code>{escape(_link_url(username, f'service_{category_id}'))}</code>\n\n"
            f"برای ساخت اسم دلخواه برای لینک:\n"
            f"<code>/linkadd custom service_{category_id}</code>",
            reply_markup=_kb([[_btn("⬅️ سرویس‌ها", "dl:cats")]]),
        )
    else:
        plans = await product_catalog.plans_for_category(category_id, only_active=True)
        rows = [
            [_btn(f"📦 {p.name[:38]}", f"dl:plan:{category_id}:{int(p.id)}")]
            for p in plans[:35]
        ]
        rows.append([_btn("⬅️ سرویس‌ها", "dl:plans")])
        await callback.message.edit_text(
            f"📦 <b>پلن‌های {escape(category.name)}</b>\n\n"
            "برای دریافت لینک ورود مستقیم به صفحه هر پلن انتخاب کن.",
            reply_markup=_kb(rows),
        )
    await callback.answer()


@post_buttons_router.callback_query(F.data.startswith("dl:plan:"))
async def deep_link_admin_plan(callback: CallbackQuery):
    if not _owner(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    from product_catalog import product_catalog
    parts = str(callback.data or "").split(":")
    if len(parts) != 4:
        return await callback.answer("گزینه نامعتبر است.", show_alert=True)
    try:
        category_id, plan_id = int(parts[2]), int(parts[3])
    except ValueError:
        return await callback.answer("شناسه نامعتبر است.", show_alert=True)
    category = await product_catalog.get_category(category_id)
    plan = await db.get_plan_by_id(plan_id)
    from service_marketplace_service import service_marketplace_service
    if not category or not category.is_active or not category.provider_enabled or not plan or not plan.is_active:
        return await callback.answer("پلن فعال نیست.", show_alert=True)
    if category.rebecca_service_id not in service_marketplace_service.plan_service_ids(plan):
        return await callback.answer("پلن به این سرویس متصل نیست.", show_alert=True)
    username = await _bot_username(callback.message)
    await callback.message.edit_text(
        f"📦 <b>{escape(plan.name)}</b>\n\n"
        "لینک مستقیم صفحه پلن:\n"
        f"<code>{escape(_link_url(username, f'plan_{plan_id}'))}</code>\n\n"
        "لینک با اسم دلخواه:\n"
        f"<code>/linkadd custom plan_{plan_id}</code>",
        reply_markup=_kb([[_btn("⬅️ پلن‌های سرویس", f"dl:category:plans:{category_id}")]]),
    )
    await callback.answer()


def _promax_category_candidates(categories) -> list:
    """Resolve the public ProMax alias without leaking unpublished products."""
    def normalized(value: str) -> str:
        # Handles ProMax, Pro Max, Pro-Max, and Persian پرو مکس.
        return re.sub(r"[\W_]+", "", str(value or "").casefold(), flags=re.UNICODE)
    matches = [
        item for item in categories
        if "promax" in normalized(item.name)
        or "پرومکس" in normalized(item.name)
    ]
    exact = [item for item in matches
             if normalized(item.name) in {"promax", "پرومکس"}]
    return exact or matches


async def _open_direct_service_deeplink(message: Message, payload: str) -> None:
    """Select a public sellable category, then reuse the existing KYC checkout."""
    import config
    from product_catalog import product_catalog
    from handlers.home_navigation import has_admin_account
    from handlers.plan_storefront import _render_category, _render_storefront

    is_reseller = await has_admin_account(int(message.from_user.id))
    source = "a" if is_reseller else "p"
    draft = await message.answer("🛒 انتخاب پلن نمایندگی")

    if str(config.PANEL_PROVIDER or "").lower() != "rebecca":
        await draft.edit_text(
            "خرید مستقیم این سرویس در این پنل فعال نیست.",
            reply_markup=_kb([[_btn("🛒 مشاهده پلن‌ها",
                                     "admin_buy_reseller" if is_reseller
                                     else "public_buy_reseller", "primary")]]),
        )
        return

    categories = await product_catalog.categories(
        active_only=True, sellable_only=True,
    )
    if payload == "promax":
        matches = _promax_category_candidates(categories)
    else:
        try:
            requested_id = int(payload.removeprefix("service_"))
        except (ValueError, TypeError):
            requested_id = -1
        matches = [item for item in categories if int(item.id) == requested_id]

    if len(matches) == 1:
        await _render_category(draft, source, int(matches[0].id))
        return
    if len(matches) > 1:
        # A store may have several ProMax variants. Keep the promised deep
        # link scoped to ProMax rather than guessing which to sell.
        rows = [[_btn(f"🛒 {item.name}", f"planmarket:c:{source}:{item.id}")]
                for item in matches]
        rows.append([_btn("⬅️ همه سرویس‌ها", f"planmarket:root:{source}")])
        await draft.edit_text(
            "🛒 <b>پلن‌های ProMax</b>\n\nمدل موردنظر را انتخاب کن.",
            reply_markup=_kb(rows),
        )
        return
    # Disabled, deleted or unsellable categories are never exposed via deep link.
    await draft.edit_text(
        "این سرویس در حال حاضر پلن فعالی برای فروش ندارد.",
        reply_markup=_kb([[_btn("🛒 مشاهده سایر سرویس‌ها",
                                 f"planmarket:root:{source}", "primary")]]),
    )


async def _open_direct_plan_deeplink(message: Message, plan_id: int) -> None:
    """Open one public, active fixed-price plan without skipping payment/KYC."""
    import config
    from product_catalog import product_catalog
    from service_marketplace_service import service_marketplace_service
    from handlers.home_navigation import has_admin_account
    from handlers.plan_storefront import _render_plan_detail

    is_reseller = await has_admin_account(int(message.from_user.id))
    source = "a" if is_reseller else "p"
    draft = await message.answer("📦 مشاهده پلن")
    if str(config.PANEL_PROVIDER or "").lower() == "rebecca":
        plan = await db.get_plan_by_id(plan_id)
        category = await product_catalog.category_for_plan(plan_id, active_only=True)
        if (
            plan and plan.is_active and category and category.is_active
            and category.provider_enabled
            and category.rebecca_service_id in service_marketplace_service.plan_service_ids(plan)
        ):
            await _render_plan_detail(draft, source, int(category.id), int(plan_id), None)
            return
    await draft.edit_text(
        "این پلن دیگر برای فروش فعال نیست.",
        reply_markup=_kb([[_btn("🛒 مشاهده پلن‌های موجود",
                                 f"planmarket:root:{source}", "primary")]]),
    )


async def _custom_destination_for_start(message: Message, payload: str) -> str | None:
    """Resolve an admin-managed alias; arbitrary callbacks can never be invoked."""
    if not payload.startswith("go_"):
        return payload
    try:
        slug = _custom_slug(payload[3:])
    except ValueError:
        return None
    target = str(await db.get_setting(f"{CUSTOM_LINK_PREFIX}{slug}") or "").strip()
    if not target:
        return None
    if target.startswith(("https://", "http://")):
        try:
            url = _validate_url(target)
        except ValueError:
            return None
        await message.answer(
            "🔗 <b>مقصد لینک</b>\n\nبرای باز کردن آدرس، دکمه زیر را انتخاب کن.",
            reply_markup=_kb([[
                InlineKeyboardButton(text="🌐 باز کردن مقصد", url=url),
            ]]),
        )
        return ""  # Responded: Telegram does not allow forced external redirects.
    if not _allowed_destination(target):
        return None
    return target


@post_buttons_router.message(
    F.chat.type == "private",
    F.text.regexp(r"^/start(?:@\w+)?\s+(?:buy_reseller|buy_fastly|free_trial|promax|support|service_[1-9]\d*|plan_[1-9]\d*|trialcfg_[1-9]\d*|trialpanel_[1-9]\d*|go_[a-z][a-z0-9_]{1,31})\s*$"),
)
async def channel_purchase_deeplink(message: Message, state: FSMContext):
    """Reuse the existing checkout callbacks and the protected Fastly storefront."""
    await state.clear()
    payload = (message.text or "").split()[-1]
    resolved = await _custom_destination_for_start(message, payload)
    if resolved == "":
        return
    if resolved is None:
        return await message.answer(
            "این لینک غیرفعال یا نامعتبر است. از /start وارد فروشگاه شو."
        )
    payload = resolved
    if payload.startswith(("trialcfg_", "trialpanel_")):
        await _open_direct_trial_deeplink(message, payload)
        return
    if payload == "support":
        from handlers.support_v2 import _render_support_home
        draft = await message.answer("🎧 پشتیبانی")
        await _render_support_home(draft, int(message.from_user.id))
        return
    if payload.startswith("plan_"):
        await _open_direct_plan_deeplink(message, int(payload[5:]))
        return
    if payload == "free_trial":
        from handlers.trial_ui_v2 import _render_root
        draft = await message.answer("🧪 انتخاب تست رایگان")
        await _render_root(draft, int(message.from_user.id))
        return
    if payload == "buy_fastly":
        from handlers.fastly_store import _home
        draft = await message.answer("🌐 فروشگاه اکانت Fastly")
        await _home(draft)
        return
    if payload == "promax" or payload.startswith("service_"):
        await _open_direct_service_deeplink(message, payload)
        return
    # Use the same entry point as the ordinary "خرید پنل نمایندگی"
    # button. Never dump all active plans into a single Telegram message:
    # service/provider, purchase method, duration and plan are already handled
    # by the canonical marketplace and KYC-protected checkout.
    from handlers.home_navigation import has_admin_account
    import config
    is_reseller = await has_admin_account(int(message.from_user.id))
    source = "a" if is_reseller else "p"
    draft = await message.answer("🛒 خرید پنل نمایندگی")
    if str(config.PANEL_PROVIDER or "").lower() == "rebecca":
        from handlers.service_marketplace import _render_provider_selection
        await _render_provider_selection(draft, source)
        return
    # Non-Rebecca installations use their existing legacy purchase callback.
    # This button delegates to that handler; no duplicate checkout logic.
    target = "admin_buy_reseller" if is_reseller else "public_buy_reseller"
    await draft.edit_text(
        "🛒 برای ورود به بخش خرید نمایندگی، دکمه زیر را انتخاب کن.",
        reply_markup=_kb([[_btn("🛒 مشاهده پلن‌های نمایندگی", target, "primary")]]),
    )
