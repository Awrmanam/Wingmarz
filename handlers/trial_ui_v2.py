from __future__ import annotations

from html import escape
import math
import time
from typing import Any

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, BufferedInputFile, CopyTextButton
from trial_delivery import (
    connection_url,
    save_connections,
    load_connections,
    load_active_trial,
    load_latest_connections,
)

import config


# Register these defaults before PremiumUIService is first constructed. They then
# behave exactly like the older config.MESSAGES entries: persisted overrides are
# restored on startup and can be edited from the UI editor.
from message_catalog import TRIAL_UI_DEFAULTS

from database import db
from operations_service import OperationsError, operations_service
from premium_ui_service import premium_ui_service
from product_catalog import product_catalog
from service_marketplace_service import service_marketplace_service
from style_engine import style_engine
from trial_experience_service import trial_experience_service
from utils.notify import format_traffic_size


trial_ui_v2_router = Router(name="trial_ui_v2")


class TrialPanelV2States(StatesGroup):
    username = State()


async def _button(
    text: str,
    callback_data: str | None = None,
    *,
    url: str | None = None,
    icon_key: str | None = None,
    fallback: str | None = None,
):
    kwargs: dict[str, Any] = {}
    if callback_data is not None:
        kwargs["callback_data"] = callback_data
    if url is not None:
        kwargs["url"] = url
    return await style_engine.styled_button(
        text,
        icon_key=icon_key,
        fallback=fallback,
        **kwargs,
    )


async def _template(key: str, **values: Any) -> str:
    body = str(config.MESSAGES.get(key, TRIAL_UI_DEFAULTS.get(key, "")))
    # Deliberately use literal replacement instead of str.format so
    # {emoji:key} placeholders survive until PremiumUIService renders them.
    for name, value in values.items():
        body = body.replace("{" + str(name) + "}", escape(str(value)))
    return await premium_ui_service.render_placeholders(body)


async def _home_callback(user_id: int) -> str:
    return "back_to_admin_main" if await db.is_admin_authorized(int(user_id)) else "public_back_main"


async def _active_config_result(user_id: int, service_id: int | None = None) -> dict[str, Any] | None:
    """Rebuild the delivery card for the caller's still-active config trial.

    Trial issuance is recorded in ``trial_issues``. Reopening it must never issue
    a second Rebecca user or touch cooldown state. The subscription URL is read
    from the owner-bound issue row; private fallback links are also owner-bound.
    """
    if str(config.PANEL_PROVIDER or "").lower() != "rebecca":
        return None
    issue = await load_active_trial(int(user_id), provider="rebecca", service_id=service_id)
    if not issue:
        return None
    expire_at = int(issue.get("expire_at") or 0)
    if expire_at <= int(time.time()):
        return None
    settings = await operations_service.get_trial_settings()
    subscription_url = connection_url(issue.get("subscription_url"))
    links: list[str] = []
    if not subscription_url:
        links = await load_latest_connections(int(user_id), expires_after=int(time.time()))
    return {
        "provider": "rebecca",
        "service_id": issue.get("service_id"),
        "service_name": "",
        "username": str(issue.get("provider_username") or ""),
        "subscription_url": subscription_url,
        "links": links,
        "expire_at": expire_at,
        "traffic_bytes": int(settings["traffic_bytes"]),
        "reopened": True,
    }


async def _trial_service_rows(trial_type: str) -> list[list[Any]]:
    """Build trial choices from the same central panel identity used elsewhere.

    Rebecca's provider/inbound name remains internal. The owner-defined panel
    name and its matching Premium Emoji are the only identity shown here.
    """
    services = await service_marketplace_service.trial_services(trial_type)
    rows: list[list[Any]] = []
    for service in services:
        category = await product_catalog.get_category_by_service(service.rebecca_service_id)
        if not category or not category.is_active or not category.provider_enabled:
            continue
        callback_data = (
            f"trialv2:cfg:{int(service.id)}"
            if trial_type == "config"
            else f"trialv2:panel:{int(service.id)}"
        )
        icon_key = await product_catalog.resolve_panel_icon_key(category)
        rows.append([
            await _button(
                category.name,
                callback_data,
                icon_key=icon_key,
                # Do not inject a generic folder icon for services without a
                # configured Premium Emoji. The visible panel name should stay
                # clean; a real service icon appears automatically when mapped.
                fallback=None,
            )
        ])
    return rows


