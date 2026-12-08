"""Regression tests for channel post buttons, purchase deep links and permissions."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from handlers import channel_post_buttons as mod


def run(coro):
    return asyncio.run(coro)


def _message(text):
    return SimpleNamespace(text=text, forward_origin=None)


def test_post_links_are_strict_and_support_public_private_channels():
    assert mod._parse_post(_message("https://t.me/armanstore/1234")) == ("@armanstore", 1234, False)
    assert mod._parse_post(_message("https://t.me/c/1234567890/19")) == (-1001234567890, 19, False)
    with pytest.raises(ValueError):
        mod._parse_post(_message("https://evil.example/armanstore/10"))
    with pytest.raises(ValueError):
        mod._parse_post(_message("https://t.me/armanstore"))


def test_external_urls_are_validated():
    assert mod._validate_url("https://t.me/armanstore2_bot") == "https://t.me/armanstore2_bot"
    for bad in ("javascript:alert(1)", "file:///etc/passwd", "https://a@b.example/x",
                "https://hello world", "ftp://example.com"):
        with pytest.raises(ValueError):
            mod._validate_url(bad)


def test_reseller_and_fastly_deeplinks_use_bot_username_and_blue_style():
    items = [
        {"title": "دریافت نمایندگی", "url": "reseller", "style": "primary"},
        {"title": "خرید Fastly", "url": "fastly", "style": "primary"},
        {"title": "ثبت سفارش میرزا", "url": "https://t.me/armanstore2_bot", "style": "success"},
    ]
    markup = mod._keyboard_for_post(items, "armanstore2_panel_bot", columns=2)
    assert [len(row) for row in markup.inline_keyboard] == [2, 1]
    assert markup.inline_keyboard[0][0].url == (
        "https://t.me/armanstore2_panel_bot?start=buy_reseller"
    )
    assert markup.inline_keyboard[0][1].url == (
        "https://t.me/armanstore2_panel_bot?start=buy_fastly"
    )
    assert markup.inline_keyboard[0][0].style == "primary"
    assert markup.inline_keyboard[1][0].style == "success"


@pytest.mark.asyncio
async def test_channel_edit_permission_is_required():
    bot = SimpleNamespace(
        get_chat=AsyncMock(return_value=SimpleNamespace(type="channel", id=-100123)),
        get_me=AsyncMock(return_value=SimpleNamespace(id=42)),
        get_chat_member=AsyncMock(return_value=SimpleNamespace(
            status="administrator", can_edit_messages=False)),
    )
    with pytest.raises(ValueError, match="مجوز"):
        await mod._check_channel(bot, -100123)
    bot.get_chat_member.return_value.can_edit_messages = True
    assert await mod._check_channel(bot, -100123) == -100123


@pytest.mark.asyncio
async def test_apply_edits_markup_only_not_post_text(monkeypatch):
    monkeypatch.setattr(mod, "_check_channel", AsyncMock(return_value=-100123))
    monkeypatch.setattr(mod, "_owner", lambda event: True)
    bot = SimpleNamespace(
        get_me=AsyncMock(return_value=SimpleNamespace(username="armanstore2_panel_bot")),
        edit_message_reply_markup=AsyncMock(),
    )
    state = SimpleNamespace(
        get_data=AsyncMock(return_value={
            "chat_id": -100123, "message_id": 88, "columns": 1,
            "buttons": [{"title": "نمایندگی", "url": "reseller", "style": "primary"}],
        }),
        clear=AsyncMock(),
    )
    cb = SimpleNamespace(
        bot=bot, from_user=SimpleNamespace(id=1),
        message=SimpleNamespace(answer=AsyncMock()),
        answer=AsyncMock(),
    )
    await mod.post_apply(cb, state)
    bot.edit_message_reply_markup.assert_awaited_once()
    kwargs = bot.edit_message_reply_markup.await_args.kwargs
    assert kwargs["chat_id"] == -100123
    assert kwargs["message_id"] == 88
    assert kwargs["reply_markup"].inline_keyboard[0][0].style == "primary"
    state.clear.assert_awaited_once()


@pytest.mark.asyncio
async def test_post_editor_auth_requires_private_staff(monkeypatch):
    monkeypatch.setattr(mod, "is_staff", lambda uid: uid == 12)
    public = SimpleNamespace(
        from_user=SimpleNamespace(id=12),
        chat=SimpleNamespace(type="channel"),
    )
    guest = SimpleNamespace(
        from_user=SimpleNamespace(id=99),
        chat=SimpleNamespace(type="private"),
    )
    owner = SimpleNamespace(
        from_user=SimpleNamespace(id=12),
        chat=SimpleNamespace(type="private"),
    )
    assert not mod._owner(public)
    assert not mod._owner(guest)
    assert mod._owner(owner)


@pytest.mark.asyncio
async def test_fastly_deeplink_opens_real_store_not_mock_catalog(monkeypatch):
    from handlers import fastly_store
    store_home = AsyncMock()
    monkeypatch.setattr(fastly_store, "_home", store_home)
    draft = SimpleNamespace()
    msg = SimpleNamespace(text="/start buy_fastly", answer=AsyncMock(return_value=draft))
    state = SimpleNamespace(clear=AsyncMock())
    await mod.channel_purchase_deeplink(msg, state)
    store_home.assert_awaited_once_with(draft)
    state.clear.assert_awaited_once()


def test_router_registered_before_legacy_start_handlers():
    code = open("bot.py", encoding="utf-8").read()
    assert code.index("self.dp.include_router(post_buttons_router)") < code.index(
        "self.dp.include_router(fastly_router)"
    )


@pytest.mark.asyncio
async def test_reseller_deeplink_uses_canonical_rebecca_purchase_wizard(monkeypatch):
    from handlers import home_navigation, service_marketplace
    import config
    monkeypatch.setattr(config, "PANEL_PROVIDER", "rebecca")
    role = AsyncMock(return_value=True)
    wizard = AsyncMock()
    monkeypatch.setattr(home_navigation, "has_admin_account", role)
    monkeypatch.setattr(service_marketplace, "_render_provider_selection", wizard)
    draft = SimpleNamespace(edit_text=AsyncMock())
    msg = SimpleNamespace(
        text="/start buy_reseller", from_user=SimpleNamespace(id=14),
        answer=AsyncMock(return_value=draft),
    )
    state = SimpleNamespace(clear=AsyncMock())
    await mod.channel_purchase_deeplink(msg, state)
    wizard.assert_awaited_once_with(draft, "a")
    state.clear.assert_awaited_once()
    assert msg.answer.await_count == 1
    assert "پلن‌های نمایندگی" not in msg.answer.await_args.args[0]
    role.return_value = False
    wizard.reset_mock()
    await mod.channel_purchase_deeplink(msg, state)
    wizard.assert_awaited_once_with(draft, "p")


@pytest.mark.asyncio
async def test_non_rebecca_deeplink_reuses_existing_buy_callback(monkeypatch):
    from handlers import home_navigation
    import config
    monkeypatch.setattr(config, "PANEL_PROVIDER", "marzban")
    monkeypatch.setattr(home_navigation, "has_admin_account", AsyncMock(return_value=False))
    draft = SimpleNamespace(edit_text=AsyncMock())
    msg = SimpleNamespace(
        text="/start buy_reseller", from_user=SimpleNamespace(id=14),
        answer=AsyncMock(return_value=draft),
    )
    await mod.channel_purchase_deeplink(msg, SimpleNamespace(clear=AsyncMock()))
    markup = draft.edit_text.await_args.kwargs["reply_markup"]
    assert markup.inline_keyboard[0][0].callback_data == "public_buy_reseller"


@pytest.mark.asyncio
async def test_default_post_buttons_include_trial_and_editable_support(monkeypatch):
    monkeypatch.setattr(mod.db, "get_setting", AsyncMock(
        return_value="https://t.me/support_example"
    ))
    defaults = await mod._default_buttons()
    assert [item["url"] for item in defaults[:3]] == ["trial","reseller","fastly"]
    assert defaults[3]["url"] == "https://t.me/support_example"
    markup = mod._keyboard_for_post(defaults, "armanstore2_panel_bot", columns=2)
    assert markup.inline_keyboard[0][0].url.endswith("?start=free_trial")
    assert markup.inline_keyboard[0][0].style == "primary"


@pytest.mark.asyncio
async def test_trial_deeplink_reuses_existing_trial_picker(monkeypatch):
    from handlers import trial_ui_v2
    picker = AsyncMock()
    monkeypatch.setattr(trial_ui_v2, "_render_root", picker)
    stub = SimpleNamespace()
    msg = SimpleNamespace(
        text="/start free_trial", from_user=SimpleNamespace(id=14),
        answer=AsyncMock(return_value=stub),
    )
    state = SimpleNamespace(clear=AsyncMock())
    await mod.channel_purchase_deeplink(msg, state)
    picker.assert_awaited_once_with(stub, 14)



def test_promax_deeplink_selects_only_published_pro_max_category():
    items = [
        SimpleNamespace(id=1, name="Economy"),
        SimpleNamespace(id=2, name="Pro Max · V2Ray"),
        SimpleNamespace(id=3, name="Direct"),
    ]
    assert [x.id for x in mod._promax_category_candidates(items)] == [2]
    items.append(SimpleNamespace(id=4, name="ProMax"))
    # Prefer the exact public product match when present.
    assert [x.id for x in mod._promax_category_candidates(items)] == [4]
    assert [x.id for x in mod._promax_category_candidates([
        SimpleNamespace(id=10, name="پرومکس"),
    ])] == [10]


@pytest.mark.asyncio
async def test_promax_start_opens_exact_active_category_and_preserves_checkout(monkeypatch):
    from handlers import home_navigation, plan_storefront
    from product_catalog import product_catalog
    import config
    monkeypatch.setattr(config, "PANEL_PROVIDER", "rebecca")
    monkeypatch.setattr(home_navigation, "has_admin_account", AsyncMock(return_value=False))
    categories = AsyncMock(return_value=[
        SimpleNamespace(id=8, name="ProMax", is_active=True),
        SimpleNamespace(id=9, name="Economy", is_active=True),
    ])
    monkeypatch.setattr(product_catalog, "categories", categories)
    render = AsyncMock()
    monkeypatch.setattr(plan_storefront, "_render_category", render)
    draft = SimpleNamespace(edit_text=AsyncMock())
    message = SimpleNamespace(
        text="/start promax", from_user=SimpleNamespace(id=42),
        answer=AsyncMock(return_value=draft),
    )
    state = SimpleNamespace(clear=AsyncMock())
    await mod.channel_purchase_deeplink(message, state)
    render.assert_awaited_once_with(draft, "p", 8)
    categories.assert_awaited_once_with(active_only=True, sellable_only=True)
    state.clear.assert_awaited_once()
    assert message.answer.await_count == 1
    # Existing reseller accounts use the admin checkout callbacks.
    home_navigation.has_admin_account.return_value = True
    render.reset_mock()
    await mod.channel_purchase_deeplink(message, state)
    render.assert_awaited_once_with(draft, "a", 8)


@pytest.mark.asyncio
async def test_direct_service_deeplink_uses_catalog_id_not_rebecca_service_id(monkeypatch):
    from handlers import home_navigation, plan_storefront
    from product_catalog import product_catalog
    import config
    monkeypatch.setattr(config, "PANEL_PROVIDER", "rebecca")
    monkeypatch.setattr(home_navigation, "has_admin_account", AsyncMock(return_value=False))
    monkeypatch.setattr(product_catalog, "categories", AsyncMock(return_value=[
        SimpleNamespace(id=12, name="ProMax"),
        SimpleNamespace(id=13, name="Economy"),
    ]))
    render = AsyncMock()
    monkeypatch.setattr(plan_storefront, "_render_category", render)
    draft = SimpleNamespace(edit_text=AsyncMock())
    message = SimpleNamespace(
        text="/start service_13", from_user=SimpleNamespace(id=42),
        answer=AsyncMock(return_value=draft),
    )
    await mod.channel_purchase_deeplink(
        message, SimpleNamespace(clear=AsyncMock()),
    )
    render.assert_awaited_once_with(draft, "p", 13)


@pytest.mark.asyncio
async def test_promax_unavailable_does_not_open_another_panel(monkeypatch):
    from handlers import home_navigation, plan_storefront
    from product_catalog import product_catalog
    import config
    monkeypatch.setattr(config, "PANEL_PROVIDER", "rebecca")
    monkeypatch.setattr(home_navigation, "has_admin_account", AsyncMock(return_value=False))
    monkeypatch.setattr(product_catalog, "categories", AsyncMock(return_value=[
        SimpleNamespace(id=4, name="Economy"),
    ]))
    render = AsyncMock()
    monkeypatch.setattr(plan_storefront, "_render_category", render)
    draft = SimpleNamespace(edit_text=AsyncMock())
    msg = SimpleNamespace(
        text="/start promax", from_user=SimpleNamespace(id=42),
        answer=AsyncMock(return_value=draft),
    )
    await mod.channel_purchase_deeplink(msg, SimpleNamespace(clear=AsyncMock()))
    render.assert_not_awaited()
    assert "پلن فعالی" in draft.edit_text.await_args.args[0]
    buttons = draft.edit_text.await_args.kwargs["reply_markup"].inline_keyboard
    assert buttons[0][0].callback_data == "planmarket:root:p"


@pytest.mark.asyncio
async def test_promax_variants_show_promax_only_without_guessing(monkeypatch):
    from handlers import home_navigation, plan_storefront
    from product_catalog import product_catalog
    import config
    monkeypatch.setattr(config, "PANEL_PROVIDER", "rebecca")
    monkeypatch.setattr(home_navigation, "has_admin_account", AsyncMock(return_value=False))
    monkeypatch.setattr(product_catalog, "categories", AsyncMock(return_value=[
        SimpleNamespace(id=8, name="ProMax Europe"),
        SimpleNamespace(id=9, name="ProMax Global"),
        SimpleNamespace(id=10, name="Economy"),
    ]))
    render = AsyncMock()
    monkeypatch.setattr(plan_storefront, "_render_category", render)
    draft = SimpleNamespace(edit_text=AsyncMock())
    msg = SimpleNamespace(
        text="/start promax", from_user=SimpleNamespace(id=42),
        answer=AsyncMock(return_value=draft),
    )
    await mod.channel_purchase_deeplink(msg, SimpleNamespace(clear=AsyncMock()))
    render.assert_not_awaited()
    buttons = draft.edit_text.await_args.kwargs["reply_markup"].inline_keyboard
    assert [b.callback_data for row in buttons for b in row] == [
        "planmarket:c:p:8",
        "planmarket:c:p:9",
        "planmarket:root:p",
    ]


def test_promax_handler_precedes_generic_start_handler():
    import pathlib
    bot_code = pathlib.Path("bot.py").read_text(encoding="utf-8")
    assert bot_code.index("self.dp.include_router(post_buttons_router)") < bot_code.index(
        "self.dp.include_router(style_admin_router)"
    )



def test_generic_link_generator_validates_safe_targets_and_username():
    assert mod._link_url("armanstore2_panel_bot", "plan_42") == (
        "https://t.me/armanstore2_panel_bot?start=plan_42"
    )
    assert mod._link_url("armanstore2_panel_bot", "go_winter") == (
        "https://t.me/armanstore2_panel_bot?start=go_winter"
    )
    assert mod._allowed_destination("plan_12")
    assert mod._allowed_destination("service_15")
    assert mod._allowed_destination("support")
    assert not mod._allowed_destination("order_approve_15")
    assert not mod._allowed_destination("sudo_menu_broadcast")
    assert not mod._allowed_destination("plan_bad")
    assert mod._custom_slug("Summer_2027") == "summer_2027"
    with pytest.raises(ValueError):
        mod._custom_slug("../bad")
    with pytest.raises(ValueError):
        mod._custom_slug("a")
    with pytest.raises(ValueError):
        mod._link_url("armanstore2_panel_bot", "go_$malicious")


@pytest.mark.asyncio
async def test_custom_admin_link_can_be_retargeted_and_disabled(monkeypatch):
    from handlers import channel_post_buttons as mod
    monkeypatch.setattr(mod, "_owner", lambda ev: True)
    monkeypatch.setattr(mod, "_validate_destination_for_sale",
                        AsyncMock(side_effect=lambda target: target))
    monkeypatch.setattr(mod, "_bot_username",
                        AsyncMock(return_value="armanstore2_panel_bot"))
    save = AsyncMock(return_value=True)
    monkeypatch.setattr(mod.db, "set_setting", save)
    msg = SimpleNamespace(
        text="/linkadd winter plan_42",
        answer=AsyncMock(),
    )
    await mod.custom_link_add(msg)
    save.assert_awaited_once_with("customer_deeplink_v1_winter", "plan_42")
    assert "?start=go_winter" in msg.answer.await_args.args[0]
    save.reset_mock()
    msg.text = "/linkadd winter service_8"
    await mod.custom_link_add(msg)
    save.assert_awaited_once_with("customer_deeplink_v1_winter", "service_8")
    save.reset_mock()
    msg.text = "/linkdelete winter"
    await mod.custom_link_delete(msg)
    save.assert_awaited_once_with("customer_deeplink_v1_winter", "")


@pytest.mark.asyncio
async def test_custom_alias_opens_exact_public_plan_without_kyc_bypass(monkeypatch):
    from handlers import home_navigation, plan_storefront
    from product_catalog import product_catalog
    from service_marketplace_service import service_marketplace_service
    import config
    monkeypatch.setattr(config, "PANEL_PROVIDER", "rebecca")
    monkeypatch.setattr(mod.db, "get_setting", AsyncMock(return_value="plan_42"))
    monkeypatch.setattr(mod.db, "get_plan_by_id",
                        AsyncMock(return_value=SimpleNamespace(
                            id=42, is_active=True,
                        )))
    monkeypatch.setattr(product_catalog, "category_for_plan",
                        AsyncMock(return_value=SimpleNamespace(
                            id=8, rebecca_service_id=41,
                            is_active=True, provider_enabled=True,
                        )))
    monkeypatch.setattr(service_marketplace_service, "plan_service_ids",
                        lambda plan: [41])
    monkeypatch.setattr(home_navigation, "has_admin_account",
                        AsyncMock(return_value=False))
    detail = AsyncMock()
    monkeypatch.setattr(plan_storefront, "_render_plan_detail", detail)
    draft = SimpleNamespace(edit_text=AsyncMock())
    msg = SimpleNamespace(
        text="/start go_winter", from_user=SimpleNamespace(id=111),
        answer=AsyncMock(return_value=draft),
    )
    await mod.channel_purchase_deeplink(msg, SimpleNamespace(clear=AsyncMock()))
    detail.assert_awaited_once_with(draft, "p", 8, 42, None)
    # A prior existing reseller gets the same user-safe detail but 'a' role.
    home_navigation.has_admin_account.return_value = True
    detail.reset_mock()
    await mod.channel_purchase_deeplink(msg, SimpleNamespace(clear=AsyncMock()))
    detail.assert_awaited_once_with(draft, "a", 8, 42, None)


@pytest.mark.asyncio
async def test_plan_deeplink_rejects_disabled_or_unlinked_products(monkeypatch):
    from handlers import home_navigation, plan_storefront
    from product_catalog import product_catalog
    from service_marketplace_service import service_marketplace_service
    import config
    monkeypatch.setattr(config, "PANEL_PROVIDER", "rebecca")
    monkeypatch.setattr(home_navigation, "has_admin_account",
                        AsyncMock(return_value=False))
    monkeypatch.setattr(mod.db, "get_plan_by_id",
                        AsyncMock(return_value=SimpleNamespace(id=42,is_active=True)))
    monkeypatch.setattr(product_catalog, "category_for_plan",
                        AsyncMock(return_value=SimpleNamespace(
                            id=8, rebecca_service_id=41,
                            is_active=True, provider_enabled=True,
                        )))
    monkeypatch.setattr(service_marketplace_service, "plan_service_ids",lambda p: [13])
    detail = AsyncMock()
    monkeypatch.setattr(plan_storefront, "_render_plan_detail",detail)
    draft=SimpleNamespace(edit_text=AsyncMock())
    msg=SimpleNamespace(
        text="/start plan_42",from_user=SimpleNamespace(id=111),
        answer=AsyncMock(return_value=draft),
    )
    await mod.channel_purchase_deeplink(msg, SimpleNamespace(clear=AsyncMock()))
    detail.assert_not_awaited()
    assert "فعال نیست" in draft.edit_text.await_args.args[0]


@pytest.mark.asyncio
async def test_custom_external_link_requires_extra_user_click(monkeypatch):
    monkeypatch.setattr(
        mod.db, "get_setting",
        AsyncMock(return_value="https://example.com/special-offer"),
    )
    msg = SimpleNamespace(
        text="/start go_campaign",from_user=SimpleNamespace(id=14),
        answer=AsyncMock(),
    )
    await mod.channel_purchase_deeplink(msg, SimpleNamespace(clear=AsyncMock()))
    markup = msg.answer.await_args.kwargs["reply_markup"]
    assert markup.inline_keyboard[0][0].url == "https://example.com/special-offer"
    assert markup.inline_keyboard[0][0].callback_data is None


@pytest.mark.asyncio
async def test_deleted_custom_link_cannot_open_another_screen(monkeypatch):
    monkeypatch.setattr(mod.db, "get_setting", AsyncMock(return_value=""))
    msg=SimpleNamespace(
        text="/start go_campaign",from_user=SimpleNamespace(id=14),
        answer=AsyncMock(),
    )
    await mod.channel_purchase_deeplink(msg, SimpleNamespace(clear=AsyncMock()))
    assert "غیرفعال" in msg.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_generic_link_admin_menu_and_category_link(monkeypatch):
    from product_catalog import product_catalog
    monkeypatch.setattr(mod, "_owner", lambda ev: True)
    monkeypatch.setattr(mod, "_bot_username",
                        AsyncMock(return_value="armanstore2_panel_bot"))
    monkeypatch.setattr(product_catalog, "categories", AsyncMock(return_value=[
        SimpleNamespace(id=8,name="ProMax",is_active=True),
        SimpleNamespace(id=9,name="Direct",is_active=True),
    ]))
    msg=SimpleNamespace(answer=AsyncMock())
    await mod.custom_links_menu(msg)
    assert "خرید:" in msg.answer.await_args.args[0]
    assert "service_" not in msg.answer.await_args.args[0]
    assert msg.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data == "dl:cats"
    cb=SimpleNamespace(
        data="dl:category:link:9",
        message=SimpleNamespace(edit_text=AsyncMock()),
        answer=AsyncMock(),
    )
    await mod.deep_link_admin_category(cb)
    assert "?start=service_9" in cb.message.edit_text.await_args.args[0]
    assert "Direct" in cb.message.edit_text.await_args.args[0]


@pytest.mark.asyncio
async def test_new_admin_commands_never_available_to_customers(monkeypatch):
    monkeypatch.setattr(mod,"_owner",lambda ev: False)
    monkeypatch.setattr(mod.db,"set_setting",AsyncMock())
    msg=SimpleNamespace(text="/linkadd spam plan_2",answer=AsyncMock())
    await mod.custom_link_add(msg)
    assert "مدیریت" in msg.answer.await_args.args[0]
    mod.db.set_setting.assert_not_awaited()
