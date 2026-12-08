from __future__ import annotations

from html import escape
from typing import Any

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

import config
from product_catalog import product_catalog
from purchase_ui_text import purchase_message
from rebecca_catalog import get_service
from service_marketplace_service import service_marketplace_service
from style_engine import style_engine


plan_storefront_router = Router(name="plan_storefront")


async def _button(
    text: str,
    callback_data: str,
    *,
    icon_key: str | None = None,
    fallback: str | None = None,
):
    return await style_engine.styled_button(
        text,
        callback_data=callback_data,
        icon_key=icon_key,
        fallback=fallback,
    )


def _home_callback(source: str) -> str:
    return "back_to_admin_main" if source == "a" else "public_back_main"


def _plan_callback(source: str, plan_id: int) -> str:
    return f"admin_order_{int(plan_id)}" if source == "a" else f"public_order_{int(plan_id)}"


def _traffic_text(value: int | None) -> str:
    if not value:
        return "نامحدود"
    return f"{float(value) / (1024 ** 3):g} GB"


def _duration_text(value: int | None) -> str:
    if not value:
        return "نامحدود"
    return service_marketplace_service.duration_label(int(value))


def _users_text(value: int | None) -> str:
    return "نامحدود" if value is None else str(int(value))


async def _categories() -> list[Any]:
    return await product_catalog.categories(active_only=True, sellable_only=True)


async def _panel_heading(category: Any) -> str:
    """Panel title without generic folder clutter.

    A configured Premium Emoji is shown; otherwise the clean service name is enough.
    """
    icon_key = await product_catalog.resolve_panel_icon_key(category)
    icon = await style_engine.render_emoji(icon_key, fallback="") if icon_key else ""
    prefix = f"{icon} " if icon else ""
    return f"{prefix}<b>{escape(category.name)}</b>"


