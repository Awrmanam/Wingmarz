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
