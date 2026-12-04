import asyncio
import logging
import sys
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, StateFilter
from aiogram.types import Message
from aiogram.fsm.context import FSMContext
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery
from aiogram.dispatcher.middlewares.base import BaseMiddleware
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

import config
from database import db
from marzban_api import marzban_api
from rebecca_api import rebecca_api
from handlers.style_admin import style_admin_router
from handlers.sudo_handlers import sudo_router
from handlers.rebecca_services import rebecca_services_router
from handlers.admin_handlers import admin_router
from handlers.public_handlers import public_router
from handlers.fastly_store import fastly_router
from handlers.channel_post_buttons import post_buttons_router
from handlers.trial_card_admin import trial_card_admin_router
from broadcast_audience import (
    broadcast_audience, broadcast_preferences_router, RegisterBotContactMiddleware,
)
from scheduler import init_scheduler
from style_engine import style_engine
from premium_ui_service import premium_ui_service
from utils.bold_fix_bot import BoldFixBot
from kyc_middleware import KycGateMiddleware, KycMessageGateMiddleware
from group_ops_middleware import GroupOpsErrorMiddleware, GroupOpsStartMiddleware
from group_ops_service import group_ops_service
from forced_join_service import ForcedJoinState, check_membership
from flow_cancel_context import FlowCancelContextMiddleware


# The production systemd unit captures stdout/stderr in journald.
# Never open the tracked 'bot.log' at import time: Git updates can recreate
# that file as root while Wingmarz runs as an unprivileged service user,
# causing PermissionError before the bot starts polling.
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)],
)

logger = logging.getLogger(__name__)


