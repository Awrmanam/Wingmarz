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
