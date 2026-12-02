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
