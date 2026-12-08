from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Iterable


@dataclass(frozen=True)
class ScreenDef:
    key: str
    scope: str
    category: str
    title: str
    rank: int = 50


@dataclass(frozen=True)
class ButtonDef:
    key: str
    screen: str
    title: str
    callback_data: str
    default_text: str | None = None
    rank: int = 50
    navigation_type: str = "action"


@dataclass(frozen=True)
class ButtonResolution:
    button: ButtonDef | None
    excluded_reason: str | None = None


SCOPE_META = {
    "customer": ("کاربر و نماینده", "👤"),
    "manage": ("مدیریت ربات", "🛠"),
}

CATEGORY_META = {
    "main": ("صفحه اصلی و ناوبری", "🏠"),
    "sales": ("خرید و پلن‌ها", "🛒"),
    "trial": ("تست رایگان", "🧪"),
    "account": ("پنل و حساب", "🧩"),
    "payment": ("پرداخت و سفارش", "💳"),
    "support": ("پشتیبانی", "🎧"),
    "dashboard": ("مرکز مدیریت", "🧭"),
    "products": ("محصولات و پنل‌ها", "📦"),
    "orders": ("سفارش‌ها", "🧾"),
    "users": ("کاربران", "👥"),
    "finance": ("مالی و پرداخت", "💵"),
    "discounts": ("تخفیف‌ها", "🎟"),
    "trial_admin": ("تنظیمات تست", "🧪"),
    "support_admin": ("تیکت و پشتیبانی", "🎧"),
    "access": ("ادمین‌ها و دسترسی", "🔐"),
    "reports": ("آمار و گزارش", "📊"),
    "broadcast": ("اطلاع‌رسانی", "📢"),
    "content": ("متن، دکمه و ظاهر", "🎨"),
    "settings": ("تنظیمات", "⚙️"),
    "tools": ("ابزارها و بکاپ", "🧰"),
}


SCREENS: dict[str, ScreenDef] = {
    "public.home": ScreenDef("public.home", "customer", "main", "صفحه اصلی مشتری", 0),
    "reseller.home": ScreenDef("reseller.home", "customer", "main", "صفحه اصلی نماینده", 1),
    "home.shared": ScreenDef("home.shared", "customer", "main", "دکمه‌های مشترک صفحه اصلی", 2),
    "access.forced_join": ScreenDef("access.forced_join", "customer", "main", "بررسی عضویت کانال‌ها", 3),
    "reseller.navigation": ScreenDef("reseller.navigation", "customer", "main", "بازگشت به صفحه اصلی نماینده", 90),
    "purchase.entry": ScreenDef("purchase.entry", "customer", "sales", "شروع خرید", 0),
    "fastly.shop": ScreenDef("fastly.shop", "customer", "sales", "فروشگاه Fastly", 6),
    "purchase.duration": ScreenDef("purchase.duration", "customer", "sales", "انتخاب مدت", 1),
    "purchase.plan": ScreenDef("purchase.plan", "customer", "sales", "انتخاب پلن", 2),
    "purchase.summary": ScreenDef("purchase.summary", "customer", "sales", "خلاصه خرید", 3),
    "tariffs.home": ScreenDef("tariffs.home", "customer", "sales", "تعرفه‌ها", 4),
    "payment.checkout": ScreenDef("payment.checkout", "customer", "payment", "پرداخت و ثبت سفارش", 0),
    "payment.kyc": ScreenDef("payment.kyc", "customer", "payment", "بررسی کارت پیش از پرداخت", 1),
    "trial.home": ScreenDef("trial.home", "customer", "trial", "صفحه تست رایگان", 0),
    "trial.config": ScreenDef("trial.config", "customer", "trial", "تست رایگان کانفیگ", 1),
    "trial.panel": ScreenDef("trial.panel", "customer", "trial", "تست پنل نمایندگی", 2),
    "reseller.account": ScreenDef("reseller.account", "customer", "account", "حساب نماینده", 0),
    "reseller.renew": ScreenDef("reseller.renew", "customer", "account", "تمدید و افزایش", 1),
    "reseller.cleanup": ScreenDef("reseller.cleanup", "customer", "account", "پاکسازی کاربران نماینده", 2),
    "wallet.home": ScreenDef("wallet.home", "customer", "account", "کیف پول مشتری", 3),
    "wallet.ledger": ScreenDef("wallet.ledger", "customer", "payment", "گردش مالی", 3),
    "payg.dashboard": ScreenDef("payg.dashboard", "customer", "account", "داشبورد PAYG", 4),
    "wallet.services": ScreenDef("wallet.services", "customer", "account", "سرویس‌های من", 5),
    "fixed.dashboard": ScreenDef("fixed.dashboard", "customer", "account", "داشبورد سرویس کامل", 6),
    "payg.report": ScreenDef("payg.report", "customer", "account", "گزارش مصرف PAYG", 7),
    "support.home": ScreenDef("support.home", "customer", "support", "پشتیبانی", 0),
    "support.mine": ScreenDef("support.mine", "customer", "support", "تیکت‌های من", 1),
    "support.ticket": ScreenDef("support.ticket", "customer", "support", "جزئیات تیکت", 2),
    "support.close": ScreenDef("support.close", "customer", "support", "تأیید بستن تیکت", 3),
    "admin.dashboard": ScreenDef("admin.dashboard", "manage", "dashboard", "مرکز مدیریت ربات", 0),
    "admin.navigation": ScreenDef("admin.navigation", "manage", "dashboard", "ناوبری مدیریت", 90),
    "admin.panels": ScreenDef("admin.panels", "manage", "products", "مرکز پنل‌ها", 0),
    "admin.panel_add": ScreenDef("admin.panel_add", "manage", "products", "افزودن پنل", 1),
    "admin.reseller_management": ScreenDef(
        "admin.reseller_management", "manage", "products", "مدیریت نمایندگان", 1
    ),
    "admin.panel_import": ScreenDef("admin.panel_import", "manage", "products", "افزودن پنل قبلی", 2),
    "admin.panel_cleanup": ScreenDef("admin.panel_cleanup", "manage", "products", "پاکسازی و نگهداری پنل‌ها", 3),
    "admin.products": ScreenDef("admin.products", "manage", "products", "محصولات و پلن‌ها", 4),
    "admin.fastly": ScreenDef("admin.fastly", "manage", "products", "مدیریت فروشگاه Fastly", 6),
    "admin.rebecca": ScreenDef("admin.rebecca", "manage", "products", "سرویس‌های Rebecca", 5),
    "admin.orders": ScreenDef("admin.orders", "manage", "orders", "سفارش‌ها", 0),
    "admin.users": ScreenDef("admin.users", "manage", "users", "کاربران", 0),
    "admin.finance": ScreenDef("admin.finance", "manage", "finance", "مالی و پرداخت", 0),
    "admin.discounts": ScreenDef("admin.discounts", "manage", "discounts", "مدیریت تخفیف‌ها", 0),
    "admin.trial": ScreenDef("admin.trial", "manage", "trial_admin", "تنظیمات تست رایگان", 0),
    "admin.trial_card": ScreenDef("admin.trial_card", "manage", "trial_admin", "تصویر و QR تست", 3),
    "admin.channel_post": ScreenDef("admin.channel_post", "manage", "content", "دکمه‌های پست کانال", 3),
    "admin.panel_trial": ScreenDef("admin.panel_trial", "manage", "trial_admin", "تنظیمات تست پنل", 1),
    "admin.support": ScreenDef("admin.support", "manage", "support_admin", "پشتیبانی و تیکت", 0),
    "admin.access": ScreenDef("admin.access", "manage", "access", "ادمین‌ها و دسترسی", 0),
    "admin.reports": ScreenDef("admin.reports", "manage", "reports", "آمار و گزارشات", 0),
    "admin.broadcast": ScreenDef("admin.broadcast", "manage", "broadcast", "اطلاع‌رسانی", 0),
    "admin.content": ScreenDef("admin.content", "manage", "content", "متن، دکمه و استایل", 0),
    "admin.settings": ScreenDef("admin.settings", "manage", "settings", "تنظیمات", 0),
    "admin.tools": ScreenDef("admin.tools", "manage", "tools", "ابزارها و بکاپ", 0),
}


