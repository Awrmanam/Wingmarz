"""Navigate from a QR/photo message without a Telegram edit-text crash."""
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import EditMessageText, SendMessage
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from utils.bold_fix_bot import BoldFixBot, _photo_to_text_navigation


def _error(method, text):
    return TelegramBadRequest(method=method, message=text)


@pytest.mark.asyncio
async def test_photo_callback_reopens_text_screen_as_new_private_message(monkeypatch):
    edit = EditMessageText(
        chat_id=5970702559, message_id=1234,
        text="<b>خرید نمایندگی</b>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="بازگشت",callback_data="public_back_main")
        ]]),
    )
    sent = []
    async def transport(_bot, method, *args, **kwargs):
        sent.append(method)
        if isinstance(method, EditMessageText):
            raise _error(method, "Bad Request: there is no text in the message to edit")
        return {"message_id": 4321}
    monkeypatch.setattr(Bot, "__call__", transport)
    bot = BoldFixBot(token="123456:FAKE_TOKEN_FOR_TESTING")
    try:
        result = await bot(edit)
    finally:
        await bot.session.close()
    assert result == {"message_id":4321}
    assert [type(x) for x in sent] == [EditMessageText, SendMessage]
    fallback = sent[1]
    assert fallback.chat_id == edit.chat_id
    assert fallback.text == edit.text
    assert fallback.parse_mode == "HTML"
    assert fallback.reply_markup.inline_keyboard[0][0].callback_data == "public_back_main"


def test_media_navigation_only_for_exact_error_and_private_text_edits():
    edit = EditMessageText(chat_id=5970702559,message_id=1,text="welcome")
    err = _error(edit, "Bad Request: there is no text in the message to edit")
    assert _photo_to_text_navigation(edit, err)
    assert not _photo_to_text_navigation(
        EditMessageText(chat_id=-10012345678,message_id=1,text="group"), err
    )
    assert not _photo_to_text_navigation(
        EditMessageText(inline_message_id="inline-id",text="inline"), err
    )
    assert not _photo_to_text_navigation(
        edit, _error(edit,"Bad Request: message to edit not found")
    )


@pytest.mark.asyncio
async def test_unrelated_bad_requests_are_not_swallowed(monkeypatch):
    edit = EditMessageText(chat_id=12345678,message_id=333,text="welcome")
    sent = []
    async def transport(_bot, method, *args, **kwargs):
        sent.append(method)
        raise _error(method,"Bad Request: message to edit not found")
    monkeypatch.setattr(Bot,"__call__",transport)
    bot = BoldFixBot(token="123456:FAKE_TOKEN_FOR_TESTING")
    try:
        with pytest.raises(TelegramBadRequest,match="message to edit not found"):
            await bot(edit)
    finally:
        await bot.session.close()
    assert len(sent)==1
