"""
bot.py – Entry point của Bot VIP:
1. Gói Locket Gold VIP (API CTV)
2. Gói Spotify Premium (API CTV)
Tích hợp web server giữ kết nối 24/7 trên Render, bảng điều khiển Admin,
quản lý đơn hàng VietQR tự động.
"""

import os
import sys
import asyncio
import logging
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler

# Đảm bảo UTF-8
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if sys.stderr and hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from datetime import datetime
from telegram import Update, BotCommand, BotCommandScopeDefault, BotCommandScopeChat
from telegram.ext import (
    ApplicationBuilder,
    ApplicationHandlerStop,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    TypeHandler,
    ConversationHandler,
    filters,
    ContextTypes,
)

import config
import database as db
import admin_security as adm_sec
from config import BOT_TOKEN, ADMIN_IDS
from handlers.user_handlers import (
    start, menu_cmd, myorders_cmd, support_cmd,
    help_cmd, account_cmd, apidocs_cmd, apierrors_cmd, setlang_cmd, check_account_cmd,
    cb_product, cb_plan,
    cb_paid, cb_buy, cb_cancel,
    cb_my_orders, cb_order_details, cb_support, cb_my_account,
    cb_cmd_setlang, cb_lang, cb_apidocs, cb_get_mobileconfig,
    cb_back_main, cb_back_products, cb_show_qr,
    receive_identifier, cancel_conv, resetspotify_user_cmd, guide_cmd, cb_show_guide, cb_free_locket, cb_user_reset_spotify_menu,
    troubleshoot_cmd, cb_troubleshoot, cb_quick_check,
    cb_coupon, cb_coupon_info, coupon_cmd, handle_user_coupon_text,
    WAITING_IDENTIFIER,
)
try:
    from handlers.user_handlers import zalo_cmd, cb_zalo_group
except (ImportError, AttributeError):
    async def zalo_cmd(update, ctx):
        import keyboards
        zkb = getattr(keyboards, "zalo_group_kb", getattr(keyboards, "support_kb", None))()
        await update.message.reply_text(
            "👥 <b>NHÓM HỖ TRỢ & GIAO LƯU ZALO — ALOPREMIUM</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "Tham gia cộng đồng Zalo để được hỗ trợ kỹ thuật và nhận mã giảm giá VIP!\n"
            "Hotline / Zalo CSKH: <code>0345.222.802</code>",
            parse_mode="HTML",
            reply_markup=zkb
        )

    async def cb_zalo_group(update, ctx):
        query = update.callback_query
        await query.answer()
        import keyboards
        zkb = getattr(keyboards, "zalo_group_kb", getattr(keyboards, "support_kb", None))()
        await query.message.reply_text(
            "👥 <b>NHÓM HỖ TRỢ & GIAO LƯU ZALO — ALOPREMIUM</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "Tham gia cộng đồng Zalo để được hỗ trợ kỹ thuật và nhận mã giảm giá VIP!\n"
            "Hotline / Zalo CSKH: <code>0345.222.802</code>",
            parse_mode="HTML",
            reply_markup=zkb
        )
try:
    from handlers.user_handlers import web_cmd
except (ImportError, AttributeError):
    async def web_cmd(update, ctx):
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup
        web_url = getattr(config, "WEBSITE_URL", "https://alopremium.shop")
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🌐 Mở Website AloPremium.Shop", url=web_url)],
            [InlineKeyboardButton("🏠 Về Menu Chính", callback_data="back_main")]
        ])
        await update.message.reply_text(
            f"🌐 <b>TRANG WEB CHÍNH THỨC — ALOPREMIUM.SHOP</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"• Mua gói VIP Locket Gold, AI Filters & Spotify tự động 24/7\n"
            f"• Tra cứu lịch sử đơn hàng & Tải lại cấu hình DNS miễn phí\n"
            f"• Nhận Link Studio chỉnh chú thích & đổi 38 khung viền\n\n"
            f"🔗 Truy cập ngay: <a href='{web_url}'>{web_url}</a>",
            parse_mode="HTML",
            reply_markup=kb
        )
