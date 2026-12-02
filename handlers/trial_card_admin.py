"""Staff controls for the private trial-card background.

The bot stores a Telegram file ID, not raw media or a public URL.
"""
from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from authorization import is_staff
from database import db
from trial_card import BACKGROUND_SETTING, MAX_BACKGROUND_BYTES, render_for_bot

trial_card_admin_router = Router(name="trial_card_admin")


class TrialCardAdminState(StatesGroup):
    waiting_photo = State()


def _ok(event) -> bool:
    msg = getattr(event, "message", event)
    chat = getattr(msg, "chat", None)
    return bool(event.from_user and is_staff(int(event.from_user.id))
                and str(getattr(chat, "type", "")).lower().split(".")[-1] == "private")


def _kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🖼 تنظیم تصویر پس‌زمینه", callback_data="trialcard:upload", style="primary")],
        [InlineKeyboardButton(text="👁 پیش‌نمایش نمونه", callback_data="trialcard:preview")],
        [InlineKeyboardButton(text="🗑 حذف تصویر پس‌زمینه", callback_data="trialcard:clear")],
        [InlineKeyboardButton(text="🛡 بررسی صدورهای معلق", callback_data="trialcard:pending")],
        [InlineKeyboardButton(text="🔙 بازگشت", callback_data="cc:test")],
    ])


async def _home(message: Message, *, edit: bool):
    configured = bool(await db.get_setting(BACKGROUND_SETTING))
    text = (
        "🖼 <b>تصویر کارت تست رایگان</b>\n\n"
        f"پس‌زمینه اختصاصی: {'✅ تنظیم شده' if configured else '— پیش‌فرض تیره'}\n\n"
        "یک تصویر عمودی یا افقی ارسال کن. ربات تصویر را به نسبت مناسب برش می‌دهد، "
        "QR واقعی و جزئیات تست را روی کارت قرار می‌دهد.\n"
        "تغییر تصویر، تست‌های قبلاً صادرشده را تغییر نمی‌دهد."
    )
    if edit:
        await message.edit_text(text, reply_markup=_kb())
    else:
        await message.answer(text, reply_markup=_kb())


@trial_card_admin_router.message(Command("trialcard"), F.chat.type == "private")
async def card_admin_command(message: Message, state: FSMContext):
    if not _ok(message):
        return
    await state.clear()
    await _home(message, edit=False)


@trial_card_admin_router.callback_query(F.data == "trialcard:home")
async def card_admin_home(callback: CallbackQuery, state: FSMContext):
    if not _ok(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    await state.clear()
    await _home(callback.message, edit=True)
    await callback.answer()


@trial_card_admin_router.callback_query(F.data == "trialcard:upload")
async def card_upload_start(callback: CallbackQuery, state: FSMContext):
    if not _ok(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    await state.set_state(TrialCardAdminState.waiting_photo)
    await callback.message.answer(
        "🖼 تصویر را به صورت Photo ارسال کن (حداکثر ۸ مگابایت). "
        "تصاویر بزرگ تغییر اندازه پیدا می‌کنند.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🔙 بازگشت", callback_data="trialcard:home")
        ]]),
    )
    await callback.answer()


@trial_card_admin_router.message(TrialCardAdminState.waiting_photo, F.chat.type == "private")
async def card_upload_value(message: Message, state: FSMContext):
    if not _ok(message):
        return
    photo = message.photo[-1] if message.photo else None
    if not photo:
        return await message.answer("لطفاً عکس را به صورت Photo بفرست، نه فایل.")
    if photo.file_size and photo.file_size > MAX_BACKGROUND_BYTES:
        return await message.answer("تصویر بیش از ۸ مگابایت است.")
    if not await db.set_setting(BACKGROUND_SETTING, str(photo.file_id)):
        return await message.answer("ذخیره تصویر انجام نشد؛ دوباره امتحان کن.")
    await state.clear()
    await message.answer("✅ تصویر پس‌زمینه کارت‌های تست ذخیره شد.", reply_markup=_kb())


