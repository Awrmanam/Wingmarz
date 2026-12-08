"""Per-panel trial deep links and Premium Emoji post-button editor regression."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiogram.types import InlineKeyboardButton
import pytest

import config
from handlers import channel_post_buttons as mod
from style_engine import StyledEmoji


class FakeState:
    def __init__(self, data=None):
        self.data = dict(data or {})
        self.state = None

    async def get_data(self):
        return dict(self.data)

    async def update_data(self, **kwargs):
        self.data.update(kwargs)

    async def set_state(self, value):
        self.state = value

    async def clear(self):
        self.data.clear()
        self.state = None


def _callback(data, *, user_id=11):
    message = SimpleNamespace(
        edit_text=AsyncMock(), answer=AsyncMock(),
        bot=SimpleNamespace(get_me=AsyncMock(
            return_value=SimpleNamespace(username="armanstore2_panel_bot")
        )),
    )
    return SimpleNamespace(
        data=data, from_user=SimpleNamespace(id=user_id),
        message=message, answer=AsyncMock(),
    )


def _message(payload):
    return SimpleNamespace(
        text="/start "+payload,
        from_user=SimpleNamespace(id=12),
        answer=AsyncMock(),
    )


def _emoji(i=1, enabled=True):
    return StyledEmoji(
        id=i,key=f"gift_{i}",custom_emoji_id=str(50000+i),
        fallback_unicode="🎁",enabled=enabled,
    )


def test_trial_link_targets_and_urls():
    assert mod._allowed_destination("trialcfg_3")
    assert mod._allowed_destination("trialpanel_19")
    assert not mod._allowed_destination("trialcfg_0")
    assert not mod._allowed_destination("trialpanel_abc")
    buttons=[
        {"title":"تست مستقیم کانفیگ","url":"trialcfg_3","style":"primary"},
        {"title":"تست پنل","url":"trialpanel_19","style":"success"},
    ]
    rows=mod._keyboard_for_post(buttons,"armanstore2_panel_bot",columns=2).inline_keyboard
    assert [button.url for button in rows[0]] == [
        "https://t.me/armanstore2_panel_bot?start=trialcfg_3",
        "https://t.me/armanstore2_panel_bot?start=trialpanel_19",
    ]


@pytest.mark.asyncio
async def test_trial_target_uses_enabled_category_service_and_global_switch(monkeypatch):
    from product_catalog import product_catalog
    from service_marketplace_service import service_marketplace_service
    from operations_service import operations_service
    from trial_experience_service import trial_experience_service

    monkeypatch.setattr(config,"PANEL_PROVIDER","rebecca")
    svc=SimpleNamespace(id=3,rebecca_service_id=41)
    cat=SimpleNamespace(is_active=True,provider_enabled=True,name="Direct")
    services=AsyncMock(return_value=[svc])
    monkeypatch.setattr(service_marketplace_service,"trial_services",services)
    monkeypatch.setattr(product_catalog,"get_category_by_service",
                        AsyncMock(return_value=cat))
    monkeypatch.setattr(operations_service,"get_trial_settings",
                        AsyncMock(return_value={"enabled":True}))
    monkeypatch.setattr(trial_experience_service,"get_panel_trial_settings",
                        AsyncMock(return_value={"enabled":True}))
    assert await mod._trial_target(3,"config") == (svc,cat)
    services.assert_awaited_with("config")
    assert await mod._trial_target(3,"panel") == (svc,cat)
    services.assert_awaited_with("panel")
    assert await mod._trial_target(4,"config") is None
    cat.provider_enabled=False
    assert await mod._trial_target(3,"config") is None
    cat.provider_enabled=True
    operations_service.get_trial_settings.return_value={"enabled":False}
    assert await mod._trial_target(3,"config") is None
    monkeypatch.setattr(config,"PANEL_PROVIDER","marzban")
    assert await mod._trial_target(3,"panel") is None


@pytest.mark.asyncio
async def test_config_trial_link_show_confirmation_not_auto_provision(monkeypatch):
    from handlers import home_navigation
    from service_marketplace_service import service_marketplace_service
    monkeypatch.setattr(home_navigation,"has_admin_account",
                        AsyncMock(return_value=False))
    monkeypatch.setattr(mod,"_trial_target",AsyncMock(
        return_value=(SimpleNamespace(id=7),SimpleNamespace(name="ProMax"))
    ))
    issued=AsyncMock()
    monkeypatch.setattr(service_marketplace_service,"issue_config_trial_for_service",
                        issued)
    msg=_message("trialcfg_7")
    state=FakeState()
    await mod.channel_purchase_deeplink(msg,state)
    reply=msg.answer.await_args.kwargs["reply_markup"]
    assert reply.inline_keyboard[0][0].callback_data=="trialv2:cfg:7"
    assert "ProMax" in msg.answer.await_args.args[0]
    issued.assert_not_awaited()
    assert state.data == {}
    msg=_message("trialpanel_7")
    await mod.channel_purchase_deeplink(msg,state)
    assert msg.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data=="trialv2:panel:7"


@pytest.mark.asyncio
async def test_disabled_trial_deeplink_fails_closed(monkeypatch):
    monkeypatch.setattr(mod,"_trial_target",AsyncMock(return_value=None))
    msg=_message("trialcfg_23")
    await mod.channel_purchase_deeplink(msg,FakeState())
    assert "فعال نیست" in msg.answer.await_args.args[0]
    buttons=msg.answer.await_args.kwargs["reply_markup"].inline_keyboard
    assert buttons[0][0].callback_data=="trialv2:root"


@pytest.mark.asyncio
async def test_per_panel_trial_owner_link_chooser_and_custom_alias(monkeypatch):
    from service_marketplace_service import service_marketplace_service
    from product_catalog import product_catalog
    from operations_service import operations_service
    monkeypatch.setattr(mod,"_owner",lambda ev: True)
    monkeypatch.setattr(config,"PANEL_PROVIDER","rebecca")
    monkeypatch.setattr(service_marketplace_service,"trial_services",
                        AsyncMock(return_value=[
                            SimpleNamespace(id=4,rebecca_service_id=41),
                        ]))
    monkeypatch.setattr(product_catalog,"get_category_by_service",
                        AsyncMock(return_value=SimpleNamespace(
                            name="Direct",is_active=True,provider_enabled=True)))
    monkeypatch.setattr(operations_service,"get_trial_settings",
                        AsyncMock(return_value={"enabled":True}))
    cb=_callback("dl:trial:config")
    await mod.deep_link_trial_picker(cb)
    rows=cb.message.edit_text.await_args.kwargs["reply_markup"].inline_keyboard
    assert rows[0][0].callback_data == "dl:triallink:config:4"
    monkeypatch.setattr(mod, "_trial_target", AsyncMock(
        return_value=(SimpleNamespace(id=4),SimpleNamespace(name="Direct"))
    ))
    monkeypatch.setattr(mod,"_bot_username",
                        AsyncMock(return_value="armanstore2_panel_bot"))
    cb.data="dl:triallink:config:4"
    await mod.deep_link_trial_service(cb)
    assert "?start=trialcfg_4" in cb.message.edit_text.await_args.args[0]
    target=await mod._validate_destination_for_sale("trialcfg_4")
    assert target=="trialcfg_4"


@pytest.mark.asyncio
async def test_channel_editor_can_select_trial_panel_and_emoji(monkeypatch):
    monkeypatch.setattr(mod,"_owner",lambda ev: True)
    monkeypatch.setattr(mod,"_trial_target",AsyncMock(
        return_value=(SimpleNamespace(id=4),SimpleNamespace(name="Direct"))
    ))
    monkeypatch.setattr(mod,"_premium_button_picker", AsyncMock())
    state=FakeState({"buttons":[],"pending_title":"تست مستقیم"})
    cb=_callback("pb:trialpick:config:4")
    await mod.post_trial_pick(cb,state)
    assert state.data["pending_url"]=="trialcfg_4"
    assert "رنگ دکمه" in cb.message.answer.await_args.args[0]
    cb.data="pb:style:primary"
    await mod.post_style(cb,state)
    assert state.data["pending_style"]=="primary"
    mod._premium_button_picker.assert_awaited_once()


@pytest.mark.asyncio
async def test_premium_emoji_picker_selects_library_item_and_renders_icon(monkeypatch):
    monkeypatch.setattr(mod,"_owner",lambda ev: True)
    monkeypatch.setattr(mod.style_engine,"list_emojis",
                        AsyncMock(return_value=[_emoji(1),_emoji(2,enabled=False)]))
    monkeypatch.setattr(mod.style_engine,"get_emoji_by_id",
                        AsyncMock(return_value=_emoji(1)))
    monkeypatch.setattr(mod.style_engine,"styled_button",
                        AsyncMock(side_effect=lambda text, **kw: InlineKeyboardButton(
                            text=text, callback_data=kw["callback_data"])))
    state=FakeState({
        "buttons":[],"pending_title":"تست مستقیم","pending_url":"trialcfg_4",
        "pending_style":"primary",
    })
    cb=_callback("pb:emoji:page:0")
    await mod.post_premium_emoji_page(cb,state)
    rows=cb.message.answer.await_args.kwargs["reply_markup"].inline_keyboard
    visible=[b.callback_data for row in rows for b in row]
    assert "pb:emoji:pick:1" in visible
    assert "pb:emoji:pick:2" not in visible
    assert "pb:emoji:skip" in visible
    cb.data="pb:emoji:pick:1"
    await mod.post_premium_emoji_pick(cb,state)
    assert len(state.data["buttons"]) == 1
    assert state.data["buttons"][0]["emoji_id"]=="50001"
    assert state.data["pending_title"] is None
    monkeypatch.setattr(mod.style_engine,"inline_button_supports_custom_icon",
                        lambda: True)
    button=mod._keyboard_for_post(state.data["buttons"],"armanstore2_panel_bot").inline_keyboard[0][0]
    assert button.icon_custom_emoji_id=="50001"
    assert button.url.endswith("?start=trialcfg_4")
    monkeypatch.setattr(mod.style_engine,"inline_button_supports_custom_icon",
                        lambda: False)
    fallback=mod._keyboard_for_post(state.data["buttons"],"armanstore2_panel_bot").inline_keyboard[0][0]
    assert fallback.text.startswith("🎁 ")


@pytest.mark.asyncio
async def test_premium_emoji_optional_skip_and_disabled_emoji_rejected(monkeypatch):
    monkeypatch.setattr(mod,"_owner",lambda ev: True)
    state=FakeState({
        "buttons":[],"pending_title":"پلن","pending_url":"https://example.com",
        "pending_style":"success",
    })
    cb=_callback("pb:emoji:pick:9")
    monkeypatch.setattr(mod.style_engine,"get_emoji_by_id",
                        AsyncMock(return_value=_emoji(9,enabled=False)))
    await mod.post_premium_emoji_pick(cb,state)
    assert state.data["buttons"]==[]
    assert cb.answer.await_args.kwargs["show_alert"] is True
    cb.data="pb:emoji:skip"
    await mod.post_premium_emoji_skip(cb,state)
    assert len(state.data["buttons"])==1
    assert "emoji_id" not in state.data["buttons"][0]
    assert state.data["buttons"][0]["style"]=="success"