try:
    from handlers.user_handlers import cb_ai_studio_opt, cb_buy_studio, cb_toggle_apps_addon
except (ImportError, AttributeError):
    try:
        import user_handlers
        cb_ai_studio_opt = getattr(user_handlers, "cb_ai_studio_opt", None)
        cb_buy_studio = getattr(user_handlers, "cb_buy_studio", None)
        cb_toggle_apps_addon = getattr(user_handlers, "cb_toggle_apps_addon", None)
    except Exception:
        cb_ai_studio_opt = None
        cb_buy_studio = None
        cb_toggle_apps_addon = None

if cb_ai_studio_opt is None:
    async def cb_ai_studio_opt(update, ctx):
        query = update.callback_query
        await query.answer("Hệ thống đang đồng bộ tính năng Studio, vui lòng thử lại sau giây lát!", show_alert=True)

if cb_buy_studio is None:
    async def cb_buy_studio(update, ctx):
        query = update.callback_query
        await query.answer("Hệ thống đang đồng bộ tính năng Studio, vui lòng thử lại sau giây lát!", show_alert=True)

if cb_toggle_apps_addon is None:
    async def cb_toggle_apps_addon(update, ctx):
        query = update.callback_query
        await query.answer("Hệ thống đang đồng bộ tùy chọn App VIP, vui lòng thử lại sau giây lát!", show_alert=True)

try:
    from handlers.user_handlers import cb_vip_pkg, cb_locket_with_addon, cb_aio_action
except (ImportError, AttributeError):
    async def cb_vip_pkg(update, ctx):
        query = update.callback_query
        await query.answer("Đang cập nhật thông tin gói VIP!", show_alert=True)

    async def cb_locket_with_addon(update, ctx):
        query = update.callback_query
        await query.answer("Đang cập nhật luồng chọn kèm Locket Gold!", show_alert=True)

    async def cb_aio_action(update, ctx):
        query = update.callback_query
        await query.answer("Đang cập nhật gói ALL IN ONE!", show_alert=True)

from handlers.admin_handlers import (
    admin_cmd, cb_admin,
    cb_admin_approve, cb_admin_reject,
    noti_cmd, notistop_cmd,
    rs_cmd, stats_cmd, users_cmd, find_cmd,
    ban_cmd, unban_cmd, orders_cmd, tokens_cmd,
    checkbank_cmd, addcode_cmd, delcode_cmd, codes_cmd, coin_cmd, packages_cmd, duyet_cmd, setprice_cmd,
    clearcache_cmd, grantcaption_cmd,
    handle_admin_text_input,
)

try:
    from handlers.admin_handlers import sync_cmd
except ImportError:
    async def sync_cmd(update, ctx):
        if update.effective_user.id not in ADMIN_IDS:
            return
        msg = await update.message.reply_text("⏳ Đang đồng bộ tài khoản từ web chủ...")
        try:
            from order_service import sync_upstream_orders
            cnt = await asyncio.to_thread(sync_upstream_orders)
            await msg.edit_text(f"✅ Đã đồng bộ <b>{cnt}</b> tài khoản từ web chủ thành công!", parse_mode="HTML")
        except Exception as e_s:
            await msg.edit_text(f"❌ Lỗi đồng bộ: {e_s}")

try:
    from handlers.admin_handlers import syncapps_cmd
except ImportError:
    syncapps_cmd = None

import web_server


logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)



# ── Luồng quét tự động số dư ngân hàng (ACB / TPBank) qua ThueAPIBank.vn ─────

