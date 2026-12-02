"""Regression coverage for private QR cards, trial delivery and per-service quota."""
import asyncio
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from trial_card import _card_png


def test_trial_card_can_render_plain_or_custom_background():
    expires = 1790000000
    data = "https://example.com/sub/test123"
    image = _card_png(None, data, service="ProMax",
                      username="trial_123", traffic="300 MB",
                      expire_at=expires)
    assert image.startswith(b"\x89PNG")
    picture = Image.open(BytesIO(image))
    assert picture.size == (1100, 660)
    background = BytesIO()
    Image.new("RGB", (1400, 900), (30, 100, 60)).save(background, "PNG")
    custom = _card_png(background.getvalue(), data, service="Economy",
                       username="trial_456", traffic="1 GB",
                       expire_at=expires)
    assert custom.startswith(b"\x89PNG")
    assert custom != image


def test_trial_card_rejects_oversize_payload_and_background():
    with pytest.raises(ValueError, match="QR"):
        _card_png(None, "a" * 2049, expire_at=1790000000)
    with pytest.raises(ValueError, match="background"):
        _card_png(b"x" * (8 * 1024 * 1024 + 1), "https://example.com",
                  expire_at=1790000000)


@pytest.mark.asyncio
async def test_render_for_bot_falls_back_when_background_file_is_broken(monkeypatch):
    from trial_card import render_for_bot, db
    monkeypatch.setattr(db, "get_setting", AsyncMock(return_value="obsolete-file-id"))
    bot = SimpleNamespace(get_file=AsyncMock(side_effect=RuntimeError("missing")))
    result = {"username": "trial", "expire_at": 1790000000}
    attachment = await render_for_bot(bot, result, "https://example.com/sub", "200 MB")
    assert attachment.filename == "trial.png"
    assert attachment.data.startswith(b"\x89PNG")


@pytest.mark.asyncio
async def test_trial_delivery_sends_photo_and_owner_only_file(monkeypatch):
    from handlers import trial_ui_v2 as mod
    import trial_card
    monkeypatch.setattr(mod, "_template", AsyncMock(return_value="✅ آزمون"))
    monkeypatch.setattr(mod, "format_traffic_size", AsyncMock(return_value="300 MB"))
    from handlers import home_navigation
    monkeypatch.setattr(home_navigation, "has_admin_account", AsyncMock(return_value=False))
    monkeypatch.setattr(trial_card, "render_for_bot", AsyncMock(return_value="IMAGE"))
    from aiogram.types import InlineKeyboardButton
    async def stub_button(text, callback_data=None, *, url=None, **kw):
        return InlineKeyboardButton(text=text, callback_data=callback_data, url=url)
    monkeypatch.setattr(mod, "_button", stub_button)
    msg = SimpleNamespace(
        bot=object(), chat=SimpleNamespace(type="private", id=55),
        answer_photo=AsyncMock(), answer=AsyncMock(), edit_text=AsyncMock(),
    )
    result = {"username": "test55", "traffic_bytes": 1234,
              "expire_at": 1790000000, "subscription_url": "https://example.com/sub",
              "links": []}
    await mod.render_config_result(msg, 55, result)
    msg.answer_photo.assert_awaited_once()
    markup = msg.answer_photo.await_args.kwargs["reply_markup"]
    assert any(button.copy_text for row in markup.inline_keyboard for button in row)
    msg.answer.assert_not_awaited()
    forbidden = SimpleNamespace(
        chat=SimpleNamespace(type="supergroup", id=-1002), answer=AsyncMock(),
        answer_photo=AsyncMock(),
    )
    await mod.render_config_result(forbidden, 55, result)
    forbidden.answer_photo.assert_not_awaited()
    forbidden.answer.assert_awaited_once()


@pytest.mark.asyncio
async def test_service_quota_reservations_block_parallel_issuance(tmp_path, monkeypatch):
    import aiosqlite
    import trial_service_quota as mod
    monkeypatch.setattr(mod.config, "DATABASE_PATH", str(tmp_path / "test.db"))
    async with aiosqlite.connect(mod.config.DATABASE_PATH) as conn:
        await conn.execute(
            "CREATE TABLE trial_issues("
            "id INTEGER PRIMARY KEY, user_id INTEGER, provider TEXT,"
            "service_id INTEGER, created_at INTEGER)"
        )
        await conn.commit()
    monkeypatch.setattr(mod.operations_service, "ensure_schema", AsyncMock())
    token = await mod.reserve_service_trial(10, 4, 3600)
    with pytest.raises(mod.OperationsError, match="در حال بررسی"):
        await mod.reserve_service_trial(10, 4, 3600)
    other = await mod.reserve_service_trial(10, 5, 3600)
    assert token != other
    await mod.mark_issued(10, 4, token)
    await mod.release_known_failure(10, 5, other)
    fresh = await mod.reserve_service_trial(10, 5, 3600)
    assert fresh != other


@pytest.mark.asyncio
async def test_service_quota_respects_preexisting_trial_history(tmp_path, monkeypatch):
    import aiosqlite
    import trial_service_quota as mod
    monkeypatch.setattr(mod.config, "DATABASE_PATH", str(tmp_path / "existing.db"))
    async with aiosqlite.connect(mod.config.DATABASE_PATH) as conn:
        await conn.execute(
            "CREATE TABLE trial_issues(id INTEGER PRIMARY KEY, user_id INTEGER,"
            "provider TEXT, service_id INTEGER, created_at INTEGER)"
        )
        import time
        await conn.execute(
            "INSERT INTO trial_issues(user_id,provider,service_id,created_at)"
            " VALUES(?,?,?,?)", (10, "rebecca", 4, int(time.time()))
        )
        await conn.commit()
    monkeypatch.setattr(mod.operations_service, "ensure_schema", AsyncMock())
    with pytest.raises(mod.OperationsError, match="ساعت"):
        await mod.reserve_service_trial(10, 4, 7200)
    await mod.reserve_service_trial(10, 5, 7200)
