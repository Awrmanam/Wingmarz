"""Telegram bot audience registry for trustworthy all-customer broadcasts.

Legacy customer records may predate this feature and Telegram cannot list bot
contacts. Collect known numeric chat identities from existing customer tables,
track future private conversations, and honor user notification preferences.
"""
from __future__ import annotations

import logging
import time
from typing import Any

import aiosqlite
from aiogram import Router, F
from aiogram.dispatcher.middlewares.base import BaseMiddleware
from aiogram.filters import Command, StateFilter
from aiogram.types import CallbackQuery, Message, InlineKeyboardButton, InlineKeyboardMarkup

import config

logger = logging.getLogger(__name__)

# Only exact, locally managed SQLite tables/columns may be used. This is not a
# free-form SQL query or a way to import unconsenting external recipient lists.
LEGACY_USER_COLUMNS: tuple[tuple[str, str], ...] = (
    ("admins", "user_id"),
    ("orders", "user_id"),
    ("support_tickets", "user_id"),
    ("trial_issues", "user_id"),
    ("fastly_orders", "buyer_id"),
    ("user_trust", "user_id"),
    ("wallets", "user_id"),
    ("payg_accounts", "user_id"),
    ("payg_topups", "user_id"),
)
MAX_TELEGRAM_ID = (1 << 52) - 1