async def bank_worker(bot):
    """Vòng lặp chạy ngầm quét biến động số dư ngân hàng và tự động từ chối đơn quá hạn 20 phút"""
    logger.info("🚀 Luồng ThueAPIBank worker đã khởi động...")
    import order_service
    cancel_counter = 5
    while True:
        interval = 2
        try:
            cancel_counter += 1
            if cancel_counter >= 5:
                cancel_counter = 0
                await asyncio.to_thread(order_service.cancel_expired_pending_orders)
            cfg = db.get_system_settings()
            interval = max(2, min(120, int(cfg.get("bot_check_interval_sec", 2) or 2)))
            if cfg.get("payments_enabled", True):
                await order_service.check_bank_payments(bot)
        except Exception as e:
            adm_sec.update_bot_runtime(bank_last_error=str(e)[:200])
            logger.warning(f"Bank worker loop error: {e}")
        await asyncio.sleep(interval)

async def keep_alive_worker():
    """Tự động ping server Render mỗi 8 phút để giữ máy chủ và bot luôn thức 24/7 (Async, không nghẽn)"""
    import httpx
    base = (os.getenv("RENDER_EXTERNAL_URL") or getattr(config, "WEBSITE_URL", "https://alopremium.shop") or "https://alopremium.shop").strip().rstrip("/")
    url = f"{base}/health"
    await asyncio.sleep(60)
    while True:
        try:
            async with httpx.AsyncClient(timeout=8) as client:
                await client.get(url, headers={"User-Agent": "RenderKeepAlive/1.0"})
        except Exception:
            pass
        await asyncio.sleep(480)


async def post_init(application):
    """Thiết lập danh sách lệnh Menu Telegram và đồng bộ Event Loop cho Web Server"""
    try:
        import web_server
        web_server.BOT_INSTANCE = application.bot
        web_server.BOT_LOOP = asyncio.get_running_loop()
    except Exception as e:
        logger.warning(f"Error binding bot loop: {e}")
    user_commands = [
        BotCommand("start", "Menu chính & Mua gói"),
        BotCommand("web", "Mở Website AloPremium.Shop"),
        BotCommand("account", "Tài khoản của tôi"),
        BotCommand("check", "Kiểm tra gói VIP & IP Spotify"),
        BotCommand("myorders", "Đơn hàng đã mua"),
        BotCommand("resetspotify", "Reset thiết bị Spotify"),
        BotCommand("support", "Hỗ trợ CSKH"),
        BotCommand("guide", "Hướng dẫn cài đặt iOS"),
        BotCommand("fix", "Cài rồi chưa lên Gold?"),
        BotCommand("help", "Hướng dẫn sử dụng"),
    ]

    admin_commands = [
        BotCommand("start", "Menu chính"),
        BotCommand("web", "Mở Website AloPremium.Shop"),
        BotCommand("admin", "Bảng điều khiển Admin"),
        BotCommand("coin", "Số dư Coin CTV API"),
        BotCommand("packages", "Bảng giá gói cước API"),
        BotCommand("orders", "Danh sách đơn hàng"),
        BotCommand("stats", "Thống kê doanh thu"),
        BotCommand("users", "Quản lý người dùng"),
        BotCommand("find", "Tìm kiếm đơn / user"),
        BotCommand("rs", "Reset thiết bị Spotify"),
        BotCommand("addcode", "Tạo mã giảm giá"),
        BotCommand("noti", "Gửi thông báo toàn hệ thống"),
        BotCommand("duyet", "Duyệt đơn thủ công"),
        BotCommand("sync", "Đồng bộ đơn hàng từ web chủ"),
        BotCommand("grantcaption", "Xem/Cấp lượt Caption VIP"),
        BotCommand("clearcache", "Xóa bộ nhớ đệm API 30s"),
        BotCommand("cancel", "Hủy thao tác đang làm"),
    ]

    try:
        await application.bot.set_my_commands(user_commands, scope=BotCommandScopeDefault())
        for aid in ADMIN_IDS:
            try:
                await application.bot.set_my_commands(admin_commands, scope=BotCommandScopeChat(chat_id=aid))
            except Exception:
                pass
        logger.info("✅ Đã cập nhật danh sách lệnh Telegram Menu thành công.")
    except Exception as e:
        logger.warning(f"Không thể cập nhật BotCommand: {e}")

    adm_sec.install_system_log_handler()
    try:
        me = await application.bot.get_me()
        adm_sec.update_bot_runtime(
            started_at=datetime.now().isoformat(),
            polling_active=True,
            bot_username=f"@{me.username}" if me and me.username else "@AloPremiumShop_Bot",
        )
    except Exception:
        adm_sec.update_bot_runtime(started_at=datetime.now().isoformat(), polling_active=True)

    if getattr(config, "THUEAPIBANK_TOKEN", ""):
        asyncio.create_task(bank_worker(application.bot))
        _bank_lbl = getattr(config, "BANK_NAME", "") or getattr(config, "BANK_ID", "") or "ACB"
        logger.info("⚡ Đã kích hoạt quét giao dịch tự động ThueAPIBank (%s).", _bank_lbl)

    asyncio.create_task(keep_alive_worker())
    logger.info("⚡ Đã kích hoạt cơ chế giữ máy chủ Render hoạt động 24/7.")

    async def sync_upstream_worker():
        from order_service import sync_all_upstream_features
        while True:
            try:
                await asyncio.to_thread(sync_all_upstream_features, True, "", True, False, False)
                adm_sec.update_bot_runtime(last_sync_at=datetime.now().isoformat())
            except Exception as e_s:
                adm_sec.update_bot_runtime(_inc_sync_error=True, last_bot_error=str(e_s)[:200], last_bot_error_at=datetime.now().isoformat())
                logger.warning(f"Sync upstream worker error: {e_s}")
            await asyncio.sleep(600)  # Lặp lại mỗi 10 phút

    asyncio.create_task(sync_upstream_worker())
    logger.info("⚡ Đã kích hoạt luồng tự động đồng bộ đơn hàng từ máy chủ CTV (web chủ).")


