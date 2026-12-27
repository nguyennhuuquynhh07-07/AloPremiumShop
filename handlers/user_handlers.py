"""
handlers/user_handlers.py
Quy trình 4 bước bán Locket & Spotify theo API locket.2707226.xyz
Giao diện chuyên nghiệp, hỗ trợ điều hướng quay lại và huỷ thao tác mượt mà.
"""

import os
import sys
import asyncio

_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _root not in sys.path:
    sys.path.insert(0, _root)

import logging
from html import escape
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes, ConversationHandler
from telegram.constants import ParseMode

import database as db
import api_client as api
import utils
import config
from config import PRODUCTS, SUPPORT_USERNAME, DNS_BASE_URL, DNS_SLUG
from keyboards import (
    main_menu_kb, plan_kb, confirm_buy_kb, back_main_kb,
    payment_kb, admin_approval_kb, back_to_plan_kb, vip_pkg_detail_kb, all_in_one_builder_kb,
    success_kb, pending_approval_kb, orders_kb, support_kb, account_kb, language_kb,
    apidocs_kb, apierrors_kb, locket_ai_ask_studio_kb, locket_ai_success_kb, studio_success_kb
)

logger = logging.getLogger(__name__)

# ── ConversationHandler states ────────────────────────────────────────────────
WAITING_IDENTIFIER = 10   # chờ user nhập link/uid/username


# ═══════════════════════════════════════════════════════════════════════════════
#  /start  &  /menu & Các lệnh chính
# ═══════════════════════════════════════════════════════════════════════════════

async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data.clear()
    user = update.effective_user
    db.upsert_user(user.id, user.username, user.first_name, user.last_name)

    banned, reason = db.is_banned(user.id)
    if banned:
        await update.message.reply_text(
            f"⛔ <b>Tài khoản của bạn đã bị tạm khoá!</b>\n\n"
            f"Lý do: <i>{reason}</i>\n"
            f"Liên hệ hỗ trợ: @{SUPPORT_USERNAME}",
            parse_mode=ParseMode.HTML
        )
        return ConversationHandler.END

    banner_line = ""
    try:
        b = db.get_banner_config()
        if b and b.get("enabled", True) and b.get("text"):
            badge = b.get("badge") or "🔥 HOT ƯU ĐÃI"
            banner_line = f"🎉 <b>[{badge}]</b> {b.get('text')}\n━━━━━━━━━━━━━━━━━━━━━━━━━\n"
    except Exception:
        pass

    web_url = getattr(config, "WEBSITE_URL", "https://alopremium.shop")
    text = (
        f"👋 Xin chào <b>{escape(user.first_name or '')}</b>!\n"
        f"Chào mừng bạn đến với <b>AloPremium.Shop — Dịch Vụ Tự Động</b> 🌟\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"{banner_line}"
        f"⚡ <b>Kích hoạt siêu tốc:</b> Cài đặt trực tiếp qua DNS Profile iOS\n"
        f"🔒 <b>Bảo mật 100%:</b> Không yêu cầu cung cấp mật khẩu tài khoản\n"
        f"🛡 <b>Bảo hành uy tín:</b> Đổi mới & hỗ trợ 1-1 trọn đời gói\n"
        f"🌐 <b>Website chính thức:</b> <a href='{web_url}'>AloPremium.Shop</a>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👇 <b>Chọn dịch vụ bạn muốn trải nghiệm hoặc mở Website bên dưới:</b>"
    )
    await update.message.reply_text(
        text, parse_mode=ParseMode.HTML,
        reply_markup=main_menu_kb(),
        disable_web_page_preview=True
    )
    return ConversationHandler.END


async def web_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Lệnh /web – Mở nhanh Website AloPremium.Shop."""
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
        f"• Nhận Link Studio chỉnh chú thích & đổi 38 khung viền\n"
        f"• Hỗ trợ đổi máy / Reset thiết bị trực tiếp\n\n"
        f"🔗 Truy cập ngay: <a href='{web_url}'>{web_url}</a>",
        parse_mode=ParseMode.HTML,
        reply_markup=kb
    )


async def menu_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data.clear()
    user = update.effective_user
    db.upsert_user(user.id, user.username, user.first_name, user.last_name)
    banned, reason = db.is_banned(user.id)
    if banned:
        await update.message.reply_text(f"⛔ Tài khoản đã bị khoá: {reason}")
        return ConversationHandler.END

    await update.message.reply_text(
        utils.build_product_menu_text(),
        parse_mode=ParseMode.HTML,
        reply_markup=main_menu_kb()
    )
    return ConversationHandler.END


async def help_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """
    Hiển thị thông tin hướng dẫn sử dụng và danh sách lệnh có sẵn.
    Hiển thị cả Admin control nếu là admin.
    """
    user = update.effective_user
    db.upsert_user(user.id, user.username, user.first_name, user.last_name)
    banned, reason = db.is_banned(user.id)
    if banned:
        await update.message.reply_text(f"⛔ Tài khoản đã bị khoá: {reason}")
        return

    text = (
        "📋 <b>Hướng dẫn sử dụng</b>\n\n"
        "<b>Bước 1</b>: Bấm /start hoặc chọn dịch vụ\n"
        "<b>Bước 2</b>: Nhập username hoặc link\n"
        "<b>Bước 3</b>: Chọn gói và phương thức thanh toán\n"
        "<b>Bước 4</b>: Cài file cấu hình ngay sau khi kích hoạt\n\n"
        "<b>Các lệnh có sẵn</b>\n"
        "<pre>\n"
        "/start        Menu chính\n"
        "/account      Tài khoản của tôi\n"
        "/check [user] Kiểm tra gói & IP Spotify\n"
        "/resetspotify Reset thiết bị Spotify\n"
        "/fix          Cài rồi chưa lên Gold?\n"
        "/apidocs      Tài liệu API\n"
        "/setlang      Đổi ngôn ngữ\n"
        "/help         Hướng dẫn\n"
        "</pre>\n\n"
        f"Liên hệ hỗ trợ @{SUPPORT_USERNAME}"
    )

    from config import ADMIN_IDS
    if user.id in ADMIN_IDS:
        text += (
            "\n\n<b>Admin control</b>\n"
            "<pre>\n"
            "/admin          Full control panel\n"
            "/noti           Broadcast đa phương tiện\n"
            "                (premium emoji OK)\n"
            "/notistop       Dừng broadcast đang chạy\n"
            "/rs [id]        Reset usage\n"
            "/stats          System stats\n"
            "/users [id]     Danh sách / chi tiết user\n"
            "/find [query]   Tìm user (id/username/\n"
            "                uid/order)\n"
            "/ban [id] [rs]  Ban user\n"
            "/unban [id]     Unban user\n"
            "/orders         Recent orders\n"
            "/tokens         Token pool status\n"
            "/checkbank      Test STC bank API\n"
            "/addcode        Tạo mã giảm giá\n"
            "/delcode        Xoá mã giảm giá\n"
            "/cancel         Huỷ thao tác hiện tại\n"
            "</pre>"
        )

    await update.message.reply_text(text, parse_mode=ParseMode.HTML)


def _format_exp_vn(exp_str: str | None) -> str:
    if not exp_str:
        return ""
    s = str(exp_str).strip()
    if s.startswith("2099") or s.startswith("2100"):
        return "Vĩnh viễn"
    return utils.fmt_datetime(s)


def _render_account_summary(user) -> tuple[str, InlineKeyboardMarkup]:
    orders = db.get_user_orders(user.id)
    done_orders = [o for o in orders if o.get("status") == "done"]
    lang = db.get_user_lang(user.id)
    lang_name = "Tiếng Việt 🇻🇳" if lang == "vi" else "English 🇬🇧"

    lines = [
        "👤 <b>THÔNG TIN TÀI KHOẢN CÁ NHÂN</b>",
        "━━━━━━━━━━━━━━━━━━━━━━━━━",
        f"🆔 <b>Telegram ID:</b> <code>{user.id}</code>",
        f"👤 <b>Họ tên:</b> {escape(user.full_name or '')}",
        f"🔗 <b>Username:</b> @{escape(user.username or 'Chưa đặt')}",
        f"🌐 <b>Ngôn ngữ:</b> {lang_name}",
        f"📦 <b>Tổng đơn hàng:</b> <b>{len(orders)}</b> (Đã kích hoạt: {len(done_orders)})\n",
        "💎 <b>DỊCH VỤ ĐÃ KÍCH HOẠT:</b>"
    ]

    if done_orders:
        latest_done = sorted(done_orders, key=lambda x: x.get("created_at") or "", reverse=True)[0]
        prod_k = latest_done.get("product")
        if prod_k in ("combo", "locket_spotify"):
            dns_link = latest_done.get("dns_link") or f"{DNS_BASE_URL}/{DNS_SLUG}"
            link_label = "👑 <b>Link DNS Combo Duo VIP (Locket & Spotify):</b>"
        elif prod_k == "locket_ai":
            dns_link = latest_done.get("vip_download_url") or latest_done.get("dns_link") or getattr(config, "VIP_DOWNLOAD_URL", "https://locket.jayteam.click/download.php?token=jt_8b08db1702f75cc06d1c4516989913a0&server=1")
            link_label = "✨ <b>Link Cài Đặt VIP ALL-IN-ONE:</b>"
        else:
            dns_link = latest_done.get("dns_link") or f"{DNS_BASE_URL}/{DNS_SLUG}"
            link_label = "🌐 <b>Link DNS Profile iOS:</b>"

        for o in sorted(done_orders, key=lambda x: x.get("created_at") or "", reverse=True)[:5]:
            prod = PRODUCTS.get(o["product"], {}).get("name", o["product"])
            plan = PRODUCTS.get(o["product"], {}).get("plans", {}).get(o["plan"], {}).get("label", o["plan"])
            exp_txt = _format_exp_vn(o.get("expires_at"))
            exp_suffix = f" · Hạn: <code>{exp_txt}</code>" if exp_txt else ""
            lines.append(f"• <b>{prod} ({plan})</b> — UID: <code>{o.get('uid')}</code>{exp_suffix}")
        lines.extend([
            "\n━━━━━━━━━━━━━━━━━━━━━━━━━",
            f"{link_label}\n<code>{dns_link}</code>",
            "💡 <i>Mở link trên Safari để tải & cài đặt cấu hình VPN & DNS.</i>"
        ])
        kb = account_kb(dns_link=dns_link)
    else:
        lines.append("<i>Chưa có gói dịch vụ nào đang kích hoạt.</i>")
        lines.append("\n💡 <i>Bấm <b>'Mua gói ngay'</b> bên dưới để kích hoạt bản quyền VIP nhé!</i>")
        kb = account_kb(dns_link=None)

    return "\n".join(lines), kb


async def account_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Lệnh /account – Xem thông tin tài khoản người dùng."""
    user = update.effective_user
    db.upsert_user(user.id, user.username, user.first_name, user.last_name)
    banned, reason = db.is_banned(user.id)
    if banned:
        await update.message.reply_text(f"⛔ Tài khoản đã bị khoá: {reason}")
        return

    text, kb = _render_account_summary(user)
    await update.message.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=kb
    )


def build_api_docs_text() -> str:
    return (
        "📖 <b>TÀI LIỆU TÍCH HỢP HỆ THỐNG API (CTV / DEV)</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "🌐 <b>Base URL:</b> <code>https://locket.2707226.xyz</code>\n"
        "🔗 <b>DNS V2 Host:</b> <code>https://doh.2707226.xyz</code>\n"
        "🔑 <b>Authentication:</b> <code>Authorization: Bearer sk_...</code> (hoặc <code>x-public-key</code> + <code>x-secret-key</code>)\n"
        "Header: <code>Content-Type: application/json</code>\n\n"
        "📌 <b>CÁC ENDPOINTS CHÍNH (Locket Gold CTV &amp; DNS V2):</b>\n\n"
        "1️⃣ <b>Tài khoản CTV, Coin &amp; DNS Brand (300/giờ):</b>\n"
        "• <code>GET /api/keys/me</code> <i>(coinBalance/balanceCoin, dnsSlug, dnsName, dnsDesc)</i>\n\n"
        "2️⃣ <b>Bảng giá gói cước &amp; Package ID (Cache 5s):</b>\n"
        "• <code>GET /api/packages?service=locket|filter|all</code>\n\n"
        "3️⃣ <b>Resolve Link/Username ra UID &amp; Avatar (300/giờ):</b>\n"
        "• <code>POST /api/uid/resolve</code> (hoặc <code>GET /api/uid/resolve?identifier=...</code>)\n"
        "• Body: <code>{\"identifier\": \"...\", \"service\": \"locket|spotify\"}</code>\n\n"
        "4️⃣ <b>Kiểm tra chi tiết gói &amp; trạng thái UID (1200/giờ):</b>\n"
        "• <code>GET /api/uid/check?username=...&amp;service=locket|spotify</code>\n"
        "  ↳ <i>Trả về active, status, expiresAt, isMine, package</i>\n\n"
        "5️⃣ <b>Kiểm tra Profile &amp; Phiên IP Spotify (600/giờ):</b>\n"
        "• <code>GET /api/spotify/check?uid=...</code>\n\n"
        "6️⃣ <b>Mua gói / Gia hạn &amp; nhận DNS V2 Token (300/giờ):</b>\n"
        "• <code>POST /api/uid/create</code>\n"
        "• Body: <code>{\"uidString\": \"&lt;uid&gt;\", \"packageId\": \"&lt;pkgId&gt;\"}</code>\n"
        "  ↳ <i>Trả về <code>data.dnsV2Token</code> &amp; <code>data.dnsV2ProfileUrl</code></i>\n\n"
        "7️⃣ <b>Tra cứu danh sách &amp; lấy lại Token DNS V2 từ Username:</b>\n"
        "• <code>GET /api/uid/list?q=&lt;username&gt;&amp;service=locket</code>\n\n"
        "8️⃣ <b>Tải cấu hình DNS V2 cá nhân (.mobileconfig):</b>\n"
        "• <code>GET https://doh.2707226.xyz/combo-profile/&lt;dnsV2Token&gt;</code>\n"
        "• Hoặc Auth: <code>GET /api/profile/v2?uid=&lt;uid&gt;</code> (Legacy: <code>/:slug_ctv</code>)\n\n"
        "9️⃣ <b>Xóa / Hoàn Coin 60p &amp; Kích hoạt lại UID SLEEPING:</b>\n"
        "• <code>POST /api/uid/delete</code> <i>(hoàn 100% Coin trong 60 phút đầu)</i>\n"
        "• <code>POST /api/uid/reactivate</code> <i>(kích hoạt lại miễn phí nếu SLEEPING &amp; còn hạn)</i>\n"
        "• <code>POST /api/spotify/reset</code> <i>(giải phóng IP Spotify tức thì)</i>\n\n"
        "🔟 <b>Locket Custom Studio (Frames, Captions, SF Symbols, LUT):</b>\n"
        "• <code>GET|POST|DELETE /api/v1/ctv/frames</code> &amp; <code>/captions</code> &amp; <code>/captions/symbols</code>\n"
        "• <code>GET /api/v1/ctv/filters</code> · <code>/filters/toggle</code> · <code>/filters/upload</code>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "💡 <i>Bấm nút bên dưới để xem <b>Bảng Tra Cứu Mã Lỗi HTTP</b> hoặc liên hệ hỗ trợ.</i>"
    )


def build_api_errors_text() -> str:
    return (
        "⚠️ <b>BẢNG TRA CỨU MÃ LỖI HTTP (API TỰ ĐỘNG HÓA)</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "🔴 <b>HTTP 400 | \"Thiếu username hoặc uid\"</b>\n"
        "• <b>Nguyên nhân:</b> Body hoặc Query gửi lên thiếu trường bắt buộc hoặc sai định dạng.\n"
        "• <b>Cách xử lý:</b> Kiểm tra lại tên key trong JSON body và chắc chắn có <code>Content-Type: application/json</code>.\n\n"
        "🔴 <b>HTTP 401 | \"Unauthorized\"</b>\n"
        "• <b>Nguyên nhân:</b> Secret Key sai, đã bị rotate đổi mới hoặc thiếu header Bearer.\n"
        "• <b>Cách xử lý:</b> Lấy lại Secret Token trong tab Mã API. Gửi header <code>Authorization: Bearer sk_....</code>\n\n"
        "🟡 <b>HTTP 402 | \"Không đủ coin. Cần 15, bạn có 8\"</b>\n"
        "• <b>Nguyên nhân:</b> Số dư tài khoản CTV không đủ để thanh toán gói này.\n"
        "• <b>Cách xử lý:</b> Nạp thêm coin trong tab Nạp Coin của Dashboard.\n\n"
        "🔴 <b>HTTP 403 | \"Tài khoản chưa kích hoạt\"</b>\n"
        "• <b>Nguyên nhân:</b> Tài khoản CTV mới tạo chưa nạp đủ 150.000đ kích hoạt ban đầu.\n"
        "• <b>Cách xử lý:</b> Nạp tối thiểu 150.000đ để kích hoạt tài khoản.\n\n"
        "🟡 <b>HTTP 404 | \"Gói không tồn tại hoặc đã ẩn\"</b>\n"
        "• <b>Nguyên nhân:</b> Mã gói packageCode viết sai (Ví dụ nhầm SPOTIFY_1Y).\n"
        "• <b>Cách xử lý:</b> Gọi <code>GET /api/packages</code> để lấy đúng mã gói (SPT, SP6M, SPOTIFY1Y, SPVV).\n\n"
        "🔴 <b>HTTP 409 | \"UID thuộc về người khác\"</b>\n"
        "• <b>Nguyên nhân:</b> UID này đã được mua bởi CTV khác và vẫn đang còn hạn dùng.\n"
        "• <b>Cách xử lý:</b> Khách phải chờ hết hạn cũ hoặc dùng đúng tài khoản CTV ban đầu gia hạn.\n\n"
        "🟡 <b>HTTP 413 | File .cube quá dung lượng</b>\n"
        "• <b>Nguyên nhân:</b> Upload file 3D LUT vượt quá giới hạn tối đa 20MB.\n\n"
        "🔴 <b>HTTP 429 | \"Tra cứu quá nhiều – thử lại sau\"</b>\n"
        "• <b>Nguyên nhân:</b> Vượt quá tần suất rate limit cho phép trong 1 giờ.\n"
        "• <b>Cách xử lý:</b> Thêm cache ở bot (ví dụ cache 30 giây cho cùng một khách) để giảm tải request.\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"💬 <i>Liên hệ hỗ trợ @{SUPPORT_USERNAME}</i>"
    )