def _clean(value: str | None) -> str:
    text = str(value or "").strip()
    text = re.sub(r"^[^\w@]+", "", text, flags=re.UNICODE).strip()
    return re.sub(r"\s+", " ", text)


BUTTONS: tuple[ButtonDef, ...] = (
    ButtonDef("admin.discounts.payg", "admin.discounts", "تخفیف اختصاصی PAYG", "paygadmin:discounts", rank=10),
    ButtonDef("admin.discounts.payg.search", "admin.discounts", "جست‌وجوی مشتری PAYG", "paygadmin:discount:search", rank=11),
    ButtonDef("admin.discounts.payg.list", "admin.discounts", "فهرست مشتریان PAYG", "paygadmin:discount:list:0", rank=12),
    ButtonDef("admin.discounts.payg.provision", "admin.discounts", "عملیات نیمه‌کاره Rebecca", "paygadmin:provision:pending", rank=13),
    ButtonDef("public.home.buy", "public.home", "خرید پنل نمایندگی", "public_buy_reseller", rank=0),
    ButtonDef("public.home.fastly", "fastly.shop", "خرید اکانت Fastly", "fastly:home", rank=1),
    ButtonDef("fastly.shop.orders", "fastly.shop", "سفارش‌های من", "fastly:orders", rank=2),
    ButtonDef("fastly.shop.claims", "fastly.shop", "درخواست تعویض", "fastly:claimitems", rank=3),
    ButtonDef("home.shared.wallet", "home.shared", "کیف پول من", "wallet:home", rank=4),
    ButtonDef("home.shared.services", "home.shared", "سرویس‌های من", "wallet:accounts", rank=5),
    ButtonDef("home.shared.payg_reports", "home.shared", "گزارش مصرف PAYG", "wallet:reports", rank=6),
    ButtonDef("home.shared.ledger", "home.shared", "گردش مالی", "wallet:ledger:all:0", rank=7),
    ButtonDef("home.shared.reports_hub", "home.shared", "گزارش‌های من", "customer:reports", rank=8),
    ButtonDef("home.shared.explore_hub", "home.shared", "تعرفه و تست", "customer:explore", rank=9),
    ButtonDef("home.shared.account_hub", "home.shared", "حساب و پشتیبانی", "customer:account", rank=10),
    ButtonDef("wallet.home.topup", "wallet.home", "افزایش اعتبار", "wallet:topup", rank=0),
    ButtonDef("wallet.home.accounts", "wallet.home", "سرویس‌های من", "wallet:accounts", rank=2),
    ButtonDef("wallet.ledger.topup", "wallet.ledger", "شارژها", "wallet:ledger:topup:0", rank=0),
    ButtonDef("wallet.ledger.usage", "wallet.ledger", "هزینه مصرف", "wallet:ledger:payg_usage:0", rank=1),
    ButtonDef("wallet.ledger.refund", "wallet.ledger", "بازپرداخت‌ها", "wallet:ledger:refund:0", rank=2),
    ButtonDef("wallet.ledger.adjustment", "wallet.ledger", "اصلاح مالی", "wallet:ledger:adjustment:0", rank=3),
    ButtonDef("wallet.ledger.other", "wallet.ledger", "سایر تراکنش‌ها", "wallet:ledger:other:0", rank=4),
    ButtonDef("reseller.home.info", "reseller.home", "اطلاعات من", "my_info", rank=0),
    ButtonDef("reseller.home.report", "reseller.home", "گزارش من", "my_report", rank=1),
    ButtonDef("reseller.home.users", "reseller.home", "کاربران من", "my_users", rank=2),
    ButtonDef("reseller.home.reactivate", "reseller.home", "فعال‌سازی کاربران", "reactivate_users", rank=3),
    ButtonDef("reseller.home.buy", "reseller.home", "خرید پنل نمایندگی", "admin_buy_reseller", rank=4),
    ButtonDef("reseller.home.renew", "reseller.home", "تمدید/افزایش", "admin_renew", rank=5),
    ButtonDef("home.shared.tariffs", "home.shared", "تعرفه‌ها", "tariffs:home", rank=0),
    ButtonDef("home.shared.trial", "home.shared", "تست رایگان", "svcmarket:trial", rank=1),
    ButtonDef("home.shared.kyc", "home.shared", "وضعیت احراز هویت", "kyc:status", rank=2),
    ButtonDef("home.shared.support", "home.shared", "پشتیبانی", "support:home", rank=3),
    ButtonDef("access.forced_join.refresh", "access.forced_join", "بررسی مجدد عضویت", "forced_join_refresh", rank=0),
    ButtonDef("reseller.navigation.back", "reseller.navigation", "بازگشت", "back_to_admin_main", rank=0, navigation_type="back"),
    ButtonDef("trial.home.config", "trial.home", "کانفیگ تست", "trialv2:choose:config", rank=0),
    ButtonDef("trial.home.panel", "trial.home", "پنل نمایندگی تست", "trialv2:choose:panel", rank=1),
    ButtonDef("trial.home.back", "trial.home", "بازگشت", "svcmarket:home", rank=90, navigation_type="back"),
    ButtonDef("trial.config.back", "trial.config", "بازگشت", "trialv2:root", rank=90, navigation_type="back"),
    ButtonDef("support.home.new", "support.home", "ایجاد تیکت", "support:new", rank=0),
    ButtonDef("support.home.mine", "support.home", "تیکت‌های من", "support:mine", rank=1),
    ButtonDef("support.home.back", "support.home", "بازگشت", "public_back_main", rank=90, navigation_type="back"),
    ButtonDef("support.mine.open", "support.mine", "تیکت‌های باز", "support:mine:open:0", rank=0),
    ButtonDef("support.mine.closed", "support.mine", "تیکت‌های بسته", "support:mine:closed:0", rank=1),
    ButtonDef("support.mine.back", "support.mine", "بازگشت", "support:home", "بازگشت", 90, navigation_type="back"),
    ButtonDef("reseller.cleanup.confirm_expired", "reseller.cleanup", "تأیید حذف کاربران منقضی", "global_cleanup_confirm", rank=0),
    ButtonDef("reseller.cleanup.confirm_quota", "reseller.cleanup", "تأیید حذف کاربران با سهمیه تمام‌شده", "global_small_quota_cleanup_confirm", rank=1),
    ButtonDef("payment.checkout.discount", "payment.checkout", "اعمال کد تخفیف", "ux:checkout:code", rank=0),
    ButtonDef("payment.checkout.continue", "payment.checkout", "ادامه به پرداخت", "ux:checkout:nocode", "ادامه به پرداخت", 1),
    ButtonDef("payment.checkout.no_discount", "payment.checkout", "ادامه بدون تخفیف", "ux:checkout:nocode", "ادامه بدون تخفیف", 2),
    ButtonDef("payment.kyc.resume", "payment.kyc", "ادامه پرداخت سفارش قبلی", "ckyc:resume", rank=0),
    ButtonDef("payment.kyc.advanced", "payment.kyc", "احراز هویت پیشرفته", "kyc:level:2", rank=1),

    ButtonDef("admin.fastly.home", "admin.fastly", "مدیریت فروشگاه Fastly", "fastlyadmin:home", rank=0),
    ButtonDef("admin.fastly.products", "admin.fastly", "محصولات Fastly", "fastlyadmin:products", rank=1),
    ButtonDef("admin.fastly.new", "admin.fastly", "افزودن محصول", "fastlyadmin:new", rank=2),
    ButtonDef("admin.fastly.orders", "admin.fastly", "رسیدهای در انتظار", "fastlyadmin:orders", rank=3),
    ButtonDef("admin.fastly.claims", "admin.fastly", "درخواست‌های تعویض", "fastlyadmin:claims", rank=4),
    ButtonDef("admin.fastly.stats", "admin.fastly", "آمار فروش", "fastlyadmin:stats", rank=5),
    ButtonDef("admin.dashboard.sales", "admin.dashboard", "فروش و تعرفه‌ها", "sudo_menu_sales", "فروش و تعرفه‌ها", 0),
    ButtonDef("admin.dashboard.panels", "admin.dashboard", "مرکز پنل‌ها", "sudo_menu_panels", rank=1),
    ButtonDef("admin.dashboard.operations", "admin.dashboard", "مرکز عملیات", "gops:home", rank=2),
    ButtonDef("admin.dashboard.hub_panels", "admin.dashboard", "پنل‌ها و ادمین‌ها", "ops:hub:panels", rank=1),
    ButtonDef("admin.dashboard.hub_sales", "admin.dashboard", "فروش و سفارش‌ها", "ops:hub:sales", rank=2),
    ButtonDef("admin.dashboard.hub_finance", "admin.dashboard", "مالی و پرداخت‌ها", "ops:hub:finance", rank=3),
    ButtonDef("admin.dashboard.hub_customers", "admin.dashboard", "کاربران و دسترسی‌ها", "ops:hub:customers", rank=4),
    ButtonDef("admin.dashboard.hub_access", "admin.dashboard", "KYC و دسترسی‌ها", "ops:hub:access", rank=4),
    ButtonDef("admin.dashboard.hub_users", "admin.dashboard", "کاربران و پشتیبانی", "ops:hub:users", rank=5),
    ButtonDef("admin.dashboard.hub_monitor", "admin.dashboard", "گزارش و مانیتورینگ", "ops:hub:monitor", rank=6),
    ButtonDef("admin.dashboard.hub_settings", "admin.dashboard", "تنظیمات و ابزارها", "ops:hub:settings", rank=7),
    ButtonDef("admin.dashboard.hub_content", "admin.dashboard", "ظاهر و محتوا", "ops:hub:content", rank=8),
    ButtonDef("admin.dashboard.orders", "admin.dashboard", "سفارش‌ها", "cc:orders:0", rank=2),
    ButtonDef("admin.dashboard.products", "admin.dashboard", "محصولات و پلن‌ها", "sales_manage", rank=3),
    ButtonDef("admin.dashboard.users", "admin.dashboard", "کاربران", "cc:users:0", rank=4),
    ButtonDef("admin.dashboard.finance", "admin.dashboard", "مالی و پرداخت", "sudo_menu_sales", "مالی و پرداخت", 5),
    ButtonDef("admin.dashboard.discounts", "admin.dashboard", "تخفیف‌ها", "cc:discounts", rank=6),
    ButtonDef("admin.dashboard.trial", "admin.dashboard", "تست رایگان", "cc:test", rank=7),
    ButtonDef("admin.dashboard.admins", "admin.dashboard", "ادمین‌های ربات", "cc:botadmins", rank=8),
    ButtonDef("admin.dashboard.stats", "admin.dashboard", "آمار و گزارشات", "cc:stats", rank=9),
    ButtonDef("admin.dashboard.broadcast", "admin.dashboard", "اطلاع‌رسانی", "sudo_menu_broadcast", rank=10),
    ButtonDef("admin.dashboard.support", "admin.dashboard", "پشتیبانی و تیکت", "cc:tickets:0", rank=11),
    ButtonDef("admin.dashboard.style", "admin.dashboard", "ایموجی و استایل", "style:menu", rank=12),
    ButtonDef("admin.dashboard.texts", "admin.dashboard", "مدیریت متن‌ها", "cc:texts", rank=13),
    ButtonDef("admin.dashboard.buttons", "admin.dashboard", "دکمه‌ها و منوها", "cc:buttons", rank=14),
    ButtonDef("admin.content.back", "admin.content", "بازگشت به مرکز ظاهر و محتوا", "ops:ui:home", "بازگشت به مرکز ظاهر و محتوا", rank=90, navigation_type="back"),
    ButtonDef("admin.dashboard.tools", "admin.dashboard", "ابزارها و بکاپ", "sudo_menu_backup", rank=15),
    ButtonDef("admin.dashboard.settings", "admin.dashboard", "تنظیمات", "sudo_menu_settings", rank=16),
    ButtonDef("admin.navigation.home", "admin.navigation", "خانه", "back_to_main", rank=0, navigation_type="home"),

    ButtonDef("admin.reseller_management.open", "admin.panels", "مدیریت نمایندگان", "resellercenter:home", "مدیریت نمایندگان", 0),
    ButtonDef("admin.reseller_management.back", "admin.reseller_management", "بازگشت به نمایندگان", "resellercenter:home", "⬅️ مدیریت نمایندگان", 90, navigation_type="back"),
    ButtonDef("admin.reseller_management.orders", "admin.reseller_management", "سفارش‌ها و پرداخت‌های نمایندگی", "cc:orders:submitted:0", "📋 سفارش‌ها و پرداخت‌های نمایندگی", 2),
    ButtonDef("admin.panels.cleanup", "admin.panels", "پاکسازی", "sudo_menu_cleanup", rank=0),
    ButtonDef("admin.panels.reports", "admin.panels", "گزارشات", "sudo_menu_reports", "گزارشات", 1),
    ButtonDef("admin.panels.status", "admin.panels", "وضعیت ادمین‌ها", "admin_status", rank=2),
    ButtonDef("admin.panels.add", "admin.panels", "افزودن ادمین", "add_admin", rank=3),
    ButtonDef("admin.panels.edit", "admin.panels", "ویرایش پنل", "edit_panel", rank=4),
    ButtonDef("admin.panels.edit_confirm", "admin.panels", "تأیید ویرایش پنل", "confirm_edit_panel", rank=5),
    ButtonDef("admin.panels.activate", "admin.panels", "فعالسازی پنل", "activate_admin", rank=6),
    ButtonDef("admin.panels.auto_import", "admin.panels", "کشف خودکار ادمین", "auto_import_admins", rank=9),
    ButtonDef("admin.panels.import", "admin.panels", "افزودن ادمین قبلی", "import_admin", rank=10),
    ButtonDef("admin.panels.remove", "admin.panels", "حذف کامل پنل", "remove_admin", rank=11),
    ButtonDef("admin.panels.list", "admin.panels", "لیست ادمین‌ها", "list_admins", rank=12),
    ButtonDef("admin.panels.refresh_import", "admin.panel_import", "بروزرسانی لیست", "auto_import_refresh", rank=0),
    ButtonDef("admin.panels.cancel_import", "admin.panel_import", "لغو", "auto_import_cancel", rank=90, navigation_type="back"),
    ButtonDef("admin.panel_add.no_plan", "admin.panel_add", "ادامه بدون پلن", "add_pick_plan_0", rank=0),
    ButtonDef("admin.panel_add.renew_inherit", "admin.panel_add", "تمدید مطابق پلن", "add_renew_mode_inherit", rank=10),
    ButtonDef("admin.panel_add.renew_inc", "admin.panel_add", "تمدید تدریجی مجاز", "add_renew_mode_inc", rank=11),
    ButtonDef("admin.panel_add.renew_full", "admin.panel_add", "فقط تمدید کامل", "add_renew_mode_full", rank=12),
    ButtonDef("admin.panel_add.confirm", "admin.panel_add", "تأیید و ایجاد", "confirm_create_admin", rank=20),
    ButtonDef("admin.panel_import.no_plan", "admin.panel_import", "ادامه بدون پلن", "import_pick_plan_0", rank=0),
    ButtonDef("admin.panel_import.renew_inherit", "admin.panel_import", "تمدید مطابق پلن", "import_renew_mode_inherit", rank=10),
    ButtonDef("admin.panel_import.renew_inc", "admin.panel_import", "تمدید تدریجی مجاز", "import_renew_mode_inc", rank=11),
    ButtonDef("admin.panel_import.renew_full", "admin.panel_import", "فقط تمدید کامل", "import_renew_mode_full", rank=12),
    ButtonDef("admin.panel_import.confirm", "admin.panel_import", "تأیید و افزودن", "confirm_import_admin", rank=20),
    ButtonDef("admin.cleanup.expired", "admin.panel_cleanup", "حذف منقضی‌های قدیمی", "sudo_cleanup_old_expired", rank=0),
    ButtonDef("admin.cleanup.quota", "admin.panel_cleanup", "حذف سهمیه‌های تمام‌شده", "sudo_cleanup_small_quota", rank=1),
    ButtonDef("admin.cleanup.reset", "admin.panel_cleanup", "ریست مصرف", "sudo_reset_usage", rank=2),
    ButtonDef("admin.cleanup.nonpayer", "admin.panel_cleanup", "ثبت عدم پرداخت", "sudo_non_payer", rank=3),

    ButtonDef("admin.products.add_plan", "admin.products", "افزودن پلن", "sales_add", rank=0),
    ButtonDef("admin.products.type_volume", "admin.products", "پلن حجمی", "sales_type_volume", rank=1),
    ButtonDef("admin.products.type_time", "admin.products", "پلن پکیجی زمانی", "sales_type_time", rank=2),
    ButtonDef("admin.products.type_unlimited", "admin.products", "پلن نامحدود", "sales_type_unlimited", rank=3),
    ButtonDef("admin.products.cap", "admin.products", "سقف هر کاربر در پلن نامحدود", "sales_unlimited_caps", rank=4),
    ButtonDef("admin.products.renew_incremental", "admin.products", "تمدید تدریجی مجاز", "sales_renew_mode_incremental", rank=3),
    ButtonDef("admin.products.renew_full", "admin.products", "فقط تمدید کامل", "sales_renew_mode_full", rank=4),
    ButtonDef("admin.products.services", "admin.products", "اتصال پلن به سرویس", "sales_edit_services", rank=5),
    ButtonDef("admin.products.rebecca", "admin.products", "سرویس‌های Rebecca", "rebecca_services", "سرویس‌های Rebecca", 6),
    ButtonDef("admin.products.rebecca_manage", "admin.products", "مدیریت سرویس‌های Rebecca", "rebecca_services", "مدیریت سرویس‌های Rebecca", 7),
    ButtonDef("admin.products.delete", "admin.products", "حذف پلن", "sales_delete", rank=8),
    ButtonDef("admin.products.back", "admin.products", "بازگشت", "pc:root", rank=90, navigation_type="back"),

    ButtonDef("admin.rebecca.add", "admin.rebecca", "افزودن سرویس", "rsvc:add", rank=0),
    ButtonDef("admin.rebecca.list", "admin.rebecca", "لیست سرویس‌ها", "rebecca_services", "لیست سرویس‌ها", 1),
    ButtonDef("admin.rebecca.custom_name", "admin.rebecca", "نام دلخواه", "radd:custom", rank=10),
    ButtonDef("admin.rebecca.confirm_add", "admin.rebecca", "ثبت سرویس", "radd:confirm", rank=11),
    ButtonDef("admin.rebecca.cancel", "admin.rebecca", "لغو", "rsvc:cancel", rank=90, navigation_type="back"),
    ButtonDef("admin.rebecca.selection_done", "admin.rebecca", "تأیید انتخاب", "rcp:done", rank=20),
    ButtonDef("admin.rebecca.manual_service", "admin.rebecca", "ورود دستی شناسه سرویس", "rcp:manual", rank=21),

    ButtonDef("admin.finance.cards", "admin.finance", "مدیریت کارت‌ها", "sales_cards", rank=0),
    ButtonDef("admin.finance.card_add", "admin.finance", "افزودن کارت", "card_add", rank=1),
    ButtonDef("admin.finance.card_delete", "admin.finance", "حذف کارت", "card_delete", rank=2),
    ButtonDef("admin.finance.card_toggle", "admin.finance", "فعال یا غیرفعال کردن کارت", "card_toggle", rank=3),
    ButtonDef("admin.finance.billing", "admin.finance", "تعرفه تمدید", "set_billing", rank=4),
    ButtonDef("admin.finance.payg_review", "admin.finance", "بازبینی مالی PAYG", "paygaudit:root", "🧾 بازبینی مالی PAYG", 30),
    ButtonDef("admin.finance.payg_hold_direct", "admin.finance", "بررسی و رفع تعلیق مالی", "paygaudit:holds", "🧾 بررسی و رفع تعلیق مالی", 31),
    ButtonDef("admin.finance.payg_review_resellers", "admin.reseller_management", "بازبینی و تعلیق مالی PAYG", "paygaudit:root", "🔒 بازبینی و تعلیق مالی PAYG", 30),
    ButtonDef("admin.finance.login_url", "admin.finance", "آدرس ورود", "set_login_url", rank=5),

    ButtonDef("admin.discounts.add", "admin.discounts", "ساخت کد تخفیف", "ops:disc:add", rank=0),
    ButtonDef("admin.discounts.percent", "admin.discounts", "درصدی", "ops:disc:type:percent", rank=10),
    ButtonDef("admin.discounts.fixed", "admin.discounts", "مبلغ ثابت", "ops:disc:type:fixed", rank=11),

    ButtonDef("admin.trial.config", "admin.trial", "تنظیم کانفیگ تست", "ux:trialadmin:config", rank=0),
    ButtonDef("admin.trial.card", "admin.trial_card", "تصویر QR تست", "trialcard:home", rank=0),
    ButtonDef("admin.channelpost.entry", "admin.channel_post", "دکمه‌های پست کانال", "pb:home", rank=0),
    ButtonDef("admin.trial.panel", "admin.trial", "تنظیم پنل تست", "ux:trialadmin:panel", rank=1),
    ButtonDef("admin.trial.services_allowed", "admin.trial", "پنل‌های قابل تست", "ux:trialadmin:plans", rank=2),
    ButtonDef("admin.trial.traffic", "admin.trial", "حجم تست", "ops:trial:traffic", rank=10),
    ButtonDef("admin.trial.duration", "admin.trial", "مدت تست", "ops:trial:duration", rank=11),
    ButtonDef("admin.trial.cooldown", "admin.trial", "فاصله دریافت تست", "ops:trial:cooldown", rank=12),
    ButtonDef("admin.trial.services", "admin.trial", "انتخاب سرویس Rebecca", "ops:trial:services", rank=13),
    ButtonDef("admin.trial.auto_service", "admin.trial", "انتخاب خودکار سرویس", "ops:trial:service:0", rank=14),
    ButtonDef("admin.trial.self", "admin.trial", "صدور تست برای خودم", "ops:trial:self", rank=15),
    ButtonDef("admin.panel_trial.traffic", "admin.panel_trial", "حجم", "ux:paneltrial:set:traffic", rank=0),
    ButtonDef("admin.panel_trial.duration", "admin.panel_trial", "اعتبار", "ux:paneltrial:set:duration", rank=1),
    ButtonDef("admin.panel_trial.users", "admin.panel_trial", "حد کاربر", "ux:paneltrial:set:users", rank=2),
    ButtonDef("admin.panel_trial.cooldown", "admin.panel_trial", "فاصله دریافت", "ux:paneltrial:set:cooldown", rank=3),

    ButtonDef("admin.support.open", "admin.support", "تیکت‌های باز", "cc:tickets:open:0", rank=0),
    ButtonDef("admin.support.closed", "admin.support", "تیکت‌های بسته", "cc:tickets:closed:0", rank=1),
    ButtonDef("admin.access.add", "admin.access", "افزودن مدیر", "ops:ba:add", rank=0),
    ButtonDef("admin.reports.legacy", "admin.reports", "گزارشات تکمیلی", "sudo_menu_reports", "گزارشات قدیمی", 0),
    ButtonDef("admin.broadcast.users", "admin.broadcast", "ارسال به تمام کاربران ربات", "broadcast_users", rank=0),
    ButtonDef("admin.broadcast.nonbuyers", "admin.broadcast", "کاربران بدون خرید", "broadcast_nonbuyers", rank=1),
    ButtonDef("admin.broadcast.all", "admin.broadcast", "ارسال به همه ادمین‌ها", "broadcast_all", rank=1),
    ButtonDef("admin.broadcast.active", "admin.broadcast", "ارسال به ادمین‌های فعال", "broadcast_active", rank=1),
    ButtonDef("admin.broadcast.confirm", "admin.broadcast", "تأیید ارسال", "broadcast_confirm", rank=20),
    ButtonDef("admin.broadcast.history", "admin.broadcast", "تاریخچه ارسال‌های همگانی", "broadcastq:list", "📊 وضعیت و مدیریت ارسال‌های همگانی", rank=2),
    ButtonDef("admin.broadcast.backhistory", "admin.broadcast", "بازگشت به تاریخچه", "broadcastq:list", "⬅️ تاریخچه ارسال همگانی", rank=90, navigation_type="back"),
    ButtonDef("admin.broadcast.backfromempty", "admin.broadcast", "بازگشت از ارسال ناموجود", "broadcastq:list", "بازگشت", rank=91, navigation_type="back"),
    ButtonDef("admin.settings.forced_join", "admin.settings", "کانال‌های اجباری", "forced_join_manage", rank=0),
    ButtonDef("admin.settings.forced_join_add", "admin.settings", "افزودن کانال اجباری", "forced_join_add", rank=1),
    ButtonDef("admin.settings.forced_join_recheck", "admin.settings", "تست مجدد کانال‌های اجباری", "forced_join_recheck", rank=2),
    ButtonDef("admin.settings.forced_join_delete", "admin.settings", "حذف کانال اجباری", "forced_join_del", rank=2),
    ButtonDef("admin.settings.forced_join_toggle", "admin.settings", "فعال یا غیرفعال کردن کانال", "forced_join_toggle", rank=3),
    ButtonDef("admin.tools.backup_now", "admin.tools", "بکاپ الان", "backup_now", rank=0),
    ButtonDef("admin.tools.backup_schedule", "admin.tools", "زمان‌بندی بکاپ", "backup_schedule", rank=1),
    ButtonDef("admin.tools.backup_restore", "admin.tools", "ریستور بکاپ", "backup_restore", rank=2),
)