class MarzbanAdminBot:
    def __init__(self):
        self.bot = BoldFixBot(
            token=config.BOT_TOKEN,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML)
        )
        from aiogram.fsm.storage.memory import SimpleEventIsolation
        self.dp = Dispatcher(events_isolation=SimpleEventIsolation())
        self.scheduler = None

    async def setup(self):
        """Setup bot components."""
        logger.info("Setting up Marzban Admin Bot...")
        
        # Initialize database
        try:
            await db.init_db()
            await broadcast_audience.ensure_schema()
            await style_engine.init()
            # Apply saved presentation overrides before any Telegram message.
            # This also migrates old dashboard menu labels without removing
            # the legacy rows required by a possible rollback.
            await premium_ui_service.init()
            logger.info("Database, presentation registry and style engine initialized successfully")

            # Heal Group Ops after upgrades. New topic types (for example
            # receipts) are created automatically for an already-connected
            # management forum, without requiring setup again.
            try:
                group_cfg = await group_ops_service.get_config()
                if group_cfg and int(group_cfg.get("enabled") or 0):
                    await group_ops_service.setup_topics(
                        self.bot, int(group_cfg["chat_id"])
                    )
                    logger.info("Group Ops topics verified/extended on startup")
            except Exception as group_exc:
                logger.warning("Group Ops startup repair skipped: %s", group_exc)
        except Exception as e:
            logger.error(f"Failed to initialize database/style engine: {e}")
            raise
        
        # Shared Rebecca HTTP pool lives for this bot event loop only.
        # Failure to construct it must not break the legacy provider.
        if config.PANEL_PROVIDER == "rebecca":
            await rebecca_api.open(max_connections=12)

        # Test Marzban API connection
        try:
            if config.PANEL_PROVIDER == "rebecca":
                logger.info("Marzban connection check disabled in Rebecca provider mode")
            elif await marzban_api.test_connection():
                logger.info("Marzban API connection successful")
            else:
                logger.warning("Marzban API connection failed - bot will continue but some features may not work")
        except Exception as e:
            logger.warning(f"Error testing Marzban API: {e}")
        
        # Register forced-join middleware BEFORE routers so it gates everything
        self.dp.message.outer_middleware(GroupOpsErrorMiddleware())
        self.dp.callback_query.outer_middleware(GroupOpsErrorMiddleware())
        self.dp.message.outer_middleware(GroupOpsStartMiddleware())
        # Record all user-initiated private chats, including non-buyers.
        self.dp.message.outer_middleware(RegisterBotContactMiddleware())
        self.dp.callback_query.outer_middleware(RegisterBotContactMiddleware())
        self.dp.message.outer_middleware(ForcedJoinMiddleware(self.bot))
        self.dp.callback_query.outer_middleware(ForcedJoinMiddleware(self.bot))
        # KYC gates sensitive regular-admin panel actions after forced-join.
        self.dp.message.outer_middleware(KycMessageGateMiddleware())
        self.dp.callback_query.outer_middleware(KycGateMiddleware())
        # Carries the live FSM state to outgoing Telegram UI decoration,
        # including text-only input stages that otherwise lack any buttons.
        self.dp.message.outer_middleware(FlowCancelContextMiddleware())
        self.dp.callback_query.outer_middleware(FlowCancelContextMiddleware())
        
        # Setup routers - IMPORTANT: Register state-specific routers FIRST
        # Style and Rebecca-specific interceptors must be before the legacy sudo router.
        logger.info("=== ROUTER REGISTRATION ORDER (CRITICAL FOR FSM) ===")
        # The isolated Fastly callback/FSM namespace takes priority over generic
        # legacy routes. Existing panel and PAYG handlers remain unchanged.
        self.dp.include_router(broadcast_preferences_router)
        logger.info("Customer broadcast preferences registered")
        self.dp.include_router(trial_card_admin_router)
        logger.info("Trial QR card administrator registered")
        self.dp.include_router(post_buttons_router)
        logger.info("Channel post button editor registered")
        self.dp.include_router(fastly_router)
        logger.info("Fastly store router registered")
        logger.info("Registering style_admin_router...")
        self.dp.include_router(style_admin_router)
        logger.info("✅ style_admin_router registered successfully")
        logger.info("Registering rebecca_services_router...")
        self.dp.include_router(rebecca_services_router)
        logger.info("✅ rebecca_services_router registered successfully")
        logger.info("Registering sudo_router (FSM-aware)...")
        self.dp.include_router(sudo_router)
        logger.info("✅ sudo_router registered successfully")
        
        logger.info("Registering admin_router (FSM-aware)...")
        self.dp.include_router(admin_router)
        logger.info("✅ admin_router registered successfully")
        logger.info("Registering public_router ...")
        self.dp.include_router(public_router)
        logger.info("✅ public_router registered successfully")
        
        logger.info("=== GENERAL HANDLERS (AFTER FSM ROUTERS) ===")
        # Add global handlers AFTER state-specific routers
        # Start is handled by routers (admin/public) now
        
        # Register help handler with proper filters to avoid FSM interference
        # Help and general handlers are optional; routers handle most routes.
        logger.info("=== ROUTER REGISTRATION COMPLETE ===")
        logger.info("📋 Handler order: Style → Rebecca → FSM routers → Command handlers → StateFilter(None) handlers")
        
        # Initialize scheduler
        self.scheduler = init_scheduler(self.bot)
        try:
            # Restore backup schedule setting on startup
            # v2 deliberately ignores a legacy "off" value once so this secure
            # always-on backup rollout is enabled on existing installations.
            val = await db.get_setting("backup_schedule_v2")
            normalized = (val or "").strip().lower()
            if normalized not in ("off", "0", "disable", "stop"):
                if normalized.endswith("h") and normalized[:-1].isdigit():
                    self.scheduler.schedule_backup(int(normalized[:-1]))
                elif config.BACKUP_AUTO_ENABLED:
                    self.scheduler.schedule_backup(config.BACKUP_INTERVAL_HOURS)
        except Exception as _e:
            logger.warning(f"Could not restore backup schedule: {_e}")
        
        logger.info("Bot setup completed")

    async def help_handler(self, message: Message, state: FSMContext = None):
        """Handler for unrecognized commands and help."""
        user_id = message.from_user.id
        current_state = await state.get_state() if state else None
        logger.info(f"Help handler activated for user {user_id}, current state: {current_state}, message: {message.text}")
        if current_state:
            logger.error(f"CRITICAL: Help handler called for user {user_id} in state {current_state} - StateFilter(None) not working properly!")
            return
        if user_id not in config.SUDO_ADMINS and not await db.is_admin_authorized(user_id):
            from handlers.public_handlers import get_public_main_keyboard
            await message.answer("به ربات خوش آمدید!", reply_markup=get_public_main_keyboard())
            return
        if user_id in config.SUDO_ADMINS:
            logger.info(f"Providing sudo admin help to user {user_id}")
            help_text = (
                "🤖 دستورات سودو ادمین:\n\n"
                "📝 مدیریت ادمین‌ها:\n"
                "• /add_admin - افزودن ادمین جدید\n"
                "• /show_admins یا /list_admins - نمایش لیست ادمین‌ها\n"
                "• /remove_admin - غیرفعالسازی پنل\n"
                "• /edit_panel - ویرایش محدودیت‌های پنل\n"
                "• /admin_status - وضعیت تفصیلی ادمین‌ها\n"
                "• /activate_admin - فعالسازی ادمین غیرفعال\n"
                "• /style - ایموجی و استایل\n\n"
                "📋 یا از دکمه‌های شیشه‌ای استفاده کنید:"
            )
            from handlers.sudo_handlers import get_sudo_keyboard
            await message.answer(help_text, reply_markup=get_sudo_keyboard())
        else:
            logger.info(f"Providing regular admin help to user {user_id}")
            help_text = (
                "🤖 دستورات ادمین معمولی:\n\n"
                "📊 گزارش‌گیری:\n"
                "• /گزارش_من - گزارش لحظه‌ای شما\n"
                "• /کاربران_من - لیست کاربران شما\n\n"
                "📋 یا از دکمه‌های شیشه‌ای استفاده کنید:"
            )
            from handlers.admin_handlers import get_admin_keyboard
            await message.answer(help_text, reply_markup=get_admin_keyboard())
        logger.info(f"Help message sent to user {user_id}")

    async def unauthorized_handler(self, message: Message, state: FSMContext = None):
        """Handler for unauthorized users."""
        user_id = message.from_user.id
        current_state = await state.get_state() if state else None
        logger.info(f"Unauthorized handler activated for user {user_id}, current state: {current_state}, message: {message.text}")
        if current_state:
            logger.warning(f"Unauthorized handler called for user {user_id} in state {current_state} with message: {message.text} - this should not happen")
            return
        if user_id not in config.SUDO_ADMINS:
            chans = await db.get_forced_channels()
            if chans:
                not_joined = []
                for ch in chans:
                    try:
                        member = await self.bot.get_chat_member(chat_id=ch.get('chat_id'), user_id=user_id)
                        status = getattr(member, 'status', None)
                        if str(status).lower() not in ['member', 'administrator', 'creator']:
                            not_joined.append(ch)
                    except Exception:
                        not_joined.append(ch)
                if not_joined:
                    lines = ["برای استفاده از ربات، ابتدا در کانال‌های زیر عضو شوید:", ""]
                    kb_rows = []
                    for ch in not_joined:
                        title = ch.get('title') or ch.get('chat_id')
                        link = ch.get('invite_link') or (f"https://t.me/{title.lstrip('@')}" if str(ch.get('chat_id')).startswith('@') else None)
                        if link:
                            lines.append(f"• {title}")
                            kb_rows.append([InlineKeyboardButton(text=title, url=link)])
                        else:
                            lines.append(f"• {title}")
                    kb_rows.append([InlineKeyboardButton(text="✅ بررسی مجدد", callback_data="forced_join_refresh")])
                    await message.answer("\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows))
                    return
        if user_id not in config.SUDO_ADMINS and not await db.is_admin_authorized(user_id):
            from handlers.public_handlers import get_public_main_keyboard
            await message.answer(
                "به ربات خوش آمدید!",
                reply_markup=get_public_main_keyboard()
            )
            logger.info(f"Public user {user_id} opened the bot")

    async def general_message_handler(self, message: Message, state: FSMContext = None):
        """General handler for unhandled messages."""
        user_id = message.from_user.id
        current_state = await state.get_state() if state else None
        logger.info(f"General message handler activated for user {user_id}, current state: {current_state}, message: {message.text}")
        if current_state:
            logger.error(f"CRITICAL: General handler called for user {user_id} in state {current_state} with message: {message.text} - StateFilter(None) not working properly!")
            return
        if user_id in config.SUDO_ADMINS:
            logger.info(f"Providing sudo admin help to user {user_id}")
            await message.answer(
                "🔐 شما سودو ادمین هستید.\n\n"
                "📋 دستورات موجود:\n"
                "• /start - منوی اصلی\n"
                "• /add_admin - افزودن ادمین جدید\n"
                "• /show_admins - نمایش لیست ادمین‌ها\n"
                "• /remove_admin - غیرفعالسازی پنل\n"
                "• /edit_panel - ویرایش محدودیت‌های پنل\n"
                "• /admin_status - وضعیت ادمین‌ها\n"
                "• /activate_admin - فعالسازی ادمین غیرفعال\n"
                "• /style - ایموجی و استایل\n\n"
                "برای دسترسی به منوی اصلی /start را بزنید."
            )
            logger.info(f"Sudo admin help message sent to user {user_id}")
            return
        if await db.is_admin_authorized(user_id):
            logger.info(f"Providing regular admin help to user {user_id}")
            await message.answer(
                "👋 شما ادمین معمولی هستید.\n\n"
                "📋 دستورات موجود:\n"
                "• /start - منوی اصلی\n"
                "• /گزارش_من - گزارش استفاده\n"
                "• /کاربران_من - لیست کاربران\n"
                "• /اطلاعات_من - اطلاعات حساب\n\n"
                "برای دسترسی به منوی اصلی /start را بزنید."
            )
            logger.info(f"Regular admin help message sent to user {user_id}")
            return
        from handlers.public_handlers import get_public_main_keyboard
        await message.answer("به ربات خوش آمدید!", reply_markup=get_public_main_keyboard())

    async def start_polling(self):
        """Start bot polling."""
        logger.info("Starting bot polling...")
        try:
            await self.scheduler.start()
            await self.dp.start_polling(self.bot)
        except Exception as e:
            logger.error(f"Error during polling: {e}")
            raise
        finally:
            await self.cleanup()

    async def cleanup(self):
        """Cleanup resources."""
        logger.info("Cleaning up bot resources...")
        try:
            if self.scheduler:
                await self.scheduler.stop()
            await rebecca_api.close()
            await db.close()
            await self.bot.session.close()
        except Exception as e:
            logger.error(f"Error during cleanup: {e}")

    async def send_startup_message(self):
        """Send startup notification to sudo admins."""
        startup_message = (
            "🚀 ربات مدیریت ادمین‌های مرزبان راه‌اندازی شد!\n\n"
            f"⏰ دوره مانیتورینگ: {config.MONITORING_INTERVAL} ثانیه\n"
            f"📊 آستانه هشدار: {int(config.WARNING_THRESHOLD * 100)}%\n"
            f"🔗 آدرس مرزبان: {config.MARZBAN_URL}"
        )
        for sudo_id in config.SUDO_ADMINS:
            try:
                await self.bot.send_message(sudo_id, startup_message)
            except Exception as e:
                logger.warning(f"Failed to send startup message to sudo {sudo_id}: {e}")


class ForcedJoinMiddleware(BaseMiddleware):
    def __init__(self, bot: Bot):
        super().__init__()
        self.bot = bot

    async def __call__(self, handler, event, data):
        try:
            user = getattr(event, "from_user", None)
            if not user:
                return await handler(event, data)
            user_id = int(user.id)
            if user_id in config.SUDO_ADMINS:
                return await handler(event, data)
            # Users must be able to opt out even without channel membership.
            if getattr(event, "data", "") in {
                "forced_join_refresh", "ui:cancel",
                "broadcast:unsubscribe", "broadcast:subscribe",
            }:
                return await handler(event, data)
            if isinstance(event, Message):
                raw_text = str(getattr(event, "text", "") or "").strip()
                first_word = raw_text.split(maxsplit=1)[0].split("@", 1)[0].lower() if raw_text else ""
                if raw_text in {"/cancel", "لغو", "❌ لغو", "انصراف"} or first_word in {
                    "/unsubscribe", "/subscribe", "/notifications",
                    "/notifications_off", "/notifications_on",
                }:
                    return await handler(event, data)

            channels = await db.get_forced_channels()
            if not channels:
                return await handler(event, data)

            not_joined = []
            errors = []
            for channel in channels:
                check = await check_membership(self.bot, channel, user_id)
                if check.state == ForcedJoinState.NOT_JOINED:
                    not_joined.append(channel)
                elif check.state == ForcedJoinState.ERROR:
                    errors.append((channel, check.error))

            if not not_joined and not errors:
                return await handler(event, data)

            lines = []
            keyboard_rows = []
            if not_joined:
                lines.extend(["برای استفاده از ربات، ابتدا در کانال‌های زیر عضو شوید:", ""])
                for channel in not_joined:
                    title = str(channel.get("title") or channel.get("chat_id"))
                    link = channel.get("invite_link")
                    if not link and str(channel.get("chat_id") or "").startswith("@"):
                        link = f"https://t.me/{str(channel['chat_id']).lstrip('@')}"
                    lines.append(f"• {title}")
                    if link:
                        keyboard_rows.append([InlineKeyboardButton(text=title, url=link)])

            if errors:
                if lines:
                    lines.append("")
                lines.append("⚠️ بررسی عضویت یک کانال موقتاً ممکن نیست.")
                lines.append("مدیریت باید اتصال کانال را از بخش «عضویت اجباری» تست/اصلاح کند.")
                for channel, error in errors:
                    logger.warning(
                        "Forced join check failed channel=%r user=%s: %s",
                        channel.get("chat_id"), user_id, error,
                    )

            keyboard_rows.append([
                InlineKeyboardButton(text="✅ بررسی مجدد", callback_data="forced_join_refresh")
            ])
            markup = InlineKeyboardMarkup(inline_keyboard=keyboard_rows)
            if isinstance(event, CallbackQuery) and event.message:
                await event.message.answer("\n".join(lines), reply_markup=markup)
            elif isinstance(event, Message):
                await event.answer("\n".join(lines), reply_markup=markup)
            else:
                await self.bot.send_message(user_id, "\n".join(lines), reply_markup=markup)
            return None
        except Exception as exc:
            logger.error("ForcedJoinMiddleware error: %s", exc)
            return await handler(event, data)

    async def help_handler(self, message: Message, state: FSMContext = None):
        """Handler for unrecognized commands and help."""
        user_id = message.from_user.id
        
        # Log handler activation with detailed state information
        current_state = await state.get_state() if state else None
        logger.info(f"Help handler activated for user {user_id}, current state: {current_state}, message: {message.text}")
        
        # This should not happen anymore due to StateFilter(None), but keep as safety check
        if current_state:
            logger.error(f"CRITICAL: Help handler called for user {user_id} in state {current_state} - StateFilter(None) not working properly!")
            return  # Don't interfere with FSM flow
        
        # Check if user is authorized
        if user_id not in config.SUDO_ADMINS and not await db.is_admin_authorized(user_id):
            from handlers.public_handlers import get_public_main_keyboard
            await message.answer("به ربات خوش آمدید!", reply_markup=get_public_main_keyboard())
            return
        
        # Different help messages for sudo and regular admins
        if user_id in config.SUDO_ADMINS:
            logger.info(f"Providing sudo admin help to user {user_id}")
            help_text = (
                "🤖 دستورات سودو ادمین:\n\n"
                "📝 مدیریت ادمین‌ها:\n"
                "• /add_admin - افزودن ادمین جدید\n"
                "• /show_admins یا /list_admins - نمایش لیست ادمین‌ها\n"
                "• /remove_admin - غیرفعالسازی پنل\n"
                "• /edit_panel - ویرایش محدودیت‌های پنل\n"
                "• /admin_status - وضعیت تفصیلی ادمین‌ها\n"
                "• /activate_admin - فعالسازی ادمین غیرفعال\n"
                "• /style - ایموجی و استایل\n\n"
                "📋 یا از دکمه‌های شیشه‌ای استفاده کنید:"
            )
            from handlers.sudo_handlers import get_sudo_keyboard
            await message.answer(help_text, reply_markup=get_sudo_keyboard())
        else:
            logger.info(f"Providing regular admin help to user {user_id}")
            help_text = (
                "🤖 دستورات ادمین معمولی:\n\n"
                "📊 گزارش‌گیری:\n"
                "• /گزارش_من - گزارش لحظه‌ای شما\n"
                "• /کاربران_من - لیست کاربران شما\n\n"
                "📋 یا از دکمه‌های شیشه‌ای استفاده کنید:"
            )
            from handlers.admin_handlers import get_admin_keyboard
            await message.answer(help_text, reply_markup=get_admin_keyboard())
        
        logger.info(f"Help message sent to user {user_id}")

    async def unauthorized_handler(self, message: Message, state: FSMContext = None):
        """Handler for unauthorized users."""
        user_id = message.from_user.id
        
        # Log handler activation with state information
        current_state = await state.get_state() if state else None
        logger.info(f"Unauthorized handler activated for user {user_id}, current state: {current_state}, message: {message.text}")
        
        # This should not happen with proper StateFilter, but keep as safety check
        if current_state:
            logger.warning(f"Unauthorized handler called for user {user_id} in state {current_state} with message: {message.text} - this should not happen")
            return  # Don't interfere with FSM flow
        
        # Forced join gate for any non-sudo
        if user_id not in config.SUDO_ADMINS:
            chans = await db.get_forced_channels()
            if chans:
                # Check membership in all active channels
                not_joined = []
                for ch in chans:
                    try:
                        member = await self.bot.get_chat_member(chat_id=ch.get('chat_id'), user_id=user_id)
                        status = getattr(member, 'status', None)
                        if str(status).lower() not in ['member', 'administrator', 'creator']:
                            not_joined.append(ch)
                    except Exception:
                        # If check fails, require join via invite link if exists
                        not_joined.append(ch)
                if not_joined:
                    lines = ["برای استفاده از ربات، ابتدا در کانال‌های زیر عضو شوید:", ""]
                    kb_rows = []
                    for ch in not_joined:
                        title = ch.get('title') or ch.get('chat_id')
                        link = ch.get('invite_link') or (f"https://t.me/{title.lstrip('@')}" if str(ch.get('chat_id')).startswith('@') else None)
                        if link:
                            lines.append(f"• {title}")
                            kb_rows.append([InlineKeyboardButton(text=title, url=link)])
                        else:
                            lines.append(f"• {title}")
                    kb_rows.append([InlineKeyboardButton(text="✅ بررسی مجدد", callback_data="forced_join_refresh")])
                    await message.answer("\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows))
                    return

        # If not sudo and not admin, show public menu
        if user_id not in config.SUDO_ADMINS and not await db.is_admin_authorized(user_id):
            from handlers.public_handlers import get_public_main_keyboard
            await message.answer(
                "به ربات خوش آمدید!",
                reply_markup=get_public_main_keyboard()
            )
            logger.info(f"Public user {user_id} opened the bot")

    async def general_message_handler(self, message: Message, state: FSMContext = None):
        """General handler for unhandled messages."""
        user_id = message.from_user.id
        
        # Log handler activation with detailed state information
        current_state = await state.get_state() if state else None
        logger.info(f"General message handler activated for user {user_id}, current state: {current_state}, message: {message.text}")
        
        # This should not happen with StateFilter(None), but keep as safety check
        if current_state:
            logger.error(f"CRITICAL: General handler called for user {user_id} in state {current_state} with message: {message.text} - StateFilter(None) not working properly!")
            return  # Don't interfere with FSM flow
        
        # Check if user is sudo admin
        if user_id in config.SUDO_ADMINS:
            logger.info(f"Providing sudo admin help to user {user_id}")
            await message.answer(
                "🔐 شما سودو ادمین هستید.\n\n"
                "📋 دستورات موجود:\n"
                "• /start - منوی اصلی\n"
                "• /add_admin - افزودن ادمین جدید\n"
                "• /show_admins - نمایش لیست ادمین‌ها\n"
                "• /remove_admin - غیرفعالسازی پنل\n"
                "• /edit_panel - ویرایش محدودیت‌های پنل\n"
                "• /admin_status - وضعیت ادمین‌ها\n"
                "• /activate_admin - فعالسازی ادمین غیرفعال\n"
                "• /style - ایموجی و استایل\n\n"
                "برای دسترسی به منوی اصلی /start را بزنید."
            )
            logger.info(f"Sudo admin help message sent to user {user_id}")
            return
        
        # Check if user is authorized admin
        if await db.is_admin_authorized(user_id):
            logger.info(f"Providing regular admin help to user {user_id}")
            await message.answer(
                "👋 شما ادمین معمولی هستید.\n\n"
                "📋 دستورات موجود:\n"
                "• /start - منوی اصلی\n"
                "• /گزارش_من - گزارش استفاده\n"
                "• /کاربران_من - لیست کاربران\n"
                "• /اطلاعات_من - اطلاعات حساب\n\n"
                "برای دسترسی به منوی اصلی /start را بزنید."
            )
            logger.info(f"Regular admin help message sent to user {user_id}")
            return
        
        # Unauthorized user
        from handlers.public_handlers import get_public_main_keyboard
        await message.answer("به ربات خوش آمدید!", reply_markup=get_public_main_keyboard())

    async def start_polling(self):
        """Start bot polling."""
        logger.info("Starting bot polling...")
        
        try:
            # Start monitoring scheduler
            await self.scheduler.start()
            
            # Start polling
            await self.dp.start_polling(self.bot)
            
        except Exception as e:
            logger.error(f"Error during polling: {e}")
            raise
        finally:
            await self.cleanup()

    async def cleanup(self):
        """Cleanup resources."""
        logger.info("Cleaning up bot resources...")
        
        try:
            if self.scheduler:
                await self.scheduler.stop()
            
            await db.close()
            await self.bot.session.close()
            
        except Exception as e:
            logger.error(f"Error during cleanup: {e}")

    async def send_startup_message(self):
        """Send startup notification to sudo admins."""
        startup_message = (
            "🚀 ربات مدیریت ادمین‌های مرزبان راه‌اندازی شد!\n\n"
            f"⏰ دوره مانیتورینگ: {config.MONITORING_INTERVAL} ثانیه\n"
            f"📊 آستانه هشدار: {int(config.WARNING_THRESHOLD * 100)}%\n"
            f"🔗 آدرس مرزبان: {config.MARZBAN_URL}"
        )
        
        for sudo_id in config.SUDO_ADMINS:
            try:
                await self.bot.send_message(sudo_id, startup_message)
            except Exception as e:
                logger.warning(f"Failed to send startup message to sudo {sudo_id}: {e}")


async def main():
    """Main function."""
    try:
        # Validate config
        if not config.BOT_TOKEN or config.BOT_TOKEN == "YOUR_BOT_TOKEN":
            logger.error("BOT_TOKEN is not set in config!")
            return
        
        if not config.SUDO_ADMINS:
            logger.error("No SUDO_ADMINS configured!")
            return
        
        # Create and setup bot
        bot = MarzbanAdminBot()
        await bot.setup()
        
        # Start polling
        await bot.start_polling()
        
    except KeyboardInterrupt:
        logger.info("Bot stopped by user")
    except Exception as e:
        logger.error(f"Critical error: {e}")
        raise


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Application terminated by user")
    except Exception as e:
        logger.error(f"Application failed: {e}")
        sys.exit(1)
