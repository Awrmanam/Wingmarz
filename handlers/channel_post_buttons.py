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

logger = logging.getLogger(__name__)
post_buttons_router = Router(name="post_buttons")
MAX_BUTTONS = 100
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
        current.append(InlineKeyboardButton(
            text=item["title"], url=url, style=item.get("style") or None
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
        lines.append(f"{idx}. {escape(item['title'])} — {dest}")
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
                                      "style": button.style})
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
    if destination == "external":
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
    buttons = list(data.get("buttons", []))
    if len(buttons) >= MAX_BUTTONS:
        return await callback.answer("تعداد دکمه‌ها به سقف رسید.", show_alert=True)
    buttons.append({"title": data["pending_title"], "url": data["pending_url"],
                    "style": None if style == "default" else style})
    await state.update_data(buttons=buttons, pending_title=None, pending_url=None)
    await state.set_state(None)
    await _editor(callback.message, state)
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


@post_buttons_router.message(
    F.chat.type == "private",
    F.text.regexp(r"^/start(?:@\w+)?\s+(?:buy_reseller|buy_fastly|free_trial|promax|service_[1-9]\d*)\s*$"),
)
async def channel_purchase_deeplink(message: Message, state: FSMContext):
    """Reuse the existing checkout callbacks and the protected Fastly storefront."""
    await state.clear()
    payload = (message.text or "").split()[-1]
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