@trial_card_admin_router.callback_query(F.data == "trialcard:clear")
async def card_clear(callback: CallbackQuery, state: FSMContext):
    if not _ok(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    await state.clear()
    await db.set_setting(BACKGROUND_SETTING, "")
    await _home(callback.message, edit=True)
    await callback.answer("پس‌زمینه پاک شد")


@trial_card_admin_router.callback_query(F.data == "trialcard:preview")
async def card_preview(callback: CallbackQuery):
    if not _ok(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    from datetime import datetime, timezone, timedelta
    result = {
        "service_name": "ProMax", "username": "demo_trial",
        "expire_at": int((datetime.now(timezone.utc)+timedelta(hours=1)).timestamp()),
    }
    try:
        picture = await render_for_bot(callback.bot, result, "https://example.com/test", "300 MB")
        await callback.message.answer_photo(picture, caption="👁 پیش‌نمایش (QR نمونه و غیرواقعی)")
        await callback.answer()
    except Exception:
        await callback.answer("ساخت تصویر نمونه ناموفق بود؛ وضعیت Pillow و qrcode را بررسی کن.", show_alert=True)



@trial_card_admin_router.message(Command("triallocks"), F.chat.type == "private")
async def trial_lock_list(message: Message):
    if not _ok(message):
        return
    await _show_pending(message)


@trial_card_admin_router.callback_query(F.data == "trialcard:pending")
async def trial_lock_callback(callback: CallbackQuery):
    if not _ok(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    await _show_pending(callback.message)
    await callback.answer()


async def _show_pending(message: Message):
    from trial_service_quota import pending_reservations
    import time
    pending = await pending_reservations()
    rows = [
        [InlineKeyboardButton(
            text=f"کاربر {uid} · سرویس {sid}",
            callback_data=f"trialcard:unlockcheck:{uid}:{sid}",
        )] for uid, sid, _ in pending
    ]
    rows.append([InlineKeyboardButton(text="🔙 بازگشت", callback_data="trialcard:home")])
    lines = ["🛡 <b>صدورهای مبهم تست</b>", ""]
    if pending:
        for uid, sid, stamp in pending:
            elapsed = max(0, (int(time.time()) - stamp) // 60)
            lines.append(f"• {uid} / سرویس {sid} — {elapsed} دقیقه قبل")
        lines.append("\nهر قفل ممکن است نشان‌دهنده یک اکانت واقعاً صادرشده باشد.")
    else:
        lines.append("مورد در انتظار بررسی وجود ندارد.")
    await message.answer("\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@trial_card_admin_router.callback_query(F.data.startswith("trialcard:unlockcheck:"))
async def trial_lock_confirm(callback: CallbackQuery):
    if not _ok(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    try:
        _, _, uid, sid = (callback.data or "").split(":")
        uid, sid = int(uid), int(sid)
        if uid <= 0 or sid <= 0:
            raise ValueError
    except (ValueError, TypeError):
        return await callback.answer("شناسه نامعتبر.", show_alert=True)
    await callback.message.answer(
        f"⚠️ کاربر {uid} / سرویس {sid}\n\n"
        "قبل از آزادکردن، در پنل Rebecca بررسی کن که اکانت تست "
        "واقعاً ایجاد نشده باشد. آزادکردن اشتباه می‌تواند باعث صدور دوباره شود.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(
                text="✅ بررسی کردم؛ حساب ساخته نشده",
                callback_data=f"trialcard:unlock:{uid}:{sid}", style="danger",
            )],
            [InlineKeyboardButton(text="🔙 انصراف", callback_data="trialcard:home")],
        ]),
    )
    await callback.answer()


@trial_card_admin_router.callback_query(F.data.startswith("trialcard:unlock:"))
async def trial_lock_unlock(callback: CallbackQuery):
    if not _ok(callback):
        return await callback.answer("غیرمجاز", show_alert=True)
    try:
        _, _, uid, sid = (callback.data or "").split(":")
        uid, sid = int(uid), int(sid)
        if uid <= 0 or sid <= 0:
            raise ValueError
    except (ValueError, TypeError):
        return await callback.answer("شناسه نامعتبر.", show_alert=True)
    from trial_service_quota import clear_confirmed_failure
    if await clear_confirmed_failure(uid, sid):
        await callback.message.answer("✅ قفل صدور تست آزاد شد.")
    else:
        await callback.message.answer("این درخواست دیگر در وضعیت قفل‌شده نیست.")
    await callback.answer()