async def _render_storefront(message: Message, source: str) -> None:
    categories = await _categories()
    if not categories:
        await message.edit_text(
            str(config.MESSAGES.get("sales_empty", "فعلاً پلن کاملی برای خرید آماده نیست.")),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                await _button("بازگشت", f"buyflow:method:{source}", icon_key="back", fallback="⬅️")
            ]]),
        )
        return

    rows = []
    for category in categories:
        icon_key = await product_catalog.resolve_panel_icon_key(category)
        rows.append([
            await _button(
                category.name,
                f"planmarket:c:{source}:{category.id}",
                icon_key=icon_key,
                fallback=None,
            )
        ])
    rows.append([
        await _button("روش خرید", f"buyflow:method:{source}", icon_key="back", fallback="⬅️")
    ])
    await message.edit_text(
        await purchase_message("sales_purchase_fixed_services"),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


async def _render_category(message: Message, source: str, category_id: int) -> None:
    category = await product_catalog.get_category(category_id)
    if not category or not category.is_active or not category.provider_enabled:
        await message.edit_text("این پنل در حال حاضر فعال نیست.")
        return
    plans = await product_catalog.plans_for_category(category_id, only_active=True)
    if not plans:
        await message.edit_text(
            "فعلاً پلن فعالی برای این پنل وجود ندارد.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                await _button("بازگشت", f"planmarket:root:{source}", fallback="⬅️")
            ]]),
        )
        return

    modes = service_marketplace_service.group_plans_by_traffic(plans)
    if len(modes) > 1:
        await _render_traffic_mode_choice(message, source, category_id, category)
        return
    grouping = await service_marketplace_service.duration_groups_enabled()
    groups = service_marketplace_service.group_plans_by_duration(plans)
    if grouping and len(groups) > 1:
        rows = [
            [await _button(group.label, f"planmarket:d:{source}:{category_id}:{group.key}", icon_key="calendar", fallback="🗓")]
            for group in groups
        ]
        rows.append([await _button("بازگشت", f"planmarket:root:{source}", icon_key="back", fallback="⬅️")])
        body = await purchase_message(
            "sales_purchase_duration",
            service=await _panel_heading(category),
            description=(f"\n\n{escape(category.description)}" if category.description else ""),
        )
        await message.edit_text(body, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
        return

    await _render_plan_list(message, source, category_id, plans)


async def _render_traffic_mode_choice(
    message: Message, source: str, category_id: int, category: Any,
) -> None:
    rows = [
        [await _button("📦 پلن‌های حجمی", f"planmarket:m:{source}:{category_id}:volume")],
        [await _button("♾ پلن‌های نامحدود", f"planmarket:m:{source}:{category_id}:unlimited")],
        [await _button("بازگشت", f"planmarket:root:{source}", icon_key="back", fallback="⬅️")],
    ]
    await message.edit_text(
        f"{await _panel_heading(category)}\n\n"
        "نوع پلن را انتخاب کن. هر دو مدل روی همین سرویس ارائه می‌شوند.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


async def _render_traffic_mode_plans(
    message: Message, source: str, category_id: int, mode: str,
) -> None:
    category = await product_catalog.get_category(category_id)
    if not category or not category.is_active or not category.provider_enabled:
        await message.edit_text("این سرویس دیگر فعال نیست.")
        return
    plans = service_marketplace_service.group_plans_by_traffic(
        await product_catalog.plans_for_category(category_id, only_active=True)
    ).get(mode, [])
    if not plans:
        await message.edit_text("پلنی برای این مدل وجود ندارد.")
        return
    groups = service_marketplace_service.group_plans_by_duration(plans)
    if await service_marketplace_service.duration_groups_enabled() and len(groups) > 1:
        rows = [
            [await _button(
                group.label,
                f"planmarket:md:{source}:{category_id}:{mode}:{group.key}",
                icon_key="calendar",fallback="🗓",
            )] for group in groups
        ]
        rows.append([await _button(
            "بازگشت", f"planmarket:c:{source}:{category_id}",
            icon_key="back",fallback="⬅️",
        )])
        await message.edit_text(
            await purchase_message(
                "sales_purchase_duration",
                service=await _panel_heading(category),
                description=(f"\n\n{escape(category.description)}"
                             if category.description else ""),
            ),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        )
        return
    await _render_plan_list(
        message, source, category_id, plans, mode=mode,
        back_callback=f"planmarket:c:{source}:{category_id}",
    )


async def _render_plan_list(
    message: Message,
    source: str,
    category_id: int,
    plans: list[Any],
    *,
    duration_key: str | None = None,
    duration_label: str | None = None,
    mode: str | None = None,
    back_callback: str | None = None,
) -> None:
    category = await product_catalog.get_category(category_id)
    if not category:
        await message.edit_text("این پنل دیگر موجود نیست.")
        return
    rows = []
    for plan in plans:
        rows.append([
            await _button(
                f"{'♾' if service_marketplace_service.plan_traffic_mode(plan) == 'unlimited' else '📦'} {plan.name} · {int(plan.price or 0):,} ت",
                (f"planmarket:mp:{source}:{category_id}:{int(plan.id)}:{mode}:{duration_key or '-'}"
                 if mode is not None else
                 f"planmarket:p:{source}:{category_id}:{int(plan.id)}:{duration_key or '-'}"),
                icon_key="plan",
                fallback=None,
            )
        ])
    back = (back_callback or
            (f"planmarket:md:{source}:{category_id}:{mode}:{duration_key}"
             if mode is not None and duration_key else
             f"planmarket:m:{source}:{category_id}:{mode}" if mode is not None else
             f"planmarket:c:{source}:{category_id}" if duration_key else
             f"planmarket:root:{source}"))
    rows.append([await _button("بازگشت", back, icon_key="back", fallback="⬅️")])
    body = await purchase_message(
        "sales_purchase_plan_list",
        service=await _panel_heading(category),
        duration=(f"\n🗓 {escape(duration_label)}" if duration_label else ""),
    )
    await message.edit_text(body, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


async def _render_plan_detail(
    message: Message,
    source: str,
    category_id: int,
    plan_id: int,
    duration_key: str | None,
    mode: str | None = None,
) -> None:
    category = await product_catalog.get_category(category_id)
    from database import db
    plan = await db.get_plan_by_id(plan_id)
    if not category or not category.is_active or not category.provider_enabled or not plan or not plan.is_active:
        await message.edit_text("این پلن دیگر برای فروش فعال نیست.")
        return
    if (mode is not None and service_marketplace_service.plan_traffic_mode(plan) != mode):
        await message.edit_text("این پلن دیگر در این دسته قرار ندارد.")
        return
    if category.rebecca_service_id not in service_marketplace_service.plan_service_ids(plan):
        await message.edit_text("این پلن دیگر برای این پنل تعریف نشده است.")
        return
    description = await product_catalog.plan_description(plan_id)
    body = (
        f"📦 <b>{escape(plan.name)}</b>\n"
        f"{await _panel_heading(category)}\n\n"
    )
    if description:
        body += f"{escape(description)}\n\n"
    body += (
        f"📊 حجم کل پنل: <b>{_traffic_text(plan.traffic_limit_bytes)}</b>\n"
        + (f"⚖️ سقف هر کاربر: <b>{int(plan.per_user_traffic_limit_bytes)/(1024**3):g} GB</b>\n"
           if plan.traffic_limit_bytes is None and getattr(plan,"per_user_traffic_limit_bytes",None)
           else "")
        + f"🗓 مدت: <b>{_duration_text(plan.time_limit_seconds)}</b>\n"
        f"👥 کاربران: <b>{_users_text(plan.max_users)}</b>\n"
        f"💵 قیمت: <b>{int(plan.price or 0):,} تومان</b>"
    )
    if mode is not None:
        back = (f"planmarket:md:{source}:{category_id}:{mode}:{duration_key}"
                if duration_key and duration_key != "-" else
                f"planmarket:m:{source}:{category_id}:{mode}")
    elif duration_key and duration_key != "-":
        back = f"planmarket:d:{source}:{category_id}:{duration_key}"
    else:
        back = f"planmarket:c:{source}:{category_id}"
    rows = [
        [await _button("انتخاب این پلن", _plan_callback(source, plan_id), icon_key="success", fallback="✅")],
        [await _button("بازگشت", back, icon_key="back", fallback="⬅️")],
    ]
    await message.edit_text(body, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@plan_storefront_router.callback_query(F.data == "admin_buy_reseller")
async def plan_storefront_admin(callback: CallbackQuery, state: FSMContext):
    if config.PANEL_PROVIDER != "rebecca":
        return
    await state.clear()
    # This router is registered before the PAYG/service marketplace routers.
    # Delegate the entry point explicitly so buyers reach the PAYG-aware flow
    # instead of being trapped in the legacy fixed-plan-only storefront.
    from handlers.service_marketplace import _render_provider_selection
    await _render_provider_selection(callback.message, "a")
    await callback.answer()


@plan_storefront_router.callback_query(F.data == "public_buy_reseller")
async def plan_storefront_public(callback: CallbackQuery, state: FSMContext):
    if config.PANEL_PROVIDER != "rebecca":
        return
    await state.clear()
    from handlers.service_marketplace import _render_provider_selection
    await _render_provider_selection(callback.message, "p")
    await callback.answer()


@plan_storefront_router.callback_query(F.data.startswith("planmarket:root:"))
async def plan_storefront_root(callback: CallbackQuery, state: FSMContext):
    source = (callback.data or "").rsplit(":", 1)[-1]
    if source not in {"a", "p"} or config.PANEL_PROVIDER != "rebecca":
        return
    await state.clear()
    await _render_storefront(callback.message, source)
    await callback.answer()


@plan_storefront_router.callback_query(F.data.startswith("svcmarket:root:"))
async def old_service_root_compat(callback: CallbackQuery, state: FSMContext):
    """Old fixed-service root buttons now enter the billing-first wizard."""
    source = (callback.data or "").rsplit(":", 1)[-1]
    if source not in {"a", "p"} or config.PANEL_PROVIDER != "rebecca":
        return
    await state.clear()
    from handlers.payg_offers import render_purchase_method
    await render_purchase_method(callback.message, source)
    await callback.answer()


@plan_storefront_router.callback_query(F.data.startswith("planmarket:c:"))
async def plan_storefront_category(callback: CallbackQuery, state: FSMContext):
    parts = (callback.data or "").split(":")
    if len(parts) != 4 or parts[2] not in {"a", "p"}:
        await callback.answer("نامعتبر", show_alert=True)
        return
    await state.clear()
    await _render_category(callback.message, parts[2], int(parts[3]))
    await callback.answer()


@plan_storefront_router.callback_query(F.data.startswith("planmarket:m:"))
async def plan_storefront_traffic_mode(callback: CallbackQuery, state: FSMContext):
    parts = (callback.data or "").split(":")
    if len(parts) != 5 or parts[2] not in {"a","p"} or parts[4] not in {"volume","unlimited"}:
        return await callback.answer("انتخاب نامعتبر است.", show_alert=True)
    try:
        category_id = int(parts[3])
    except ValueError:
        return await callback.answer("شناسه نامعتبر است.", show_alert=True)
    await state.clear()
    await _render_traffic_mode_plans(callback.message, parts[2], category_id, parts[4])
    await callback.answer()


@plan_storefront_router.callback_query(F.data.startswith("planmarket:md:"))
async def plan_storefront_traffic_mode_duration(callback: CallbackQuery, state: FSMContext):
    parts = (callback.data or "").split(":")
    if (len(parts) != 6 or parts[2] not in {"a","p"}
            or parts[4] not in {"volume","unlimited"}):
        return await callback.answer("انتخاب نامعتبر است.", show_alert=True)
    source, mode, key = parts[2], parts[4], parts[5]
    try:
        category_id = int(parts[3])
    except ValueError:
        return await callback.answer("شناسه نامعتبر است.", show_alert=True)
    plans = service_marketplace_service.group_plans_by_traffic(
        await product_catalog.plans_for_category(category_id, only_active=True)
    ).get(mode, [])
    groups = {
        group.key:group for group in service_marketplace_service.group_plans_by_duration(plans)
    }
    group = groups.get(key)
    if not group:
        return await callback.answer("این دسته دیگر فعال نیست.", show_alert=True)
    await state.clear()
    await _render_plan_list(
        callback.message, source, category_id, list(group.plans),
        duration_key=key, duration_label=group.label, mode=mode,
    )
    await callback.answer()


@plan_storefront_router.callback_query(F.data.startswith("planmarket:mp:"))
async def plan_storefront_mode_plan(callback: CallbackQuery, state: FSMContext):
    parts = (callback.data or "").split(":")
    if (len(parts) != 7 or parts[2] not in {"a","p"}
            or parts[5] not in {"volume","unlimited"}):
        return await callback.answer("انتخاب نامعتبر است.", show_alert=True)
    try:
        category_id, plan_id = int(parts[3]), int(parts[4])
    except ValueError:
        return await callback.answer("شناسه نامعتبر است.", show_alert=True)
    await state.clear()
    await _render_plan_detail(
        callback.message, parts[2], category_id, plan_id,
        None if parts[6] == "-" else parts[6],mode=parts[5],
    )
    await callback.answer()


@plan_storefront_router.callback_query(F.data.startswith("planmarket:d:"))
async def plan_storefront_duration(callback: CallbackQuery, state: FSMContext):
    parts = (callback.data or "").split(":")
    if len(parts) != 5 or parts[2] not in {"a", "p"}:
        await callback.answer("نامعتبر", show_alert=True)
        return
    source, category_id, key = parts[2], int(parts[3]), parts[4]
    plans = await product_catalog.plans_for_category(category_id, only_active=True)
    groups = {item.key: item for item in service_marketplace_service.group_plans_by_duration(plans)}
    group = groups.get(key)
    if not group:
        await callback.answer("این دسته زمانی دیگر موجود نیست.", show_alert=True)
        return
    await state.clear()
    await _render_plan_list(
        callback.message,
        source,
        category_id,
        list(group.plans),
        duration_key=group.key,
        duration_label=group.label,
    )
    await callback.answer()


@plan_storefront_router.callback_query(F.data.startswith("planmarket:p:"))
async def plan_storefront_plan(callback: CallbackQuery, state: FSMContext):
    parts = (callback.data or "").split(":")
    if len(parts) != 6 or parts[2] not in {"a", "p"}:
        await callback.answer("نامعتبر", show_alert=True)
        return
    source, category_id, plan_id = parts[2], int(parts[3]), int(parts[4])
    duration_key = None if parts[5] == "-" else parts[5]
    await state.clear()
    await _render_plan_detail(callback.message, source, category_id, plan_id, duration_key)
    await callback.answer()


@plan_storefront_router.callback_query(F.data.startswith("svcmarket:s:"))
async def old_service_button_compat(callback: CallbackQuery, state: FSMContext):
    """Old already-sent service buttons are translated to the canonical panel identity."""
    parts = (callback.data or "").split(":")
    if len(parts) != 4 or parts[2] not in {"a", "p"} or config.PANEL_PROVIDER != "rebecca":
        return
    try:
        old_service = await get_service(int(parts[3]))
    except ValueError:
        old_service = None
    if not old_service:
        await callback.answer("این گزینه قدیمی شده؛ دوباره وارد خرید شوید.", show_alert=True)
        return
    category = await product_catalog.get_category_by_service(old_service.rebecca_service_id)
    if not category or not category.is_active or not category.provider_enabled:
        await callback.answer("این پنل در حال حاضر فعال نیست.", show_alert=True)
        return
    await state.clear()
    await _render_category(callback.message, parts[2], category.id)
    await callback.answer()
