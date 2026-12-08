"""Regression coverage for the *active* product_center and plan_storefront routers."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiosqlite
import pytest
from aiogram.types import InlineKeyboardButton

import config
from models.schemas import PlanModel
from product_catalog import ProductCatalogService
from service_marketplace_service import service_marketplace_service


def _category():
    return SimpleNamespace(
        id=8, rebecca_service_id=41, name="Direct",
        description="",is_active=True,provider_enabled=True,
        provider_name="Direct",
    )


def _offers():
    return [
        PlanModel(id=1,name="Direct 100GB",plan_type="volume",
                  traffic_limit_bytes=100*1024**3,time_limit_seconds=30*86400,
                  max_users=12,price=300000,rebecca_service_ids="41"),
        PlanModel(id=2,name="Direct unlimited",plan_type="unlimited",
                  traffic_limit_bytes=None,per_user_traffic_limit_bytes=50*1024**3,
                  time_limit_seconds=30*86400,max_users=12,price=450000,
                  rebecca_service_ids="41"),
    ]


def _fake_button(label, callback, **kwargs):
    return InlineKeyboardButton(text=str(label),callback_data=callback)


@pytest.mark.asyncio
async def test_primary_storefront_routes_both_modes_on_one_category(monkeypatch):
    from handlers import plan_storefront as mod
    cat = _category()
    monkeypatch.setattr(mod.product_catalog,"get_category",AsyncMock(return_value=cat))
    monkeypatch.setattr(mod.product_catalog,"plans_for_category",AsyncMock(return_value=_offers()))
    monkeypatch.setattr(mod, "_panel_heading",AsyncMock(return_value="<b>Direct</b>"))
    monkeypatch.setattr(mod, "_button",AsyncMock(side_effect=_fake_button))
    monkeypatch.setattr(mod.service_marketplace_service,"duration_groups_enabled",AsyncMock(return_value=True))
    msg=SimpleNamespace(edit_text=AsyncMock())
    await mod._render_category(msg,"p",8)
    callbacks=[
        b.callback_data for row in msg.edit_text.await_args.kwargs["reply_markup"].inline_keyboard
        for b in row
    ]
    assert callbacks == [
        "planmarket:m:p:8:volume",
        "planmarket:m:p:8:unlimited",
        "planmarket:root:p",
    ]
    cb=SimpleNamespace(
        data="planmarket:m:p:8:unlimited",message=msg,answer=AsyncMock()
    )
    state=SimpleNamespace(clear=AsyncMock())
    await mod.plan_storefront_traffic_mode(cb,state)
    callbacks=[
        b.callback_data for row in msg.edit_text.await_args.kwargs["reply_markup"].inline_keyboard
        for b in row
    ]
    assert "planmarket:mp:p:8:2:unlimited:-" in callbacks
    assert "planmarket:mp:p:8:1:volume:-" not in callbacks
    assert "planmarket:c:p:8" in callbacks


@pytest.mark.asyncio
async def test_primary_mode_plan_detail_discloses_cap_and_returns_to_mode(monkeypatch):
    from handlers import plan_storefront as mod
    from database import db
    cat=_category()
    monkeypatch.setattr(mod.product_catalog,"get_category",AsyncMock(return_value=cat))
    monkeypatch.setattr(mod.product_catalog,"plan_description",AsyncMock(return_value=""))
    monkeypatch.setattr(db,"get_plan_by_id",AsyncMock(return_value=_offers()[1]))
    monkeypatch.setattr(mod,"_panel_heading",AsyncMock(return_value="<b>Direct</b>"))
    monkeypatch.setattr(mod,"_button",AsyncMock(side_effect=_fake_button))
    msg=SimpleNamespace(edit_text=AsyncMock())
    cb=SimpleNamespace(
        data="planmarket:mp:p:8:2:unlimited:-",
        message=msg,answer=AsyncMock()
    )
    await mod.plan_storefront_mode_plan(cb,SimpleNamespace(clear=AsyncMock()))
    args=msg.edit_text.await_args
    assert "50 GB" in args.args[0]
    callbacks=[
        b.callback_data for row in args.kwargs["reply_markup"].inline_keyboard
        for b in row
    ]
    assert "public_order_2" in callbacks
    assert "planmarket:m:p:8:unlimited" in callbacks


@pytest.mark.asyncio
async def test_primary_editor_asks_user_cap_only_for_unlimited(monkeypatch):
    from handlers import product_center as mod
    msg=SimpleNamespace(text="0",answer=AsyncMock())
    state=SimpleNamespace(update_data=AsyncMock(),set_state=AsyncMock())
    await mod.product_new_traffic(msg,state)
    assert state.set_state.await_args.args[0] == mod.ProductEditStates.create_per_user_cap
    msg.text="50"
    await mod.product_new_per_user_cap(msg,state)
    assert state.update_data.await_args.kwargs["pc_new_per_user_cap"] == 50*1024**3
    assert state.set_state.await_args.args[0] == mod.ProductEditStates.create_days

    state.update_data.reset_mock()
    msg.text="100"
    await mod.product_new_traffic(msg,state)
    assert state.update_data.await_args.kwargs["pc_new_per_user_cap"] is None
    assert state.set_state.await_args.args[0] == mod.ProductEditStates.create_days


@pytest.mark.asyncio
async def test_primary_catalog_creation_and_conversion_clears_cap(tmp_path,monkeypatch):
    from database import Database
    path = str(tmp_path/"shop.sqlite")
    db=Database(path)
    await db.init_db()
    catalog=ProductCatalogService(path)
    monkeypatch.setattr(catalog,"get_category",AsyncMock(return_value=_category()))
    # Standalone DB has no Rebecca service catalog, so the existing
    # product_catalog.ensure_schema safely initializes presentation tables.
    new=await catalog.create_plan(
        category_id=8,name="Unlimited",description="Test",
        price=450000,traffic_bytes=None,duration_seconds=30*86400,
        max_users=12,per_user_traffic_limit_bytes=50*1024**3,
    )
    async with aiosqlite.connect(path) as con:
        async with con.execute(
            "SELECT plan_type,traffic_limit_bytes,per_user_traffic_limit_bytes,rebecca_service_ids "
            "FROM plans WHERE id=?",(new,),
        ) as cur:
            assert await cur.fetchone() == ("unlimited",None,50*1024**3,"41")
    assert await catalog.update_plan_field(new,"traffic_limit_bytes",100*1024**3)
    async with aiosqlite.connect(path) as con:
        async with con.execute(
            "SELECT plan_type,per_user_traffic_limit_bytes FROM plans WHERE id=?",(new,),
        ) as cur:
            assert await cur.fetchone() == ("volume",None)
    with pytest.raises(ValueError,match="فقط برای پلن نامحدود"):
        await catalog.update_plan_field(new,"per_user_traffic_limit_bytes",100*1024**3)



@pytest.mark.asyncio
async def test_direct_admin_sees_existing_volume_and_unlimited_shortcut(monkeypatch):
    from handlers import product_center as mod
    cat = _category()
    monkeypatch.setattr(mod.product_catalog, "get_category", AsyncMock(return_value=cat))
    monkeypatch.setattr(mod.product_catalog, "plans_for_category", AsyncMock(return_value=_offers()))
    monkeypatch.setattr(mod, "_button", AsyncMock(side_effect=_fake_button))
    msg = SimpleNamespace(edit_text=AsyncMock())
    await mod._category_detail(msg, 8)
    args = msg.edit_text.await_args
    assert "حجمی فعال: <b>1</b>" in args.args[0]
    assert "نامحدود فعال: <b>1</b>" in args.args[0]
    callbacks = [
        b.callback_data for row in args.kwargs["reply_markup"].inline_keyboard
        for b in row
    ]
    assert "pc:new:8" in callbacks
    assert "pc:newunlimited:8" in callbacks


@pytest.mark.asyncio
async def test_direct_unlimited_shortcut_keeps_original_service_and_skips_volume(monkeypatch):
    from handlers import product_center as mod
    monkeypatch.setattr(config, "PANEL_PROVIDER", "rebecca")
    monkeypatch.setattr(mod, "_deny", AsyncMock(return_value=False))
    monkeypatch.setattr(mod.product_catalog, "get_category", AsyncMock(return_value=_category()))
    msg = SimpleNamespace(edit_text=AsyncMock())
    callback = SimpleNamespace(
        data="pc:newunlimited:8",
        from_user=SimpleNamespace(id=9001), message=msg,
        answer=AsyncMock(),
    )
    state = SimpleNamespace(
        clear=AsyncMock(), update_data=AsyncMock(),
        set_state=AsyncMock(),
        get_data=AsyncMock(return_value={"pc_new_force_unlimited": True}),
    )
    await mod.product_center_new_unlimited(callback, state)
    state.clear.assert_awaited_once()
    state.update_data.assert_awaited_once_with(
        pc_category_id=8,
        pc_new_force_unlimited=True,
        pc_new_traffic=None,
        pc_new_per_user_cap=None,
    )
    assert state.set_state.await_args.args[0] == mod.ProductEditStates.create_name
    assert "Direct" in msg.edit_text.await_args.args[0]
    assert "پلن‌های حجمی فعلی حذف یا تغییر نمی‌کنند" in msg.edit_text.await_args.args[0]

    new_price = SimpleNamespace(text="450000", answer=AsyncMock())
    state.set_state.reset_mock()
    await mod.product_new_price(new_price, state)
    assert state.set_state.await_args.args[0] == mod.ProductEditStates.create_per_user_cap
    assert "سقف حجم هر کاربر" in new_price.answer.await_args.args[0]
    state.update_data.assert_any_await(pc_new_traffic=None)

    state.set_state.reset_mock()
    new_cap = SimpleNamespace(text="50", answer=AsyncMock())
    await mod.product_new_per_user_cap(new_cap, state)
    assert state.update_data.await_args.kwargs["pc_new_per_user_cap"] == 50 * 1024**3
    assert state.set_state.await_args.args[0] == mod.ProductEditStates.create_days


@pytest.mark.asyncio
async def test_direct_unlimited_shortcut_refuses_disabled_rebecca_category(monkeypatch):
    from handlers import product_center as mod
    monkeypatch.setattr(config, "PANEL_PROVIDER", "rebecca")
    monkeypatch.setattr(mod, "_deny", AsyncMock(return_value=False))
    cat = _category()
    cat.is_active = False
    monkeypatch.setattr(mod.product_catalog, "get_category", AsyncMock(return_value=cat))
    callback = SimpleNamespace(
        data="pc:newunlimited:8",
        message=SimpleNamespace(edit_text=AsyncMock()),
        from_user=SimpleNamespace(id=9001),
        answer=AsyncMock(),
    )
    state = SimpleNamespace(clear=AsyncMock(), update_data=AsyncMock())
    await mod.product_center_new_unlimited(callback, state)
    callback.answer.assert_awaited_once()
    state.update_data.assert_not_awaited()
    callback.message.edit_text.assert_not_awaited()
