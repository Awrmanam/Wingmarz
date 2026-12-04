"""Restart-safe Telegram broadcasts with per-recipient durable delivery receipts.

Delivery is at-least-once: Telegram does not expose an idempotency key, so a
crash after Telegram accepts a message but before local ACK may duplicate it.
Each recipient is leased under SQLite BEGIN IMMEDIATE to prevent normal races.
"""
from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any

import aiosqlite

import config


class BroadcastError(ValueError):
    pass


class BroadcastOutbox:
    def __init__(self, db_path: str | None = None):
        self._db_path = db_path

    @property
    def db_path(self) -> str:
        return self._db_path or config.DATABASE_PATH

    async def ensure_schema(self) -> None:
        async with aiosqlite.connect(self.db_path) as conn:
            await conn.executescript("""
                CREATE TABLE IF NOT EXISTS broadcast_jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_key TEXT NOT NULL UNIQUE,
                    creator_telegram_id INTEGER NOT NULL,
                    audience TEXT NOT NULL CHECK(audience IN ('all','active')),
                    text TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'running'
                        CHECK(status IN ('running','paused','completed')),
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS broadcast_deliveries (
                    job_id INTEGER NOT NULL,
                    recipient_telegram_id INTEGER NOT NULL,
                    state TEXT NOT NULL DEFAULT 'pending'
                        CHECK(state IN ('pending','sending','sent','failed')),
                    attempts INTEGER NOT NULL DEFAULT 0,
                    retry_at INTEGER NOT NULL DEFAULT 0,
                    lease_token TEXT,
                    lease_until INTEGER NOT NULL DEFAULT 0,
                    delivered_at INTEGER,
                    last_error TEXT,
                    PRIMARY KEY(job_id,recipient_telegram_id)
                );
                CREATE INDEX IF NOT EXISTS idx_broadcast_deliveries_due
                    ON broadcast_deliveries(state,retry_at,lease_until,job_id);
                CREATE INDEX IF NOT EXISTS idx_broadcast_jobs_created
                    ON broadcast_jobs(created_at DESC);
            """)
            # Existing installations have the original text-only schema.
            # Add optional image fields without deleting queued campaigns.
            async with conn.execute("PRAGMA table_info(broadcast_jobs)") as cur:
                columns = {str(r[1]) for r in await cur.fetchall()}
            if "audience_scope" not in columns:
                await conn.execute("ALTER TABLE broadcast_jobs ADD COLUMN audience_scope TEXT")
            if "media_type" not in columns:
                await conn.execute("ALTER TABLE broadcast_jobs ADD COLUMN media_type TEXT")
            if "media_file_id" not in columns:
                await conn.execute("ALTER TABLE broadcast_jobs ADD COLUMN media_file_id TEXT")
            if "forward_chat_id" not in columns:
                await conn.execute("ALTER TABLE broadcast_jobs ADD COLUMN forward_chat_id INTEGER")
            if "forward_message_id" not in columns:
                await conn.execute("ALTER TABLE broadcast_jobs ADD COLUMN forward_message_id INTEGER")
            await conn.commit()

    async def create_job(
        self, *, actor_id: int, request_key: str, audience: str,
        text: str, recipient_ids: list[int], now: int | None = None,
        media_type: str | None = None, media_file_id: str | None = None,
        forward_chat_id: int | None = None, forward_message_id: int | None = None,
    ) -> int:
        if int(actor_id) not in config.SUDO_ADMINS:
            raise BroadcastError("broadcast operator permission required")
        if audience not in {"all","active","users","nonbuyers"}:
            raise BroadcastError("invalid broadcast audience")
        message = str(text or "").strip()
        if media_type not in (None, "photo", "forward"):
            raise BroadcastError("نوع رسانه پشتیبانی نمی‌شود.")
        if media_type == "forward":
            if not forward_chat_id or not forward_message_id or int(forward_message_id) <= 0:
                raise BroadcastError("اطلاعات فوروارد معتبر نیست.")
            if abs(int(forward_chat_id)) > (1 << 52):
                raise BroadcastError("شناسه مبدأ پیام نامعتبر است.")
            if media_file_id or message:
                raise BroadcastError("فوروارد فقط باید به پیام اصلی اشاره کند.")
        elif media_type == "photo":
            if not media_file_id or len(str(media_file_id)) > 512:
                raise BroadcastError("شناسه تصویر معتبر نیست.")
            if len(message) > 1024:
                raise BroadcastError("توضیح عکس حداکثر ۱۰۲۴ کاراکتر است.")
        elif not message or len(message) > 3500:
            raise BroadcastError("پیام باید بین ۱ تا ۳۵۰۰ کاراکتر باشد.")
        unique = sorted({int(uid) for uid in recipient_ids if int(uid) > 0})
        if not unique:
            raise BroadcastError("گیرنده معتبری پیدا نشد.")
        key = str(request_key or "")
        if not 4 <= len(key) <= 180:
            raise BroadcastError("invalid broadcast request key")
        await self.ensure_schema()
        instant = int(now if now is not None else time.time())
        async with aiosqlite.connect(self.db_path) as conn:
            await conn.execute("BEGIN IMMEDIATE")
            async with conn.execute(
                "SELECT id FROM broadcast_jobs WHERE request_key=?", (key,),
            ) as cur:
                old = await cur.fetchone()
            if old:
                await conn.rollback()
                return int(old[0])
            cur = await conn.execute(
                "INSERT INTO broadcast_jobs(request_key,creator_telegram_id,"
                "audience,text,status,created_at,updated_at,"
                "audience_scope,media_type,media_file_id,forward_chat_id,forward_message_id) "
                "VALUES(?,?,?,?,'running',?,?,?,?,?,?,?)",
                (key,int(actor_id),"all" if audience in ("users","nonbuyers") else audience,
                 message,instant,instant,
                 audience if audience in ("users","nonbuyers") else None,
                 media_type,media_file_id,forward_chat_id,forward_message_id),
            )
            job_id = int(cur.lastrowid)
            await conn.executemany(
                "INSERT INTO broadcast_deliveries(job_id,recipient_telegram_id)"
                " VALUES(?,?)",
                [(job_id,uid) for uid in unique],
            )
            await conn.commit()
        return job_id

    async def get_job(self, job_id: int) -> dict[str, Any] | None:
        await self.ensure_schema()
        async with aiosqlite.connect(self.db_path) as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute(
                "SELECT j.id,j.creator_telegram_id,"
                "COALESCE(j.audience_scope,j.audience) AS audience,j.status,"
                "j.created_at,j.updated_at,"
                "COUNT(d.recipient_telegram_id) AS total,"
                "SUM(CASE WHEN d.state='sent' THEN 1 ELSE 0 END) AS sent,"
                "SUM(CASE WHEN d.state='failed' THEN 1 ELSE 0 END) AS failed,"
                "SUM(CASE WHEN d.state IN ('pending','sending') THEN 1 ELSE 0 END) AS queued "
                "FROM broadcast_jobs j JOIN broadcast_deliveries d ON d.job_id=j.id "
                "WHERE j.id=? GROUP BY j.id",
                (int(job_id),),
            ) as cur:
                row = await cur.fetchone()
        return dict(row) if row else None

    async def list_jobs(self, limit: int = 12) -> list[dict[str, Any]]:
        await self.ensure_schema()
        async with aiosqlite.connect(self.db_path) as conn:
            async with conn.execute(
                "SELECT id FROM broadcast_jobs ORDER BY id DESC LIMIT ?",
                (max(1,min(int(limit),30)),),
            ) as cur:
                ids = [int(item[0]) for item in await cur.fetchall()]
        return [row for uid in ids if (row:=await self.get_job(uid)) is not None]

    async def set_paused(self, job_id: int, actor_id: int, paused: bool) -> bool:
        if int(actor_id) not in config.SUDO_ADMINS:
            raise BroadcastError("broadcast operator permission required")
        await self.ensure_schema()
        now = int(time.time())
        async with aiosqlite.connect(self.db_path) as conn:
            await conn.execute("BEGIN IMMEDIATE")
            cur = await conn.execute(
                "UPDATE broadcast_jobs SET status=?,updated_at=? "
                "WHERE id=? AND status IN ('running','paused')",
                ("paused" if paused else "running",now,int(job_id)),
            )
            await conn.commit()
            return cur.rowcount > 0

    async def claim_due(self, now: int | None = None, limit: int = 20) -> tuple[str,list[dict[str, Any]]]:
        await self.ensure_schema()
        instant = int(now if now is not None else time.time())
        token = uuid.uuid4().hex
        cap = max(1,min(int(limit),40))
        async with aiosqlite.connect(self.db_path) as conn:
            conn.row_factory = aiosqlite.Row
            await conn.execute("BEGIN IMMEDIATE")
            async with conn.execute(
                "SELECT d.job_id,d.recipient_telegram_id,j.text,"
                "COALESCE(j.audience_scope,j.audience) AS audience,"
                "j.media_type,j.media_file_id,j.forward_chat_id,j.forward_message_id "
                "FROM broadcast_deliveries d "
                "JOIN broadcast_jobs j ON j.id=d.job_id "
                "WHERE j.status='running' AND d.retry_at<=? "
                "AND (d.state='pending' OR "
                "(d.state='sending' AND d.lease_until<?)) "
                "ORDER BY d.job_id,d.recipient_telegram_id LIMIT ?",
                (instant,instant,cap),
            ) as cur:
                rows = [dict(row) for row in await cur.fetchall()]
            for row in rows:
                await conn.execute(
                    "UPDATE broadcast_deliveries SET state='sending',"
                    "lease_token=?,lease_until=? WHERE job_id=? "
                    "AND recipient_telegram_id=?",
                    (token,instant+180,int(row["job_id"]),
                     int(row["recipient_telegram_id"])),
                )
            await conn.commit()
        return token,rows

    async def requeue_paused(
        self, job_id: int, recipient_id: int, token: str,
    ) -> None:
        """Pausing a scheduled send is not a Telegram delivery failure."""
        await self.ensure_schema()
        async with aiosqlite.connect(self.db_path) as conn:
            await conn.execute("BEGIN IMMEDIATE")
            await conn.execute(
                "UPDATE broadcast_deliveries SET state='pending',"
                "lease_token=NULL,lease_until=0 WHERE job_id=? "
                "AND recipient_telegram_id=? AND state='sending' "
                "AND lease_token=?",
                (int(job_id),int(recipient_id),token),
            )
            await conn.commit()

    async def finish(
        self, job_id: int, recipient_id: int, token: str,
        *, delivered: bool, now: int | None = None, permanent: bool = False,
    ) -> None:
        instant = int(now if now is not None else time.time())
        await self.ensure_schema()
        async with aiosqlite.connect(self.db_path) as conn:
            await conn.execute("BEGIN IMMEDIATE")
            if delivered:
                await conn.execute(
                    "UPDATE broadcast_deliveries SET state='sent',"
                    "delivered_at=?,lease_token=NULL,lease_until=0,last_error=NULL "
                    "WHERE job_id=? AND recipient_telegram_id=? "
                    "AND state='sending' AND lease_token=?",
                    (instant,int(job_id),int(recipient_id),token),
                )
            else:
                await conn.execute(
                    "UPDATE broadcast_deliveries SET "
                    "attempts=attempts+1,"
                    "state=CASE WHEN ? OR attempts>=9 THEN 'failed' ELSE 'pending' END,"
                    "retry_at=?+MIN(3600,30*(1 << MIN(attempts,7))),"
                    "lease_token=NULL,lease_until=0,last_error='Telegram delivery failed' "
                    "WHERE job_id=? AND recipient_telegram_id=? "
                    "AND state='sending' AND lease_token=?",
                    (1 if permanent else 0,instant,int(job_id),int(recipient_id),token),
                )
            # Completed means all receipts have reached a terminal state,
            # whether successful or failed. The summary exposes both counts.
            await conn.execute(
                "UPDATE broadcast_jobs SET status='completed',updated_at=? "
                "WHERE id=? AND status='running' AND NOT EXISTS("
                "SELECT 1 FROM broadcast_deliveries d WHERE d.job_id=? "
                "AND d.state IN ('pending','sending'))",
                (instant,int(job_id),int(job_id)),
            )
            await conn.commit()

    async def process(self, bot, *, now: int | None = None, limit: int = 20) -> int:
        """Deliver safely and respect preferences even after queue creation."""
        from aiogram.exceptions import TelegramForbiddenError, TelegramBadRequest
        from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
        from broadcast_audience import broadcast_audience

        token, rows = await self.claim_due(now, limit)
        delivered = 0
        # Re-evaluate the non-buyer segment at delivery, too: a user may
        # purchase after the campaign is queued but before their turn arrives.
        nonbuyer_eligible = None
        optout_markup = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="🔕 لغو پیام‌های تبلیغاتی",
                callback_data="broadcast:unsubscribe",
            )
        ]])
        for item in rows:
            ident = int(item["recipient_telegram_id"])
            job_id = int(item["job_id"])
            try:
                # A pause can happen after the recipient was leased.
                status = await self.get_job(job_id)
                if not status or status["status"] == "paused":
                    await self.requeue_paused(job_id, ident, token)
                    continue
                is_customer_campaign = item.get("audience") in ("users","nonbuyers")
                if item.get("audience") == "nonbuyers":
                    if nonbuyer_eligible is None:
                        nonbuyer_eligible = set(await broadcast_audience.recipient_ids("nonbuyers"))
                    if ident not in nonbuyer_eligible:
                        await self.finish(job_id, ident, token, delivered=False,
                                          permanent=True, now=now)
                        continue
                if is_customer_campaign and not await broadcast_audience.allows_marketing(ident):
                    await self.finish(job_id, ident, token, delivered=False,
                                      permanent=True, now=now)
                    continue
                kw = {"reply_markup": optout_markup} if is_customer_campaign else {}
                if item.get("media_type") == "forward":
                    # Bot API forwards with original source attribution; there
                    # is no reply_markup argument for forwardMessage. Users may
                    # still opt out through /unsubscribe at any time.
                    await bot.forward_message(
                        chat_id=ident,
                        from_chat_id=int(item["forward_chat_id"]),
                        message_id=int(item["forward_message_id"]),
                    )
                elif item.get("media_type") == "photo":
                    await bot.send_photo(
                        chat_id=ident, photo=str(item["media_file_id"]),
                        caption=str(item["text"]), parse_mode=None, **kw,
                    )
                else:
                    await bot.send_message(
                        chat_id=ident, text=str(item["text"]),
                        parse_mode=None, **kw,
                    )
            except TelegramForbiddenError:
                # The user blocked the bot; do not retry an impossible delivery.
                if item.get("audience") == "users":
                    try:
                        await broadcast_audience.mark_blocked(ident)
                    except Exception:
                        pass
                await self.finish(job_id, ident, token, delivered=False,
                                  permanent=True, now=now)
            except TelegramBadRequest as exc:
                reason = str(exc).casefold()
                permanent = any(x in reason for x in (
                    "chat not found", "user is deactivated", "bot was blocked",
                ))
                if permanent and item.get("audience") == "users":
                    try:
                        await broadcast_audience.mark_blocked(ident)
                    except Exception:
                        pass
                await self.finish(job_id, ident, token, delivered=False,
                                  permanent=permanent, now=now)
            except Exception:
                await self.finish(job_id, ident, token, delivered=False, now=now)
            else:
                await self.finish(job_id, ident, token, delivered=True, now=now)
                delivered += 1
            if len(rows) > 1:
                await asyncio.sleep(0.05)
        return delivered


broadcast_outbox = BroadcastOutbox()