async def _render_root(message: Message, user_id: int) -> None:
    rows = [
        [await _button("کانفیگ تست", "trialv2:choose:config", icon_key="test", fallback="🧪")],
        [await _button("پنل نمایندگی تست", "trialv2:choose:panel", icon_key="panel", fallback="🧩")],
        [await _button("بازگشت", await _home_callback(user_id), icon_key="back", fallback="⬅️")],
    ]
    await message.edit_text(
        await _template("trial_v2_root"),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


async def _render_service_picker(message: Message, user_id: int, trial_type: str) -> None:
    if str(config.PANEL_PROVIDER or "").lower() != "rebecca":
        from handlers.trial_experience import _render_trial_plans
        await _render_trial_plans(message, trial_type)
        return
    rows = await _trial_service_rows(trial_type)
    if not rows:
        rows.append([
            await _button("بازگشت", "trialv2:root", icon_key="back", fallback="⬅️")
        ])
        await message.edit_text(
            "⛔ در حال حاضر سرویسی برای این نوع تست فعال نیست.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        )
        return
    rows.append([await _button("بازگشت", "trialv2:root", icon_key="back", fallback="⬅️")])
    key = "trial_v2_config_select" if trial_type == "config" else "trial_v2_panel_select"
    await message.edit_text(
        await _template(key),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@trial_ui_v2_router.callback_query(F.data.in_({"svcmarket:trial", "trialv2:root"}))
async def trial_root(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await _render_root(callback.message, callback.from_user.id)
    await callback.answer()


@trial_ui_v2_router.callback_query(
    F.data.in_({"svcmarket:trial:config", "ops:configtrial:request", "ops:trial:request", "trialv2:choose:config"})
)
async def trial_config_picker(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    from trial_service_quota import per_service_enabled
    active = None if await per_service_enabled() else await _active_config_result(callback.from_user.id)
    if active:
        await render_config_result(callback.message, callback.from_user.id, active, edit=True)
        await callback.answer("تست فعال شما")
        return
    await _render_service_picker(callback.message, callback.from_user.id, "config")
    await callback.answer()


@trial_ui_v2_router.callback_query(
    F.data.in_({"svcmarket:trial:panel", "ops:paneltrial:request", "trialv2:choose:panel"})
)
async def trial_panel_picker(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await _render_service_picker(callback.message, callback.from_user.id, "panel")
    await callback.answer()


@trial_ui_v2_router.message(Command("test"))
async def trial_config_command(message: Message, state: FSMContext):
    if (str(getattr(message.chat, "type", "")).lower().split(".")[-1] != "private"
            or int(message.chat.id) != int(message.from_user.id)):
        return await message.answer("برای دریافت تست به گفتگوی خصوصی ربات برو.")
    await state.clear()
    if str(config.PANEL_PROVIDER or "").lower() != "rebecca":
        from handlers.trial_experience import public_config_trial_command
        await public_config_trial_command(message, state)
        return
    from trial_service_quota import per_service_enabled
    active = None if await per_service_enabled() else await _active_config_result(message.from_user.id)
    if active:
        await render_config_result(message, message.from_user.id, active, edit=False)
        return
    rows = await _trial_service_rows("config")
    rows.append([await _button("بازگشت", "trialv2:root", fallback="⬅️")])
    await message.answer(
        await _template("trial_v2_config_select"),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@trial_ui_v2_router.message(Command("paneltest"))
async def trial_panel_command(message: Message, state: FSMContext):
    await state.clear()
    if str(config.PANEL_PROVIDER or "").lower() != "rebecca":
        from handlers.trial_experience import public_panel_trial_command
        await public_panel_trial_command(message, state)
        return
    rows = await _trial_service_rows("panel")
    rows.append([await _button("بازگشت", "trialv2:root", fallback="⬅️")])
    await message.answer(
        await _template("trial_v2_panel_select"),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def _catalog_id(data: str | None) -> int | None:
    try:
        return int(str(data or "").rsplit(":", 1)[-1])
    except (TypeError, ValueError):
        return None


@trial_ui_v2_router.callback_query(F.data.startswith("trialv2:cfg:") | F.data.startswith("svcmarket:trialcfg:"))
async def issue_config_trial(callback: CallbackQuery, state: FSMContext):
    chat = getattr(callback.message, "chat", None)
    if (str(getattr(chat, "type", "")).lower().split(".")[-1] != "private"
            or int(getattr(chat, "id", 0)) != int(callback.from_user.id)):
        return await callback.answer("تست را فقط در گفتگوی خصوصی ربات دریافت کن.", show_alert=True)
    catalog_id = _catalog_id(callback.data)
    if not catalog_id:
        await callback.answer("نامعتبر", show_alert=True)
        return

    # Reopening is scoped to the selected service when the optional service
    # quota is enabled. The default global cooldown behavior is unchanged.
    await state.clear()
    service = await service_marketplace_service.get_service_by_catalog_id(catalog_id)
    if not service:
        await callback.answer("این سرویس دیگر فعال نیست.", show_alert=True)
        return
    from trial_service_quota import per_service_enabled
    sid = int(service.rebecca_service_id) if await per_service_enabled() else None
    active = await _active_config_result(callback.from_user.id, service_id=sid)
    if active:
        await render_config_result(callback.message, callback.from_user.id, active, edit=True)
        await callback.answer("تست فعال همین سرویس")
        return
    try:
        result = await service_marketplace_service.issue_config_trial_for_service(
            callback.from_user.id,
            service.rebecca_service_id,
        )
    except OperationsError as exc:
        await callback.answer(str(exc), show_alert=True)
        return

    await render_config_result(callback.message, callback.from_user.id, result, edit=True)
    await callback.answer("تست آماده شد")


async def render_config_result(message, user_id, result, *, edit=False):
    """Deliver one private QR card with the same connection/expiry ledger.

    The photo is optional: failing to render it must never lose the text/link
    delivery. We never reveal an account in a group or another user's chat.
    """
    chat = getattr(message, "chat", None)
    if str(getattr(chat, "type", "")).lower().split(".")[-1] != "private" or int(getattr(chat, "id", 0)) != int(user_id):
        await message.answer("برای مشاهده تست، گفتگوی خصوصی ربات را باز کنید.")
        return

    minutes = max(1, math.ceil((int(result["expire_at"]) - time.time()) / 60))
    traffic = await format_traffic_size(int(result["traffic_bytes"]))
    body = await _template("trial_v2_config_success", traffic=traffic, minutes=minutes)
    rows = []
    url = connection_url(result.get("subscription_url"))
    links = list(dict.fromkeys(str(x).strip() for x in result.get("links", []) if str(x).strip()))
    if not url:
        url = next((connection_url(x) for x in links if connection_url(x)), None)
    if url:
        rows.append([await _button("🔗 باز کردن اشتراک", url=url, icon_key="link")])
        if len(url) <= 256:
            rows.append([InlineKeyboardButton(
                text="📋 کپی لینک اشتراک", copy_text=CopyTextButton(text=url), style="primary"
            )])
    if links:
        token = await save_connections(user_id, result)
        rows.append([await _button("📥 دریافت لیست کانفیگ‌ها", f"trialv2:links:{token}")])
    elif not url:
        body += "\n\nلینک اتصال دریافت نشد؛ با پشتیبانی تماس بگیر."
    rows.append([await _button("🎧 پشتیبانی", "support:home")])
    from handlers.home_navigation import has_admin_account
    purchase = "admin_buy_reseller" if await has_admin_account(int(user_id)) else "public_buy_reseller"
    rows.append([await _button("🛒 خرید سرویس کامل", purchase)])
    rows.append([await _button("🔙 بازگشت", "trialv2:root")])
    markup = InlineKeyboardMarkup(inline_keyboard=rows)

    qr_data = url or next((link for link in links if link.startswith(
        ("vless://", "vmess://", "trojan://", "ss://", "wg://", "wireguard://")
    )), None)
    if qr_data:
        try:
            from trial_card import render_for_bot
            picture = await render_for_bot(message.bot, result, qr_data, traffic)
            # Avoid truncating HTML tags in editable caption templates.
            caption = body if len(body) <= 1024 else "✅ تست رایگان آماده شد. برای اتصال از دکمه‌های زیر استفاده کن."
            await message.answer_photo(picture, caption=caption, reply_markup=markup)
            if edit:
                try:
                    await message.edit_text("✅ تست شما در پیام جدید ارسال شد.")
                except Exception:
                    pass
            return
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Trial card rendering failed (text fallback)")

    send = message.edit_text if edit else message.answer
    await send(body, reply_markup=markup)

@trial_ui_v2_router.callback_query(F.data.startswith("trialv2:links:"))
async def trial_connection_file(callback):
    chat = getattr(callback.message, "chat", None)
    if (str(getattr(chat, "type", "")).lower().split(".")[-1] != "private"
            or int(getattr(chat, "id", 0)) != int(callback.from_user.id)):
        return await callback.answer("فایل اتصال فقط در گفتگوی خصوصی قابل دریافت است.", show_alert=True)
    links = await load_connections((callback.data or "").rsplit(":", 1)[-1], callback.from_user.id)
    if not links:
        await callback.answer("لینک منقضی شده یا متعلق به شما نیست.", show_alert=True)
        return
    await callback.message.answer_document(
        BufferedInputFile("\n".join(links).encode(), filename="connection.txt"),
        caption="فایل اتصال تست شما",
    )
    await callback.answer()


@trial_ui_v2_router.callback_query(F.data.startswith("trialv2:panel:") | F.data.startswith("svcmarket:trialpanel:"))
async def panel_trial_selected(callback: CallbackQuery, state: FSMContext):
    catalog_id = _catalog_id(callback.data)
    if not catalog_id:
        await callback.answer("نامعتبر", show_alert=True)
        return
    service = await service_marketplace_service.get_service_by_catalog_id(catalog_id)
    if not service:
        await callback.answer("این سرویس دیگر فعال نیست.", show_alert=True)
        return
    settings = await trial_experience_service.get_panel_trial_settings()
    if not settings["enabled"]:
        await callback.answer("تست پنل فعلاً غیرفعال است.", show_alert=True)
        return
    wait = await trial_experience_service.panel_trial_wait_seconds(callback.from_user.id)
    if wait > 0:
        await callback.answer(
            f"برای دریافت تست بعدی حدود {max(1, math.ceil(wait / 3600))} ساعت صبر کنید.",
            show_alert=True,
        )
        return

    await state.clear()
    await state.update_data(trial_v2_catalog_id=catalog_id)
    await state.set_state(TrialPanelV2States.username)
    await callback.message.edit_text(
        await _template("trial_v2_panel_username"),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            await _button("بازگشت", "trialv2:choose:panel", icon_key="back", fallback="⬅️")
        ]]),
    )
    await callback.answer()


@trial_ui_v2_router.message(TrialPanelV2States.username, F.text)
async def issue_panel_trial(message: Message, state: FSMContext):
    data = await state.get_data()
    catalog_id = int(data.get("trial_v2_catalog_id") or 0)
    service = await service_marketplace_service.get_service_by_catalog_id(catalog_id)
    if not service:
        await state.clear()
        await message.answer("❌ این سرویس دیگر فعال نیست.")
        return
    try:
        result = await service_marketplace_service.issue_panel_trial_for_service(
            user_id=message.from_user.id,
            service_id=service.rebecca_service_id,
            requested_username=message.text or "",
            telegram_username=message.from_user.username,
            first_name=message.from_user.first_name,
            last_name=message.from_user.last_name,
        )
    except OperationsError as exc:
        await message.answer(f"❌ {escape(str(exc))}")
        return

    await state.clear()
    remaining = max(0, int(result.get("expire_at") or 0) - int(time.time()))
    hours = max(1, math.ceil(remaining / 3600)) if remaining else 1
    body = await _template(
        "trial_v2_panel_success",
        username=result["username"],
        password=result["password"],
        hours=hours,
    )
    rows: list[list[Any]] = []
    login_url = str(result.get("login_url") or "").strip()
    if connection_url(login_url):
        rows.append([
            await _button("ورود به پنل", url=login_url, icon_key="panel", fallback="🌐")
        ])
    else:
        body += "\n\nبرای دریافت آدرس ورود با پشتیبانی تماس بگیرید."
    rows.append([await _button("بازگشت", "trialv2:root", icon_key="back", fallback="⬅️")])
    await message.answer(body, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
