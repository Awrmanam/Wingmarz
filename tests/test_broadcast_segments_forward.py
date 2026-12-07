"""Non-buyer segmentation and real Telegram forwarded-message campaigns."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiosqlite
import pytest

import config
from broadcast_audience import BroadcastAudience
from broadcast_outbox import BroadcastOutbox, BroadcastError


@pytest.mark.asyncio
async def test_nonbuyers_excludes_successful_orders_and_existing_panel_holders(tmp_path, monkeypatch):
    path = str(tmp_path / "audience.sqlite")
    monkeypatch.setattr(config, "SUDO_ADMINS", [9001])
    audience = BroadcastAudience(path)
    async with aiosqlite.connect(path) as con:
        await con.executescript("""
            CREATE TABLE admins(user_id INTEGER,is_active INTEGER);
            CREATE TABLE orders(user_id INTEGER,status TEXT);
            CREATE TABLE fastly_orders(buyer_id INTEGER,state TEXT);
            CREATE TABLE payg_topups(user_id INTEGER,status TEXT);
            CREATE TABLE payg_accounts(user_id INTEGER,status TEXT);
        """)
        await con.execute("INSERT INTO admins VALUES(101,0)")
        await con.executemany("INSERT INTO orders VALUES(?,?)", [
            (102, "completed"), (103, "pending"), (104, "rejected"),
        ])
        await con.executemany("INSERT INTO fastly_orders VALUES(?,?)", [
            (105, "allocated"), (106, "submitted"),
        ])
        await con.executemany("INSERT INTO payg_topups VALUES(?,?)", [
            (107, "approved"), (108, "pending"),
        ])
        await con.execute("INSERT INTO payg_accounts VALUES(109,'active')")
        await con.commit()
    for user in [103, 104, 106, 108, 110, 9001]:
        await audience.record_interaction(user)
    assert await audience.recipient_ids("nonbuyers") == [103, 104, 106, 108, 110]
    assert await audience.recipient_ids("buyers") == [101, 102, 105, 107, 109]
    await audience.set_unsubscribed(106, True)
    assert await audience.recipient_ids("nonbuyers") == [103, 104, 108, 110]
    with pytest.raises(ValueError):
        await audience.recipient_ids("unknown")


@pytest.mark.asyncio
async def test_forwarded_post_is_sent_as_genuine_forward_not_copy(tmp_path, monkeypatch):
    import broadcast_audience as mod
    path = str(tmp_path / "queue.sqlite")
    audience = BroadcastAudience(path)
    monkeypatch.setattr(mod, "broadcast_audience", audience)
    monkeypatch.setattr(config, "SUDO_ADMINS", [9001])
    await audience.record_interaction(101)
    await audience.record_interaction(102)
    queue = BroadcastOutbox(path)
    job = await queue.create_job(
        actor_id=9001, request_key="forward-abc",
        audience="users", text="", recipient_ids=[101, 102],
        media_type="forward", forward_chat_id=9001,
        forward_message_id=567, now=1000,
    )
    bot = SimpleNamespace(
        forward_message=AsyncMock(), send_message=AsyncMock(), send_photo=AsyncMock()
    )
    await queue.process(bot, now=1000, limit=20)
    assert bot.forward_message.await_count == 2
    assert {c.kwargs["chat_id"] for c in bot.forward_message.await_args_list} == {101,102}
    assert all(c.kwargs["from_chat_id"] == 9001 and c.kwargs["message_id"] == 567
               for c in bot.forward_message.await_args_list)
    bot.send_photo.assert_not_awaited()
    bot.send_message.assert_not_awaited()
    assert (await queue.get_job(job))["status"] == "completed"


@pytest.mark.asyncio
async def test_nonbuyer_campaign_rechecks_recent_purchase_before_delivery(tmp_path, monkeypatch):
    import broadcast_audience as mod
    path = str(tmp_path / "queue.sqlite")
    audience = BroadcastAudience(path)
    monkeypatch.setattr(mod, "broadcast_audience", audience)
    monkeypatch.setattr(config, "SUDO_ADMINS", [9001])
    for uid in [101, 102]:
        await audience.record_interaction(uid)
    async with aiosqlite.connect(path) as con:
        await con.execute("CREATE TABLE orders(user_id INTEGER,status TEXT)")
        await con.commit()
    assert await audience.recipient_ids("nonbuyers") == [101,102]
    queue = BroadcastOutbox(path)
    job = await queue.create_job(
        actor_id=9001, request_key="first-purchase",
        audience="nonbuyers", text="First order offer",
        recipient_ids=[101,102], now=1000,
    )
    # Customer 102 buys after preview but before queue drains.
    async with aiosqlite.connect(path) as con:
        await con.execute("INSERT INTO orders VALUES(102,'approved')")
        await con.commit()
    bot = SimpleNamespace(send_message=AsyncMock(), send_photo=AsyncMock())
    await queue.process(bot,now=1000,limit=20)
    bot.send_message.assert_awaited_once()
    assert bot.send_message.await_args.kwargs["chat_id"] == 101
    summary = await queue.get_job(job)
    assert summary["sent"] == 1
    assert summary["failed"] == 1


@pytest.mark.asyncio
async def test_forward_request_requires_valid_original_message(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SUDO_ADMINS", [9001])
    queue = BroadcastOutbox(str(tmp_path / "queue.sqlite"))
    with pytest.raises(BroadcastError):
        await queue.create_job(
            actor_id=9001, request_key="bad-forward", audience="users",
            text="", recipient_ids=[101],
            media_type="forward", forward_chat_id=9001,
        )
    with pytest.raises(BroadcastError):
        await queue.create_job(
            actor_id=9001, request_key="bad-forward-two", audience="users",
            text="extra-text", recipient_ids=[101],
            media_type="forward", forward_chat_id=9001,
            forward_message_id=500,
        )


@pytest.mark.asyncio
async def test_forwarded_admin_post_preview_and_confirm(monkeypatch):
    from handlers import sudo_handlers as handler
    monkeypatch.setattr(config, "SUDO_ADMINS", [9001])
    recipients = AsyncMock(return_value=[101,102])
    monkeypatch.setattr(handler, "_broadcast_recipients", recipients)
    queue_create = AsyncMock(return_value=4)
    monkeypatch.setattr(handler.broadcast_outbox, "create_job", queue_create)
    monkeypatch.setattr(handler, "_broadcast_show_job", AsyncMock())
    state = SimpleNamespace(
        get_data=AsyncMock(return_value={"broadcast_target":"nonbuyers"}),
        update_data=AsyncMock(), clear=AsyncMock(),
    )
    owner_bot = SimpleNamespace(forward_message=AsyncMock())
    message = SimpleNamespace(
        bot=owner_bot, from_user=SimpleNamespace(id=9001),
        chat=SimpleNamespace(id=9001), message_id=500,
        forward_origin=SimpleNamespace(), has_protected_content=False,
        text="forwarded", caption=None, photo=None,
        answer=AsyncMock(), answer_photo=AsyncMock(),
    )
    await handler.broadcast_receive_text(message, state)
    owner_bot.forward_message.assert_awaited_once_with(
        chat_id=9001,from_chat_id=9001,message_id=500,
    )
    state.update_data.assert_awaited_once_with(
        broadcast_text="",broadcast_media_file_id=None,
        broadcast_forward_chat_id=9001,broadcast_forward_message_id=500,
    )
    assert message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data == "broadcast_confirm"
    state.get_data.return_value = {
        "broadcast_target":"nonbuyers", "broadcast_text":"",
        "broadcast_media_file_id":None,
        "broadcast_forward_chat_id":9001,
        "broadcast_forward_message_id":500,
    }
    callback = SimpleNamespace(
        from_user=SimpleNamespace(id=9001),
        message=SimpleNamespace(chat=SimpleNamespace(id=9001),message_id=600),
        answer=AsyncMock(),
    )
    await handler.broadcast_confirm(callback,state)
    kwargs=queue_create.await_args.kwargs
    assert kwargs["media_type"] == "forward"
    assert kwargs["audience"] == "nonbuyers"
    assert kwargs["forward_chat_id"] == 9001
    assert kwargs["forward_message_id"] == 500
    state.clear.assert_awaited_once()


@pytest.mark.asyncio
async def test_protected_or_unforwardable_message_is_rejected(monkeypatch):
    from handlers import sudo_handlers as handler
    monkeypatch.setattr(config, "SUDO_ADMINS", [9001])
    state = SimpleNamespace(
        get_data=AsyncMock(return_value={"broadcast_target":"users"}),
        update_data=AsyncMock(),
    )
    bot = SimpleNamespace(forward_message=AsyncMock(side_effect=Exception("can't forward")))
    msg = SimpleNamespace(
        bot=bot, from_user=SimpleNamespace(id=9001),
        chat=SimpleNamespace(id=9001), message_id=50,
        forward_origin=SimpleNamespace(), has_protected_content=False,
        text=None, caption=None,photo=None,answer=AsyncMock()
    )
    await handler.broadcast_receive_text(msg,state)
    state.update_data.assert_not_awaited()
    msg.answer.assert_awaited_once()
    msg.has_protected_content = True
    bot.forward_message.reset_mock()
    await handler.broadcast_receive_text(msg,state)
    bot.forward_message.assert_not_awaited()



@pytest.mark.asyncio
async def test_owner_broadcast_command_opens_new_menu_even_with_fsm_state(monkeypatch):
    from broadcast_audience import broadcast_admin_shortcut, broadcast_preferences_router
    from handlers import sudo_handlers
    monkeypatch.setattr(config, "SUDO_ADMINS", [9001])
    message = SimpleNamespace(
        from_user=SimpleNamespace(id=9001), answer=AsyncMock(),
    )
    state = SimpleNamespace(clear=AsyncMock())
    await broadcast_admin_shortcut(message, state)
    state.clear.assert_awaited_once()
    args = message.answer.await_args
    assert "نسخه جدید" in args.args[0]
    buttons = [
        b.callback_data for row in args.kwargs["reply_markup"].inline_keyboard
        for b in row
    ]
    assert "broadcast_nonbuyers" in buttons
    assert "broadcast_users" in buttons
    assert "broadcast_all" in buttons
    assert "broadcast_active" in buttons
    guest = SimpleNamespace(
        from_user=SimpleNamespace(id=1100), answer=AsyncMock(),
    )
    state.clear.reset_mock()
    await broadcast_admin_shortcut(guest,state)
    state.clear.assert_not_awaited()
    assert guest.answer.await_args.args[0].startswith("⛔")
    # Verify the command is on the first-registered router and accepts any state.
    matches = [h for h in broadcast_preferences_router.message.handlers
               if h.callback.__name__ == "broadcast_admin_shortcut"]
    assert len(matches) == 1