async def apidocs_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Lệnh /apidocs – Xem tài liệu API CTV."""
    user = update.effective_user
    db.upsert_user(user.id, user.username, user.first_name, user.last_name)
    await update.message.reply_text(
        build_api_docs_text(),
        parse_mode=ParseMode.HTML,
        reply_markup=apidocs_kb()
    )


async def apierrors_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Lệnh /apierrors – Tra cứu bảng mã lỗi HTTP của API."""
    user = update.effective_user
    db.upsert_user(user.id, user.username, user.first_name, user.last_name)
    await update.message.reply_text(
        build_api_errors_text(),
        parse_mode=ParseMode.HTML,
        reply_markup=apierrors_kb()
    )


async def cb_apidocs(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Chuyển đổi giữa Tổng quan API và Bảng Mã Lỗi."""
    query = update.callback_query
    await query.answer()
    action = query.data.split(":")[1]

    if action == "errors":
        try:
            await query.edit_message_text(
                build_api_errors_text(),
                parse_mode=ParseMode.HTML,
                reply_markup=apierrors_kb()
            )
        except Exception:
            await query.message.reply_text(
                build_api_errors_text(),
                parse_mode=ParseMode.HTML,
                reply_markup=apierrors_kb()
            )
    else:  # overview
        try:
            await query.edit_message_text(
                build_api_docs_text(),
                parse_mode=ParseMode.HTML,
                reply_markup=apidocs_kb()
            )
        except Exception:
            await query.message.reply_text(
                build_api_docs_text(),
                parse_mode=ParseMode.HTML,
                reply_markup=apidocs_kb()
            )


async def setlang_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Lệnh /setlang – Đổi ngôn ngữ người dùng."""
    user = update.effective_user
    db.upsert_user(user.id, user.username, user.first_name, user.last_name)
    await update.message.reply_text(
        "🌐 <b>CHỌN NGÔN NGỮ / SELECT LANGUAGE:</b>\n\nVui lòng chọn ngôn ngữ hiển thị bên dưới:",
        parse_mode=ParseMode.HTML,
        reply_markup=language_kb()
    )


async def cb_my_account(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Callback xem tài khoản cá nhân."""
    query = update.callback_query
    await query.answer()
    user = query.from_user
    db.upsert_user(user.id, user.username, user.first_name, user.last_name)
    text, kb = _render_account_summary(user)

    try:
        await query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=kb
        )
    except Exception:
        await query.message.reply_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=kb
        )


async def cb_cmd_setlang(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Callback mở menu chọn ngôn ngữ."""
    query = update.callback_query
    await query.answer()
    try:
        await query.edit_message_text(
            "🌐 <b>CHỌN NGÔN NGỮ / SELECT LANGUAGE:</b>\n\nVui lòng chọn ngôn ngữ hiển thị bên dưới:",
            parse_mode=ParseMode.HTML,
            reply_markup=language_kb()
        )
    except Exception:
        await query.message.reply_text(
            "🌐 <b>CHỌN NGÔN NGỮ / SELECT LANGUAGE:</b>\n\nVui lòng chọn ngôn ngữ hiển thị bên dưới:",
            parse_mode=ParseMode.HTML,
            reply_markup=language_kb()
        )


async def cb_lang(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Callback lưu ngôn ngữ người dùng."""
    query = update.callback_query
    await query.answer()
    lang = query.data.split(":")[1]
    db.set_user_lang(query.from_user.id, lang)
    msg = (
        "✅ Ngôn ngữ đã được đặt thành: <b>Tiếng Việt 🇻🇳</b>\n"
        "Đã lưu cài đặt của bạn thành công!"
        if lang == "vi" else
        "✅ Language set to: <b>English 🇬🇧</b>\n"
        "Your preferences have been saved successfully!"
    )
    try:
        await query.edit_message_text(msg, parse_mode=ParseMode.HTML, reply_markup=main_menu_kb())
    except Exception:
        await query.message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=main_menu_kb())


async def cb_get_mobileconfig(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Callback gửi trực tiếp file .mobileconfig cho người dùng ĐÃ THANH TOÁN."""
    query = update.callback_query
    user = query.from_user

    orders = db.get_user_orders(user.id)
    done_orders = [o for o in orders if o.get("status") == "done"]

    if not done_orders:
        await query.answer(
            "⚠️ Bạn chưa có đơn hàng nào được duyệt thanh toán thành công!\nVui lòng thanh toán và đợi hệ thống duyệt để nhận file DNS.",
            show_alert=True
        )
        return

    await query.answer("Đang xuất file cấu hình...")
    latest = sorted(done_orders, key=lambda x: x.get("created_at") or "", reverse=True)[0]
    prod_key = latest.get("product", "locket")
    pv = PRODUCTS.get(prod_key, {})
    prod_name = pv.get("name", "Locket & Spotify Premium")
    uid_name = latest.get("display_name") or latest.get("uid") or user.first_name

    if prod_key in ("combo", "locket_spotify"):
        dns_link = latest.get("dns_link") or f"{DNS_BASE_URL}/{DNS_SLUG}"
    elif prod_key == "locket_ai":
        dns_link = latest.get("vip_download_url") or latest.get("dns_link") or getattr(config, "VIP_DOWNLOAD_URL", "https://locket.jayteam.click/download.php?token=jt_8b08db1702f75cc06d1c4516989913a0&server=1")
    else:
        dns_link = latest.get("dns_link") or f"{DNS_BASE_URL}/{DNS_SLUG}"

    profile_bytes = None
    dns_v2_tok = str(latest.get("dns_v2_token") or "").strip()
    if prod_key != "locket_ai":
        svc_lk = "spotify" if prod_key == "spotify" else "locket"
        uid_for_v2 = str(
            latest.get("spotify_uid") if prod_key == "spotify"
            else (latest.get("locket_uid") or latest.get("upstream_uid") or latest.get("uid") or latest.get("locket_username") or latest.get("account_target") or "")
        ).strip().lstrip("@")
        if " | " in uid_for_v2:
            uid_for_v2 = str(latest.get("locket_uid") or latest.get("locket_username") or latest.get("account_target") or "").strip().lstrip("@")
        if not dns_v2_tok and uid_for_v2:
            try:
                looked = await asyncio.to_thread(api.lookup_dns_v2_for_customer, uid_for_v2, svc_lk)
                if looked:
                    if looked.get("uid"):
                        uid_for_v2 = str(looked["uid"]).strip()
                    if looked.get("dns_v2_token"):
                        dns_v2_tok = str(looked["dns_v2_token"]).strip()
                    if looked.get("dns_v2_profile_url"):
                        dns_link = str(looked["dns_v2_profile_url"]).strip()
                    if latest.get("order_id") and (dns_v2_tok or "/combo-profile/" in dns_link):
                        db.update_order(latest["order_id"], dns_v2_token=dns_v2_tok, dns_link=dns_link)
            except Exception:
                pass
        try:
            profile_bytes = await asyncio.to_thread(api.download_profile_v2, uid_for_v2, dns_v2_tok)
        except Exception:
            profile_bytes = None

    if not profile_bytes:
        try:
            import httpx
            async with httpx.AsyncClient(timeout=5) as client:
                r_ctv = await client.get(dns_link)
                if r_ctv.is_success and b"PayloadContent" in r_ctv.content:
                    profile_bytes = r_ctv.content
        except Exception:
            pass

    if profile_bytes:
        import io
        bio = io.BytesIO(profile_bytes)
        bio.name = f"LocketGold_{uid_name}.mobileconfig"
        bio.seek(0)
    else:
        bio = utils.generate_mobileconfig(
            service_name=prod_name,
            display_name=uid_name,
            dns_link=dns_link
        )
    safe_uid = str(uid_name).replace(" ", "_")
    bio.name = f"{prod_key.capitalize()}_{safe_uid}.mobileconfig"

    web_base_dl = str(getattr(config, "WEBSITE_URL", "https://alopremium.shop") or "https://alopremium.shop").rstrip("/")
    target_link = (
        dns_link
        if prod_key in ("jayteam_ext", "locket_ai") or not latest.get("order_id")
        else f"{web_base_dl}/api/download_profile?order_id={latest['order_id']}"
    )
    if target_link:
        try:
            qr_buf = utils.generate_qr_code(target_link)
            await ctx.bot.send_photo(
                chat_id=user.id,
                photo=qr_buf,
                caption=(
                    f"📷 <b>MÃ QR TẢI HỒ SƠ ({prod_name})</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"Mở <b>Camera iPhone</b> quét mã để mở Safari tải tự động!\n"
                    f"Hoặc tải trực tiếp file đính kèm bên dưới:"
                ),
                parse_mode=ParseMode.HTML
            )
        except Exception:
            pass

    caption = (
        f"📥 <b>HỒ SƠ CẤU HÌNH DNS PROFILE (.mobileconfig)</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 Tài khoản: <b>@{uid_name}</b>\n"
        f"📦 Dịch vụ: <b>{prod_name}</b>\n\n"
        f"⚡ <b>HƯỚNG DẪN CÀI ĐẶT 1 CHẠM TRÊN IPHONE:</b>\n"
        f"1️⃣ Bấm trực tiếp vào file đính kèm phía trên để tải về máy.\n"
        f"2️⃣ Bấm <b>\"Cho phép\" (Allow)</b> khi có thông báo hiện lên.\n"
        f"3️⃣ Mở <b>Cài đặt (Settings)</b> trên iPhone → Chọn mục <b>Đã tải về hồ sơ</b> (ở đầu trang Cài đặt).\n"
        f"4️⃣ Bấm <b>Cài đặt (Install)</b> ở góc trên bên phải → Nhập mật mã máy và xác nhận là xong! 🎉\n\n"
        f"💡 <i>Nếu cần hỗ trợ kỹ thuật, hãy bấm /support để gặp CSKH.</i>"
    )

    await ctx.bot.send_document(
        chat_id=user.id,
        document=bio,
        filename=bio.name,
        caption=caption,
        parse_mode=ParseMode.HTML
    )


async def cb_show_qr(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Callback bấm nút '📷 Tạo Mã QR Code' từ link DNS cấu hình của khách."""
    query = update.callback_query
    await query.answer("Đang tạo mã QR cho link DNS của bạn...")
    user = query.from_user

    orders = db.get_user_orders(user.id)
    done_orders = [o for o in orders if o.get("status") == "done"]

    if not done_orders:
        await query.answer("⚠️ Bạn chưa có đơn hàng nào được kích hoạt để tạo mã QR DNS!", show_alert=True)
        return

    web_base_qr = str(getattr(config, "WEBSITE_URL", "https://alopremium.shop") or "https://alopremium.shop").rstrip("/")
    target_service = query.data.split(":")[1] if ":" in query.data else None
    if target_service in ("combo", "locket_spotify"):
        matching = [o for o in done_orders if o.get("product") in ("combo", "locket_spotify")]
        if not matching:
            await query.answer("⚠️ Bạn chưa mua hoặc chưa thanh toán gói này!", show_alert=True)
            return
        latest = sorted(matching, key=lambda x: x.get("created_at") or "", reverse=True)[0]
        target_link = f"{web_base_qr}/api/download_profile?order_id={latest['order_id']}" if latest.get("order_id") else (latest.get("dns_link") or f"{DNS_BASE_URL}/{DNS_SLUG}")
        prod_name = "Combo Duo VIP"
        svc_label = "Combo Duo"
        uid_name = latest.get("display_name") or latest.get("uid") or user.first_name
    elif target_service:
        matching = [o for o in done_orders if o.get("product") == target_service]
        latest = sorted(matching, key=lambda x: x.get("created_at") or "", reverse=True)[0] if matching else sorted(done_orders, key=lambda x: x.get("created_at") or "", reverse=True)[0]
        prod_key = latest.get("product", "locket")
        pv = PRODUCTS.get(prod_key, {})
        prod_name = latest.get("standalone_app_name") or pv.get("name", "Dịch vụ Premium")
        uid_name = latest.get("display_name") or latest.get("uid") or user.first_name
        is_spotify = (prod_key == "spotify")
        svc_label = "Spotify" if is_spotify else (latest.get("standalone_app") or "Locket").capitalize()
        if prod_key in ("combo", "locket_spotify"):
            target_link = f"{web_base_qr}/api/download_profile?order_id={latest['order_id']}" if latest.get("order_id") else (latest.get("dns_link") or f"{DNS_BASE_URL}/{DNS_SLUG}")
            prod_name = "Combo Duo VIP"
            svc_label = "Combo Duo"
        elif prod_key == "locket_ai":
            target_link = latest.get("vip_download_url") or latest.get("dns_link") or getattr(config, "VIP_DOWNLOAD_URL", "https://locket.jayteam.click/download.php?token=jt_8b08db1702f75cc06d1c4516989913a0&server=1")
            prod_name = "VIP ALL-IN-ONE"
            svc_label = "VIP"
        elif prod_key == "jayteam_ext":
            target_link = latest.get("dns_link") or latest.get("apk_download_url") or f"{web_base_qr}/api/download_profile?order_id={latest['order_id']}"
        else:
            target_link = f"{web_base_qr}/api/download_profile?order_id={latest['order_id']}" if latest.get("order_id") else (latest.get("dns_link") or f"{DNS_BASE_URL}/{DNS_SLUG}")
    else:
        latest = sorted(done_orders, key=lambda x: x.get("created_at") or "", reverse=True)[0]
        prod_key = latest.get("product", "locket")
        pv = PRODUCTS.get(prod_key, {})
        prod_name = latest.get("standalone_app_name") or pv.get("name", "Dịch vụ Premium")
        uid_name = latest.get("display_name") or latest.get("uid") or user.first_name
        is_spotify = (prod_key == "spotify")
        svc_label = "Spotify" if is_spotify else (latest.get("standalone_app") or "Locket").capitalize()
        if prod_key in ("combo", "locket_spotify"):
            target_link = f"{web_base_qr}/api/download_profile?order_id={latest['order_id']}" if latest.get("order_id") else (latest.get("dns_link") or f"{DNS_BASE_URL}/{DNS_SLUG}")
            prod_name = "Combo Duo VIP"
            svc_label = "Combo Duo"
        elif prod_key == "locket_ai":
            target_link = latest.get("vip_download_url") or latest.get("dns_link") or getattr(config, "VIP_DOWNLOAD_URL", "https://locket.jayteam.click/download.php?token=jt_8b08db1702f75cc06d1c4516989913a0&server=1")
            prod_name = "VIP ALL-IN-ONE"
            svc_label = "VIP"
        elif prod_key == "jayteam_ext":
            target_link = latest.get("dns_link") or latest.get("apk_download_url") or f"{web_base_qr}/api/download_profile?order_id={latest['order_id']}"
        else:
            target_link = f"{web_base_qr}/api/download_profile?order_id={latest['order_id']}" if latest.get("order_id") else (latest.get("dns_link") or f"{DNS_BASE_URL}/{DNS_SLUG}")

    try:
        qr_buf = utils.generate_qr_code(target_link)
        caption = (
            f"📷 <b>MÃ QR CODE TẢI DNS PROFILE ({prod_name})</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 Tài khoản: <b>@{uid_name}</b>\n"
            f"🌐 Link DNS: <code>{target_link}</code>\n\n"
            f"⚡ <b>Cách quét mã cài đặt:</b>\n"
            f"1️⃣ Dùng <b>Camera iPhone</b> quét mã QR trên màn hình.\n"
            f"2️⃣ Bấm thông báo màu vàng <b>\"Mở trong Safari\"</b> để tải hồ sơ cấu hình vào máy!"
        )
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(f"📋 Copy Link DNS {svc_label}", api_kwargs={"copy_text": {"text": target_link}}),
                InlineKeyboardButton("📖 Hướng dẫn cài đặt iOS", callback_data="show_guide")
            ],
            [
                InlineKeyboardButton("💬 Hỗ trợ kỹ thuật", callback_data="support"),
                InlineKeyboardButton("🏠 Menu Chính", callback_data="back_main")
            ]
        ])
        await ctx.bot.send_photo(
            chat_id=user.id,
            photo=qr_buf,
            caption=caption,
            parse_mode=ParseMode.HTML,
            reply_markup=kb
        )
    except Exception as e:
        logger.error(f"Error in cb_show_qr: {e}")
        await query.message.reply_text(f"❌ Không thể tạo mã QR: {e}")

# ═══════════════════════════════════════════════════════════════════════════════
#  BƯỚC 1: Chọn sản phẩm & Gói (Callback)
# ═══════════════════════════════════════════════════════════════════════════════

def _is_aio_component_enabled_tg(aid: str, pk: str) -> bool:
    bundles = getattr(config, "LOCKET_BUNDLE_PLANS", {})
    if aid == "locket":
        return db.is_product_enabled("locket") and db.is_plan_enabled("locket", pk)
    if aid == "spotify":
        return db.is_product_enabled("spotify") and db.is_plan_enabled("spotify", pk)
    if aid == "locket_spotify":
        return db.is_product_enabled("locket_spotify") and db.is_plan_enabled("locket_spotify", pk)
    if aid in bundles:
        return db.is_plan_enabled(f"locket_bundle_{aid}", pk)
    return False


async def cb_product(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    ctx.user_data.pop("preselect_addon_app", None)
    product_key = query.data.split(":")[1]

    if product_key == "all_in_one":
        if not db.is_product_enabled("locket"):
            await query.message.reply_text("🚫 Gói ALL IN ONE hiện đang tạm đóng để bảo trì.", reply_markup=main_menu_kb())
            return
        ctx.user_data["product"] = "all_in_one"
        ctx.user_data["aio_plan"] = ctx.user_data.get("aio_plan") or "6m"
        if not ctx.user_data.get("aio_apps"):
            ctx.user_data["aio_apps"] = ["locket", "youtube"]
        text = utils.build_all_in_one_text(ctx.user_data["aio_apps"], ctx.user_data["aio_plan"])
        kb = all_in_one_builder_kb(ctx.user_data["aio_apps"], ctx.user_data["aio_plan"])
        try:
            await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
        except Exception:
            await query.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
        return

    if product_key in ("meitu", "youtube"):
        has_any = any(db.is_plan_enabled(f"locket_bundle_{product_key}", k) for k in ("6m", "1y", "ltm"))
        if not has_any:
            await query.message.reply_text("🚫 Gói này hiện đang tạm đóng.", reply_markup=main_menu_kb())
            return
        ctx.user_data["product"] = product_key
        text = utils.build_plan_text(product_key)
        try:
            await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=plan_kb(product_key))
        except Exception:
            await query.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=plan_kb(product_key))
        return

    if product_key == "locket_ai" or not db.is_product_enabled(product_key):
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("👑 Xem Bảng Giá Locket Gold VIP", callback_data="product:locket")],
            [InlineKeyboardButton("👑 Xem Gói Combo Duo VIP", callback_data="product:locket_spotify")],
            [InlineKeyboardButton("🏠 Menu Chính", callback_data="back_main")],
        ])
        closed_msg = (
            "🚫 <b>THÔNG BÁO: DỊCH VỤ ĐANG TẠM ĐÓNG</b>\n\n"
            "⚠️ Gói bạn chọn hiện đang tạm ngưng nhận đơn mới.\n\n"
            "👉 Quý khách vui lòng chọn gói <b>Locket Gold VIP</b>, <b>ALL IN ONE</b> hoặc <b>Combo Duo VIP</b> kích hoạt tự động trong 30 giây bên dưới nhé!"
        )
        try:
            await query.edit_message_text(closed_msg, parse_mode=ParseMode.HTML, reply_markup=kb)
        except Exception:
            await query.message.reply_text(closed_msg, parse_mode=ParseMode.HTML, reply_markup=kb)
        return
    ctx.user_data["product"] = product_key

    text = utils.build_plan_text(product_key)
    try:
        await query.edit_message_text(
            text, parse_mode=ParseMode.HTML,
            reply_markup=plan_kb(product_key)
        )
    except Exception:
        await query.message.reply_text(
            text, parse_mode=ParseMode.HTML,
            reply_markup=plan_kb(product_key)
        )


async def cb_aio_action(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Xử lý chọn App / Thời hạn / Tổ hợp cho gói ALL IN ONE trên Telegram."""
    query = update.callback_query
    data = query.data or ""
    parts = data.split(":", 1)
    action = parts[0]
    arg = parts[1].strip().lower() if len(parts) > 1 else ""

    plan_key = ctx.user_data.get("aio_plan") or "6m"
    selected = list(ctx.user_data.get("aio_apps") or ["locket", "youtube"])

    if action == "aio_dur" and arg in ("6m", "1y", "ltm"):
        plan_key = arg
        ctx.user_data["aio_plan"] = plan_key
    elif action == "aio_pick" and arg:
        if arg in selected:
            selected = [a for a in selected if a != arg]
        else:
            selected.append(arg)
        ctx.user_data["aio_apps"] = selected
    elif action == "aio_preset":
        if arg == "locket_yt":
            selected = ["locket", "youtube"]
        elif arg == "locket_meitu":
            selected = ["locket", "meitu"]
        elif arg == "all":
            selected = [
                aid
                for aid in getattr(config, "ALL_IN_ONE_SELECTABLE_APPS", ("locket", "meitu", "youtube", "spotify", "duolingo"))
                if _is_aio_component_enabled_tg(aid, plan_key)
            ]
        ctx.user_data["aio_apps"] = selected
    elif action == "aio_confirm":
        aio_res = config.calc_all_in_one_pricing(
            selected,
            plan=plan_key,
            combo_cfg=db.get_addon_combo_config() if hasattr(db, "get_addon_combo_config") else None,
            is_enabled_fn=_is_aio_component_enabled_tg,
        )
        if not aio_res.get("ok"):
            await query.answer(str(aio_res.get("error") or "Vui lòng chọn ít nhất 1 App!"), show_alert=True)
            return ConversationHandler.END
        await query.answer()
        ctx.user_data["product"] = "all_in_one"
        ctx.user_data["plan"] = plan_key
        ctx.user_data["aio_apps"] = list(aio_res["chosen_apps"])
        summary_apps = " + ".join(
            getattr(config, "ALL_IN_ONE_APP_META", {}).get(a, {}).get("short", a)
            for a in aio_res["chosen_apps"]
        )
        prompt = (
            f"📦 <b>DỊCH VỤ ĐÃ CHỌN:</b> 🔥 <b>{escape(aio_res['display_name'])} — {aio_res['plan_label']}</b>\n"
            f"✨ <b>Bao gồm:</b> {escape(summary_apps)} + <b>Wink VIP (Tặng 0đ)</b>\n"
            f"💰 <b>Giá thanh toán:</b> <code>{utils.fmt_price(aio_res['final_price'])}</code>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📌 <b>BƯỚC 1: GỬI USERNAME LOCKET CỦA BẠN (KHÔNG DÁN LINK)</b>\n"
            f"• Hệ thống dùng chung Username Locket để tạo 1 cấu hình DNS Profile duy nhất cho toàn bộ App đã chọn.\n"
            f"• Mở Locket → Avatar góc trên → xem phần <b>@username</b> (VD: <code>conlaigii</code>)\n\n"
            f"👇 <b>Gửi Username Locket vào ô chat bên dưới:</b>\n"
            f"💡 <i>(Có thể gửi kèm mã giảm giá, VD: <code>conlaigii NOEL2026</code>)</i>"
        )
        try:
            await query.edit_message_text(prompt, parse_mode=ParseMode.HTML, reply_markup=back_to_plan_kb("all_in_one"))
        except Exception:
            await query.message.reply_text(prompt, parse_mode=ParseMode.HTML, reply_markup=back_to_plan_kb("all_in_one"))
        return WAITING_IDENTIFIER

    await query.answer()
    text = utils.build_all_in_one_text(selected, plan_key)
    kb = all_in_one_builder_kb(selected, plan_key)
    try:
        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    except Exception:
        pass
    return None


async def cb_vip_pkg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Hiển thị thông tin chi tiết 4 gói ứng dụng VIP (Meitu, Wink, CapCut, YouTube) không để giá."""
    query = update.callback_query
    await query.answer()
    ctx.user_data.pop("preselect_addon_app", None)
    pkg_id = (query.data.split(":", 1)[1] if ":" in query.data else "").strip().lower()
    text = utils.build_vip_pkg_detail_text(pkg_id)
    kb = vip_pkg_detail_kb(pkg_id)
    try:
        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    except Exception:
        await query.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    return ConversationHandler.END


async def cb_locket_with_addon(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Chuyển sang chọn gói Locket Gold VIP và đánh dấu app sẽ được + thêm vào hoá đơn."""
    query = update.callback_query
    await query.answer()
    addon_id = (query.data.split(":", 1)[1] if ":" in query.data else "").strip().lower()
    if not db.is_product_enabled("locket"):
        await query.message.reply_text(
            "🚫 Gói Locket Gold VIP hiện đang tạm đóng!",
            parse_mode=ParseMode.HTML,
            reply_markup=main_menu_kb(),
        )
        return
    ctx.user_data["product"] = "locket"
    app_info = getattr(config, "APPS_ADDON_MAP", {}).get(addon_id)
    hint_line = ""
    if app_info and db.is_product_enabled("apps_addon") and db.is_plan_enabled("apps_addon", addon_id):
        ctx.user_data["preselect_addon_app"] = addon_id
        hint_line = (
            f"✨ <b>Đang chọn mua kèm:</b> <b>{escape(app_info['label'])}</b> "
            f"<i>(sẽ tự động tích sẵn trên hoá đơn từ gói 6 Tháng trở lên)</i>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        )
    else:
        ctx.user_data.pop("preselect_addon_app", None)
    text = hint_line + utils.build_plan_text("locket")
    try:
        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=plan_kb("locket"))
    except Exception:
        await query.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=plan_kb("locket"))
    return ConversationHandler.END


async def cb_plan(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """
    Người dùng chọn gói → lưu product/plan vào user_data → hỏi Username Locket (thống nhất mọi gói).
    """
    query = update.callback_query
    await query.answer()
    _, product_key, plan_key = query.data.split(":")
    if not db.get_system_settings().get("payments_enabled", True):
        await query.message.reply_text(
            "🚫 Hệ thống thanh toán qua Bot đang tạm bảo trì. Vui lòng thử lại sau ít phút!",
            parse_mode=ParseMode.HTML,
            reply_markup=main_menu_kb(),
        )
        return
    bundles = getattr(config, "LOCKET_BUNDLE_PLANS", {})
    is_bundle_standalone = product_key in ("meitu", "youtube") and product_key in bundles
    plan_ok = (
        db.is_plan_enabled(f"locket_bundle_{product_key}", plan_key)
        if is_bundle_standalone
        else db.is_plan_enabled(product_key, plan_key)
    )
    if product_key == "locket_ai" or not plan_ok:
        await query.message.reply_text(
            "🚫 Gói này hiện đang tạm đóng. Vui lòng chọn gói <b>Locket Gold VIP</b>, <b>ALL IN ONE</b> hoặc <b>Combo Duo VIP</b>!",
            parse_mode=ParseMode.HTML,
            reply_markup=main_menu_kb(),
        )
        return

    ctx.user_data["product"] = product_key
    ctx.user_data["plan"]    = plan_key

    prods = getattr(utils, "get_dynamic_products", lambda: PRODUCTS)()
    if is_bundle_standalone:
        bpv = bundles[product_key]
        plnv = bpv["plans"][plan_key]
        pkg_header = f"{bpv['emoji']} <b>{bpv['name']} — {plnv['label']}</b>"
        extra_gift_note = "🎁 <b>Đã bao gồm:</b> <b>✨ Wink Video VIP (Tặng kèm 0đ)</b> · Nâng qua UserLocket\n"
    else:
        pv = prods.get(product_key, PRODUCTS[product_key])
        plnv = pv["plans"][plan_key]
        pkg_header = f"{pv['emoji']} <b>{pv['name']} — {plnv['label']}</b>"
        extra_gift_note = (
            "🎁 <b>Đã bao gồm:</b> <b>✨ Wink Video VIP (Tặng kèm 0đ)</b>\n"
            if not config.is_test_trial_plan(plan_key, str(plnv.get("packageCode") or ""))
            else ""
        )

    service_hint = ""
    if product_key == "spotify":
        service_hint = "🎵 <i>Spotify Premium được kích hoạt tự động qua DNS UserLocket (không cần gửi link Spotify).</i>\n\n"
    elif product_key in ("combo", "locket_spotify"):
        service_hint = "👑 <i>Combo Duo VIP (Locket Gold + Spotify Premium) kích hoạt chung qua 1 Username Locket duy nhất!</i>\n\n"

    prompt = (
        f"📦 <b>DỊCH VỤ ĐÃ CHỌN:</b> {pkg_header}\n"
        f"{extra_gift_note}"
        f"💰 <b>Giá thanh toán:</b> <code>{utils.fmt_price(plnv['price'])}</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"{service_hint}"
        f"📌 <b>BƯỚC 1: GỬI USERNAME LOCKET CỦA BẠN (CHỈ ĐIỀN USER, KHÔNG DÁN LINK)</b>\n\n"
        f"<b>Hướng dẫn lấy @username (10 giây):</b>\n"
        f"  Mở app Locket → Bấm <b>Avatar</b> góc trên → Xem dòng <b>@username</b>\n\n"
        f"<i>Ví dụ:</i> <code>conlaigii</code>\n\n"
        f"👇 <b>Gửi Username Locket của bạn vào ô chat bên dưới:</b>\n"
        f"💡 <i>(Nếu có mã giảm giá, bạn có thể gửi kèm, ví dụ: <code>conlaigii NOEL2026</code> hoặc bấm nút nhập mã sau khi hoá đơn xuất hiện)</i>"
    )

    try:
        await query.edit_message_text(
            prompt, parse_mode=ParseMode.HTML,
            reply_markup=back_to_plan_kb(product_key)
        )
    except Exception as e:
        logger.warning(f"edit_message_text in cb_plan: {e}")
        try:
            await query.message.reply_text(
                prompt, parse_mode=ParseMode.HTML,
                reply_markup=back_to_plan_kb(product_key)
            )
        except Exception:
            pass
    return WAITING_IDENTIFIER


# ═══════════════════════════════════════════════════════════════════════════════
#  BƯỚC 2: Nhận identifier → Xác thực Profile → Hiện hoá đơn & QR thanh toán
# ═══════════════════════════════════════════════════════════════════════════════

async def receive_identifier(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    raw_text = update.message.text.strip()
    tokens = raw_text.split()
    coupon_candidate = None
    product_key_pre = ctx.user_data.get("product")
    plan_key_pre = ctx.user_data.get("plan")
    prods = getattr(utils, "get_dynamic_products", lambda: PRODUCTS)()
    bundles = getattr(config, "LOCKET_BUNDLE_PLANS", {})
    base_price = 0
    if product_key_pre == "all_in_one" and plan_key_pre:
        _pre_aio = config.calc_all_in_one_pricing(
            ctx.user_data.get("aio_apps") or ["locket", "youtube"],
            plan=plan_key_pre,
            combo_cfg=db.get_addon_combo_config() if hasattr(db, "get_addon_combo_config") else None,
            is_enabled_fn=_is_aio_component_enabled_tg,
        )
        base_price = int(_pre_aio.get("final_price") or 0)
    elif product_key_pre in ("meitu", "youtube") and plan_key_pre and product_key_pre in bundles:
        base_price = int(((bundles[product_key_pre].get("plans") or {}).get(plan_key_pre) or {}).get("price") or 0)
    elif product_key_pre and plan_key_pre:
        base_price = prods.get(product_key_pre, {}).get("plans", {}).get(plan_key_pre, {}).get("price", 0)

    if len(tokens) >= 2 and base_price > 0:
        potential = tokens[-1].strip().upper()
        _chk_prod = "locket" if product_key_pre in ("all_in_one", "meitu", "youtube", "spotify") else (product_key_pre or "")
        chk = utils.check_and_apply_coupon(
            potential,
            base_price,
            product=_chk_prod,
            standalone_app=product_key_pre if product_key_pre in ("meitu", "youtube", "spotify") else "",
            plan=plan_key_pre or "",
            is_all_in_one=(product_key_pre == "all_in_one"),
        )
        if chk.get("ok"):
            coupon_candidate = chk
            raw_identifier = " ".join(tokens[:-1]).strip()
        else:
            raw_identifier = raw_text
    else:
        raw_identifier = raw_text
    product_key = ctx.user_data.get("product")
    plan_key    = ctx.user_data.get("plan")

    if not product_key or not plan_key:
        await update.message.reply_text(
            "⚠️ Phiên làm việc đã hết hạn. Vui lòng bấm bên dưới để bắt đầu lại:",
            reply_markup=main_menu_kb()
        )
        return ConversationHandler.END

    is_aio = (product_key == "all_in_one")
    is_bundle_standalone = (product_key in ("meitu", "youtube") and product_key in bundles)
    if is_aio:
        pv = prods.get("locket", PRODUCTS["locket"])
        plnv = dict(pv["plans"].get(plan_key) or {"label": config.UPGRADE_DURATION_LABELS.get(plan_key, plan_key), "price": 0})
        aio_res = config.calc_all_in_one_pricing(
            ctx.user_data.get("aio_apps") or ["locket", "youtube"],
            plan=plan_key,
            combo_cfg=db.get_addon_combo_config() if hasattr(db, "get_addon_combo_config") else None,
            is_enabled_fn=_is_aio_component_enabled_tg,
        )
        if not aio_res.get("ok"):
            await update.message.reply_text(f"❌ {aio_res.get('error', 'Gói ALL IN ONE không hợp lệ.')}", reply_markup=main_menu_kb())
            return ConversationHandler.END
        plnv["price"] = int(aio_res["final_price"])
        plnv["label"] = aio_res["plan_label"]
        service_title = aio_res["display_name"]
    elif is_bundle_standalone:
        bpv = bundles[product_key]
        pv = prods.get("locket", PRODUCTS["locket"])
        plnv = dict(bpv["plans"][plan_key])
        service_title = bpv["name"]
    elif product_key == "spotify":
        sp_meta = prods.get("spotify", PRODUCTS["spotify"])
        pv = prods.get("locket", PRODUCTS["locket"])
        plnv = dict(sp_meta["plans"][plan_key])
        service_title = sp_meta["name"]
    else:
        pv = prods.get(product_key, PRODUCTS[product_key])
        plnv = pv["plans"][plan_key]
        service_title = pv["name"]

    checking_msg = await update.message.reply_text(
        f"🔍 <b>Đang kiểm tra tài khoản Locket cho {escape(service_title)}…</b>\nVui lòng chờ trong giây lát.",
        parse_mode=ParseMode.HTML
    )

    try:
        avatar_url = None
        spotify_extra_info = ""
        extra_order_fields = {}
        import re

        if re.search(r"(https?://|/|spotify\.com|locket\.cam)", raw_identifier, re.I):
            raise ValueError("Chỉ cần nhập Username Locket (VD: conlaigii), không dán đường link!")
        cleaned_username = utils.clean_input(raw_identifier)
        if len(cleaned_username) < 2:
            raise ValueError("Username Locket quá ngắn. Vui lòng nhập chính xác @username của bạn!")

        res = await asyncio.to_thread(api.locket_resolve, cleaned_username)
        data = res.get("data") if isinstance(res.get("data"), dict) else res
        locket_username = data.get("username") or cleaned_username
        uid = str(data.get("uid") or data.get("id") or locket_username).strip()
        display = locket_username
        avatar_url = data.get("avatar") or data.get("avatarUrl")

        lk_uid_info = {}
        try:
            lk_chk = await asyncio.to_thread(api.check_uid_details, locket_username, "locket")
            lk_uid_info = api.parse_uid_check_data(lk_chk)
        except Exception:
            lk_uid_info = {}
        if product_key != "locket_ai" and lk_uid_info.get("active") and lk_uid_info.get("is_mine") is False:
            exp_lk = _format_exp_vn(lk_uid_info.get("expires_at"))
            exp_note = f" (hạn tới {exp_lk})" if exp_lk else ""
            raise ValueError(
                f"Tài khoản Locket @{locket_username} đang dùng gói từ đại lý/CTV khác{exp_note}. "
                "Hệ thống tạm chặn mua đè để tránh lỗi giao dịch (HTTP 409)!"
            )
        if lk_uid_info.get("active"):
            exp_lk = _format_exp_vn(lk_uid_info.get("expires_at"))
            pkg_lbl = lk_uid_info.get("package_name") or "Locket Gold VIP"
            spotify_extra_info = f"👑 <b>Trạng thái hiện tại:</b> <code>{escape(pkg_lbl)}</code>" + (f" (Hạn: <code>{exp_lk}</code>)" if exp_lk else "") + "\n"

        extra_order_fields = {
            "account_target": locket_username,
            "locket_username": locket_username,
            "locket_uid": uid,
            "avatar": avatar_url,
        }

        pkg_code = str(plnv.get("packageCode") or "")
        is_test_plan = config.is_test_trial_plan(plan_key, pkg_code)

        # Chặn dùng thử Test 3 Ngày lần 2 trên cùng một tài khoản
        if is_test_plan:
            trial_cands = [uid, raw_identifier, display, locket_username]
            check_prod_trial = "locket" if product_key in ("meitu", "youtube", "all_in_one") else product_key
            if utils.has_used_test_trial(check_prod_trial, trial_cands):
                raise ValueError("Mỗi tài khoản chỉ được dùng thử gói Test 3 Ngày 1 lần! Tài khoản này đã dùng thử trước đó — vui lòng bấm Quay lại để chọn gói 6 Tháng, 1 Năm hoặc Vĩnh Viễn.")

        # Chuẩn hóa product, standalone_app, is_all_in_one & addons giống hệt Website
        if is_aio:
            order_product = "locket"
            chosen_aio = list(aio_res["chosen_apps"])
            standalone_app_val = "" if aio_res["includes_locket"] else chosen_aio[0]
            standalone_app_name = aio_res["display_name"]
            all_apps_to_save = list(aio_res["all_enabled_apps"])
            can_addon = False
            init_addons = all_apps_to_save
            init_addon_bundle = {
                "raw_price": int(aio_res["raw_price"]),
                "discount_amount": int(aio_res["discount_amount"]),
                "final_price": 0,
                "combo_applied": int(aio_res["discount_amount"]) > 0,
            }
            extra_order_fields.update({
                "is_all_in_one": True,
                "all_in_one_apps": chosen_aio,
                "standalone_app": standalone_app_val,
                "standalone_app_name": standalone_app_name,
            })
        elif is_bundle_standalone or product_key == "spotify":
            order_product = "locket"
            standalone_app_val = product_key
            standalone_app_name = service_title
            all_apps_to_save = config.normalize_addon_apps([product_key], product="locket", plan=plan_key, package_code=pkg_code) or [product_key]
            if "wink" in getattr(config, "APPS_ADDON_MAP", {}) and "wink" not in all_apps_to_save:
                all_apps_to_save.append("wink")
            can_addon = False
            init_addons = all_apps_to_save
            init_addon_bundle = {"raw_price": 0, "discount_amount": 0, "final_price": 0, "combo_applied": False}
            extra_order_fields.update({
                "standalone_app": standalone_app_val,
                "standalone_app_name": standalone_app_name,
            })
        else:
            order_product = product_key
            standalone_app_val = ""
            standalone_app_name = ""
            pre_addon = str(ctx.user_data.pop("preselect_addon_app", "") or "").strip().lower()
            can_addon = (
                order_product in ("locket", "combo", "locket_spotify")
                and not is_test_plan
            )
            init_addons: list[str] = []
            init_addon_bundle: dict = {"raw_price": 0, "discount_amount": 0, "final_price": 0, "combo_applied": False}
            seed_addons = []
            if (
                can_addon
                and pre_addon
                and pre_addon in getattr(config, "APPS_ADDON_MAP", {})
                and db.is_product_enabled("apps_addon")
                and db.is_plan_enabled("apps_addon", pre_addon)
            ):
                seed_addons.append(pre_addon)
            # Tự động tặng kèm Wink VIP (0đ) cho toàn bộ đơn (kể cả Test 3 Ngày / Locket / Combo)
            if order_product in ("locket", "combo", "locket_spotify") and "wink" in getattr(config, "APPS_ADDON_MAP", {}):
                if "wink" not in seed_addons:
                    seed_addons.append("wink")
            if seed_addons:
                init_addons = config.normalize_addon_apps(
                    seed_addons,
                    product=order_product,
                    plan=plan_key,
                    package_code=pkg_code,
                )
                if init_addons:
                    init_addon_bundle = config.calc_addon_bundle_pricing(
                        init_addons,
                        product=order_product,
                        plan=plan_key,
                        package_code=pkg_code,
                        combo_cfg=db.get_addon_combo_config() if hasattr(db, "get_addon_combo_config") else None,
                    )
        init_addon_price = int(init_addon_bundle.get("final_price") or 0)

        # Tính toán giá sau giảm nếu khách gửi kèm mã giảm giá
        orig_price = int(plnv["price"]) + init_addon_price
        final_price = orig_price
        discount_amount = 0
        applied_coupon_code = ""
        discount_desc = ""

        if coupon_candidate and coupon_candidate.get("ok"):
            rechk = utils.check_and_apply_coupon(
                coupon_candidate["code"],
                orig_price,
                product=order_product,
                user_key=str(uid or ""),
                addon_apps=init_addons,
                standalone_app=standalone_app_val,
                plan=plan_key or "",
                is_all_in_one=bool(is_aio),
            )
            if rechk.get("ok"):
                final_price = int(rechk["final_price"])
                discount_amount = int(rechk["discount_amount"])
                applied_coupon_code = rechk["code"]
                discount_desc = rechk.get("desc", "")

        extra_order_fields["discount_code"] = applied_coupon_code
        extra_order_fields["discount_amount"] = discount_amount
        extra_order_fields["original_price"] = orig_price
        if init_addons:
            extra_order_fields["has_apps_addon"] = True
            extra_order_fields["apps_addon_apps"] = init_addons
            extra_order_fields["apps_addon_price"] = init_addon_price
            extra_order_fields["addon_raw_price"] = int(init_addon_bundle.get("raw_price") or init_addon_price)
            extra_order_fields["addon_combo_discount"] = int(init_addon_bundle.get("discount_amount") or 0)

        user = update.effective_user

        # Tái sử dụng đơn chờ thanh toán còn hạn nếu trùng y hệt tài khoản & cấu hình gói
        from order_service import payment_deadline
        import time as _time_mod
        reused_order_id = None
        for prev_od in sorted(db.get_user_orders(user.id), key=lambda o: o.get("created_at") or "", reverse=True):
            if prev_od.get("status") not in ("waiting_payment", "pending"):
                continue
            dl_ts = payment_deadline(prev_od)
            if dl_ts is not None and _time_mod.time() >= dl_ts:
                continue
            if (
                prev_od.get("product") == order_product
                and prev_od.get("plan") == plan_key
                and str(prev_od.get("standalone_app") or "") == standalone_app_val
                and bool(prev_od.get("is_all_in_one", False)) == bool(is_aio)
                and list(prev_od.get("all_in_one_apps") or []) == list(extra_order_fields.get("all_in_one_apps") or [])
                and str(prev_od.get("locket_username") or prev_od.get("account_target") or "").lower().lstrip("@") == locket_username.lower().lstrip("@")
            ):
                reused_order_id = prev_od["order_id"]
                break

        if reused_order_id:
            order_id = reused_order_id
            db.update_order(
                order_id,
                price=final_price,
                original_price=orig_price,
                discount_code=applied_coupon_code,
                discount_amount=discount_amount,
                apps_addon_apps=init_addons,
                apps_addon_price=init_addon_price,
                has_apps_addon=bool(init_addons),
            )
        else:
            order_id = utils.gen_order_id()
            db.create_order(
                order_id=order_id,
                user_id=user.id,
                username=user.username or user.first_name,
                product=order_product,
                plan=plan_key,
                price=final_price,
                uid=uid,
                display_name=display,
                **extra_order_fields
            )
            db.update_order(order_id, expected_statuses=("pending",), status="waiting_payment")
        ctx.user_data["order_id"] = order_id

        await checking_msg.delete()

        # Tạo ảnh QR VietQR chuẩn PNG (nội bộ, không phụ thuộc cổng ngoài; không gạch dưới tương thích mọi ngân hàng)
        transfer_memo = utils.format_bank_memo(order_id)
        qr_url = utils.generate_vietqr_png(final_price, transfer_memo)
        bank_id = getattr(config, "BANK_ID", "ACB") or "ACB"
        account_no = getattr(config, "ACCOUNT_NO", "")
        account_name = getattr(config, "ACCOUNT_NAME", "")

        if applied_coupon_code and discount_amount > 0:
            price_line = (
                f"💵 <b>Giá gốc:</b> <s>{utils.fmt_price(orig_price)}</s>\n"
                f"🎟 <b>Mã giảm giá:</b> <code>{applied_coupon_code}</code> <i>({discount_desc})</i>\n"
                f"🔥 <b>Cần thanh toán:</b> <b>{utils.fmt_price(final_price)}</b> (-{utils.fmt_price(discount_amount)})\n"
            )
        else:
            price_line = f"💵 <b>Số tiền:</b> <b>{utils.fmt_price(final_price)}</b>\n"

        apps_addon_hint = (
            "💡 <i>Tuỳ chọn: Bấm nút từng app bên dưới (Meitu, YouTube, Spotify, Duolingo) để tự động bật kèm ngay sau khi thanh toán!</i>\n"
            if can_addon else ""
        )
        paid_extra_addons = [a for a in init_addons if not (a == "wink" and init_addon_price == 0)]
        gift_wink_line = "🎁 <b>Quà tặng:</b> ✨ Wink Video VIP (0đ)\n" if "wink" in init_addons else ""
        init_addon_line = (
            f"✨ <b>App kích hoạt:</b> <b>{escape(config.format_addon_apps_label(init_addons))}</b>"
            + (f" (+{utils.fmt_price(init_addon_price)})" if init_addon_price > 0 else "")
            + "\n"
            if (paid_extra_addons or is_aio or standalone_app_val) else gift_wink_line
        )
        display_pkg_emoji = "🔥" if is_aio else ("🪄" if product_key == "meitu" else ("▶️" if product_key == "youtube" else ("🎵" if product_key == "spotify" else pv["emoji"])))
        caption = (
            f"🧾 <b>HOÁ ĐƠN THANH TOÁN #{order_id}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📦 <b>Dịch vụ:</b> {display_pkg_emoji} {escape(service_title)} — {escape(str(plnv['label']))}\n"
            f"{init_addon_line}"
            f"👤 <b>Locket:</b> <b>@{escape(str(display))}</b>\n"
            f"🆔 <b>UID:</b> <code>{escape(str(uid))}</code>\n"
            f"{spotify_extra_info}"
            f"{price_line}"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"🏦 <b>Ngân hàng:</b> <b>{bank_id}</b>\n"
            f"🔢 <b>Số tài khoản:</b> <code>{account_no}</code>\n"
            f"👤 <b>Chủ tài khoản:</b> <b>{account_name}</b>\n"
            f"📝 <b>Nội dung CK:</b> <code>{transfer_memo}</code>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"⚠️ <b>LƯU Ý:</b>\n"
            f"• Thời gian chuyển khoản là <b>20 phút</b> (đơn sẽ tự động từ chối nếu quá hạn).\n"
            f"• Quét mã QR để chuyển khoản chính xác số tiền & nội dung.\n"
            f"{apps_addon_hint}"
            f"• Hệ thống tự động kích hoạt ngay khi nhận tiền hoặc bấm nút <b>\"✅ Tôi đã chuyển khoản\"</b> bên dưới!"
        )

        inv_kb = payment_kb(
            order_id,
            applied_coupon=applied_coupon_code,
            show_apps_addon=can_addon,
            has_apps_addon=bool(init_addons),
            addon_apps=init_addons,
            product_key=order_product,
        )
        try:
            await update.message.reply_photo(
                photo=qr_url,
                caption=caption,
                parse_mode=ParseMode.HTML,
                reply_markup=inv_kb
            )
        except Exception as e:
            logger.error(f"Error sending QR photo: {e}")
            await update.message.reply_text(
                caption,
                parse_mode=ParseMode.HTML,
                reply_markup=inv_kb
            )

        return ConversationHandler.END

    except Exception as e:
        logger.warning("Account check failed for %s: %s", product_key, type(e).__name__)
        message = str(e) if isinstance(e, ValueError) else "Chưa thể kiểm tra tài khoản. Vui lòng thử lại."
        await checking_msg.edit_text(
            f"❌ {escape(message)}\n\nHãy gửi lại thông tin tài khoản cho gói đã chọn.",
            parse_mode=ParseMode.HTML,
            reply_markup=back_to_plan_kb(product_key),
        )
        return WAITING_IDENTIFIER


# ═══════════════════════════════════════════════════════════════════════════════
#  BƯỚC 3: Khách bấm "Tôi đã chuyển khoản" → Báo Admin duyệt
# ═══════════════════════════════════════════════════════════════════════════════

async def cb_paid(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    order_id = query.data.split(":")[1]
    order = db.get_order(order_id)
    if not order or order.get("user_id") != query.from_user.id:
        await query.answer("Không tìm thấy đơn hàng của bạn.", show_alert=True)
        return
    await query.answer("Đang kiểm tra giao dịch…")

    from order_service import check_bank_payments
    try:
        await check_bank_payments(ctx.bot, order_id)
    except Exception:
        logger.warning("Could not check payment for %s", order_id)
    order = db.get_order(order_id)
    status = order.get("status")
    if status in ("paid_review", "done", "cancelled", "rejected", "pending_approval"):
        await show_order_details(query.message, order)
        return
    if not db.update_order(order_id, expected_statuses=("pending", "waiting_payment"), status="pending_approval"):
        await show_order_details(query.message, db.get_order(order_id))
        return

    pv = PRODUCTS.get(order["product"], {"name": "Studio", "emoji": "🎨"})
    plnv = pv.get("plans", {}).get(order["plan"], {"label": "Studio"})
    memo_code = utils.format_bank_memo(order_id)
    customer_msg = (
        f"⏳ <b>XÁC NHẬN THANH TOÁN ĐÃ ĐƯỢC GỬI!</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🧾 <b>Mã đơn hàng:</b> <code>{memo_code}</code>\n"
        f"📦 <b>Dịch vụ:</b> {pv['emoji']} {pv['name']} — {plnv['label']}\n"
        f"👤 <b>Tài khoản:</b> <b>{escape(str(order.get('display_name') or ''))}</b>\n"
        f"💰 <b>Số tiền:</b> <b>{utils.fmt_price(order['price'])}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "Hệ thống chưa xác nhận được giao dịch. Hãy giữ mã đơn để đối soát."
    )
    try:
        await query.edit_message_caption(customer_msg, parse_mode=ParseMode.HTML, reply_markup=pending_approval_kb())
    except Exception:
        await query.edit_message_text(customer_msg, parse_mode=ParseMode.HTML, reply_markup=pending_approval_kb())

    # Gửi thông báo đến Admin
    from config import ADMIN_IDS
    admin_text = (
        f"🔔 <b>YÊU CẦU DUYỆT ĐƠN HÀNG MỚI!</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🧾 <b>Mã đơn:</b> <code>{memo_code}</code>\n"
        f"👤 <b>Khách:</b> @{escape(str(order.get('username') or ''))} (ID: <code>{order['user_id']}</code>)\n"
        f"📦 <b>Dịch vụ:</b> {pv['emoji']} {pv['name']} — {plnv['label']}\n"
        f"🎯 <b>Tài khoản nạp:</b> <b>{escape(str(order.get('display_name') or ''))}</b>\n"
        f"🆔 <b>UID:</b> <code>{escape(str(order.get('uid') or ''))}</code>\n"
        f"💰 <b>Số tiền:</b> <b>{utils.fmt_price(order['price'])}</b>\n"
        f"📝 <b>Nội dung CK:</b> <code>{memo_code}</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"Kiểm tra tài khoản {getattr(config, 'BANK_NAME', 'ACB') or 'ACB'} và chọn hành động:"
    )
    for admin_id in ADMIN_IDS:
        try:
            await ctx.bot.send_message(
                admin_id,
                admin_text,
                parse_mode=ParseMode.HTML,
                reply_markup=admin_approval_kb(order_id)
            )
        except Exception as e:
            logger.error(f"Error notifying admin {admin_id}: {e}")


async def cb_ai_studio_opt(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Xử lý lựa chọn Có / Không thêm Studio (+10.000đ) khi mua gói Locket Gold & AI Filters VIP."""
    query = update.callback_query
    await query.answer()
    parts = query.data.split(":")
    choice = parts[1]   # "yes" hoặc "no"
    order_id = parts[2]
    order = db.get_order(order_id)
    if not order:
        await query.answer("❌ Không tìm thấy đơn hàng!", show_alert=True)
        return

    has_studio = (choice == "yes")
    base_price = order.get("original_price") or PRODUCTS.get("locket_ai", {}).get("plans", {}).get("ltm", {}).get("price", 250000)
    discount_amount = order.get("discount_amount", 0)
    applied_coupon_code = order.get("discount_code", "")

    final_price = (base_price - discount_amount) + (10000 if has_studio else 0)

    db.update_order(
        order_id,
        price=final_price,
        has_studio=has_studio,
        studio_addon=has_studio
    )

    transfer_memo = utils.format_bank_memo(order_id)
    qr_url = utils.generate_vietqr_png(final_price, transfer_memo)
    bank_id = getattr(config, "BANK_ID", "ACB") or "ACB"
    account_no = getattr(config, "ACCOUNT_NO", "")
    account_name = getattr(config, "ACCOUNT_NAME", "")

    pv = PRODUCTS.get("locket_ai", {"name": "Locket Gold & AI Filters VIP", "emoji": "✨"})
    plnv = pv.get("plans", {}).get("ltm", {"label": "Vĩnh Viễn"})

    studio_line = "🎨 <b>Gói Studio thêm:</b> <b>Đã chọn (+10.000đ)</b> ✓\n" if has_studio else ""

    caption = (
        f"🧾 <b>HOÁ ĐƠN THANH TOÁN #{order_id}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📦 <b>Dịch vụ:</b> {pv.get('emoji', '✨')} {pv.get('name')} — {plnv.get('label')}\n"
        f"👤 <b>Tài khoản:</b> <b>{escape(str(order.get('display_name') or ''))}</b>\n"
        f"🆔 <b>UID:</b> <code>{escape(str(order.get('uid') or ''))}</code>\n"
        f"{studio_line}"
        f"💵 <b>Số tiền thanh toán:</b> <b>{utils.fmt_price(final_price)}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🏦 <b>Ngân hàng:</b> <b>{bank_id}</b>\n"
        f"🔢 <b>Số tài khoản:</b> <code>{account_no}</code>\n"
        f"👤 <b>Chủ tài khoản:</b> <b>{account_name}</b>\n"
        f"📝 <b>Nội dung CK:</b> <code>{transfer_memo}</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⚠️ <b>LƯU Ý:</b>\n"
        f"• Quét mã QR để chuyển khoản chính xác số tiền & nội dung.\n"
        f"• Chuyển tiền xong, bấm nút <b>\"✅ Tôi đã chuyển khoản\"</b> bên dưới để Admin duyệt và nhận link cấu hình VIP!"
    )

    try:
        await query.message.reply_photo(
            photo=qr_url,
            caption=caption,
            parse_mode=ParseMode.HTML,
            reply_markup=payment_kb(order_id, applied_coupon=applied_coupon_code)
        )
        try:
            await query.message.delete()
        except Exception:
            pass
    except Exception as e:
        logger.error(f"Error replying QR photo in cb_ai_studio_opt: {e}")
        await query.message.reply_text(
            caption,
            parse_mode=ParseMode.HTML,
            reply_markup=payment_kb(order_id, applied_coupon=applied_coupon_code)
        )


async def cb_buy_studio(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Khách hàng đã mua gói VIP bấm thêm Studio Chỉnh Chú Thích & Khung Viền (+10.000đ)."""
    query = update.callback_query
    await query.answer()
    order_id = query.data.split(":")[1]
    parent_order = db.get_order(order_id)
    if not parent_order:
        await query.answer("❌ Không tìm thấy thông tin đơn hàng gốc!", show_alert=True)
        return

    user = update.effective_user
    sub_order_id = utils.gen_order_id()
    studio_price = getattr(config, "STUDIO_CAPTION_PRICE", 10000)

    db.create_order(
        order_id=sub_order_id,
        user_id=user.id,
        username=user.username or user.first_name,
        product="studio_caption",
        plan="extra",
        price=studio_price,
        uid=parent_order.get("uid"),
        display_name=parent_order.get("display_name"),
        parent_order_id=order_id
    )
    db.update_order(sub_order_id, expected_statuses=("pending",), status="waiting_payment")

    transfer_memo = utils.format_bank_memo(sub_order_id)
    qr_url = utils.generate_vietqr_png(studio_price, transfer_memo)
    bank_id = getattr(config, "BANK_ID", "ACB") or "ACB"
    account_no = getattr(config, "ACCOUNT_NO", "")
    account_name = getattr(config, "ACCOUNT_NAME", "")

    caption = (
        f"🎨 <b>MỞ KHÓA STUDIO CHỈNH CHÚ THÍCH & ĐỔI KHUNG VIỀN</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🧾 <b>Mã đơn:</b> <code>{transfer_memo}</code>\n"
        f"👤 <b>Tài khoản Locket:</b> <b>@{parent_order.get('display_name') or parent_order.get('uid')}</b>\n"
        f"💵 <b>Số tiền thanh toán:</b> <b>{utils.fmt_price(studio_price)}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🏦 <b>Ngân hàng:</b> <b>{bank_id}</b>\n"
        f"🔢 <b>Số tài khoản:</b> <code>{account_no}</code>\n"
        f"👤 <b>Chủ tài khoản:</b> <b>{account_name}</b>\n"
        f"📝 <b>Nội dung CK:</b> <code>{transfer_memo}</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"💡 <i>Sau khi chuyển khoản thành công, bấm nút <b>'✅ Tôi đã chuyển khoản'</b> bên dưới để nhận Link Studio ngay nhé!</i>"
    )

    try:
        await query.message.reply_photo(
            photo=qr_url,
            caption=caption,
            parse_mode=ParseMode.HTML,
            reply_markup=payment_kb(sub_order_id)
        )
    except Exception as e:
        logger.error(f"Error sending studio QR: {e}")
        await query.message.reply_text(
            caption,
            parse_mode=ParseMode.HTML,
            reply_markup=payment_kb(sub_order_id)
        )


# ═══════════════════════════════════════════════════════════════════════════════
#  BƯỚC 4: Hướng dẫn cài đặt cấu hình DNS
# ═══════════════════════════════════════════════════════════════════════════════

def _build_success_message(order, pv, plnv, dns_link: str) -> str:
    is_test = order.get("plan") == "test" or plnv.get("packageCode") in ["LKGT3D", "SPT"]
    if is_test:
        days = int(plnv.get("durationDays") or 3)
        hours = days * 24
        duration_note = (
            f"⏱️ <b>Thời hạn dùng thử:</b> <b>{days} Ngày ({hours} Giờ)</b>\n"
            f"⚠️ <i>Lưu ý: Hết {days} ngày, hệ thống API & DNS sẽ tự động ngắt kích hoạt cho tài khoản này.</i>"
        )
    else:
        duration_note = f"💡 <i>Chỉ cần cài 1 lần là dùng theo thời hạn gói. Nếu đổi thiết bị hãy nhắn Admin để reset.</i>"

    if order["product"] in ("combo", "locket_spotify"):
        dns_vip = order.get("dns_link") or getattr(config, "DNS_COMBO_URL", f"{config.DNS_BASE_URL}/{config.DNS_SLUG}")
        step4 = (
            f"📌 <b>BƯỚC CÀI ĐẶT CẤU HÌNH COMBO DUO VIP (LOCKET & SPOTIFY):</b>\n"
            f"1️⃣ Mở trình duyệt <b>Safari</b> trên iPhone và truy cập link DNS:\n"
            f"   👉 <code>{dns_vip}</code>\n"
            f"2️⃣ Bấm <b>Cho phép (Allow)</b> khi thông báo tải hồ sơ xuất hiện\n"
            f"3️⃣ Mở <b>Cài đặt iPhone</b> → <b>Đã tải về hồ sơ</b> → Bấm <b>Cài đặt</b>\n"
            f"4️⃣ Vào <b>Cài đặt chung</b> → <b>Giới thiệu</b> → Kéo xuống cuối → <b>Cài đặt tin cậy chứng nhận</b> → Bật xanh <b>LocketGold</b>\n"
            f"5️⃣ Mở đồng thời cả Locket và Spotify lên và tận hưởng trọn bộ tính năng VIP (Locket Gold 4K gốc, video 60s, Spotify nghe nhạc không quảng cáo)! 🎉\n"
            f"6️⃣ <b>Nếu chưa lên full tính năng:</b> Hãy <b>xóa Locket đi tải lại</b>, đồng thời vào <i>Cài đặt → Cài đặt chung → Quản lý VPN &amp; Thiết bị</i> <b>xóa toàn bộ DNS của bên khác</b>, chỉ để lại DNS của shop nhé!\n\n"
            f"{duration_note}"
        )

    elif order["product"] == "spotify":
        step4 = (
            f"📌 <b>BƯỚC 4: CÀI ĐẶT CẤU HÌNH DNS SPOTIFY:</b>\n"
            f"1️⃣ Mở trình duyệt <b>Safari</b> trên iPhone và truy cập link DNS của bạn:\n"
            f"   👉 <code>{dns_link}</code>\n"
            f"2️⃣ Bấm <b>Cho phép tải về hồ sơ</b>\n"
            f"3️⃣ Mở <b>Cài đặt iPhone</b> → Chọn <b>Đã tải về hồ sơ</b> → Bấm <b>Cài đặt</b>\n"
            f"4️⃣ Vào <b>Cài đặt chung</b> → <b>Giới thiệu</b> → Kéo xuống cuối → <b>Cài đặt tin cậy chứng nhận</b> → Bật tin cậy chứng chỉ\n"
            f"5️⃣ Mở app Spotify và tận hưởng Premium không quảng cáo! 🎉\n\n"
            f"🛡 <b>Cơ chế dùng & đổi thiết bị:</b>\n"
            f"• <i>Hệ thống phát nhạc 1 thiết bị/IP tại 1 thời điểm.</i>\n"
            f"• <i>Tự động đổi mạng (Wifi/4G) & đổi máy: Dừng phát ở máy cũ, sau 25s máy mới tự động nhận quyền nghe hoàn toàn mà <b>không cần thao tác thủ công</b>!</i>\n"
            f"• <i>Nếu cần giải phóng phiên gấp khi đổi máy ngay lập tức, gõ lệnh <code>/resetspotify</code> hoặc liên hệ CSKH.</i>\n\n"
            f"{duration_note}"
        )
    elif order["product"] == "filter_topup":
        step4 = (
            f"🎭 <b>TRẠNG THÁI NẠP LƯỢT FILTER AI:</b>\n"
            f"• Hệ thống đã xác nhận thanh toán tự động cho gói <b>{plnv['label']}</b>.\n"
            f"• Admin đang cộng lượt chụp AI Filter trực tiếp vào tài khoản Locket của bạn (thường xong trong 1–3 phút).\n"
            f"• Mọi lượt mua thêm sẽ được cộng dồn trực tiếp và không bị reset theo tháng."
        )
    elif order["product"] == "caption_pack":
        step4 = (
            f"💬 <b>TRẠNG THÁI GÓI THÊM CAPTION VIP:</b>\n"
            f"• Hệ thống đã tự động cộng lượt tạo Caption mới (<b>{plnv['label']}</b>) vào tài khoản của bạn.\n"
            f"• Hãy quay lại mục <b>Tính Năng VIP → Caption Chú Thích</b> trên website để tạo thêm Caption ngay!"
        )
    elif order["product"] == "apps_upgrade":
        order_addons_up = config.normalize_addon_apps(order.get("apps_addon_apps"), product="apps_upgrade")
        addons_txt = config.format_addon_apps_label(order_addons_up) or plnv.get("label", "App đi kèm")
        step4 = (
            f"📱 <b>TRẠNG THÁI NÂNG CẤP APP ĐI KÈM:</b>\n"
            f"• Hệ thống đã tự động BẬT <b>{escape(addons_txt)}</b> ngay trên hồ sơ DNS V2 của bạn!\n"
            f"• Bạn chỉ cần vuốt tắt hẳn app mới bật thêm và mở lại là dùng được VIP ngay.\n"
            f"• Nếu bạn đổi máy hoặc chưa cài hồ sơ DNS V2, mở Safari truy cập link dưới đây để cài lại:\n"
            f"   👉 <code>{dns_link}</code>"
        )
    else:
        target_app_lbl = str(order.get("standalone_app_name") or pv.get("name") or "Locket Gold").strip()
        step4 = (
            f"📌 <b>BƯỚC CÀI ĐẶT CẤU HÌNH DNS PROFILE ({escape(target_app_lbl)}):</b>\n"
            f"1️⃣ Mở trình duyệt <b>Safari</b> trên iPhone và truy cập link:\n"
            f"   👉 <code>{dns_link}</code>\n"
            f"2️⃣ Bấm <b>Cho phép tải về hồ sơ cấu hình</b>\n"
            f"3️⃣ Mở <b>Cài đặt iPhone</b> → <b>Đã tải về hồ sơ</b> → Bấm <b>Cài đặt</b>\n"
            f"4️⃣ Vào <b>Cài đặt</b> → <b>Cài đặt chung</b> → <b>Giới thiệu</b> → Kéo xuống cuối → Bấm <b>Cài đặt tin cậy chứng nhận</b> → Bật tin cậy chứng chỉ <b>LocketGold / UserLocket</b>\n"
            f"5️⃣ Mở app và tận hưởng trọn bộ tính năng VIP! 🎉\n"
            f"6️⃣ <b>Nếu chưa lên full tính năng:</b> Hãy <b>xóa app đi tải lại</b>, đồng thời vào <i>Cài đặt → Cài đặt chung → Quản lý VPN &amp; Thiết bị</i> <b>xóa toàn bộ DNS của bên khác</b>, chỉ để lại DNS của shop nhé!\n\n"
            f"{duration_note}"
        )

    order_addons = config.normalize_addon_apps(
        order.get("apps_addon_apps"),
        product=order.get("product") or "locket",
        legacy_has_addon=bool(order.get("has_apps_addon") and not order.get("apps_addon_apps")),
    )
    pkg_display_name = str(order.get("standalone_app_name") or pv.get("name") or "Locket Gold VIP").strip()
    pkg_display_emoji = "🔥" if order.get("is_all_in_one") else pv.get("emoji", "💛")
    apps_addon_line = (
        f"✨ <b>App VIP tự động bật:</b> <b>{escape(config.format_addon_apps_label(order_addons) or 'App VIP')}</b>\n"
        if order_addons else ""
    )
    return (
        f"🎉 <b>ĐƠN HÀNG ĐÃ ĐƯỢC KÍCH HOẠT THÀNH CÔNG!</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📦 <b>Gói:</b> {pkg_display_emoji} {escape(pkg_display_name)} — {escape(str(plnv.get('label') or order.get('plan_label') or ''))}\n"
        f"{apps_addon_line}"
        f"👤 <b>Tài khoản:</b> <b>{escape(str(order.get('display_name') or ''))}</b>\n"
        f"🆔 <b>UID:</b> <code>{escape(str(order.get('uid') or ''))}</code>\n"
        f"💰 <b>Đã thanh toán:</b> <b>{utils.fmt_price(order['price'])}</b>\n"
        f"🧾 <b>Mã đơn hàng:</b> <code>{order['order_id']}</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"{step4}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"✨ <i>Cảm ơn bạn đã tin tưởng và đồng hành cùng shop!</i>"
    )


async def cb_buy(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Fallback nếu dùng nút mua trực tiếp."""
    query = update.callback_query
    await query.answer()
    order_id = query.data.split(":")[1]
    order = db.get_order(order_id)
    if not order:
        await query.edit_message_caption("❌ Không tìm thấy đơn hàng.")
        return
    await query.answer("Vui lòng chuyển khoản và bấm 'Tôi đã chuyển khoản' để Admin duyệt!", show_alert=True)


# ═══════════════════════════════════════════════════════════════════════════════
#  HUỶ ĐƠN HÀNG
# ═══════════════════════════════════════════════════════════════════════════════

async def cb_cancel(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    order_id = query.data.split(":")[1]
    order = db.get_order(order_id)
    if not order or order.get("user_id") != query.from_user.id:
        await query.answer("Không tìm thấy đơn hàng của bạn.", show_alert=True)
        return
    if not db.update_order(order_id, expected_statuses=("pending", "waiting_payment"), status="cancelled"):
        await query.answer("Đơn đã chuyển trạng thái. Hãy mở Đơn hàng của tôi để kiểm tra.", show_alert=True)
        return
    await query.answer()
    memo_code = utils.format_bank_memo(order_id) or order_id
    cancel_text = (
        f"❌ <b>ĐÃ HUỶ ĐƠN HÀNG</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"Đơn hàng <code>{escape(memo_code)}</code> đã được huỷ bỏ theo yêu cầu của bạn.\n\n"
        f"Bạn có thể chọn gói dịch vụ khác bất kỳ lúc nào:"
    )
    try:
        await query.message.delete()
        await query.message.reply_text(
            cancel_text,
            parse_mode=ParseMode.HTML,
            reply_markup=orders_kb()
        )
    except Exception:
        try:
            await query.edit_message_caption(
                cancel_text,
                parse_mode=ParseMode.HTML,
                reply_markup=orders_kb()
            )
        except Exception:
            await query.edit_message_text(
                cancel_text,
                parse_mode=ParseMode.HTML,
                reply_markup=orders_kb()
            )


# ═══════════════════════════════════════════════════════════════════════════════
#  ĐƠN HÀNG CỦA TÔI
# ═══════════════════════════════════════════════════════════════════════════════

def render_customer_orders(user_id: int):
    orders = sorted(db.get_user_orders(user_id), key=lambda o: o.get("created_at") or "", reverse=True)[:10]
    if not orders:
        return "Bạn chưa có đơn hàng nào.", orders_kb()

    lines = ["📦 <b>ĐƠN HÀNG CỦA TÔI</b>"]
    rows = []
    for order in orders:
        order_id = order["order_id"]
        product = PRODUCTS.get(order.get("product"), {})
        name = order.get("standalone_app_name") or product.get("name", "Studio" if order.get("product") == "studio_caption" else "Dịch vụ")
        memo_code = utils.format_bank_memo(order_id) or order_id
        lines.append(
            f"<b>{escape(memo_code)}</b> · {escape(name)} · {utils.fmt_price(order.get('price', 0))}\n"
            f"{customer_order_status(order)}"
        )
        rows.append([InlineKeyboardButton(f"Xem đơn {order_id}", callback_data=f"order_details:{order_id}")])
    has_done = any(o.get("status") == "done" for o in orders)
    has_spotify = any("spotify" in o.get("product", "") for o in orders)
    rows.extend(orders_kb(has_done_order=has_done, has_spotify=has_spotify).inline_keyboard)
    return "\n\n".join(lines), InlineKeyboardMarkup(rows)


def customer_order_status(order: dict) -> str:
    from order_service import payment_deadline
    import time

    status = order.get("status")
    if status in ("pending", "waiting_payment"):
        deadline = payment_deadline(order)
        if deadline is not None and time.time() >= deadline:
            return "Hết hạn chuyển khoản"
    if status == "cancelled" and order.get("cancel_reason"):
        return "Hết hạn chuyển khoản"
    return {
        "done": "Hoàn tất", "pending_approval": "Đang kiểm tra giao dịch",
        "paid_review": "Đã nhận tiền · đang đối soát", "cancelled": "Đã hủy",
        "rejected": "Đã từ chối", "failed": "Cần hỗ trợ",
    }.get(status, "Chờ chuyển khoản")


async def show_order_details(message, order: dict):
    order_id = order["order_id"]
    status_text = customer_order_status(order)
    memo = utils.format_bank_memo(order_id)
    text = (
        f"<b>{escape(memo)}</b>\n{status_text}\n"
        f"Số tiền: <b>{utils.fmt_price(order.get('price', 0))}</b>"
    )
    if status_text == "Chờ chuyển khoản":
        text += (
            f"\nNgân hàng: {escape(str(getattr(config, 'BANK_NAME', 'ACB') or 'ACB'))}"
            f"\nSố tài khoản: <code>{escape(str(config.ACCOUNT_NO))}</code>"
            f"\nChủ tài khoản: {escape(str(config.ACCOUNT_NAME))}"
            f"\nNội dung: <code>{escape(memo)}</code>"
        )
        can_addon_od = (
            order.get("product") in ("locket", "combo", "locket_spotify")
            and not config.is_test_trial_plan(order.get("plan") or "")
        )
        markup = payment_kb(
            order_id,
            applied_coupon=order.get("discount_code"),
            show_apps_addon=can_addon_od,
            has_apps_addon=bool(order.get("has_apps_addon")),
            addon_apps=order.get("apps_addon_apps"),
            product_key=order.get("product") or "locket",
        )
        try:
            await message.reply_photo(
                utils.generate_vietqr_png(order["price"], memo), caption=text,
                parse_mode=ParseMode.HTML, reply_markup=markup,
            )
            return
        except Exception:
            logger.warning("Could not send payment QR for %s", order_id)
    else:
        text += "\nNếu cần hỗ trợ, gửi kèm mã đơn ở trên."
        rows = [[InlineKeyboardButton("Liên hệ hỗ trợ", callback_data="support")]]
        if order.get("status") in ("cancelled", "pending", "waiting_payment", "pending_approval"):
            rows.insert(0, [InlineKeyboardButton("Kiểm tra giao dịch", callback_data=f"paid:{order_id}")])
        rows.append([InlineKeyboardButton("Đơn hàng của tôi", callback_data="my_orders")])
        markup = InlineKeyboardMarkup(rows)
    await message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)


async def cb_order_details(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    order = db.get_order(query.data.split(":", 1)[1])
    if not order or order.get("user_id") != query.from_user.id:
        await query.answer("Không tìm thấy đơn hàng của bạn.", show_alert=True)
        return
    await query.answer()
    await show_order_details(query.message, order)


async def myorders_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    text, markup = render_customer_orders(update.effective_user.id)
    await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)


async def cb_my_orders(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    text, markup = render_customer_orders(query.from_user.id)
    if query.message.text is None:
        await query.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)
    else:
        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)


async def support_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    support_text = (
        "💬 <b>TRUNG TÂM HỖ TRỢ KHÁCH HÀNG 24/7</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "Đội ngũ kỹ thuật luôn sẵn sàng hỗ trợ bạn kích hoạt và giải quyết mọi thắc mắc:\n\n"
        "👤 <b>Admin hỗ trợ:</b> Như Quỳnh\n"
        "📞 <b>Hotline / Zalo:</b> <code>0345.222.802</code>\n"
        "✈️ <b>Telegram cá nhân:</b> <a href=\"https://t.me/nguyennhuquynh28\">@nguyennhuquynh28 (Click để chat)</a>\n"
        "⏰ <b>Thời gian làm việc:</b> 08:00 - 24:00 (Hàng ngày)\n"
        "🛡 <b>Chính sách cam kết:</b> Bảo hành 1-1 trọn đời gói mua\n\n"
        "💡 <i>Gửi kèm Mã đơn hàng hoặc ảnh chụp màn hình để được xử lý nhanh nhất!</i>"
    )
    await update.message.reply_text(
        support_text,
        parse_mode=ParseMode.HTML,
        reply_markup=support_kb()
    )


async def cb_support(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    support_text = (
        "💬 <b>TRUNG TÂM HỖ TRỢ KHÁCH HÀNG 24/7</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "Đội ngũ kỹ thuật luôn sẵn sàng hỗ trợ bạn kích hoạt và giải quyết mọi thắc mắc:\n\n"
        "👤 <b>Admin hỗ trợ:</b> Như Quỳnh\n"
        "📞 <b>Hotline / Zalo:</b> <code>0345.222.802</code>\n"
        "✈️ <b>Telegram cá nhân:</b> <a href=\"https://t.me/nguyennhuquynh28\">@nguyennhuquynh28 (Click để chat)</a>\n"
        "⏰ <b>Thời gian làm việc:</b> 08:00 - 24:00 (Hàng ngày)\n"
        "🛡 <b>Chính sách cam kết:</b> Bảo hành 1-1 trọn đời gói mua\n\n"
        "💡 <i>Gửi kèm Mã đơn hàng hoặc ảnh chụp màn hình để được xử lý nhanh nhất!</i>"
    )
    try:
        await query.edit_message_text(
            support_text,
            parse_mode=ParseMode.HTML,
            reply_markup=support_kb()
        )
    except Exception:
        await query.message.reply_text(
            support_text,
            parse_mode=ParseMode.HTML,
            reply_markup=support_kb()
        )


async def zalo_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Lệnh /zalo – Nhóm Hỗ Trợ & Giao Lưu Zalo."""
    from keyboards import zalo_group_kb
    qr_filename = getattr(config, "ZALO_GROUP_QR", "zalo_group_qr.png")
    qr_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), qr_filename)
    if not os.path.exists(qr_path):
        qr_path = os.path.join(os.getcwd(), qr_filename)

    caption = (
        "👥 <b>NHÓM HỖ TRỢ & GIAO LƯU ZALO — ALOPREMIUM</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "Tham gia cộng đồng Zalo chính thức của shop để:\n"
        "• ⚡ Cập nhật chứng chỉ DNS & thông báo iOS mới nhất\n"
        "• 🛡 Được hỗ trợ kích hoạt, bảo hành 1-1 trực tiếp 24/7\n"
        "• 🎁 Nhận mã giảm giá độc quyền & GiveAway hàng tuần\n"
        "• 💬 Giao lưu và chia sẻ mẹo sử dụng Locket Gold, Spotify Premium\n\n"
        "📲 <b>Cách tham gia:</b>\n"
        "1️⃣ Mở ứng dụng <b>Zalo</b> trên điện thoại\n"
        "2️⃣ Bấm vào biểu tượng <b>Quét mã QR</b> góc trên màn hình\n"
        "3️⃣ Quét mã QR đính kèm hoặc bấm nút <b>Tham Gia Nhóm Ngay</b> bên dưới!"
    )

    if os.path.exists(qr_path):
        with open(qr_path, "rb") as photo:
            await update.message.reply_photo(
                photo=photo,
                caption=caption,
                parse_mode=ParseMode.HTML,
                reply_markup=zalo_group_kb()
            )
    else:
        await update.message.reply_text(
            caption,
            parse_mode=ParseMode.HTML,
            reply_markup=zalo_group_kb()
        )


async def cb_zalo_group(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Callback hiển thị Nhóm Hỗ Trợ & Share Zalo."""
    query = update.callback_query
    await query.answer()
    from keyboards import zalo_group_kb

    qr_filename = getattr(config, "ZALO_GROUP_QR", "zalo_group_qr.png")
    qr_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), qr_filename)
    if not os.path.exists(qr_path):
        qr_path = os.path.join(os.getcwd(), qr_filename)

    caption = (
        "👥 <b>NHÓM HỖ TRỢ & GIAO LƯU ZALO — ALOPREMIUM</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "Tham gia cộng đồng Zalo chính thức của shop để:\n"
        "• ⚡ Cập nhật chứng chỉ DNS & thông báo iOS mới nhất\n"
        "• 🛡 Được hỗ trợ kích hoạt, bảo hành 1-1 trực tiếp 24/7\n"
        "• 🎁 Nhận mã giảm giá độc quyền & GiveAway hàng tuần\n"
        "• 💬 Giao lưu và chia sẻ mẹo sử dụng Locket Gold, Spotify Premium\n\n"
        "📲 <b>Cách tham gia:</b>\n"
        "1️⃣ Mở ứng dụng <b>Zalo</b> trên điện thoại\n"
        "2️⃣ Bấm vào biểu tượng <b>Quét mã QR</b> góc trên màn hình\n"
        "3️⃣ Quét mã QR đính kèm hoặc bấm nút <b>Tham Gia Nhóm Ngay</b> bên dưới!"
    )

    if os.path.exists(qr_path):
        with open(qr_path, "rb") as photo:
            await query.message.reply_photo(
                photo=photo,
                caption=caption,
                parse_mode=ParseMode.HTML,
                reply_markup=zalo_group_kb()
            )
    else:
        try:
            await query.edit_message_text(
                caption,
                parse_mode=ParseMode.HTML,
                reply_markup=zalo_group_kb()
            )
        except Exception:
            await query.message.reply_text(
                caption,
                parse_mode=ParseMode.HTML,
                reply_markup=zalo_group_kb()
            )


# ═══════════════════════════════════════════════════════════════════════════════
#  ĐIỀU HƯỚNG QUAY LẠI & VỀ TRANG CHỦ
# ═══════════════════════════════════════════════════════════════════════════════

async def cb_back_products(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Quay lại danh sách sản phẩm."""
    query = update.callback_query
    await query.answer()
    ctx.user_data.clear()
    text = utils.build_product_menu_text()
    try:
        await query.edit_message_text(
            text, parse_mode=ParseMode.HTML,
            reply_markup=main_menu_kb()
        )
    except Exception:
        try:
            await query.message.delete()
            await query.message.reply_text(
                text, parse_mode=ParseMode.HTML,
                reply_markup=main_menu_kb()
            )
        except Exception:
            pass
    return ConversationHandler.END


async def cb_back_main(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Về menu trang chủ từ bất kỳ đâu."""
    query = update.callback_query
    await query.answer()
    ctx.user_data.clear()
    text = (
        "🏠 <b>TRANG CHỦ ALOPREMIUM.SHOP</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "Vui lòng chọn dịch vụ bạn quan tâm bên dưới:"
    )
    try:
        # Nếu đang ở tin nhắn có ảnh QR, xóa ảnh đi và gửi menu text mới
        await query.message.delete()
        await query.message.reply_text(
            text, parse_mode=ParseMode.HTML,
            reply_markup=main_menu_kb()
        )
    except Exception:
        try:
            await query.edit_message_text(
                text, parse_mode=ParseMode.HTML,
                reply_markup=main_menu_kb()
            )
        except Exception:
            await query.message.reply_text(
                text, parse_mode=ParseMode.HTML,
                reply_markup=main_menu_kb()
            )
    return ConversationHandler.END


async def cancel_conv(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Xử lý lệnh /cancel hoặc huỷ thao tác."""
    ctx.user_data.clear()
    await update.message.reply_text(
        "↩️ <b>Đã huỷ thao tác hiện tại thành công.</b>\nĐưa bạn quay về menu chính:",
        parse_mode=ParseMode.HTML,
        reply_markup=main_menu_kb()
    )
    return ConversationHandler.END



# ── /resetspotify: Khách tự giải phóng phiên thiết bị Spotify ─────────────────

async def check_account_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Lệnh /check <username_locket hoặc link_spotify> — Tra cứu gói VIP, hạn dùng & phiên IP Spotify."""
    user = update.effective_user
    db.upsert_user(user.id, user.username, user.first_name, user.last_name)
    if not ctx.args:
        await update.message.reply_text(
            "🔍 <b>KIỂM TRA TRẠNG THÁI GÓI VIP & PHIÊN SPOTIFY</b>\n\n"
            "Gửi kèm <b>Username Locket</b> hoặc <b>Link/UID Spotify</b> theo cú pháp:\n"
            "• <code>/check conlaigii</code>\n"
            "• <code>/check https://open.spotify.com/user/...</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    args = list(ctx.args)
    explicit_svc = None
    if len(args) >= 2 and args[0].lower() in ("locket", "spotify"):
        explicit_svc = args[0].lower()
        raw_target = " ".join(args[1:]).strip()
    else:
        raw_target = " ".join(args).strip()

    is_spotify = (
        explicit_svc == "spotify"
        or ("spotify.com" in raw_target.lower())
        or raw_target.lower().startswith("spotify:user:")
    )

    msg = await update.message.reply_text("⏳ Đang kiểm tra tài khoản trên máy chủ...", parse_mode=ParseMode.HTML)
    try:
        # Cho phép tra nhanh theo Mã đơn hàng (/check ALO123)
        ext_oid = utils.extract_order_id(raw_target)
        if ext_oid and ext_oid in db.get_orders():
            od = db.get_order(ext_oid)
            pv_od = PRODUCTS.get(od.get("product"), {})
            pkg_od = od.get("standalone_app_name") or pv_od.get("name") or od.get("product") or "Dịch vụ VIP"
            st_lbl = customer_order_status(od)
            web_u = getattr(config, "WEBSITE_URL", "https://alopremium.shop").rstrip("/")
            dl_link = f"{web_u}/api/download_profile?order_id={ext_oid}" if od.get("status") == "done" else None
            kb_od = InlineKeyboardMarkup([[InlineKeyboardButton("🌐 Tải DNS Profile", url=dl_link)]]) if dl_link else None
            await msg.edit_text(
                f"🧾 <b>TRA CỨU ĐƠN HÀNG #{escape(ext_oid)}</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"📦 <b>Gói:</b> <b>{escape(str(pkg_od))}</b> ({escape(str(od.get('plan_label') or od.get('plan') or ''))})\n"
                f"👤 <b>Tài khoản:</b> <code>@{escape(str(od.get('display_name') or od.get('account_target') or od.get('uid') or ''))}</code>\n"
                f"💰 <b>Số tiền:</b> <b>{utils.fmt_price(od.get('price', 0))}</b>\n"
                f"⚡ <b>Trạng thái:</b> <b>{escape(st_lbl)}</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━",
                parse_mode=ParseMode.HTML,
                reply_markup=kb_od,
            )
            return
        if is_spotify:
            sp_uid = utils.extract_spotify_uid(raw_target) or raw_target
            sp_res = await asyncio.to_thread(api.spotify_check, raw_target, True)
            sp = api.parse_spotify_check_data(sp_res)
            uid = sp["uid"] or sp_uid
            uid_info = {}
            try:
                uid_info = api.parse_uid_check_data(await asyncio.to_thread(api.check_uid_details, uid, "spotify"))
            except Exception:
                uid_info = {}

            pkg_name = uid_info.get("package_name") or ("Spotify Premium VIP" if sp["active"] else "Chưa kích hoạt")
            exp_txt = _format_exp_vn(sp.get("expires_at") or uid_info.get("expires_at")) or "---"
            status_lbl = "✅ ĐANG HOẠT ĐỘNG" if sp["active"] else "❌ CHƯA KÍCH HOẠT"
            bound_lbl = f"🔒 Đang khóa IP ({sp['device_sig'] or 'Thiết bị iOS'})" if sp["is_bound"] else "🟢 Chưa khóa IP (Sẵn sàng)"
            mine_lbl = "AloPremiumShop" if sp["is_mine"] else ("Hệ thống/CTV khác" if sp["active"] and sp["is_mine"] is False else "---")

            await msg.edit_text(
                f"🎵 <b>KIỂM TRA TÀI KHOẢN SPOTIFY</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"👤 <b>Tên hiển thị:</b> <b>{escape(sp['username'] or uid)}</b>\n"
                f"🆔 <b>UID:</b> <code>{escape(uid)}</code>\n"
                f"⚡ <b>Trạng thái:</b> {status_lbl}\n"
                f"📦 <b>Gói cước:</b> <b>{escape(pkg_name)}</b>\n"
                f"📅 <b>Hạn dùng:</b> <code>{escape(exp_txt)}</code>\n"
                f"🛡 <b>Nguồn quản lý:</b> <i>{mine_lbl}</i>\n"
                f"📶 <b>Phiên IP:</b> {bound_lbl}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"💡 <i>Nếu đổi mạng/đổi máy mới bị văng nhạc: dừng máy cũ 20–25s sẽ tự chuyển, hoặc bấm <code>/resetspotify {escape(uid)}</code> để giải phóng ngay.</i>",
                parse_mode=ParseMode.HTML,
            )
            return

        cleaned_lk = utils.clean_input(raw_target)
        res_lk = await asyncio.to_thread(api.locket_resolve, cleaned_lk)
        dt_lk = res_lk.get("data") if isinstance(res_lk.get("data"), dict) else res_lk
        locket_username = dt_lk.get("username") or cleaned_lk
        locket_uid = str(dt_lk.get("uid") or dt_lk.get("id") or locket_username).strip()

        uid_info = {}
        try:
            uid_info = api.parse_uid_check_data(await asyncio.to_thread(api.check_uid_details, locket_username, "locket", True))
        except Exception:
            uid_info = {}

        is_active = bool(uid_info.get("active"))
        pkg_name = uid_info.get("package_name") or ("Locket Gold VIP" if is_active else "Chưa kích hoạt")
        exp_txt = _format_exp_vn(uid_info.get("expires_at")) or "---"
        status_lbl = "✅ ĐANG KÍCH HOẠT GOLD" if is_active else "❌ CHƯA KÍCH HOẠT"
        mine_lbl = "AloPremiumShop" if uid_info.get("is_mine") else ("Hệ thống/CTV khác" if is_active and uid_info.get("is_mine") is False else "---")

        web_u = getattr(config, "WEBSITE_URL", "https://alopremium.shop").rstrip("/")
        if is_active:
            from urllib.parse import quote
            studio_deep_link = f"{web_u}/?u={quote(locket_username)}#section_features"
            lk_kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("🎨 Mở Studio Đổi Khung, Caption & 28 LUT", url=studio_deep_link)],
                [InlineKeyboardButton("🔄 Lấy lại DNS (Đổi máy)", url=f"{web_u}/#reset")],
                [
                    InlineKeyboardButton("🛠 Chưa lên Gold?", callback_data="troubleshoot"),
                    InlineKeyboardButton("📖 Hướng dẫn", callback_data="show_guide"),
                ],
            ])
        else:
            lk_kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("👑 Mua Locket Gold", callback_data="product:locket")],
                [InlineKeyboardButton("🏠 Menu Chính", callback_data="back_main")],
            ])

        await msg.edit_text(
            f"💛 <b>KIỂM TRA TÀI KHOẢN LOCKET</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 <b>Username:</b> <code>@{escape(locket_username)}</code>\n"
            f"🆔 <b>UID:</b> <code>{escape(locket_uid)}</code>\n"
            f"⚡ <b>Trạng thái:</b> {status_lbl}\n"
            f"📦 <b>Gói cước:</b> <b>{escape(pkg_name)}</b>\n"
            f"📅 <b>Hạn dùng:</b> <code>{escape(exp_txt)}</code>\n"
            f"🛡 <b>Nguồn quản lý:</b> <i>{mine_lbl}</i>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━",
            parse_mode=ParseMode.HTML,
            reply_markup=lk_kb,
        )
    except Exception as e:
        await msg.edit_text(
            f"❌ <b>Không thể tra cứu tài khoản!</b>\nChi tiết: <code>{escape(str(e))}</code>",
            parse_mode=ParseMode.HTML,
        )


def _has_paid_spotify_access(sp_uid: str, raw_target: str = "") -> bool:
    sp_l = (sp_uid or "").lower().strip().lstrip("@")
    raw_l = (raw_target or "").lower().strip().lstrip("@")
    for od in db.get_orders().values():
        if od.get("status") != "done":
            continue
        od_has_sp = (
            od.get("product") in ("spotify", "combo", "locket_spotify", "locket_ai")
            or str(od.get("standalone_app") or "").strip().lower() == "spotify"
            or "spotify" in [str(x).strip().lower() for x in (od.get("apps_addon_apps") or [])]
            or "spotify" in [str(x).strip().lower() for x in (od.get("all_in_one_apps") or [])]
        )
        if od_has_sp:
            cands = {
                str(od.get("uid", "")).lower().strip().lstrip("@"),
                str(od.get("spotify_uid", "")).lower().strip().lstrip("@"),
                str(od.get("identifier", "")).lower().strip().lstrip("@"),
                str(od.get("account_target", "")).lower().strip().lstrip("@"),
                str(od.get("locket_username", "")).lower().strip().lstrip("@"),
                str(od.get("display_name", "")).lower().strip().lstrip("@"),
            }
            cands.discard("")
            if (sp_l and sp_l in cands) or (raw_l and raw_l in cands):
                return True
    try:
        chk = api.parse_uid_check_data(api.check_uid_details(sp_uid, "spotify"))
        if chk.get("active") and chk.get("is_mine") is True:
            return True
    except Exception:
        pass
    return False


async def resetspotify_user_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Khách hàng tự reset thiết bị Spotify khi đổi điện thoại / cài lại app (POST /api/spotify/reset)."""
    if not db.is_feature_enabled("reset_device"):
        await update.message.reply_text(
            "🚫 <b>Tính năng Reset thiết bị hiện đang tạm bảo trì bởi Admin.</b>\n"
            "Vui lòng thử lại sau hoặc nhắn /support nếu cần hỗ trợ.",
            parse_mode=ParseMode.HTML,
        )
        return
    if not ctx.args:
        await update.message.reply_text(
            "🔄 <b>TỰ ĐỘNG RESET THIẾT BỊ SPOTIFY</b>\n\n"
            "Nếu bạn đổi điện thoại hoặc cài lại app Spotify, hãy gửi kèm Link hoặc UID Spotify theo cú pháp:\n"
            "👉 <code>/resetspotify &lt;link_hoặc_uid_spotify&gt;</code>\n\n"
            "💡 <i>Lưu ý: Hệ thống cũng tự động chuyển thiết bị sau 20–25 giây dừng phát ở máy cũ.</i>\n"
            "<i>Ví dụ:</i> <code>/resetspotify 31t3tcqtl7dugzvuubw2ydhqy6km</code>",
            parse_mode=ParseMode.HTML
        )
        return

    raw_target = ctx.args[0].strip()
    msg = await update.message.reply_text("⏳ Đang kiểm tra phiên & giải phóng thiết bị Spotify...", parse_mode=ParseMode.HTML)
    try:
        uid = utils.extract_spotify_uid(raw_target) or raw_target
        if not await asyncio.to_thread(_has_paid_spotify_access, uid, raw_target):
            await msg.edit_text(
                "❌ <b>Không thể Reset!</b>\n"
                "Tài khoản Spotify này chưa từng mua gói tại AloPremiumShop hoặc chưa kích hoạt.\n"
                "💡 Nếu cần hỗ trợ kiểm tra đơn hàng, vui lòng bấm /support.",
                parse_mode=ParseMode.HTML,
            )
            return

        sp_info = {}
        try:
            sp_res = await asyncio.to_thread(api.spotify_check, raw_target, True)
            sp_info = api.parse_spotify_check_data(sp_res)
            if sp_info.get("uid"):
                uid = sp_info["uid"]
        except Exception:
            sp_info = {}

        if sp_info and sp_info.get("is_bound") is False:
            await msg.edit_text(
                f"🟢 <b>TÀI KHOẢN HIỆN KHÔNG BỊ KHÓA IP!</b>\n\n"
                f"🆔 <b>UID:</b> <code>{escape(uid)}</code>\n"
                f"📶 <b>Trạng thái:</b> Chưa kết nối IP thiết bị nào.\n\n"
                f"👉 Bạn có thể mở app Spotify trên thiết bị mới và nghe nhạc bình thường ngay!",
                parse_mode=ParseMode.HTML,
            )
            return

        res = await asyncio.to_thread(api.spotify_reset, uid)
        resp_msg = res.get("message", "Đã giải phóng phiên thiết bị thành công!")
        dev_note = f"\n📱 <b>Đã gỡ khóa khỏi:</b> <code>{escape(sp_info['device_sig'])}</code>" if sp_info.get("device_sig") else ""
        await msg.edit_text(
            f"✅ <b>ĐÃ RESET THIẾT BỊ SPOTIFY THÀNH CÔNG!</b>\n\n"
            f"🆔 <b>UID:</b> <code>{escape(uid)}</code>{dev_note}\n"
            f"💬 <b>Kết quả:</b> {escape(str(resp_msg))}\n\n"
            f"👉 Bây giờ bạn có thể mở ứng dụng Spotify trên thiết bị mới để kết nối nghe nhạc bình thường!",
            parse_mode=ParseMode.HTML
        )
    except Exception as e:
        await msg.edit_text(
            f"❌ <b>Reset thiết bị thất bại!</b>\n"
            f"Chi tiết: <code>{escape(str(e))}</code>\n\n"
            f"💡 <i>Vui lòng kiểm tra lại UID hoặc liên hệ hỗ trợ /support để được giúp đỡ.</i>",
            parse_mode=ParseMode.HTML
        )


# ── HƯỚNG DẪN CÀI ĐẶT TRỰC QUAN (SAFARI 3 BƯỚC) ──────────────────────────────

GUIDE_TEXT = """
📲 <b>HƯỚNG DẪN CÀI ĐẶT CẤU HÌNH TRÊN IPHONE (iOS)</b>
━━━━━━━━━━━━━━━━━━━━━━━━━

🔹 <b>BƯỚC 1: Tải hồ sơ qua trình duyệt Safari</b>
• Nhấn nút <b>Copy Link DNS</b> hoặc link tải mà bot gửi.
• Mở trình duyệt <b>Safari</b> trên iPhone, dán link vào thanh địa chỉ rồi bấm <b>Đi (Go)</b>.
• Khi Safari hỏi: <i>"Trang web này đang cố tải về một hồ sơ cấu hình. Bạn có muốn cho phép không?"</i> → Bấm chọn <b>Cho phép (Allow)</b>.
• Khi hiện thông báo <i>"Đã tải về hồ sơ"</i> → Bấm <b>Đóng</b>.
<i>(Hồ sơ đã tự động nạp vào mục Cài đặt của iPhone, bạn KHÔNG CẦN tìm trong ứng dụng Tệp!)</i>

🔹 <b>BƯỚC 2: Cài đặt hồ sơ vào hệ thống</b>
• Mở ứng dụng <b>Cài đặt (Settings)</b> trên iPhone.
• Ở ngay dòng đầu tiên (dưới tên iCloud của bạn), nhấn vào <b>Đã tải về hồ sơ (Profile Downloaded)</b> (tên hồ sơ: <b>AloPremiumShop</b>).
• Nhấn <b>Cài đặt (Install)</b> ở góc trên bên phải → Nhập mật mã mở khóa màn hình iPhone → Tiếp tục nhấn <b>Cài đặt</b> xác nhận.

🔹 <b>BƯỚC 3: Bật tin cậy chứng chỉ LocketGold</b>
• Vào <b>Cài đặt (Settings)</b> → <b>Cài đặt chung (General)</b> → <b>Giới thiệu (About)</b>.
• Kéo xuống dưới cùng, chọn <b>Cài đặt tin cậy chứng nhận (Certificate Trust Settings)</b>.
• Tại mục <i>"Bật tin cậy hoàn toàn cho các chứng nhận gốc"</i>, tìm dòng <b>LocketGold</b> và <b>BẬT XANH CÔNG TẮC (ON)</b>.
• Chọn <b>Tiếp tục (Continue)</b> để xác nhận.

🎉 <b>Hoàn tất!</b> Mở Locket hoặc Spotify lên để tận hưởng trọn vẹn các tính năng VIP!

⚠️ <b>Lưu ý nếu chưa lên full tính năng:</b> Hãy <b>xóa Locket đi tải lại</b> từ App Store, đồng thời vào <i>Cài đặt → Cài đặt chung → Quản lý VPN &amp; Thiết bị</i> để <b>xóa toàn bộ DNS của bên khác</b>, chỉ để lại duy nhất DNS của shop nhé!
⛔ <b>Lưu ý:</b> Máy dính <b>MDM</b> thì sẽ <b>không cài được</b> hồ sơ DNS.
"""

async def guide_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Lệnh /guide – Xem hướng dẫn cài đặt iOS trực quan."""
    from keyboards import back_main_kb
    await update.message.reply_text(GUIDE_TEXT, parse_mode=ParseMode.HTML, reply_markup=back_main_kb())


async def cb_free_locket(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Xử lý nút Gói DNS Free theo trạng thái Admin cấu hình (Mở / Tạm đóng)."""
    query = update.callback_query
    await query.answer()
    web_url = getattr(config, "WEBSITE_URL", "https://alopremium.shop").rstrip("/")

    if db.is_free_tier_enabled():
        guide_url = f"{web_url}/huong-dan"
        free_config_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "Free.mobileconfig")
        caption = (
            "🎁 <b>HỒ SƠ CẤU HÌNH DNS LOCKET GOLD MIỄN PHÍ (0đ)</b>\n\n"
            "✨ <b>Đặc quyền bản thử nghiệm FREE:</b>\n"
            "• Quay video 30s dài nhất\n"
            "• Xem ai xem lén ảnh của bạn\n"
            "• Đăng ảnh &amp; video từ thư viện\n"
            "• Caption dài hơn, không quảng cáo\n"
            "• Cài đặt DNS iOS hoàn toàn miễn phí\n\n"
            f"📖 <b>Xem hướng dẫn 15 bước cài đặt chi tiết tại:</b>\n"
            f"👉 <a href='{guide_url}'>{guide_url}</a>\n\n"
            "<i>File cấu hình .mobileconfig được đính kèm ngay bên dưới. Chúc bạn trải nghiệm vui vẻ!</i>"
        )
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("📖 Xem Hướng Dẫn 15 Bước (Web)", url=guide_url)],
            [InlineKeyboardButton("⚡ Nâng Cấp Locket VIP 1 Năm / Vĩnh Viễn", callback_data="product:locket_spotify")],
            [InlineKeyboardButton("🏠 Menu Chính", callback_data="back_main")]
        ])
        if os.path.exists(free_config_path):
            with open(free_config_path, "rb") as f:
                await ctx.bot.send_document(
                    chat_id=update.effective_user.id,
                    document=f,
                    filename="Free.mobileconfig",
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                    reply_markup=kb
                )
        else:
            await query.message.reply_text(
                caption + f"\n\n🔗 Tải trực tiếp qua trình duyệt: {web_url}/Free.mobileconfig",
                parse_mode=ParseMode.HTML,
                reply_markup=kb
            )
        return

    caption = (
        "🚫 <b>THÔNG BÁO: GÓI LOCKET GOLD FREE ĐÃ TẠM ĐÓNG</b>\n\n"
        "⚠️ Do hệ thống nâng cấp máy chủ DNS và đảm bảo quyền lợi dịch vụ, gói dùng thử miễn phí <b>Locket Gold Free 0đ</b> hiện đã tạm ngưng phát hành.\n\n"
        "👑 <b>GIẢI PHÁP TỐT HƠN DÀNH CHO BẠN:</b>\n"
        "Quý khách có thể lựa chọn các gói VIP bản quyền chính chủ, kích hoạt tự động chỉ 30 giây, không dính lỗi chứng chỉ và đầy đủ 100% đặc quyền cao cấp:\n"
        "• <b>Locket Gold VIP:</b> Chỉ từ <b>5.000đ</b>\n"
        "• <b>Spotify Premium:</b> Chỉ từ <b>5.000đ</b>\n"
        "• <b>Combo Duo VIP (Locket + Spotify):</b> Tiết kiệm tối đa\n"
        "• <b>VIP ALL-IN-ONE:</b> Bản quyền vĩnh viễn trọn đời\n\n"
        f"🌐 <i>Xem bảng giá và đặt mua ngay tại: <a href='{web_url}'>{web_url}</a></i>"
    )

    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("👑 Xem Bảng Giá Locket VIP (Từ 5K)", callback_data="product:locket")],
        [InlineKeyboardButton("👑 Xem Gói Combo Duo VIP", callback_data="product:locket_spotify")],
        [InlineKeyboardButton("🌐 Mở Website Mua Hàng", url=web_url)],
        [InlineKeyboardButton("🏠 Menu Chính", callback_data="back_main")]
    ])

    await query.message.reply_text(
        caption,
        parse_mode=ParseMode.HTML,
        reply_markup=kb
    )


async def cb_show_guide(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Callback bấm nút xem Hướng dẫn cài đặt iOS."""
    query = update.callback_query
    await query.answer()
    from keyboards import back_main_kb
    try:
        await query.message.reply_text(GUIDE_TEXT, parse_mode=ParseMode.HTML, reply_markup=back_main_kb())
    except Exception:
        await query.edit_message_text(GUIDE_TEXT, parse_mode=ParseMode.HTML, reply_markup=back_main_kb())


TROUBLESHOOT_TEXT = (
    "🛠 <b>CÀI RỒI MÀ CHƯA LÊN GOLD? LÀM LẦN LƯỢT:</b>\n"
    "━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
    "1️⃣ Kiểm tra đã bật tin cậy chứng nhận (<b>Cài đặt</b> → <b>Cài đặt chung</b> → <b>Giới thiệu</b> → <b>Cài đặt tin cậy chứng nhận</b>).\n"
    "2️⃣ Xóa toàn bộ DNS/hồ sơ của bên khác trong <b>Quản lý VPN &amp; Thiết bị</b>, chỉ giữ DNS của shop.\n"
    "3️⃣ Tắt các ứng dụng VPN khác (nếu có).\n"
    "4️⃣ Xóa app Locket đi tải lại từ App Store.\n"
    "5️⃣ Vẫn chưa được: gửi <code>/check username</code> để kiểm tra gói, hoặc bấm <b>Hỗ trợ</b>.\n\n"
    "⚠️ <i>Link cài DNS phải mở bằng Safari, không mở trong Telegram/Zalo/TikTok.</i>"
)


def _troubleshoot_kb() -> InlineKeyboardMarkup:
    web = getattr(config, "WEBSITE_URL", "https://alopremium.shop").rstrip("/")
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📖 Hướng dẫn có hình ảnh", url=f"{web}/huong-dan")],
        [InlineKeyboardButton("🔄 Lấy lại DNS (Đổi máy)", url=f"{web}/#reset")],
        [
            InlineKeyboardButton("💬 Hỗ trợ CSKH", callback_data="support"),
            InlineKeyboardButton("🏠 Menu Chính", callback_data="back_main"),
        ],
    ])


async def troubleshoot_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Lệnh /fix – Hướng dẫn xử lý khi cài xong nhưng chưa lên Locket Gold."""
    await update.message.reply_text(
        TROUBLESHOOT_TEXT,
        parse_mode=ParseMode.HTML,
        reply_markup=_troubleshoot_kb(),
    )


async def cb_troubleshoot(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Callback nút 'Cài rồi chưa lên Gold?'."""
    query = update.callback_query
    await query.answer()
    await query.message.reply_text(
        TROUBLESHOOT_TEXT,
        parse_mode=ParseMode.HTML,
        reply_markup=_troubleshoot_kb(),
    )


async def cb_quick_check(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Callback nút 'Kiểm tra Gold & DNS'."""
    query = update.callback_query
    await query.answer()
    web = getattr(config, "WEBSITE_URL", "https://alopremium.shop").rstrip("/")
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🌐 Tra cứu & lấy lại DNS trên Web", url=f"{web}/#lookup")],
        [InlineKeyboardButton("🏠 Menu Chính", callback_data="back_main")],
    ])
    await query.message.reply_text(
        "🔍 <b>KIỂM TRA TRẠNG THÁI GOLD &amp; DNS</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "Gửi lệnh: <code>/check username_locket</code> hoặc <code>/check link_spotify</code>\n\n"
        "<i>Ví dụ:</i> <code>/check conlaigii</code>",
        parse_mode=ParseMode.HTML,
        reply_markup=kb,
    )


async def cb_user_reset_spotify_menu(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Khách bấm nút Reset thiết bị Spotify trong menu đơn hàng (hỗ trợ cả đơn Spotify & Combo Duo)."""
    query = update.callback_query
    if not db.is_feature_enabled("reset_device"):
        await query.answer("🚫 Tính năng Reset thiết bị hiện đang tạm đóng.", show_alert=True)
        return
    await query.answer()
    user_id = query.from_user.id
    orders = db.get_user_orders(user_id)
    spot_orders = [
        o for o in orders
        if o.get("product") in ("spotify", "combo", "locket_spotify", "locket_ai")
        and o.get("status") == "done"
    ]

    if spot_orders:
        latest_spot = sorted(spot_orders, key=lambda x: x.get("created_at") or "", reverse=True)[0]
        raw_sp = str(latest_spot.get("spotify_uid") or "").strip()
        if not raw_sp:
            raw_uid = str(latest_spot.get("uid") or "").strip()
            raw_sp = raw_uid.split("|")[-1].strip() if "|" in raw_uid else raw_uid
        uid = utils.extract_spotify_uid(raw_sp) or raw_sp
        if uid:
            try:
                sp_info = {}
                try:
                    sp_info = api.parse_spotify_check_data(await asyncio.to_thread(api.spotify_check, uid, True))
                except Exception:
                    sp_info = {}
                if sp_info and sp_info.get("is_bound") is False:
                    await query.message.reply_text(
                        f"🟢 <b>TÀI KHOẢN SPOTIFY HIỆN KHÔNG BỊ KHÓA IP!</b>\n\n"
                        f"🆔 <b>UID:</b> <code>{escape(uid)}</code>\n"
                        f"👉 Bạn có thể mở app Spotify nghe nhạc bình thường trên thiết bị mới!",
                        parse_mode=ParseMode.HTML,
                        reply_markup=orders_kb(True, True),
                    )
                    return

                res = await asyncio.to_thread(api.spotify_reset, uid)
                resp_msg = res.get("message", "Đã giải phóng phiên thiết bị thành công!")
                dev_note = f"\n📱 <b>Đã gỡ khỏi:</b> <code>{escape(sp_info['device_sig'])}</code>" if sp_info.get("device_sig") else ""
                text = (
                    f"✅ <b>ĐÃ RESET THIẾT BỊ SPOTIFY THÀNH CÔNG!</b>\n\n"
                    f"🆔 <b>UID:</b> <code>{escape(uid)}</code>{dev_note}\n"
                    f"💬 <b>Kết quả:</b> {escape(str(resp_msg))}\n\n"
                    f"👉 Bây giờ bạn có thể mở ứng dụng Spotify trên thiết bị mới để kết nối nghe nhạc bình thường!"
                )
                await query.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=orders_kb(True, True))
                return
            except Exception as e:
                logger.warning(f"Auto reset spotify error: {e}")

    await query.message.reply_text(
        "🔄 <b>TỰ ĐỘNG RESET THIẾT BỊ SPOTIFY</b>\n\n"
        "Nếu bạn đổi điện thoại hoặc cài lại app, hãy dùng lệnh sau để reset:\n"
        "👉 <code>/resetspotify &lt;uid_hoặc_link_spotify&gt;</code>\n\n"
        "<i>Ví dụ:</i> <code>/resetspotify 31t3tcqtl7dugzvuubw2ydhqy6km</code>",
        parse_mode=ParseMode.HTML,
        reply_markup=orders_kb(True, True)
    )


# ═══════════════════════════════════════════════════════════════════════════════
#  QUẢN LÝ MÃ GIẢM GIÁ (COUPON) TRÊN BOT TELEGRAM
# ═══════════════════════════════════════════════════════════════════════════════

async def _apply_and_respond_coupon(update: Update, ctx: ContextTypes.DEFAULT_TYPE, order_id: str, code: str):
    if not db.is_feature_enabled("coupon"):
        await update.message.reply_text("🚫 Tính năng mã giảm giá hiện đang tạm đóng bởi Admin.")
        return
    order = db.get_order(order_id)
    if not order:
        await update.message.reply_text("❌ Không tìm thấy thông tin đơn hàng!")
        return
    if order.get("status") not in ("waiting_payment", "pending"):
        await update.message.reply_text("⚠️ Đơn hàng này không ở trạng thái chờ thanh toán.")
        return
    if order.get("discount_code"):
        await update.message.reply_text(
            f"⚠️ Đơn hàng #{order_id} đã áp dụng mã <code>{order['discount_code']}</code> trước đó rồi.",
            parse_mode=ParseMode.HTML
        )
        return

    pv = PRODUCTS.get(order["product"], {})
    plnv = pv.get("plans", {}).get(order["plan"], {})
    orig_price = order.get("original_price") or (int(plnv.get("price") or 0) + int(order.get("apps_addon_price") or 0)) or order.get("price", 0)

    chk = utils.check_and_apply_coupon(
        code,
        orig_price,
        product=order.get("product") or "",
        user_key=str(order.get("uid") or ""),
        addon_apps=order.get("apps_addon_apps"),
        standalone_app=order.get("standalone_app") or "",
        plan=order.get("plan") or "",
        is_all_in_one=bool(order.get("is_all_in_one")),
    )
    if not chk.get("ok"):
        await update.message.reply_text(
            f"❌ {chk.get('error', 'Mã giảm giá không hợp lệ hoặc đã hết hạn.')}\n"
            f"Vui lòng kiểm tra lại mã hoặc thử mã khác.",
            parse_mode=ParseMode.HTML
        )
        return

    final_price = chk["final_price"]
    discount_amount = chk["discount_amount"]
    applied_code = chk["code"]
    desc = chk.get("desc", "")

    db.update_order(
        order_id,
        price=final_price,
        discount_code=applied_code,
        discount_amount=discount_amount,
        original_price=orig_price
    )
    ctx.user_data.pop("waiting_coupon_order", None)

    transfer_memo = utils.format_bank_memo(order_id)
    qr_url = utils.generate_vietqr_png(final_price, transfer_memo)
    bank_id = getattr(config, "BANK_ID", "ACB") or "ACB"
    account_no = getattr(config, "ACCOUNT_NO", "")
    account_name = getattr(config, "ACCOUNT_NAME", "")
    display = order.get("display_name") or order.get("uid")

    caption = (
        f"🎉 <b>ÁP DỤNG MÃ GIẢM GIÁ THÀNH CÔNG!</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🔖 <b>Mã ưu đãi:</b> <code>{applied_code}</code>\n"
        f"🎁 <b>Chi tiết:</b> <i>{desc}</i>\n"
        f"💵 <b>Giá gốc:</b> <s>{utils.fmt_price(orig_price)}</s>\n"
        f"💰 <b>Tiết kiệm:</b> <b>-{utils.fmt_price(discount_amount)}</b>\n"
        f"🔥 <b>CẦN THANH TOÁN:</b> <b>{utils.fmt_price(final_price)}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📦 <b>Dịch vụ:</b> {pv.get('emoji', '💎')} {pv.get('name', '')} — {plnv.get('label', '')}\n"
        f"👤 <b>Tài khoản:</b> <b>{display}</b>\n"
        f"🏦 <b>Ngân hàng:</b> <b>{bank_id}</b>\n"
        f"🔢 <b>Số tài khoản:</b> <code>{account_no}</code>\n"
        f"👤 <b>Chủ tài khoản:</b> <b>{account_name}</b>\n"
        f"📝 <b>Nội dung CK:</b> <code>{transfer_memo}</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"👇 <i>Mã VietQR đã cập nhật lại đúng số tiền sau giảm. Vui lòng quét mã bên dưới để thanh toán:</i>"
    )

    try:
        can_addon_cp = (
            order.get("product") in ("locket", "combo", "locket_spotify")
            and not config.is_test_trial_plan(order.get("plan") or "")
        )
        inv_kb = payment_kb(
            order_id,
            applied_coupon=applied_code,
            show_apps_addon=can_addon_cp,
            has_apps_addon=bool(order.get("has_apps_addon")),
            addon_apps=order.get("apps_addon_apps"),
            product_key=order.get("product") or "locket",
        )
        await update.message.reply_photo(
            photo=qr_url,
            caption=caption,
            parse_mode=ParseMode.HTML,
            reply_markup=inv_kb
        )
    except Exception as e:
        logger.error(f"Error sending updated QR: {e}")
        await update.message.reply_text(
            caption,
            parse_mode=ParseMode.HTML,
            reply_markup=inv_kb
        )


async def cb_toggle_apps_addon(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Bật/Tắt từng App đi kèm (YouTube, Wink, Meitu, Spotify, Duolingo) ngay trên hóa đơn Telegram."""
    try:
        db.apply_custom_prices()
    except Exception:
        pass
    query = update.callback_query
    parts = query.data.split(":")
    order_id = parts[1] if len(parts) > 1 else ""
    target_app = parts[2].strip().lower() if len(parts) > 2 else ""

    order = db.get_order(order_id)
    if not order or order.get("user_id") != query.from_user.id:
        await query.answer("❌ Không tìm thấy đơn hàng của bạn.", show_alert=True)
        return
    if order.get("status") not in ("waiting_payment", "pending"):
        await query.answer("Đơn hàng này không còn ở trạng thái chờ thanh toán.", show_alert=True)
        return
    prod_key = order.get("product") or "locket"
    if prod_key not in ("locket", "combo", "locket_spotify"):
        await query.answer("Tùy chọn app đi kèm áp dụng cho gói Locket / Combo.", show_alert=True)
        return
    if config.is_test_trial_plan(order.get("plan") or ""):
        await query.answer("Gói Test 3 Ngày không hỗ trợ thêm app đi kèm.", show_alert=True)
        return

    current_addons = config.normalize_addon_apps(
        order.get("apps_addon_apps"),
        product=prod_key,
        legacy_has_addon=bool(order.get("has_apps_addon") and not order.get("apps_addon_apps")),
    )
    if target_app == "__all__":
        visible_all = [
            item["id"]
            for item in getattr(config, "APPS_ADDON_CATALOG", ())
            if not (prod_key in ("combo", "locket_spotify") and item["id"] == "spotify")
            and db.is_plan_enabled("apps_addon", item["id"])
        ]
        if visible_all and all(aid in current_addons for aid in visible_all):
            next_addons = []
            toggled_on = False
        else:
            next_addons = config.normalize_addon_apps(visible_all, product=prod_key, plan=order.get("plan") or "")
            toggled_on = True
        bundle = config.calc_addon_bundle_pricing(
            next_addons,
            product=prod_key,
            plan=order.get("plan") or "",
            combo_cfg=db.get_addon_combo_config() if hasattr(db, "get_addon_combo_config") else None,
        )
        addon_price = int(bundle["final_price"])
        new_addon = bool(next_addons)
    elif target_app:
        if target_app not in current_addons and not db.is_plan_enabled("apps_addon", target_app):
            await query.answer("App này hiện đang tạm đóng bởi Admin.", show_alert=True)
            return
        if target_app in current_addons:
            next_addons = [aid for aid in current_addons if aid != target_app]
            toggled_on = False
        else:
            next_addons = config.normalize_addon_apps([*current_addons, target_app], product=prod_key, plan=order.get("plan") or "")
            toggled_on = True
        bundle = config.calc_addon_bundle_pricing(
            next_addons,
            product=prod_key,
            plan=order.get("plan") or "",
            combo_cfg=db.get_addon_combo_config() if hasattr(db, "get_addon_combo_config") else None,
        )
        addon_price = int(bundle["final_price"])
        new_addon = bool(next_addons)
    else:
        # Tương thích callback cũ không có appId
        new_addon = not bool(order.get("has_apps_addon", False))
        next_addons = config.normalize_addon_apps(None, product=prod_key, legacy_has_addon=new_addon)
        addon_price = int(getattr(config, "APPS_ADDON_PRICE", 20000) or 20000) if new_addon else 0
        bundle = {"raw_price": addon_price, "discount_amount": 0, "final_price": addon_price, "combo_applied": False}
        toggled_on = new_addon

    pv = PRODUCTS.get(prod_key, {"name": "Locket Gold VIP", "emoji": "💛", "plans": {}})
    plnv = pv.get("plans", {}).get(order["plan"], {"label": order.get("plan_label") or order.get("plan", "")})

    prev_addon_price = int(order.get("apps_addon_price") or 0) if (order.get("has_apps_addon") or order.get("apps_addon_apps")) else 0
    base_pkg_price = int(plnv.get("price") or max(0, int(order.get("original_price") or order.get("price") or 0) - prev_addon_price))
    orig_price = base_pkg_price + addon_price
    final_price = orig_price
    discount_amount = 0
    applied_code = str(order.get("discount_code") or "").strip().upper()
    if applied_code:
        chk = utils.check_and_apply_coupon(
            applied_code,
            orig_price,
            product=prod_key,
            user_key=str(order.get("uid") or ""),
            addon_apps=next_addons,
            standalone_app=order.get("standalone_app") or "",
            plan=order.get("plan") or "",
            is_all_in_one=bool(order.get("is_all_in_one")),
        )
        if chk.get("ok"):
            final_price = int(chk["final_price"])
            discount_amount = int(chk["discount_amount"])
        else:
            applied_code = ""

    db.update_order(
        order_id,
        has_apps_addon=new_addon,
        apps_addon_price=addon_price,
        addon_raw_price=int(bundle.get("raw_price") or addon_price),
        addon_combo_discount=int(bundle.get("discount_amount") or 0),
        apps_addon_apps=next_addons,
        original_price=orig_price,
        price=final_price,
        discount_amount=discount_amount,
        discount_code=applied_code,
    )

    if target_app == "__all__":
        toast = f"⚡ Đã chọn tất cả {len(next_addons)} app đi kèm!" if toggled_on else "Đã bỏ tất cả app đi kèm."
    elif target_app and target_app in getattr(config, "APPS_ADDON_MAP", {}):
        app_info = config.APPS_ADDON_MAP[target_app]
        toast = (
            f"✅ Đã thêm {app_info['label']} (+{utils.fmt_price(app_info['price'])})!"
            if toggled_on
            else f"Đã bỏ {app_info['label']}."
        )
    else:
        toast = "Đã cập nhật danh sách app đi kèm!"
    await query.answer(toast)

    transfer_memo = utils.format_bank_memo(order_id)
    qr_url = utils.generate_vietqr_png(final_price, transfer_memo)
    bank_id = getattr(config, "BANK_ID", "ACB") or "ACB"
    account_no = getattr(config, "ACCOUNT_NO", "")
    account_name = getattr(config, "ACCOUNT_NAME", "")
    display = escape(str(order.get("display_name") or order.get("uid") or ""))
    addons_label = config.format_addon_apps_label(next_addons)
    combo_cfg_bot = db.get_addon_combo_config() if hasattr(db, "get_addon_combo_config") else {}
    hide_combo_bot = bool(combo_cfg_bot.get("hide_from_customer", True)) if isinstance(combo_cfg_bot, dict) else True
    combo_save_note = f" · Đã giảm -{utils.fmt_price(int(bundle['discount_amount']))} combo" if (bundle.get("discount_amount") and not hide_combo_bot) else ""
    addon_line = (
        f"✨ <b>App đi kèm:</b> <b>{escape(addons_label)} (+{utils.fmt_price(addon_price)}{combo_save_note})</b>\n"
        if next_addons else ""
    )
    coupon_line = (
        f"🎟 <b>Mã giảm giá:</b> <code>{escape(applied_code)}</code> (-{utils.fmt_price(discount_amount)})\n"
        if applied_code and discount_amount > 0 else ""
    )

    caption = (
        f"🧾 <b>HOÁ ĐƠN THANH TOÁN #{order_id}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📦 <b>Dịch vụ:</b> {pv.get('emoji', '💛')} {escape(str(pv.get('name', 'Locket Gold VIP')))} — {escape(str(plnv.get('label', '')))}\n"
        f"{addon_line}"
        f"👤 <b>Tài khoản:</b> <b>{display}</b>\n"
        f"🆔 <b>UID:</b> <code>{escape(str(order.get('uid') or ''))}</code>\n"
        f"{coupon_line}"
        f"💵 <b>Cần thanh toán:</b> <b>{utils.fmt_price(final_price)}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🏦 <b>Ngân hàng:</b> <b>{escape(str(bank_id))}</b>\n"
        f"🔢 <b>Số tài khoản:</b> <code>{escape(str(account_no))}</code>\n"
        f"👤 <b>Chủ tài khoản:</b> <b>{escape(str(account_name))}</b>\n"
        f"📝 <b>Nội dung CK:</b> <code>{escape(transfer_memo)}</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"👇 <i>Mã VietQR đã cập nhật đúng số tiền mới. Vui lòng quét mã để thanh toán:</i>"
    )
    inv_kb = payment_kb(
        order_id,
        applied_coupon=applied_code or None,
        show_apps_addon=True,
        has_apps_addon=new_addon,
        addon_apps=next_addons,
        product_key=prod_key,
    )
    try:
        await query.message.reply_photo(
            photo=qr_url,
            caption=caption,
            parse_mode=ParseMode.HTML,
            reply_markup=inv_kb,
        )
        try:
            await query.message.delete()
        except Exception:
            pass
    except Exception as e_tog:
        logger.error("Error updating QR in cb_toggle_apps_addon: %s", e_tog)
        await query.message.reply_text(caption, parse_mode=ParseMode.HTML, reply_markup=inv_kb)


async def cb_coupon(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not db.is_feature_enabled("coupon"):
        await query.answer("🚫 Tính năng mã giảm giá hiện đang tạm đóng.", show_alert=True)
        return
    await query.answer()
    order_id = query.data.split(":")[1]
    order = db.get_order(order_id)
    if not order:
        await query.answer("❌ Đơn hàng không tồn tại!", show_alert=True)
        return
    if order.get("status") not in ("waiting_payment", "pending"):
        await query.answer("Đơn hàng này không còn ở trạng thái chờ thanh toán.", show_alert=True)
        return
    if order.get("discount_code"):
        await query.answer(f"Đơn hàng đã áp dụng mã: {order['discount_code']}", show_alert=True)
        return

    ctx.user_data["waiting_coupon_order"] = order_id
    await query.message.reply_text(
        f"🎟 <b>NHẬP MÃ GIẢM GIÁ CHO ĐƠN HÀNG #{order_id}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"👇 Vui lòng <b>gửi mã giảm giá</b> vào ô chat bên dưới:\n"
        f"<i>(Hoặc gõ lệnh: <code>/coupon MÃ_CỦA_BẠN</code>)</i>\n"
        f"<i>Gõ /cancel nếu muốn huỷ bỏ.</i>",
        parse_mode=ParseMode.HTML
    )


async def cb_coupon_info(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    order_id = query.data.split(":")[1]
    order = db.get_order(order_id)
    if order and order.get("discount_code"):
        await query.answer(
            f"Đã áp dụng mã {order['discount_code']}: Tiết kiệm {utils.fmt_price(order.get('discount_amount', 0))}",
            show_alert=True
        )
    else:
        await query.answer("Chưa áp dụng mã giảm giá.", show_alert=True)


async def coupon_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Lệnh /coupon hoặc /magg <MÃ> để áp mã giảm giá vào đơn hàng chờ thanh toán."""
    if not db.is_feature_enabled("coupon"):
        await update.message.reply_text("🚫 Tính năng mã giảm giá hiện đang tạm đóng bởi Admin.")
        return
    user = update.effective_user
    if not ctx.args:
        await update.message.reply_text(
            "Cú pháp: <code>/coupon &lt;MÃ_GIẢM_GIÁ&gt;</code>\n"
            "<i>Ví dụ:</i> <code>/coupon MÃ_GIẢM_GIÁ</code>",
            parse_mode=ParseMode.HTML
        )
        return

    code = ctx.args[0].strip().upper()
    order_id = ctx.user_data.get("waiting_coupon_order") or ctx.user_data.get("order_id")
    if not order_id:
        orders = db.get_orders()
        user_pending = [o for o in orders.values() if o.get("user_id") == user.id and o.get("status") in ("waiting_payment", "pending")]
        if user_pending:
            user_pending.sort(key=lambda x: x.get("created_at", ""), reverse=True)
            order_id = user_pending[0]["order_id"]

    if not order_id:
        await update.message.reply_text(
            "❌ Bạn hiện không có đơn hàng nào đang chờ thanh toán để áp dụng mã giảm giá.\n"
            "Hãy chọn gói dịch vụ trước bằng lệnh /start.",
            parse_mode=ParseMode.HTML
        )
        return

    await _apply_and_respond_coupon(update, ctx, order_id, code)


async def handle_user_coupon_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> bool:
    order_id = ctx.user_data.get("waiting_coupon_order")
    if not order_id:
        return False

    text = update.message.text.strip() if update.message and update.message.text else ""
    if not text:
        return False

    if text.startswith("/"):
        ctx.user_data.pop("waiting_coupon_order", None)
        return False

    code = text.upper()
    await _apply_and_respond_coupon(update, ctx, order_id, code)
    return True
