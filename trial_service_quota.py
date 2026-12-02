"""Opt-in per-Rebecca-service trial quota.

Existing global cooldown remains the default. In per-service mode, one
customer can test different product categories, but not repeatedly issue the
same service inside its cooldown. A durable reservation prevents simultaneous
button taps from issuing duplicate remote accounts.
"""
from __future__ import annotations

import math
import secrets
import time

import aiosqlite
import config
from database import db
from operations_service import OperationsError, operations_service


async def per_service_enabled() -> bool:
    if str(config.PANEL_PROVIDER or "").lower() != "rebecca":
        return False
    return str(await db.get_setting("trial_per_service_enabled") or "0") == "1"


async def set_per_service_enabled(enabled: bool) -> bool:
    return await db.set_setting("trial_per_service_enabled", "1" if enabled else "0")


async def reserve_service_trial(user_id: int, service_id: int, cooldown: int) -> str:
    """Atomic reservation, even across multiple bot processes.

    A failed/ambiguous remote request is intentionally not retried by releasing
    the lock automatically: an account may have been created at Rebecca.
    """
    await operations_service.ensure_schema()
    uid, sid = int(user_id), int(service_id)
    if uid <= 0 or sid <= 0:
        raise OperationsError("شناسه کاربر یا سرویس نامعتبر است.")
    now = int(time.time())
    token = secrets.token_hex(16)
    async with aiosqlite.connect(config.DATABASE_PATH, timeout=30) as conn:
        await conn.execute("BEGIN IMMEDIATE")
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS trial_service_reservations (
                user_id INTEGER NOT NULL,
                service_id INTEGER NOT NULL,
                reservation_token TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('pending','issued')),
                created_at INTEGER NOT NULL,
                PRIMARY KEY(user_id,service_id)
            )
        """)
        async with conn.execute(
            "SELECT created_at FROM trial_issues "
            "WHERE user_id=? AND provider='rebecca' AND service_id=? "
            "ORDER BY created_at DESC LIMIT 1",
            (uid, sid),
        ) as cur:
            latest = await cur.fetchone()
        if latest and now < int(latest[0]) + max(0, int(cooldown)):
            remaining = max(1, math.ceil((int(latest[0]) + int(cooldown) - now) / 3600))
            raise OperationsError(f"برای این سرویس {remaining} ساعت دیگر امکان تست مجدد داری.")
        async with conn.execute(
            "SELECT status FROM trial_service_reservations "
            "WHERE user_id=? AND service_id=?", (uid, sid),
        ) as cur:
            existing = await cur.fetchone()
        if existing and existing[0] == "pending":
            raise OperationsError("صدور تست این سرویس هنوز در حال بررسی است؛ از پشتیبانی پیگیری کن.")
        # Old 'issued' rows are safe to overwrite once the issued trial expires
        # under the service's configured cooldown.
        await conn.execute("""
            INSERT INTO trial_service_reservations(user_id,service_id,reservation_token,status,created_at)
            VALUES(?,?,?,'pending',?)
            ON CONFLICT(user_id,service_id) DO UPDATE SET
                reservation_token=excluded.reservation_token,
                status='pending', created_at=excluded.created_at
        """, (uid, sid, token, now))
        await conn.commit()
    return token


async def release_known_failure(user_id: int, service_id: int, token: str) -> None:
    """Release only when the remote provider explicitly rejected creation."""
    async with aiosqlite.connect(config.DATABASE_PATH) as conn:
        await conn.execute(
            "DELETE FROM trial_service_reservations "
            "WHERE user_id=? AND service_id=? AND reservation_token=? AND status='pending'",
            (int(user_id), int(service_id), token),
        )
        await conn.commit()


async def mark_issued(user_id: int, service_id: int, token: str) -> None:
    async with aiosqlite.connect(config.DATABASE_PATH) as conn:
        cur = await conn.execute(
            "UPDATE trial_service_reservations SET status='issued' "
            "WHERE user_id=? AND service_id=? AND reservation_token=? AND status='pending'",
            (int(user_id), int(service_id), token),
        )
        if cur.rowcount != 1:
            raise OperationsError("تخصیص تست ثبت نشد؛ با پشتیبانی تماس بگیر.")
        await conn.commit()



async def pending_reservations(limit: int = 15) -> list[tuple[int, int, int]]:
    """Owner-only diagnostics. Never includes credentials or subscriber URLs."""
    await operations_service.ensure_schema()
    async with aiosqlite.connect(config.DATABASE_PATH) as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS trial_service_reservations (
                user_id INTEGER NOT NULL, service_id INTEGER NOT NULL,
                reservation_token TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('pending','issued')),
                created_at INTEGER NOT NULL, PRIMARY KEY(user_id,service_id)
            )
        """)
        async with conn.execute(
            "SELECT user_id,service_id,created_at FROM trial_service_reservations "
            "WHERE status='pending' ORDER BY created_at DESC LIMIT ?",
            (max(1, min(int(limit), 100)),),
        ) as cur:
            return [(int(u), int(s), int(t)) for u,s,t in await cur.fetchall()]


async def clear_confirmed_failure(user_id: int, service_id: int) -> bool:
    """Manual owner recovery after verifying the provider did NOT issue a user."""
    async with aiosqlite.connect(config.DATABASE_PATH) as conn:
        cur = await conn.execute(
            "DELETE FROM trial_service_reservations "
            "WHERE user_id=? AND service_id=? AND status='pending'",
            (int(user_id), int(service_id)),
        )
        await conn.commit()
        return cur.rowcount == 1