def main():
    if not BOT_TOKEN or BOT_TOKEN == "YOUR_BOT_TOKEN_HERE":
        print("❌ LỖI: Chưa cấu hình TELEGRAM_BOT_TOKEN!")
        sys.exit(1)

    print("🚀 Đang khởi động Bot AloPremium.shop (Locket Gold & Spotify Premium)...")

    app = (
        ApplicationBuilder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .concurrent_updates(True)
        .connection_pool_size(64)
        .connect_timeout(20.0)
        .read_timeout(30.0)
        .write_timeout(20.0)
        .pool_timeout(20.0)
        .get_updates_connect_timeout(20.0)
        .get_updates_read_timeout(30.0)
        .build()
    )

    # ── Middleware kiểm soát trạng thái Bot ON/OFF & Bảo trì từ Super Admin ───
    async def bot_gate_middleware(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        adm_sec.update_bot_runtime(_inc_messages=True)
        uid = update.effective_user.id if update.effective_user else None
        if uid in ADMIN_IDS:
            return
        cfg = db.get_system_settings()
        if not cfg.get("bot_enabled", True) or cfg.get("maintenance_mode", False):
            adm_sec.update_bot_runtime(_inc_blocked=True)
            msg_txt = (
                (cfg.get("bot_auto_replies") or {}).get("maintenance")
                or cfg.get("maintenance_message")
                or "🔧 Bot đang tạm bảo trì. Vui lòng quay lại sau!"
            )
            try:
                if update.callback_query:
                    await update.callback_query.answer(msg_txt[:180], show_alert=True)
                elif update.message:
                    await update.message.reply_text(msg_txt)
            except Exception:
                pass
            raise ApplicationHandlerStop()

    app.add_handler(TypeHandler(Update, bot_gate_middleware), group=-1)

    # ── ConversationHandler: Luồng mua hàng (allow_reentry=True, nhận click gói liên tục) ──
    buy_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(cb_plan, pattern=r"^plan:"),
            CallbackQueryHandler(cb_aio_action, pattern=r"^aio_confirm$"),
        ],
        states={
            WAITING_IDENTIFIER: [
                CallbackQueryHandler(cb_plan, pattern=r"^plan:"),
                CallbackQueryHandler(cb_aio_action, pattern=r"^aio_(dur|pick|preset|confirm)"),
                CallbackQueryHandler(cb_product, pattern=r"^product:"),
                CallbackQueryHandler(cb_vip_pkg, pattern=r"^vip_pkg:"),
                CallbackQueryHandler(cb_locket_with_addon, pattern=r"^locket_addon:"),
                CallbackQueryHandler(cb_back_products, pattern=r"^back_products$"),
                CallbackQueryHandler(cb_back_main, pattern=r"^back_main$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_identifier),
            ],
        },
        fallbacks=[
            CommandHandler("start", start),
            CommandHandler("menu", menu_cmd),
            CommandHandler("web", web_cmd),
            CommandHandler("account", account_cmd),
            CommandHandler("check", check_account_cmd),
            CommandHandler("help", help_cmd),
            CommandHandler("apidocs", apidocs_cmd),
            CommandHandler("setlang", setlang_cmd),
            CommandHandler("myorders", myorders_cmd),
            CommandHandler("support", support_cmd),
            CommandHandler("cancel", cancel_conv),
            CallbackQueryHandler(cb_plan, pattern=r"^plan:"),
            CallbackQueryHandler(cb_aio_action, pattern=r"^aio_(dur|pick|preset|confirm)"),
            CallbackQueryHandler(cb_back_main, pattern=r"^back_main$"),
            CallbackQueryHandler(cb_back_products, pattern=r"^back_products$"),
            CallbackQueryHandler(cb_product, pattern=r"^product:"),
            CallbackQueryHandler(cb_vip_pkg, pattern=r"^vip_pkg:"),
            CallbackQueryHandler(cb_locket_with_addon, pattern=r"^locket_addon:"),
            CallbackQueryHandler(cb_support, pattern=r"^support$"),
            CallbackQueryHandler(cb_zalo_group, pattern=r"^zalo_group$"),
            CallbackQueryHandler(cb_show_guide, pattern=r"^show_guide$"),
            CallbackQueryHandler(cb_troubleshoot, pattern=r"^troubleshoot$"),
            CallbackQueryHandler(cb_quick_check, pattern=r"^quick_check$"),
            CallbackQueryHandler(cb_free_locket, pattern=r"^free_locket$"),
            CallbackQueryHandler(cb_my_orders, pattern=r"^my_orders$"),
            CallbackQueryHandler(cb_my_account, pattern=r"^my_account$"),
        ],
        allow_reentry=True,
        per_user=True,
        per_chat=True,
        per_message=False,
    )

    # ── Lệnh người dùng ──────────────────────────────────────────────────────
    app.add_handler(CommandHandler("start",     start))
    app.add_handler(CommandHandler("web",       web_cmd))
    app.add_handler(CommandHandler("zalo",      zalo_cmd))
    app.add_handler(CommandHandler("account",   account_cmd))
    app.add_handler(CommandHandler("check",     check_account_cmd))
    app.add_handler(CommandHandler("apidocs",   apidocs_cmd))
    app.add_handler(CommandHandler("apierrors", apierrors_cmd))
    app.add_handler(CommandHandler("setlang",   setlang_cmd))
    app.add_handler(CommandHandler("help",      help_cmd))
    app.add_handler(CommandHandler("menu",      menu_cmd))
    app.add_handler(CommandHandler("myorders",  myorders_cmd))
    app.add_handler(CommandHandler("support",   support_cmd))
    app.add_handler(CommandHandler("guide",      guide_cmd))
    app.add_handler(CommandHandler("fix",        troubleshoot_cmd))
    app.add_handler(CommandHandler("resetspotify", resetspotify_user_cmd))
    app.add_handler(CommandHandler("coupon",    coupon_cmd))
    app.add_handler(CommandHandler("magg",      coupon_cmd))
    app.add_handler(CommandHandler("cancel",    cancel_conv))

    # ── Lệnh Admin ───────────────────────────────────────────────────────────
    app.add_handler(CommandHandler("admin",        admin_cmd))
    app.add_handler(CommandHandler("setprice",     setprice_cmd))
    app.add_handler(CommandHandler("duyet",        duyet_cmd))
    app.add_handler(CommandHandler("sync",         sync_cmd))
    if syncapps_cmd is not None:
        app.add_handler(CommandHandler("syncapps", syncapps_cmd))
    app.add_handler(CommandHandler("clearcache",   clearcache_cmd))
    app.add_handler(CommandHandler("grantcaption", grantcaption_cmd))
    app.add_handler(CommandHandler("coin",      coin_cmd))
    app.add_handler(CommandHandler("balance",   coin_cmd))
    app.add_handler(CommandHandler("packages",  packages_cmd))
    app.add_handler(CommandHandler("noti",      noti_cmd))
    app.add_handler(CommandHandler("notistop",  notistop_cmd))
    app.add_handler(CommandHandler("rs",        rs_cmd))
    app.add_handler(CommandHandler("resetspotify", rs_cmd))
    app.add_handler(CommandHandler("stats",     stats_cmd))
    app.add_handler(CommandHandler("users",     users_cmd))
    app.add_handler(CommandHandler("find",      find_cmd))
    app.add_handler(CommandHandler("ban",       ban_cmd))
    app.add_handler(CommandHandler("unban",     unban_cmd))
    app.add_handler(CommandHandler("orders",    orders_cmd))
    app.add_handler(CommandHandler("tokens",    tokens_cmd))
    app.add_handler(CommandHandler("checkbank", checkbank_cmd))
    app.add_handler(CommandHandler("addcode",   addcode_cmd))
    app.add_handler(CommandHandler("delcode",   delcode_cmd))
    app.add_handler(CommandHandler("codes",     codes_cmd))

    # ── Luồng mua hàng ───────────────────────────────────────────────────────
    app.add_handler(buy_conv)
    app.add_handler(CallbackQueryHandler(cb_plan, pattern=r"^plan:"))

    # ── Callback người dùng ──────────────────────────────────────────────────
    app.add_handler(CallbackQueryHandler(cb_show_guide,   pattern=r"^show_guide$"))
    app.add_handler(CallbackQueryHandler(cb_troubleshoot, pattern=r"^troubleshoot$"))
    app.add_handler(CallbackQueryHandler(cb_quick_check,  pattern=r"^quick_check$"))
    app.add_handler(CallbackQueryHandler(cb_free_locket,  pattern=r"^free_locket$"))
    app.add_handler(CallbackQueryHandler(cb_user_reset_spotify_menu, pattern=r"^user_reset_spotify_menu$"))
    app.add_handler(CallbackQueryHandler(cb_coupon,        pattern=r"^coupon:"))
    app.add_handler(CallbackQueryHandler(cb_coupon_info,   pattern=r"^coupon_info:"))
    app.add_handler(CallbackQueryHandler(cb_product,       pattern=r"^product:"))
    app.add_handler(CallbackQueryHandler(cb_aio_action,    pattern=r"^aio_(dur|pick|preset|confirm)"))
    app.add_handler(CallbackQueryHandler(cb_vip_pkg,       pattern=r"^vip_pkg:"))
    app.add_handler(CallbackQueryHandler(cb_locket_with_addon, pattern=r"^locket_addon:"))
    app.add_handler(CallbackQueryHandler(cb_ai_studio_opt,     pattern=r"^ai_studio_opt:"))
    app.add_handler(CallbackQueryHandler(cb_buy_studio,        pattern=r"^buy_studio:"))
    app.add_handler(CallbackQueryHandler(cb_toggle_apps_addon, pattern=r"^toggle_apps_addon:"))
    app.add_handler(CallbackQueryHandler(cb_paid,          pattern=r"^paid:"))
    app.add_handler(CallbackQueryHandler(cb_buy,           pattern=r"^buy:"))
    app.add_handler(CallbackQueryHandler(cb_cancel,        pattern=r"^cancel:"))
    app.add_handler(CallbackQueryHandler(cb_order_details, pattern=r"^order_details:"))
    app.add_handler(CallbackQueryHandler(cb_my_orders,     pattern=r"^my_orders$"))
    app.add_handler(CallbackQueryHandler(cb_my_account,    pattern=r"^my_account$"))
    app.add_handler(CallbackQueryHandler(cb_cmd_setlang,   pattern=r"^cmd_setlang$"))
    app.add_handler(CallbackQueryHandler(cb_lang,          pattern=r"^lang:"))
    app.add_handler(CallbackQueryHandler(cb_apidocs,       pattern=r"^apidocs:"))
    app.add_handler(CallbackQueryHandler(cb_get_mobileconfig, pattern=r"^get_mobileconfig$"))
    app.add_handler(CallbackQueryHandler(cb_show_qr,          pattern=r"^show_qr(:.*)?$"))
    app.add_handler(CallbackQueryHandler(cb_support,       pattern=r"^support$"))
    app.add_handler(CallbackQueryHandler(cb_zalo_group,    pattern=r"^zalo_group$"))
    app.add_handler(CallbackQueryHandler(cb_back_products, pattern=r"^back_products$"))
    app.add_handler(CallbackQueryHandler(cb_back_main,     pattern=r"^back_main$"))

    # ── Callback admin ───────────────────────────────────────────────────────
    app.add_handler(CallbackQueryHandler(cb_admin_approve, pattern=r"^admin_approve:"))
    app.add_handler(CallbackQueryHandler(cb_admin_reject,  pattern=r"^admin_reject:"))
    app.add_handler(CallbackQueryHandler(cb_admin,         pattern=r"^admin:"))

    # ── Text input handler (User Coupon & Admin) ─────────────────────────────
    async def unified_text_handler(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if await handle_user_coupon_text(update, ctx):
            return
        await handle_admin_text_input(update, ctx)

    app.add_handler(MessageHandler(
        (filters.ALL) & ~filters.COMMAND,
        unified_text_handler
    ))

    async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        err_obj = context.error
        err_str = str(err_obj or "")
        err_name = type(err_obj).__name__ if err_obj else "Error"
        adm_sec.update_bot_runtime(
            last_bot_error=f"{err_name}: {err_str}"[:300],
            last_bot_error_at=datetime.now().isoformat(),
        )
        low_err = err_str.lower()
        if "terminated by other getupdates" in low_err or "conflict:" in low_err:
            logger.warning(f"Telegram rolling-deploy conflict (tu dong thu lai): {err_str[:180]}")
            return
        if "message is not modified" in low_err:
            logger.warning(f"Telegram harmless warning ({err_name}): {err_str[:180]}")
            return
        logger.error(f"Exception while handling an update: {err_name}: {err_str[:250]}", exc_info=err_obj)

    app.add_error_handler(error_handler)

    # Khởi động Web App Storefront & API Server trên cổng 8080 (hoặc $PORT trên Render)
    web_server.start_web_server(bot=app.bot)
    print("✅ Web App Storefront & Bot Telegram đã sẵn sàng hoạt động 24/7!")
    app.run_polling(drop_pending_updates=True, bootstrap_retries=-1)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        import traceback
        print("💥 FATAL ERROR ON STARTUP:")
        traceback.print_exc()
        sys.exit(1)