_BY_CALLBACK: dict[str, list[ButtonDef]] = {}
for _button in BUTTONS:
    _BY_CALLBACK.setdefault(_button.callback_data, []).append(_button)

_HIDDEN_PREFIX_REASONS: tuple[tuple[str, str], ...] = (
    ("sudo_manage_admins", "مسیر سازگاری قدیمی مدیریت ادمین"),
    ("manage_list_all", "مسیر سازگاری قدیمی مدیریت ادمین"),
    ("manage_user_", "مسیر سازگاری قدیمی مدیریت ادمین"),
    ("manage_panel_", "مسیر سازگاری قدیمی مدیریت ادمین"),
    ("gops:", "کنترل داخلی مرکز عملیات"),
    ("pui:", "کنترل داخلی ویرایشگر"),
    ("puc:", "کنترل داخلی ویرایشگر"),
    ("uiv2:", "رابط قدیمی ویرایشگر"),
    ("uiv3:", "رابط قدیمی ویرایشگر"),
    ("uiv4:", "کنترل داخلی ویرایشگر"),
    ("style:", "کنترل داخلی استایل"),
    ("broadcast:", "تنظیمات خصوصی اعلان‌های کاربر"),
    ("pb:", "کنترل داخلی ویرایشگر پست"),
    ("dl:", "کنترل داخلی لینک‌ساز و انتخاب مقصد"),
    ("trialcard:", "کنترل داخلی تنظیمات تصویر و سهمیه تست"),
    ("svcmarket:trial:config", "مسیر سازگاری قدیمی تست"),
    ("svcmarket:trial:panel", "مسیر سازگاری قدیمی تست"),
    ("ops:configtrial:request", "مسیر دسترسی داخلی تست"),
    ("ops:paneltrial:request", "مسیر دسترسی داخلی تست"),
    ("ops:trial:request", "مسیر دسترسی داخلی تست"),
)

