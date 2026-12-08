"""Unlimited and volume offers share one Rebecca service without cross-contamination."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiosqlite
import httpx
import pytest
from aiogram.types import InlineKeyboardButton

import config
from database import Database
from models.schemas import PlanModel
from service_marketplace_service import ServiceMarketplaceService
from rebecca_api import RebeccaAPI, RebeccaAPIError
from rebecca_permissions import (
    standard_user_only_permissions, permissions_are_user_only,
)


def _plan(id, volume, *, cap=None, days=30, service="41"):
    return PlanModel(
        id=id, name=f"Offer {id}", plan_type="unlimited" if volume is None else "volume",
        traffic_limit_bytes=volume, per_user_traffic_limit_bytes=cap,
        time_limit_seconds=days*86400, max_users=12, price=300000,
        is_active=True, rebecca_service_ids=service,
    )


@pytest.mark.asyncio
async def test_db_migration_retains_volume_plan_and_stores_unlimited_cap(tmp_path):
    path = str(tmp_path / "plans.sqlite")
    async with aiosqlite.connect(path) as con:
        await con.execute("""
            CREATE TABLE plans(
              id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
              plan_type TEXT DEFAULT 'both', traffic_limit_bytes INTEGER,
              time_limit_seconds INTEGER,max_users INTEGER,price INTEGER,
              is_active BOOLEAN DEFAULT 1,
              allow_incremental_renewal BOOLEAN DEFAULT 1,
              rebecca_service_ids TEXT NULL
            )
        """)
        await con.execute("""
            INSERT INTO plans (name, plan_type,traffic_limit_bytes,time_limit_seconds,
             max_users,price,is_active,rebecca_service_ids)
            VALUES('old-volume','volume',107374182400,2592000,12,100000,1,'41')
        """)
        await con.commit()
    db = Database(path)
    await db.init_db()
    limit = 50*1024**3
    assert await db.add_plan(_plan(None, None, cap=limit))
    offers = await db.get_plans(only_active=True)
    assert len(offers) == 2
    assert offers[0].name == "old-volume"
    assert offers[0].per_user_traffic_limit_bytes is None
    assert offers[0].traffic_limit_bytes == 107374182400
    assert offers[1].plan_type == "unlimited"
    assert offers[1].per_user_traffic_limit_bytes == limit
    assert offers[1].traffic_limit_bytes is None
    assert await db.update_plan(offers[1].id, per_user_traffic_limit_bytes=100*1024**3)
    updated = await db.get_plan_by_id(offers[1].id)
    assert updated.per_user_traffic_limit_bytes == 100*1024**3


def test_two_traffic_offers_have_distinct_mode_in_same_service():
    products = [_plan(1,100*1024**3), _plan(2,None,cap=50*1024**3)]
    groups = ServiceMarketplaceService.group_plans_by_traffic(products)
    assert list(groups) == ["volume","unlimited"]
    assert [p.id for p in groups["volume"]] == [1]
    assert [p.id for p in groups["unlimited"]] == [2]
    assert all(ServiceMarketplaceService.plan_service_ids(p) == [41] for p in products)


@pytest.mark.asyncio
async def test_customer_selects_volume_or_unlimited_before_duration(monkeypatch):
    from handlers import service_marketplace as mod
    offers = [_plan(1,100*1024**3), _plan(2,None,cap=50*1024**3)]
    service = SimpleNamespace(id=8,rebecca_service_id=41,display_name="Direct")
    monkeypatch.setattr(mod.service_marketplace_service, "plans_for_service", AsyncMock(return_value=offers))
    monkeypatch.setattr(mod.service_marketplace_service, "get_service_by_catalog_id", AsyncMock(return_value=service))
    monkeypatch.setattr(mod.service_marketplace_service, "duration_groups_enabled", AsyncMock(return_value=True))
    monkeypatch.setattr(mod, "_render_tokens", AsyncMock(side_effect=lambda s:s))
    monkeypatch.setattr(mod, "_button", AsyncMock(side_effect=lambda label, cb, **kw: InlineKeyboardButton(text=label,callback_data=cb)))
    msg = SimpleNamespace(edit_text=AsyncMock())
    await mod._render_service_offers(msg,"p",service)
    markup = msg.edit_text.await_args.kwargs["reply_markup"]
    callbacks = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert "svcmarket:m:p:8:volume" in callbacks
    assert "svcmarket:m:p:8:unlimited" in callbacks
    assert "svcmarket:root:p" in callbacks
    cb = SimpleNamespace(
        data="svcmarket:m:p:8:unlimited",message=msg,answer=AsyncMock(),
    )
    state = SimpleNamespace(clear=AsyncMock())
    await mod.service_purchase_mode(cb,state)
    rows = msg.edit_text.await_args.kwargs["reply_markup"].inline_keyboard
    callbacks = [b.callback_data for row in rows for b in row]
    assert "public_order_2" in callbacks
    assert "public_order_1" not in callbacks
    assert "svcmarket:s:p:8" in callbacks
    await state.clear()


def test_rebecca_permissions_restrict_unlimited_user_creation():
    cap = 80*1024**3
    perms = standard_user_only_permissions(max_data_limit_per_user=cap)
    assert perms["users"]["max_data_limit_per_user"] == cap
    assert perms["users"]["allow_unlimited_data"] is False
    assert perms["sections"]["hosts"] is False
    assert perms["admin_management"]["can_edit"] is False
    assert permissions_are_user_only(perms,max_data_limit_per_user=cap)
    perms["users"]["allow_unlimited_data"] = True
    assert not permissions_are_user_only(perms,max_data_limit_per_user=cap)
    perms["users"]["allow_unlimited_data"] = False
    perms["users"]["max_data_limit_per_user"] = cap * 2
    assert not permissions_are_user_only(perms,max_data_limit_per_user=cap)
    assert standard_user_only_permissions()["users"]["allow_unlimited_data"] is True


@pytest.mark.asyncio
async def test_rebecca_admin_create_and_verify_restrictive_payload(monkeypatch):
    monkeypatch.setattr(config,"REBECCA_URL","https://rebecca.example")
    monkeypatch.setattr(config,"REBECCA_BEARER_TOKEN","mock")
    captured=[]
    cap=60*1024**3
    async def handler(request):
        captured.append(request)
        payload=json.loads(request.content)
        return httpx.Response(201,json={**payload,"status":"active"})
    tr=httpx.MockTransport(handler)
    real=httpx.AsyncClient
    monkeypatch.setattr(httpx,"AsyncClient",lambda *a, **kw: real(transport=tr,**kw))
    admin=await RebeccaAPI().create_admin_verified(
        "reseller_1","secret",42,data_limit=None,
        expire=2_000_000_000,users_limit=10,services=[41],
        max_data_limit_per_user=cap,
    )
    payload=json.loads(captured[0].content)
    assert payload["services"] == [41]
    assert payload["data_limit"] is None
    assert payload["permissions"]["users"]["max_data_limit_per_user"] == cap
    assert payload["permissions"]["users"]["allow_unlimited_data"] is False
    assert admin["role"]=="standard"


def test_rebecca_cap_verification_fails_closed_when_missing_or_bypassed():
    api=RebeccaAPI()
    payload=dict(username="agent",role="standard",status="active",telegram_id=7)
    kwargs=dict(data_limit=None,expire=None,users_limit=None,services=[41],max_data_limit_per_user=100*1024**3)
    with pytest.raises(RebeccaAPIError,match="permissions"):
        api.verify_admin(payload,"agent",7,**kwargs)
    payload["permissions"]=standard_user_only_permissions(max_data_limit_per_user=100*1024**3)
    payload["permissions"]["users"]["allow_unlimited_data"]=True
    with pytest.raises(RebeccaAPIError,match="permissions"):
        api.verify_admin(payload,"agent",7,**kwargs)


@pytest.mark.asyncio
async def test_unlimited_sales_wizard_collects_quota_before_expiry(monkeypatch):
    from handlers import sudo_handlers as mod
    monkeypatch.setattr(config,"SUDO_ADMINS",[9001])
    monkeypatch.setattr(config,"PANEL_PROVIDER","rebecca")
    state=SimpleNamespace(
        update_data=AsyncMock(),set_state=AsyncMock(),
        get_data=AsyncMock(return_value={"name":"Unlimited","plan_type":"unlimited"}),
    )
    callback=SimpleNamespace(
        data="sales_type_unlimited",from_user=SimpleNamespace(id=9001),
        message=SimpleNamespace(edit_text=AsyncMock()),answer=AsyncMock(),
    )
    await mod.sales_type_selected(callback,state)
    assert state.set_state.await_args.args[0] == mod.CreatePlanStates.waiting_for_per_user_limit
    assert state.update_data.await_args.kwargs["traffic_limit_bytes"] is None
    state.set_state.reset_mock()
    message=SimpleNamespace(
        text="50",from_user=SimpleNamespace(id=9001),
        answer=AsyncMock(),
    )
    await mod.sales_enter_per_user_traffic_limit(message,state)
    assert state.update_data.await_args.kwargs["per_user_traffic_limit_bytes"] == 50*1024**3
    assert state.set_state.await_args.args[0] == mod.CreatePlanStates.waiting_for_time



@pytest.mark.asyncio
async def test_rebecca_startup_permission_repair_preserves_existing_cap(monkeypatch):
    monkeypatch.setattr(config,"REBECCA_URL","https://rebecca.example")
    monkeypatch.setattr(config,"REBECCA_BEARER_TOKEN","mock")
    cap=75*1024**3
    permissions=standard_user_only_permissions(max_data_limit_per_user=cap)
    writes=[]
    async def handler(request):
        if request.method=="GET":
            return httpx.Response(200,json=[{
                "username":"reseller", "role":"standard", "permissions":permissions,
            }])
        writes.append(json.loads(request.content))
        return httpx.Response(200,json={
            "username":"reseller", "role":"standard",
            "permissions":writes[-1]["permissions"],
        })
    tr=httpx.MockTransport(handler)
    real=httpx.AsyncClient
    monkeypatch.setattr(httpx,"AsyncClient",lambda *a, **kw: real(transport=tr,**kw))
    admin=await RebeccaAPI().enforce_standard_user_only("reseller")
    assert admin["role"]=="standard"
    assert len(writes)==1
    assert writes[0]["permissions"]["users"]["max_data_limit_per_user"]==cap
    assert writes[0]["permissions"]["users"]["allow_unlimited_data"] is False
    assert writes[0]["permissions"]["sections"]["hosts"] is False


@pytest.mark.asyncio
async def test_rebecca_permission_repair_refuses_to_erase_unreadable_cap(monkeypatch):
    monkeypatch.setattr(config,"REBECCA_URL","https://rebecca.example")
    monkeypatch.setattr(config,"REBECCA_BEARER_TOKEN","mock")
    writes=[]
    async def handler(request):
        if request.method=="GET":
            return httpx.Response(200,json=[{"username":"reseller","role":"standard"}])
        writes.append(request)
        return httpx.Response(200,json={})
    tr=httpx.MockTransport(handler)
    real=httpx.AsyncClient
    monkeypatch.setattr(httpx,"AsyncClient",lambda *a, **kw: real(transport=tr,**kw))
    with pytest.raises(RebeccaAPIError,match="Cannot safely preserve"):
        await RebeccaAPI().enforce_standard_user_only("reseller")
    assert not writes


def test_unlimited_checkout_discloses_max_end_user_quota():
    from checkout_presentation import plan_summary
    unlimited = _plan(2, None, cap=100*1024**3)
    finite = _plan(1, 200*1024**3)
    assert "سقف حجم قابل تعیین برای هر کاربر" in plan_summary(unlimited)
    assert "100 GB" in plan_summary(unlimited)
    assert "سقف حجم قابل تعیین برای هر کاربر" not in plan_summary(finite)