class BroadcastAudience:
    def __init__(self, path: str | None = None):
        self._path = path

    @property
    def path(self) -> str:
        return self._path or config.DATABASE_PATH

    async def ensure_schema(self) -> None:
        async with aiosqlite.connect(self.path, timeout=20) as conn:
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS bot_broadcast_contacts (
                    user_id INTEGER PRIMARY KEY,
                    first_seen INTEGER NOT NULL,
                    last_seen INTEGER NOT NULL,
                    unsubscribed INTEGER NOT NULL DEFAULT 0
                        CHECK(unsubscribed IN (0,1)),
                    blocked INTEGER NOT NULL DEFAULT 0
                        CHECK(blocked IN (0,1))
                )
            """)
            await conn.commit()

    @staticmethod
    def _checked_id(user_id: int) -> int:
        uid = int(user_id)
        if not (0 < uid <= MAX_TELEGRAM_ID):
            raise ValueError("Invalid Telegram user ID")
        return uid

    async def record_interaction(self, user_id: int) -> None:
        """Only private, user-initiated bot conversations are recorded."""
        uid = self._checked_id(user_id)
        now = int(time.time())
        await self.ensure_schema()
        async with aiosqlite.connect(self.path, timeout=20) as conn:
            await conn.execute("""
                INSERT INTO bot_broadcast_contacts
                    (user_id,first_seen,last_seen,unsubscribed,blocked)
                VALUES(?,?,?,0,0)
                ON CONFLICT(user_id) DO UPDATE SET
                    last_seen=excluded.last_seen,
                    blocked=0
            """, (uid, now, now))
            await conn.commit()

    async def set_unsubscribed(self, user_id: int, value: bool) -> None:
        uid = self._checked_id(user_id)
        now = int(time.time())
        await self.ensure_schema()
        async with aiosqlite.connect(self.path, timeout=20) as conn:
            await conn.execute("""
                INSERT INTO bot_broadcast_contacts
                    (user_id,first_seen,last_seen,unsubscribed,blocked)
                VALUES(?,?,?,?,0)
                ON CONFLICT(user_id) DO UPDATE SET
                    unsubscribed=excluded.unsubscribed,
                    last_seen=excluded.last_seen,
                    blocked=0
            """, (uid,now,now,1 if value else 0))
            await conn.commit()

    async def mark_blocked(self, user_id: int) -> None:
        uid = self._checked_id(user_id)
        now = int(time.time())
        await self.ensure_schema()
        async with aiosqlite.connect(self.path, timeout=20) as conn:
            await conn.execute("""
                INSERT INTO bot_broadcast_contacts
                    (user_id,first_seen,last_seen,unsubscribed,blocked)
                VALUES(?,?,?,0,1)
                ON CONFLICT(user_id) DO UPDATE SET blocked=1
            """, (uid,now,now))
            await conn.commit()

    async def allows_marketing(self, user_id: int) -> bool:
        uid = self._checked_id(user_id)
        await self.ensure_schema()
        async with aiosqlite.connect(self.path, timeout=20) as conn:
            async with conn.execute(
                "SELECT unsubscribed,blocked FROM bot_broadcast_contacts WHERE user_id=?",
                (uid,),
            ) as cur:
                row = await cur.fetchone()
        return row is None or (not bool(row[0]) and not bool(row[1]))

    async def recipient_ids(self, segment: str = "all") -> list[int]:
        """Union existing customer identity records with private-chat contacts.

        Anonymous visitors from before this feature who never purchased and
        were not stored anywhere cannot be recovered retroactively.
        """
        if segment not in {"all", "nonbuyers", "buyers"}:
            raise ValueError("Invalid audience segment")
        await self.ensure_schema()
        async with aiosqlite.connect(self.path, timeout=20) as conn:
            async with conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ) as cur:
                tables = {str(r[0]) for r in await cur.fetchall()}
            selects = ["SELECT user_id AS uid FROM bot_broadcast_contacts"]
            for table, field in LEGACY_USER_COLUMNS:
                if table not in tables:
                    continue
                async with conn.execute(f"PRAGMA table_info({table})") as cur:
                    columns = {str(row[1]) for row in await cur.fetchall()}
                if field in columns:
                    selects.append(f"SELECT {field} AS uid FROM {table}")
            query = (
                "SELECT DISTINCT c.uid FROM ("
                + " UNION ALL ".join(selects)
                + ") AS c LEFT JOIN bot_broadcast_contacts r ON r.user_id=c.uid "
                "WHERE c.uid BETWEEN 1 AND ? "
                "AND COALESCE(r.unsubscribed,0)=0 "
                "AND COALESCE(r.blocked,0)=0 "
                "ORDER BY c.uid"
            )
            async with conn.execute(query, (MAX_TELEGRAM_ID,)) as cur:
                ids = [int(row[0]) for row in await cur.fetchall()]
            if segment == "all":
                return ids
            # Conservatively treat existing reseller panel holders as buyers,
            # even if their historical receipt predates the local orders ledger.
            # This avoids sending a misleading 'first purchase' offer to them.
            purchase_sources = (
                ("admins", "user_id", None, None),
                ("orders", "user_id", "status", ("approved", "completed")),
                ("fastly_orders", "buyer_id", "state", ("allocated",)),
                ("payg_topups", "user_id", "status", ("approved", "completed")),
                ("payg_accounts", "user_id", None, None),
            )
            purchasers: set[int] = set()
            for table, field, status_field, paid_statuses in purchase_sources:
                if table not in tables:
                    continue
                async with conn.execute(f"PRAGMA table_info({table})") as cur:
                    columns = {str(row[1]) for row in await cur.fetchall()}
                if field not in columns or (status_field and status_field not in columns):
                    continue
                if paid_statuses:
                    marks = ",".join("?" for _ in paid_statuses)
                    paid_query = (
                        f"SELECT DISTINCT {field} FROM {table} "
                        f"WHERE {status_field} IN ({marks})"
                    )
                    params = paid_statuses
                else:
                    paid_query = f"SELECT DISTINCT {field} FROM {table}"
                    params = ()
                async with conn.execute(paid_query, params) as cur:
                    purchasers.update(int(row[0]) for row in await cur.fetchall()
                                      if row[0] is not None)
            if segment == "buyers":
                return [uid for uid in ids if uid in purchasers]
            return [uid for uid in ids
                    if uid not in purchasers and uid not in config.SUDO_ADMINS]


broadcast_audience = BroadcastAudience()
broadcast_preferences_router = Router(name="broadcast_preferences")


def _private(event: Message | CallbackQuery) -> bool:
    message = getattr(event, "message", event)
    chat = getattr(message, "chat", None)
    sender = getattr(event, "from_user", None)
    return bool(sender and not sender.is_bot and chat
                and str(chat.type).lower().split(".")[-1] == "private"
                and int(chat.id) == int(sender.id))


class RegisterBotContactMiddleware(BaseMiddleware):
    """Best-effort tracking; never block checkout or support on registry errors."""

    def __init__(self):
        # Skip repetitive SQLite writes from fast button navigation.
        self._last_seen: dict[int, float] = {}

    async def __call__(self, handler, event, data):
        if _private(event):
            uid = int(event.from_user.id)
            now = time.monotonic()
            if now - self._last_seen.get(uid, -99999.0) > 3600:
                try:
                    await broadcast_audience.record_interaction(uid)
                except Exception as exc:
                    logger.warning("Cannot register bot contact: %s", type(exc).__name__)
                else:
                    if len(self._last_seen) >= 10000:
                        self._last_seen.clear()
                    self._last_seen[uid] = now
        return await handler(event, data)


def _pref_keyboard(disable: bool) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="🔕 قطع پیام‌های تبلیغاتی" if disable else "🔔 دریافت پیام‌های تبلیغاتی",
            callback_data="broadcast:unsubscribe" if disable else "broadcast:subscribe",
        ),
    ]])


@broadcast_preferences_router.message(
    Command("broadcast"), StateFilter("*"), F.chat.type == "private"
)
async def broadcast_admin_shortcut(message: Message, state):
    """Owner shortcut that bypasses stale Telegram inline keyboards and FSM."""
    if not message.from_user or message.from_user.id not in config.SUDO_ADMINS:
        return await message.answer("⛔ این بخش فقط برای مدیریت ربات است.")
    await state.clear()
    from handlers.sudo_handlers import render_broadcast_menu
    await render_broadcast_menu(message, edit=False)


@broadcast_preferences_router.message(Command("unsubscribe", "notifications_off"), F.chat.type == "private")
async def marketing_unsubscribe(message: Message):
    if not _private(message):
        return
    await broadcast_audience.set_unsubscribed(message.from_user.id, True)
    await message.answer(
        "✅ پیام‌های تبلیغاتی غیرفعال شدند. "
        "پیام‌های ضروری مربوط به سفارش و پشتیبانی همچنان ارسال می‌شوند.",
        reply_markup=_pref_keyboard(False),
    )


@broadcast_preferences_router.message(Command("subscribe", "notifications_on"), F.chat.type == "private")
async def marketing_subscribe(message: Message):
    if not _private(message):
        return
    await broadcast_audience.set_unsubscribed(message.from_user.id, False)
    await message.answer(
        "✅ دریافت پیام‌های فروشگاه فعال شد. هر زمان خواستی با /unsubscribe غیرفعالش کن.",
        reply_markup=_pref_keyboard(True),
    )


@broadcast_preferences_router.message(Command("notifications"), F.chat.type == "private")
async def marketing_preferences(message: Message):
    if not _private(message):
        return
    active = await broadcast_audience.allows_marketing(message.from_user.id)
    await message.answer(
        "🔔 پیام‌های فروشگاه\n\n"
        + ("دریافت پیام‌های تبلیغاتی فعال است." if active
           else "دریافت پیام‌های تبلیغاتی غیرفعال است."),
        reply_markup=_pref_keyboard(active),
    )


@broadcast_preferences_router.callback_query(
    F.data.in_({"broadcast:unsubscribe", "broadcast:subscribe"})
)
async def marketing_preferences_callback(callback: CallbackQuery):
    if not _private(callback):
        return await callback.answer("فقط در گفتگوی خصوصی.", show_alert=True)
    opt_out = callback.data == "broadcast:unsubscribe"
    await broadcast_audience.set_unsubscribed(callback.from_user.id, opt_out)
    await callback.answer("ارسال تبلیغات قطع شد" if opt_out else "دریافت تبلیغات فعال شد")
    await callback.message.answer(
        "🔕 پیام‌های تبلیغاتی غیرفعال شدند." if opt_out
        else "🔔 پیام‌های فروشگاه فعال شدند.",
        reply_markup=_pref_keyboard(not opt_out),
    )