_DYNAMIC_PREFIX_REASONS: tuple[tuple[str, str], ...] = (
    ("buyflow:", "مرحله داخلی جریان خرید"),
    ("fastly:", "عملیات پویای فروشگاه اکانت"),
    ("fastlyadmin:", "عملیات پویای مدیریت فروشگاه"),
    ("planmarket:c:", "نام پنل یا دسته پویا"),
    ("planmarket:d:", "دسته زمانی پویا"),
    ("planmarket:p:", "پلن پویا"),
    ("planmarket:m:", "نوع پلن حجمی یا نامحدود در فروشگاه اصلی"),
    ("planmarket:md:", "دسته زمانی در حالت فروش"),
    ("planmarket:mp:", "جزئیات پلن در حالت فروش"),
    ("svcmarket:m:", "نوع پلن پویا در یک سرویس Rebecca"),
    ("svcmarket:md:", "دسته زمانی پلن در یک حالت فروش"),
    ("sales_cap:select:", "ویرایش سقف پویا برای پلن نامحدود"),
    ("trialv2:cfg:", "پنل تست پویا"),
    ("trialv2:panel:", "پنل تست پویا"),
    ("support:ticket:", "تیکت کاربر پویا"),
    ("support:closeask:", "عملیات روی تیکت پویا"),
    ("support:closeconfirm:", "عملیات روی تیکت پویا"),
    ("support:mine:open:", "صفحه‌بندی تیکت‌های باز"),
    ("support:mine:closed:", "صفحه‌بندی تیکت‌های بسته"),
    ("cc:ticket:", "تیکت مدیریت پویا"),
    ("cc:ticketclose:", "عملیات روی تیکت پویا"),
    ("cc:ticketcloseconfirm:", "عملیات روی تیکت پویا"),
    ("cc:user:", "کاربر پویا"),
    ("cc:order:", "سفارش پویا"),
    ("cc:receipt:", "رسید پویا"),
    ("ops:disc:item:", "کد تخفیف پویا"),
    ("ops:disc:toggle:", "عملیات روی کد تخفیف پویا"),
    ("ops:disc:delete:", "عملیات روی کد تخفیف پویا"),
    ("ops:trial:service:", "سرویس تست پویا"),
    ("order_approve_", "عملیات روی سفارش پویا"),
    ("order_reject_", "عملیات روی سفارش پویا"),
    ("order_retry_", "عملیات روی سفارش پویا"),
)


