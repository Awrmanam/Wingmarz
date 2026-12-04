"""Customer broadcast audience, media queue, preferences and delivery regression tests."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiosqlite
import pytest

import config
from broadcast_audience import BroadcastAudience
from broadcast_outbox import BroadcastOutbox, BroadcastError


@pytest.mark.asyncio
async def test_union_prior_customers_and_new_visitors_without_duplicates(tmp_path):
    path = str(tmp_path / "contacts.sqlite")
    audience = BroadcastAudience(path)
    async with aiosqlite.connect(path) as con:
        await con.execute("CREATE TABLE admins(user_id INTEGER,is_active INTEGER)")
        await con.execute("CREATE TABLE orders(user_id INTEGER)")
        await con.execute("CREATE TABLE fastly_orders(buyer_id INTEGER)")
        await con.execute("CREATE TABLE trial_issues(user_id INTEGER)")
        await con.execute("CREATE TABLE wallets(user_id INTEGER)")
        await con.executemany("INSERT INTO admins VALUES(?,?)",[(101,1),(102,0)])
        await con.executemany("INSERT INTO orders VALUES(?)",[(102,),(103,)])
        await con.execute("INSERT INTO fastly_orders VALUES(104)")
        await con.execute("INSERT INTO trial_issues VALUES(105)")
        await con.execute("INSERT INTO wallets VALUES(106)")
        await con.commit()
    await audience.record_interaction(107)
    assert await audience.recipient_ids() == [101,102,103,104,105,106,107]
    await audience.set_unsubscribed(103,True)
    await audience.mark_blocked(104)
    assert await audience.recipient_ids() == [101,102,105,106,107]
    await audience.record_interaction(104)
    assert await audience.recipient_ids() == [101,102,104,105,106,107]
    # Explicit marketing opt-out survives future bot interactions.
    await audience.record_interaction(103)
    assert not await audience.allows_marketing(103)
    await audience.set_unsubscribed(103,False)
    assert await audience.allows_marketing(103)


@pytest.mark.asyncio
async def test_all_users_broadcast_migrates_existing_audience_constraint(tmp_path,monkeypatch):
    monkeypatch.setattr(config,"SUDO_ADMINS",[9001])
    path = str(tmp_path/"legacy.sqlite")
    async with aiosqlite.connect(path) as con:
        await con.executescript("""
            CREATE TABLE broadcast_jobs(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                request_key TEXT NOT NULL UNIQUE,
                creator_telegram_id INTEGER NOT NULL,
                audience TEXT NOT NULL CHECK(audience IN ('all','active')),
                text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'running',
                created_at INTEGER NOT NULL,updated_at INTEGER NOT NULL
            );
        """)
        await con.commit()
    queue = BroadcastOutbox(path)
    job = await queue.create_job(
        actor_id=9001,request_key="users-event",audience="users",
        text="سلام", recipient_ids=[101,102,102], now=1000,
    )
    detail = await queue.get_job(job)
    assert detail["audience"] == "users"
    assert detail["total"] == 2
    async with aiosqlite.connect(path) as con:
        async with con.execute(
            "SELECT audience,audience_scope FROM broadcast_jobs WHERE id=?",(job,)
        ) as cur:
            assert await cur.fetchone() == ("all","users")
    # Idempotency across multiple admin taps.
    assert await queue.create_job(
        actor_id=9001,request_key="users-event",audience="users",
        text="سلام",recipient_ids=[101,102],now=1001
    ) == job


@pytest.mark.asyncio
async def test_customer_text_and_photo_delivery_include_optout_and_can_resume(tmp_path,monkeypatch):
    import broadcast_audience as mod
    path = str(tmp_path/"media.sqlite")
    audience = BroadcastAudience(path)
    monkeypatch.setattr(mod,"broadcast_audience",audience)
    monkeypatch.setattr(config,"SUDO_ADMINS",[9001])
    await audience.record_interaction(101)
    await audience.record_interaction(102)
    await audience.set_unsubscribed(102, True)
    queue = BroadcastOutbox(path)
    job1 = await queue.create_job(
        actor_id=9001,request_key="photo-event",audience="users",
        text="توضیح عکس",recipient_ids=[101,102],media_type="photo",
        media_file_id="telegram_file_identifier",now=1000,
    )
    bot = SimpleNamespace(send_message=AsyncMock(),send_photo=AsyncMock())
    assert await queue.process(bot,now=1000,limit=20) == 1
    bot.send_photo.assert_awaited_once()
    kw = bot.send_photo.await_args.kwargs
    assert kw["chat_id"] == 101
    assert kw["photo"] == "telegram_file_identifier"
    assert kw["caption"] == "توضیح عکس"
    assert kw["reply_markup"].inline_keyboard[0][0].callback_data == "broadcast:unsubscribe"
    assert bot.send_message.await_count == 0
    detail = await queue.get_job(job1)
    assert detail["sent"] == 1 and detail["failed"] == 1
    assert detail["status"] == "completed"
    job2 = await queue.create_job(
        actor_id=9001,request_key="text-event",audience="users",
        text="تخفیف ویژه",recipient_ids=[101],now=1010,
    )
    assert await queue.set_paused(job2,9001,True)
    assert await queue.process(bot,now=1010) == 0
    assert await queue.set_paused(job2,9001,False)
    assert await queue.process(bot,now=1010) == 1
    assert bot.send_message.await_args.kwargs["text"] == "تخفیف ویژه"
    assert (await queue.get_job(job2))["status"] == "completed"


@pytest.mark.asyncio
async def test_admin_only_new_campaign_validation(tmp_path,monkeypatch):
    monkeypatch.setattr(config,"SUDO_ADMINS",[9001])
    queue = BroadcastOutbox(str(tmp_path/"invalid.sqlite"))
    with pytest.raises(BroadcastError):
        await queue.create_job(
            actor_id=1002,request_key="not-authorized",audience="users",
            text="hi",recipient_ids=[101],
        )
    with pytest.raises(BroadcastError):
        await queue.create_job(
            actor_id=9001,request_key="no-photo",audience="users",
            text="",media_type="photo",recipient_ids=[101],
        )
    with pytest.raises(BroadcastError):
        await queue.create_job(
            actor_id=9001,request_key="long-caption",audience="users",
            text="x"*1025,media_type="photo",media_file_id="f",recipient_ids=[101],
        )


@pytest.mark.asyncio
async def test_broadcast_all_users_handler_snapshots_full_registry(monkeypatch):
    from handlers import sudo_handlers as handler
    from broadcast_audience import broadcast_audience
    audience_ids = AsyncMock(return_value=[101,102,103])
    monkeypatch.setattr(broadcast_audience, "recipient_ids", audience_ids)
    monkeypatch.setattr(config, "SUDO_ADMINS", [9001])
    state = SimpleNamespace(
        get_data=AsyncMock(return_value={"broadcast_target":"users"}),
        update_data=AsyncMock(),
        clear=AsyncMock(),
    )
    message = SimpleNamespace(
        from_user=SimpleNamespace(id=9001),
        text="پیام ویژه",photo=None,caption=None,
        answer=AsyncMock(),answer_photo=AsyncMock(),
    )
    await handler.broadcast_receive_text(message, state)
    audience_ids.assert_awaited_once()
    state.update_data.assert_awaited_once_with(
        broadcast_text="پیام ویژه", broadcast_media_file_id=None,
        broadcast_forward_chat_id=None, broadcast_forward_message_id=None,
    )
    reply = message.answer.await_args.kwargs["reply_markup"]
    assert reply.inline_keyboard[0][0].callback_data == "broadcast_confirm"
    assert "3 نفر" in reply.inline_keyboard[0][0].text
    confirm_job = AsyncMock(return_value=9)
    monkeypatch.setattr(handler.broadcast_outbox, "create_job", confirm_job)
    monkeypatch.setattr(handler, "_broadcast_show_job", AsyncMock())
    callback = SimpleNamespace(
        from_user=SimpleNamespace(id=9001),
        message=SimpleNamespace(chat=SimpleNamespace(id=9001),message_id=14),
        answer=AsyncMock(),
    )
    state.get_data.return_value = {
        "broadcast_target":"users","broadcast_text":"پیام ویژه",
        "broadcast_media_file_id":None
    }
    await handler.broadcast_confirm(callback,state)
    assert confirm_job.await_args.kwargs["audience"] == "users"
    assert confirm_job.await_args.kwargs["recipient_ids"] == [101,102,103]
    state.clear.assert_awaited_once()
