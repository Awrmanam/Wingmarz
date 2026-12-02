"""Fastly buyer UX tests; inventory, KYC and payment code must stay untouched."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest


@pytest.mark.asyncio
async def test_fastly_catalog_shows_status_and_purchase_style(monkeypatch):
    from handlers import fastly_store as mod
    monkeypatch.setattr(mod.fastly_store, "is_enabled", lambda: True)
    monkeypatch.setattr(mod.fastly_store, "_cipher", lambda: object())
    monkeypatch.setattr(mod.fastly_store, "products", AsyncMock(return_value=[
        {"id": 1, "title": "Fastly Starter", "price_toman": 250000, "stock": 3},
        {"id": 2, "title": "Fastly Plus", "price_toman": 400000, "stock": 0},
    ]))
    monkeypatch.setattr(mod, "_message", AsyncMock(return_value="فروشگاه Fastly"))
    from aiogram.types import InlineKeyboardButton
    async def stub(text, data, emoji="🛍"):
        return InlineKeyboardButton(text=text, callback_data=data)
    monkeypatch.setattr(mod, "_button", stub)
    msg = SimpleNamespace(edit_text=AsyncMock())
    await mod._home(msg)
    markup = msg.edit_text.await_args.kwargs["reply_markup"]
    assert markup.inline_keyboard[0][0].style == "primary"
    assert markup.inline_keyboard[1][0].style is None
    assert markup.inline_keyboard[0][0].callback_data == "fastly:product:1"
    assert len(markup.inline_keyboard) == 5
    assert len(markup.inline_keyboard[2]) == 2
    assert len(markup.inline_keyboard[3]) == 2
    assert len(markup.inline_keyboard[4]) == 1
    assert markup.inline_keyboard[4][0].callback_data == "back_to_admin_main"
    for row in markup.inline_keyboard:
        for button in row:
            assert "تومان" not in button.text
            assert "ناموجود" not in button.text
            assert "لغو" not in button.text


@pytest.mark.asyncio
async def test_fastly_credential_copy_stays_in_buyers_private_chat(monkeypatch):
    from handlers import fastly_store as mod
    monkeypatch.setattr(mod.fastly_store, "reveal", AsyncMock(return_value=[
        {"login": "demo@example.com", "password": "secret"}
    ]))
    mark_revealed = AsyncMock()
    monkeypatch.setattr(mod.fastly_store, "mark_revealed", mark_revealed)
    from aiogram.types import InlineKeyboardButton
    async def stub(text, data, emoji="🛍"):
        return InlineKeyboardButton(text=text, callback_data=data)
    monkeypatch.setattr(mod, "_button", stub)
    msg = SimpleNamespace(
        chat=SimpleNamespace(type="private", id=123),
        answer=AsyncMock(),
    )
    await mod._send_credentials(msg, 99, 123, edit=False)
    copy_markup = next(
        kwargs["reply_markup"] for args, kwargs in
        ((call.args, call.kwargs) for call in msg.answer.await_args_list)
        if "reply_markup" in kwargs and any(
            btn.copy_text for row in kwargs["reply_markup"].inline_keyboard for btn in row
        )
    )
    copy_values = [b.copy_text.text for row in copy_markup.inline_keyboard
                   for b in row if b.copy_text]
    assert copy_values == ["demo@example.com", "secret"]
    mark_revealed.assert_awaited_once_with(99, 123)

    forbidden = SimpleNamespace(
        chat=SimpleNamespace(type="supergroup", id=-100),
        answer=AsyncMock(),
    )
    await mod._send_credentials(forbidden, 99, 123, edit=False)
    assert mod.fastly_store.reveal.await_count == 1
    forbidden.answer.assert_awaited_once()



@pytest.mark.asyncio
async def test_fastly_product_unavailable_never_offers_checkout(monkeypatch):
    from handlers import fastly_store as mod
    monkeypatch.setattr(mod.fastly_store, "product", AsyncMock(return_value={
        "id": 2, "title": "Fastly Plus", "price_toman": 400000, "stock": 0,
        "enabled": True, "description": "", "warranty_days": 0,
        "warranty_replacements": 0,
    }))
    monkeypatch.setattr(mod, "_message", AsyncMock(return_value="جزئیات محصول"))
    callback = SimpleNamespace(
        data="fastly:product:2",
        message=SimpleNamespace(edit_text=AsyncMock()),
        answer=AsyncMock(),
    )
    state = SimpleNamespace(clear=AsyncMock())
    await mod.show_product(callback, state)
    markup = callback.message.edit_text.await_args.kwargs["reply_markup"]
    callbacks = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert callbacks == ["fastly:home"]


@pytest.mark.asyncio
async def test_fastly_quantity_choices_are_short_and_final_total_is_preserved(monkeypatch):
    from handlers import fastly_store as mod
    monkeypatch.setattr(mod.fastly_store, "product", AsyncMock(return_value={
        "id": 2, "title": "Fastly Plus", "price_toman": 400000, "stock": 5,
        "enabled": True, "max_quantity": 5,
    }))
    callback = SimpleNamespace(
        data="fastly:qty:2",
        message=SimpleNamespace(edit_text=AsyncMock()),
        answer=AsyncMock(),
    )
    await mod.select_quantity(callback)
    args = callback.message.edit_text.await_args
    text = args.args[0]
    buttons = [b for row in args.kwargs["reply_markup"].inline_keyboard for b in row]
    assert "400,000" in text
    assert [b.text for b in buttons[:5]] == [f"{i} عدد" for i in range(1,6)]
    assert buttons[-1].callback_data == "fastly:product:2"
    assert all("تومان" not in b.text for b in buttons)


@pytest.mark.asyncio
async def test_product_label_removes_repeated_fasly_prefix_only():
    from handlers.fastly_store import _product_title
    assert _product_title("اکانت فستلی با ضمانت تعویض") == "با ضمانت تعویض"
    assert _product_title("Fastly Account Plus") == "Plus"
    assert _product_title("Fastly ProMax") == "Fastly ProMax"