def screen_for(key: str) -> ScreenDef | None:
    return SCREENS.get(key)


def screens_for(scope: str, category: str | None = None) -> list[ScreenDef]:
    rows = [s for s in SCREENS.values() if s.scope == scope and (category is None or s.category == category)]
    return sorted(rows, key=lambda s: (s.rank, s.title))


def categories_for(scope: str) -> list[str]:
    present = {s.category for s in SCREENS.values() if s.scope == scope}
    return [key for key in CATEGORY_META if key in present]


def _excluded(callback_data: str) -> str | None:
    for prefix, reason in _HIDDEN_PREFIX_REASONS:
        if callback_data.startswith(prefix):
            return reason
    for prefix, reason in _DYNAMIC_PREFIX_REASONS:
        if callback_data.startswith(prefix):
            return reason
    return None


def resolve_button(callback_data: str, default_text: str | None = None) -> ButtonResolution:
    callback = str(callback_data or "")
    if not callback:
        return ButtonResolution(None, "callback خالی")
    candidates = _BY_CALLBACK.get(callback, [])
    if candidates:
        if len(candidates) == 1:
            return ButtonResolution(candidates[0], None)
        wanted = _clean(default_text)
        for candidate in candidates:
            if candidate.default_text and _clean(candidate.default_text) == wanted:
                return ButtonResolution(candidate, None)
        # When a callback has multiple declared screen entries, match the
        # human-facing title before falling back to ambiguous generic entries.
        # This keeps shared identity/KYC navigation discoverable in the editor.
        title_matches = [candidate for candidate in candidates if _clean(candidate.title) == wanted]
        if len(title_matches) == 1:
            return ButtonResolution(title_matches[0], None)
        # A shared home button can also appear in older customer/reseller
        # declarations with the same callback and title. Keep one owner in
        # the common home editor instead of hiding every duplicate as ambiguous.
        if len(title_matches) > 1:
            shared = [candidate for candidate in title_matches if candidate.screen == "home.shared"]
            if len(shared) == 1:
                return ButtonResolution(shared[0], None)
        generic = [candidate for candidate in candidates if candidate.default_text is None]
        if len(generic) == 1:
            return ButtonResolution(generic[0], None)
        return ButtonResolution(None, "دکمه نمایشی مشترک و مبهم")
    reason = _excluded(callback)
    if reason:
        return ButtonResolution(None, reason)
    return ButtonResolution(None, None)


def buttons_for_screen(screen_key: str) -> list[ButtonDef]:
    return sorted((b for b in BUTTONS if b.screen == screen_key), key=lambda b: (b.rank, b.title))


def is_explicitly_excluded(callback_data: str) -> bool:
    return _excluded(str(callback_data or "")) is not None


def all_registered_callbacks() -> set[str]:
    return set(_BY_CALLBACK)


def unresolved_static(callbacks: Iterable[tuple[str, str]]) -> list[tuple[str, str]]:
    missing: list[tuple[str, str]] = []
    for callback, text in callbacks:
        resolved = resolve_button(callback, text)
        if resolved.button is None and resolved.excluded_reason is None:
            missing.append((callback, text))
    return missing
