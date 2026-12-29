"""
handlers/admin_handlers.py – Bảng điều khiển quản trị viên và xử lý lệnh Admin
Hỗ trợ đầy đủ các lệnh:
/admin, /noti, /notistop, /rs, /stats, /users, /find, /ban, /unban,
/orders, /tokens, /checkbank, /addcode, /delcode, /cancel
"""

import os
import sys

_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _root not in sys.path:
    sys.path.insert(0, _root)

import asyncio
import logging
from html import escape
import httpx
from datetime import datetime
from telegram import Update
from telegram.ext import ContextTypes
from telegram.constants import ParseMode

import database as db
import api_client as api
import utils
import config
from config import PRODUCTS, ADMIN_IDS, BANK_ID, ACCOUNT_NO, ACCOUNT_NAME
from keyboards import admin_kb, back_admin_kb, admin_orders_kb, admin_prices_overview_kb, admin_prices_plans_kb

logger = logging.getLogger(__name__)

# Quản lý trạng thái phát sóng Broadcast
is_broadcasting = False
stop_broadcast_flag = False


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


# ── /admin ────────────────────────────────────────────────────────────────────

def build_admin_menu_text() -> tuple[str, int]:
    header = "⚙️ <b>BẢNG ĐIỀU KHIỂN QUẢN TRỊ VIÊN</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━\n"
    try:
        acc = api.get_account_info().get("data", {})
        coin = acc.get("coinBalance", acc.get("balanceCoin", 0))
        user = acc.get("username", "quynh28")
        is_act = acc.get("isActivated", True)
        act_note = "" if is_act else " | 🚨 <b>CHƯA KÍCH HOẠT CTV (403)</b>"
        coin_warn = " ⚠️ <b>(SẮP HẾT)</b>" if float(coin or 0) < 15 else ""
        header += f"👤 CTV: <code>{user}</code> | 🪙 Số dư: <b>{coin:,.0f} Coin</b> ({utils.fmt_price(coin * 1000)}){coin_warn}{act_note}\n━━━━━━━━━━━━━━━━━━━━━━━━━\n"
    except Exception:
        pass

    all_orders = db.get_orders()
    pending_orders = [o for o in all_orders.values() if o.get("status") in (*db.UNPAID_ORDER_STATUSES, "paid_review")]
    pending_count = len(pending_orders)
    if pending_count > 0:
        header += f"🔔 <b>Đang có {pending_count} đơn hàng chờ xử lý!</b> Bấm nút 'Duyệt đơn chờ' để kích hoạt ngay.\n━━━━━━━━━━━━━━━━━━━━━━━━━\n"

    free_state = "🟢 <b>ĐANG MỞ</b> (Khách có thể tải Free 0đ)" if db.is_free_tier_enabled() else "🚫 <b>TẠM ĐÓNG</b> (Đang ẩn/chặn tải Free 0đ)"
    sys_cfg = db.get_system_settings()
    web_txt = "🔴 TẮT" if not sys_cfg.get("website_enabled", True) else ("🛠️ BẢO TRÌ" if sys_cfg.get("maintenance_mode", False) else "🟢 BẬT")
    bot_txt = "🟢 BẬT" if sys_cfg.get("bot_enabled", True) else "🔴 TẮT"
    pay_txt = "🟢 BẬT" if sys_cfg.get("payments_enabled", True) else "⏸️ TẠM NGƯNG"
    db_ov = db.get_db_overview()
    disk_txt = "💾 Disk" if db_ov.get("is_persistent_mount") else ("⚠️ Ephemeral" if db_ov.get("on_render") else "📁 Local")
    header += (
        f"🎁 Gói Locket Gold Free (0đ): {free_state}\n"
        f"⚙️ Web: {web_txt} | 🤖 Bot: {bot_txt} | 💳 Thanh toán: {pay_txt} | {disk_txt}\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━\n"
    )

    admin_controls = (
        "<b>Lệnh quản trị nhanh</b>\n"
        "<pre>\n"
        "/admin          Bảng điều khiển trực quan\n"
        "/stats          Thống kê doanh thu & sản phẩm\n"
        "/orders         Lịch sử & duyệt đơn hàng\n"
        "/duyet          Duyệt/Sửa username đơn tay\n"
        "/users [id]     Danh sách & quản lý khách\n"
        "/find [query]   Tìm đơn/khách (mã/username/uid)\n"
        "/setprice       Chỉnh sửa bảng giá Web & Bot\n"
        "/grantcaption   Xem/Cấp lượt Caption VIP\n"
        "/sync           Đồng bộ UID từ web chủ\n"
        "/syncapps       Rà soát Bật/Tắt đúng App khách mua\n"
        "/clearcache     Xóa bộ nhớ đệm API 30s\n"
        "/tokens /coin   Kiểm tra số dư Coin CTV API\n"
        "/packages       Bảng giá gói sỉ từ máy chủ\n"
        "/checkbank      Kiểm tra VietQR & ThueAPIBank Live\n"
        "/rs [uid]       Reset thiết bị Spotify\n"
        "/addcode /codes Tạo & xem mã giảm giá\n"
        "/ban /unban     Khóa & mở khóa người dùng\n"
        "/noti /notistop Broadcast toàn hệ thống\n"
        "</pre>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "👇 <i>Chọn chức năng bên dưới hoặc bấm nút 'Mở Web Admin' để quản lý trên web:</i>"
    )
    return f"{header}{admin_controls}", pending_count


async def admin_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ Bạn không có quyền truy cập.")
        return

    text, pending = build_admin_menu_text()
    await update.message.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=admin_kb(pending)
    )


# ── /stats ────────────────────────────────────────────────────────────────────

async def stats_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Thống kê chi tiết hệ thống."""
    if not is_admin(update.effective_user.id):
        return

    orders = list(db.get_orders().values())
    users = db.get_users()
    total_orders = len(orders)
    done_orders = [o for o in orders if o.get("status") == "done"]
    pending_orders = [o for o in orders if o.get("status") in (*db.UNPAID_ORDER_STATUSES, "paid_review")]
    rejected_orders = [o for o in orders if o.get("status") in ("rejected", "cancelled", "failed")]
    total_revenue = sum(o.get("price", 0) for o in done_orders)

    # Thống kê theo sản phẩm
    locket_done = [o for o in done_orders if o.get("product") == "locket"]
    spotify_done = [o for o in done_orders if o.get("product") == "spotify"]
    combo_done = [o for o in done_orders if o.get("product") in ("combo", "locket_spotify")]
    ai_done = [o for o in done_orders if o.get("product") == "locket_ai"]
    addon_done = [o for o in done_orders if o.get("product") in ("filter_topup", "caption_pack", "studio_caption", "apps_upgrade")]

    locket_rev = sum(o.get("price", 0) for o in locket_done)
    spotify_rev = sum(o.get("price", 0) for o in spotify_done)
    combo_rev = sum(o.get("price", 0) for o in combo_done)
    ai_rev = sum(o.get("price", 0) for o in ai_done)
    addon_rev = sum(o.get("price", 0) for o in addon_done)
    total_coin_spent = sum(float(o.get("ctv_cost_coin", 0) or 0) for o in done_orders)

    # Lấy thông tin coin CTV
    coin_text = "N/A"
    try:
        acc = api.get_account_info().get("data", {})
        coin_val = acc.get("coinBalance", acc.get("balanceCoin", 0))
        coin_text = f"{coin_val:,.0f} Coin ({utils.fmt_price(coin_val * 1000)})"
    except Exception:
        pass

    text = (
        "📊 <b>THỐNG KÊ TOÀN DIỆN HỆ THỐNG</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"👥 <b>Tổng người dùng:</b> <code>{len(users)}</code> users\n"
        f"📦 <b>Tổng đơn hàng:</b> <code>{total_orders}</code> đơn\n"
        f"  ├ ✅ Thành công: <b>{len(done_orders)}</b> đơn\n"
        f"  ├ ⏳ Đang xử lý: <b>{len(pending_orders)}</b> đơn\n"
        f"  └ 🚫 Đã huỷ/thất bại: <b>{len(rejected_orders)}</b> đơn\n"
        f"💰 <b>Tổng doanh thu:</b> <b>{utils.fmt_price(total_revenue)}</b>\n"
        f"🪙 <b>Tổng Coin API đã dùng:</b> <b>{total_coin_spent:,.1f} Coin</b>\n\n"
        "━━━━━ Phân loại dịch vụ ━━━━━\n"
        f"💛 <b>Locket Gold:</b> {len(locket_done)} đơn | {utils.fmt_price(locket_rev)}\n"
        f"🎵 <b>Spotify Premium:</b> {len(spotify_done)} đơn | {utils.fmt_price(spotify_rev)}\n"
        f"👑 <b>Combo Duo VIP:</b> {len(combo_done)} đơn | {utils.fmt_price(combo_rev)}\n"
        f"✨ <b>VIP All-in-One:</b> {len(ai_done)} đơn | {utils.fmt_price(ai_rev)}\n"
        f"🎨 <b>Studio Filter/Caption:</b> {len(addon_done)} đơn | {utils.fmt_price(addon_rev)}\n\n"
        "━━━━━ Số dư CTV API ━━━━━\n"
        f"🪙 <b>Ví Coin CTV:</b> <b>{coin_text}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━"
    )

    if update.callback_query:
        await update.callback_query.answer()
        try:
            await update.callback_query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=back_admin_kb())
        except Exception:
            await update.callback_query.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=back_admin_kb())
    else:
        await update.message.reply_text(text, parse_mode=ParseMode.HTML)


# ── /orders ───────────────────────────────────────────────────────────────────

async def orders_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE, filter_type: str = "all"):
    """Lịch sử mua hàng toàn hệ thống dành cho Admin."""
    user_id = update.effective_user.id if update.effective_user else 0
    if not is_admin(user_id):
        return

    if ctx.args and len(ctx.args) > 0:
        arg = ctx.args[0].lower().strip()
        if arg in ("done", "pending", "all"):
            filter_type = arg

    all_orders = list(db.get_orders().values())
    total_count = len(all_orders)
    done_count = sum(1 for o in all_orders if o.get("status") == "done")
    pending_count = sum(1 for o in all_orders if o.get("status") in (*db.UNPAID_ORDER_STATUSES, "paid_review"))

    if filter_type == "done":
        filtered = [o for o in all_orders if o.get("status") == "done"]
        title_filter = "ĐÃ DUYỆT / HOÀN TẤT (✅)"
    elif filter_type == "pending":
        filtered = [o for o in all_orders if o.get("status") in (*db.UNPAID_ORDER_STATUSES, "paid_review")]
        title_filter = "CHỜ THANH TOÁN / DUYỆT (💳)"
    else:
        filtered = all_orders
        title_filter = "TẤT CẢ"

    recent = sorted(filtered, key=lambda x: x.get("created_at", 0), reverse=True)[:15]

    from telegram import InlineKeyboardMarkup, InlineKeyboardButton
    kb_rows = []
    if filter_type == "pending" and recent:
        for o in recent[:3]:
            oid = o.get("order_id")
            kb_rows.append([
                InlineKeyboardButton(f"⚡ Duyệt #{oid}", callback_data=f"admin_approve:{oid}"),
                InlineKeyboardButton(f"❌ Hủy #{oid}", callback_data=f"admin_reject:{oid}")
            ])
    for row in admin_orders_kb(filter_type).inline_keyboard:
        kb_rows.append(row)
    kb = InlineKeyboardMarkup(kb_rows)

    if not recent:
        msg = (
            f"📦 <b>LỊCH SỬ MUA HÀNG — {title_filter}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📊 <i>Tổng: {total_count} đơn | Đã xong: {done_count} | Chờ TT: {pending_count}</i>\n\n"
            f"<i>Chưa có đơn hàng nào trong danh mục này.</i>"
        )
        if update.callback_query:
            await update.callback_query.answer()
            try:
                await update.callback_query.edit_message_text(msg, parse_mode=ParseMode.HTML, reply_markup=kb)
            except Exception:
                pass
        else:
            await update.message.reply_text(msg, parse_mode=ParseMode.HTML, reply_markup=kb)
        return

    lines = [
        f"📦 <b>LỊCH SỬ MUA HÀNG — {title_filter}</b>",
        f"📊 <i>Tổng: {total_count} đơn | Đã xong: {done_count} | Chờ TT: {pending_count}</i>",
        "━━━━━━━━━━━━━━━━━━━━━━━━━"
    ]
    for o in recent:
        prod = PRODUCTS.get(o.get("product"), {}).get("name", o.get("product", "N/A"))
        plan = PRODUCTS.get(o.get("product"), {}).get("plans", {}).get(o.get("plan"), {}).get("label", o.get("plan", "N/A"))

        # Tên khách hàng & UID
        cust_name = o.get("display_name") or o.get("username") or "Khách"
        uid_str = o.get("uid") or o.get("username") or "N/A"

        # Giá tiền & Coupon
        orig_p = o.get("original_price")
        curr_p = o.get("price", 0)
        coupon = o.get("coupon_code")
        if coupon and orig_p and orig_p > curr_p:
            price_text = f"<s>{utils.fmt_price(orig_p)}</s> ➔ <b>{utils.fmt_price(curr_p)}</b> (🏷 <code>{coupon}</code>)"
        else:
            price_text = f"<b>{utils.fmt_price(curr_p)}</b>"

        status_str = {
            "done": "✅ Đã kích hoạt",
            "waiting_payment": "💳 Chờ thanh toán",
            "pending_approval": "⏳ Chờ duyệt",
            "pending": "⏳ Đang xử lý",
            "failed": "❌ Thất bại",
            "cancelled": "🚫 Đã huỷ",
            "rejected": "🚫 Từ chối"
        }.get(o.get("status"), "❓ " + str(o.get("status")))

        time_str = utils.fmt_datetime(o.get("created_at", 0))

        lines.append(
            f"🧾 <code>{escape(utils.format_bank_memo(o['order_id']) or o['order_id'])}</code> • {status_str}\n"
            f"   👤 Khách: <b>{cust_name}</b> (<code>{uid_str}</code>)\n"
            f"   🎁 Dịch vụ: {prod} - {plan}\n"
            f"   💰 Số tiền: {price_text}\n"
            f"   🕒 <i>{time_str}</i>"
        )

    lines.append("━━━━━━━━━━━━━━━━━━━━━━━━━\n💡 <i>Dùng lệnh /find [mã_đơn] để xem chi tiết hoặc duyệt thủ công.</i>")
    text = "\n".join(lines)

    if update.callback_query:
        await update.callback_query.answer()
        try:
            await update.callback_query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
        except Exception:
            await update.callback_query.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
    else:
        await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)


# ── /tokens ───────────────────────────────────────────────────────────────────

async def tokens_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Kiểm tra số dư và tình trạng Token/Coin API CTV."""
    if not is_admin(update.effective_user.id):
        return

    send_func = update.callback_query.edit_message_text if update.callback_query else update.message.reply_text
    if update.callback_query:
        await update.callback_query.answer()

    loading_msg = await send_func("⏳ Đang tra cứu số dư Token CTV từ hệ thống API…", parse_mode=ParseMode.HTML)

    try:
        res = api.get_account_info()
        data = res.get("data", {})
        username = data.get("username", "quynh28")
        email = data.get("email", "")
        coin = data.get("coinBalance", data.get("balanceCoin", 0))
        role = data.get("role", "CTV")
        dns_slug = str(data.get("dnsSlug") or getattr(config, "DNS_SLUG", "") or "").strip()
        dns_name = str(data.get("dnsName") or "").strip()
        is_act_bool = bool(data.get("isActivated"))
        is_act = "Đang kích hoạt ✅" if is_act_bool else "Chưa kích hoạt (HTTP 403 — cần nạp tối thiểu 150.000đ) ⚠️"
        vnd_equiv = coin * 1000
        warn_lines = ""
        if not is_act_bool:
            warn_lines += "\n🚨 <b>CẢNH BÁO HTTP 403:</b> Tài khoản CTV chưa kích hoạt, API tạo đơn có thể bị chặn!"
        if float(coin or 0) < 15:
            warn_lines += "\n⚠️ <b>CẢNH BÁO COIN THẤP:</b> Số dư Coin dưới 15 Coin, hãy nạp thêm trên Dashboard CTV!"

        # Lấy thông tin các gói từ server
        packages_info = ""
        try:
            pkg_res = api.get_packages("all")
            pkgs = pkg_res.get("data", [])
            if isinstance(pkgs, list) and pkgs:
                packages_info = "\n📦 <b>Bảng giá nhập sỉ từ hệ thống:</b>\n"
                for p in pkgs[:8]:
                    pname = p.get("name") or p.get("code")
                    pcoin = p.get("priceCoin", 0)
                    packages_info += f"  • <code>{pname}</code>: <b>{pcoin:,.0f} coin</b>\n"
        except Exception:
            pass

        text = (
            f"🪙 <b>TRẠNG THÁI TOKEN POOL & TÀI KHOẢN CTV</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 <b>Tài khoản CTV:</b> <code>{username}</code>\n"
            f"📧 <b>Email đăng ký:</b> <code>{email}</code>\n"
            f"🎖 <b>Vai trò hệ thống:</b> <b>{role}</b> ({is_act})\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"💰 <b>Số dư hiện có:</b> <b>{coin:,.0f} Coin</b>\n"
            f"💵 <b>Giá trị quy đổi:</b> <b>{utils.fmt_price(vnd_equiv)}</b>"
            f"{warn_lines}\n"
            f"{packages_info}"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"💡 <i>Mỗi khi duyệt đơn thành công, hệ thống tự động trừ Coin tương ứng.</i>"
        )
        if update.callback_query:
            await update.callback_query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=back_admin_kb())
        else:
            await update.message.reply_text(text, parse_mode=ParseMode.HTML)
    except Exception as e:
        err = f"❌ Không thể kiểm tra Token CTV: <code>{e}</code>"
        if update.callback_query:
            await update.callback_query.edit_message_text(err, parse_mode=ParseMode.HTML, reply_markup=back_admin_kb())
        else:
            await update.message.reply_text(err, parse_mode=ParseMode.HTML)


# ── /users [id] ───────────────────────────────────────────────────────────────

async def users_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Xem danh sách user hoặc thông tin chi tiết của 1 user theo ID."""
    if not is_admin(update.effective_user.id):
        return

    users = db.get_users()

    # Nếu có truyền ID cụ thể
    if ctx.args:
        target_id = ctx.args[0].strip()
        user_info = db.get_user(target_id)
        if not user_info:
            await update.message.reply_text(f"❌ Không tìm thấy người dùng có ID <code>{target_id}</code>.", parse_mode=ParseMode.HTML)
            return

        orders = db.get_user_orders(int(target_id) if target_id.isdigit() else 0)
        done_cnt = len([o for o in orders if o.get("status") == "done"])
        banned = "🚫 ĐÃ BỊ BAN" if user_info.get("is_banned") else "✅ Hoạt động bình thường"
        ban_rs = f"\n  └ <i>Lý do ban: {user_info.get('ban_reason')}</i>" if user_info.get("is_banned") else ""

        text = (
            f"👤 <b>CHI TIẾT NGƯỜI DÙNG</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"🆔 <b>Telegram ID:</b> <code>{user_info.get('user_id')}</code>\n"
            f"👤 <b>Tên hiển thị:</b> {user_info.get('first_name', '')} {user_info.get('last_name', '')}\n"
            f"🔗 <b>Username:</b> @{user_info.get('username') or 'Chưa đặt'}\n"
            f"🌐 <b>Ngôn ngữ:</b> <code>{user_info.get('lang', 'vi')}</code>\n"
            f"📅 <b>Tham gia lúc:</b> <code>{utils.fmt_datetime(user_info.get('joined_at'))}</code>\n"
            f"⚡ <b>Trạng thái:</b> <b>{banned}</b>{ban_rs}\n"
            f"📦 <b>Tổng đơn:</b> {len(orders)} (Đã mua: {done_cnt} gói)\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━"
        )
        await update.message.reply_text(text, parse_mode=ParseMode.HTML)
        return

    # Nếu không truyền ID -> liệt kê 15 user gần nhất
    if not users:
        await update.message.reply_text("👥 Hiện tại chưa có người dùng nào.")
        return

    recent_users = list(users.values())[-15:]
    recent_users.reverse()

    lines = [f"👥 <b>DANH SÁCH NGƯỜI DÙNG ({len(users)} TỔNG CỘNG):</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━"]
    for u in recent_users:
        status_tag = "🚫" if u.get("is_banned") else "🟢"
        uname = f"@{u['username']}" if u.get("username") else u.get("first_name", "User")
        lines.append(f"{status_tag} <code>{u.get('user_id')}</code> | {uname}")
    lines.append("━━━━━━━━━━━━━━━━━━━━━━━━━\n💡 <i>Dùng <code>/users &lt;id&gt;</code> để xem chi tiết 1 người dùng.</i>")

    text = "\n".join(lines)
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=back_admin_kb())
    else:
        await update.message.reply_text(text, parse_mode=ParseMode.HTML)


# ── /find [query] ─────────────────────────────────────────────────────────────

async def find_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Tìm kiếm user / đơn hàng theo ID, username, UID hoặc mã đơn."""
    if not is_admin(update.effective_user.id):
        return

    if not ctx.args:
        ctx.user_data["admin_action"] = "waiting_find_query"
        await update.message.reply_text(
            "🔍 <b>TÌM KIẾM TRONG HỆ THỐNG</b>\n\n"
            "Nhập từ khoá cần tìm:\n"
            "• Telegram ID (VD: <code>8313153487</code>)\n"
            "• Username (VD: <code>@quynh</code>)\n"
            "• UID Locket / Spotify (VD: <code>conlaigii</code>)\n"
            "• Mã đơn hàng (VD: <code>ALO1</code>)\n\n"
            "<i>(Gõ /cancel để huỷ)</i>",
            parse_mode=ParseMode.HTML
        )
        return

    query = " ".join(ctx.args).strip()
    results = db.find_all(query)
    found_users = results["users"]
    found_orders = results["orders"]

    if not found_users and not found_orders:
        await update.message.reply_text(
            f"❌ Không tìm thấy kết quả nào khớp với: <code>{query}</code>",
            parse_mode=ParseMode.HTML
        )
        return

    lines = [f"🔍 <b>KẾT QUẢ TÌM KIẾM CHO:</b> <code>{query}</code>\n━━━━━━━━━━━━━━━━━━━━━━━━━"]

    if found_users:
        lines.append("👥 <b>Người dùng tìm thấy:</b>")
        for u in found_users[:5]:
            ban_str = " (🚫 Bị ban)" if u.get("is_banned") else ""
            lines.append(f"  • ID: <code>{u.get('user_id')}</code> | @{u.get('username') or u.get('first_name')}{ban_str}")
        lines.append("")

    if found_orders:
        lines.append("📦 <b>Đơn hàng tìm thấy:</b>")
        for o in found_orders[:5]:
            prod = PRODUCTS.get(o["product"], {}).get("name", o["product"])
            plan = PRODUCTS.get(o["product"], {}).get("plans", {}).get(o["plan"], {}).get("label", o["plan"])
            lines.append(
                f"  • {utils.status_emoji(o['status'])} <code>{escape(utils.format_bank_memo(o['order_id']) or o['order_id'])}</code> | "
                f"UID: <code>{o.get('uid')}</code> | {prod} ({plan}) | {utils.fmt_price(o['price'])}"
            )

    lines.append("━━━━━━━━━━━━━━━━━━━━━━━━━")
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


# ── /ban [id] [reason] ────────────────────────────────────────────────────────

async def ban_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Ban người dùng."""
    if not is_admin(update.effective_user.id):
        return

    if not ctx.args:
        await update.message.reply_text("Cú pháp: <code>/ban &lt;id&gt; [lý do]</code>", parse_mode=ParseMode.HTML)
        return

    target_id = ctx.args[0].strip()
    reason = " ".join(ctx.args[1:]).strip() if len(ctx.args) > 1 else "Vi phạm điều khoản dịch vụ"

    db.ban_user(target_id, reason)
    await update.message.reply_text(
        f"🚫 <b>ĐÃ BAN NGƯỜI DÙNG!</b>\n\n"
        f"🆔 ID: <code>{target_id}</code>\n"
        f"📝 Lý do: <i>{reason}</i>\n"
        f"Tài khoản này sẽ không thể sử dụng bất kỳ tính năng nào của bot.",
        parse_mode=ParseMode.HTML
    )


# ── /unban [id] ───────────────────────────────────────────────────────────────

async def unban_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Unban người dùng."""
    if not is_admin(update.effective_user.id):
        return

    if not ctx.args:
        await update.message.reply_text("Cú pháp: <code>/unban &lt;id&gt;</code>", parse_mode=ParseMode.HTML)
        return

    target_id = ctx.args[0].strip()
    db.unban_user(target_id)
    await update.message.reply_text(
        f"✅ <b>ĐÃ MỞ KHOÁ CHO NGƯỜI DÙNG!</b>\n\n"
        f"🆔 ID: <code>{target_id}</code> đã được khôi phục quyền sử dụng bot.",
        parse_mode=ParseMode.HTML
    )


# ── /rs [id] ──────────────────────────────────────────────────────────────────

async def rs_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Reset IP / thiết bị Spotify theo UID."""
    if not is_admin(update.effective_user.id):
        return

    if not ctx.args:
        ctx.user_data["admin_action"] = "reset_spotify"
        await update.message.reply_text(
            "🔄 <b>RESET THIẾT BỊ SPOTIFY</b>\n\n"
            "Vui lòng gửi <b>UID Spotify</b> hoặc Link Spotify của khách cần giải phóng phiên:\n"
            "<i>(Gõ /cancel để huỷ)</i>",
            parse_mode=ParseMode.HTML
        )
        return

    raw_target = ctx.args[0].strip()
    uid = utils.extract_spotify_uid(raw_target) or raw_target
    msg = await update.message.reply_text(f"🔄 Đang reset thiết bị Spotify cho <code>{uid}</code>…", parse_mode=ParseMode.HTML)
    try:
        res = api.spotify_reset(uid)
        resp_msg = res.get("message", "Giải phóng phiên thiết bị thành công!")
        await msg.edit_text(
            f"✅ <b>RESET SPOTIFY THÀNH CÔNG!</b>\n\n"
            f"🆔 UID: <code>{uid}</code>\n"
            f"📡 Phản hồi hệ thống: <code>{resp_msg}</code>\n\n"
            f"Khách hàng đã có thể kết nối trên thiết bị mới.",
            parse_mode=ParseMode.HTML
        )
    except Exception as e:
        await msg.edit_text(f"❌ Reset thất bại cho UID <code>{uid}</code>: <code>{e}</code>", parse_mode=ParseMode.HTML)


# ── /checkbank ────────────────────────────────────────────────────────────────

async def checkbank_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Test VietQR PNG nội bộ & ThueAPIBank Live API."""
    if not is_admin(update.effective_user.id):
        return

    bank_lbl = str(getattr(config, "BANK_NAME", "") or getattr(config, "BANK_ID", "") or "ACB").strip()
    is_cb = bool(update.callback_query)
    if is_cb:
        await update.callback_query.answer()
        msg = await update.callback_query.edit_message_text(f"⏳ Đang kiểm tra cổng VietQR & ThueAPIBank {bank_lbl} API…", parse_mode=ParseMode.HTML)
    else:
        msg = await update.message.reply_text(f"⏳ Đang kiểm tra cổng VietQR & ThueAPIBank {bank_lbl} API…", parse_mode=ParseMode.HTML)

    test_amount = 10000
    test_memo = "TESTAPIBANKOK"
    qr_url = utils.get_vietqr_url(test_amount, test_memo)

    status_api = "PNG Nội Bộ (EMVCo NAPAS) 🟢"
    status_code = 200
    bank_api_status = "Chưa cấu hình ⚠️"
    recent_lines = []
    try:
        qr_buf = utils.generate_vietqr_png(test_amount, test_memo)
        if not qr_buf.getvalue():
            status_api = "Lỗi tạo ảnh PNG ⚠️"
        bank_token = str(getattr(config, "THUEAPIBANK_TOKEN", "") or "").strip()
        outbound_ip = ""
        if bank_token:
            from html import escape as _html_esc
            from order_service import get_bank_reconciliation_list, probe_bank_api_live
            probe = await asyncio.to_thread(probe_bank_api_live, 5, True)
            outbound_ip = str(probe.get("outbound_ip") or "").strip()
            if probe.get("ok"):
                reconciled_list = await asyncio.to_thread(get_bank_reconciliation_list)
                bank_api_status = f"200 OK · {probe.get('tx_count', len(reconciled_list))} GD {bank_lbl} ({probe.get('latency_ms', 0)}ms) 🟢"
                for it in (reconciled_list or [])[:5]:
                    amt_in = float(it.get("amount_in") or 0)
                    amt_out = float(it.get("amount_out") or 0)
                    amt_lbl = f"+{utils.fmt_price(int(amt_in))}" if amt_in > 0 else f"-{utils.fmt_price(int(amt_out))}"
                    tag = f" [✅ {utils.format_bank_memo(it.get('order_id'))}]" if it.get("reconciled") else ""
                    dt_short = str(it.get("transaction_date") or "")[:16]
                    desc_short = _html_esc(str(it.get("content") or "")[:38])
                    recent_lines.append(f"• <code>{dt_short}</code> | <b>{amt_lbl}</b> | {desc_short}{tag}")
            else:
                bank_api_status = f"{_html_esc(str(probe.get('error', 'Lỗi kết nối')))} 🔴"
    except Exception as e:
        bank_api_status = f"Lỗi kết nối ({e}) ❌"

    web_base = str(getattr(config, "WEBSITE_URL", "https://alopremium.shop") or "https://alopremium.shop").rstrip("/")
    full_qr_url = f"{web_base}{qr_url}" if qr_url.startswith("/") else qr_url
    recent_block = (
        "\n━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📋 <b>5 giao dịch {bank_lbl} gần nhất:</b>\n" + "\n".join(recent_lines)
        if recent_lines else ""
    )
    ip_line = f"\n🌐 <b>IP Outbound Server (Whitelist):</b> <code>{outbound_ip}</code>" if outbound_ip else ""
    text = (
        f"💳 <b>KẾT QUẢ KIỂM TRA VIETQR &amp; THUEAPIBANK LIVE</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🏦 <b>Ngân hàng thụ hưởng:</b> <b>{BANK_ID}</b>\n"
        f"🔢 <b>Số tài khoản:</b> <code>{ACCOUNT_NO}</code>\n"
        f"👤 <b>Tên tài khoản:</b> <b>{ACCOUNT_NAME}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⚡ <b>VietQR Engine:</b> <b>{status_api}</b> (HTTP {status_code})\n"
        f"🏦 <b>ThueAPIBank Live:</b> <b>{bank_api_status}</b>{ip_line}\n"
        f"📸 <b>Ảnh VietQR mẫu (test 10K):</b> <a href=\"{full_qr_url}\">Bấm vào đây để xem ảnh QR</a>"
        f"{recent_block}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"✅ Hệ thống thanh toán tự động sẵn sàng tiếp nhận giao dịch!"
    )
    if is_cb:
        await update.callback_query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=back_admin_kb(), disable_web_page_preview=True)
    else:
        await msg.edit_text(text, parse_mode=ParseMode.HTML, disable_web_page_preview=True)


# ── /addcode [code] [discount%] [limit] ───────────────────────────────────────

async def addcode_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Tạo mã giảm giá."""
    if not is_admin(update.effective_user.id):
        return

    if len(ctx.args) < 2:
        await update.message.reply_text(
            "Cú pháp: <code>/addcode &lt;MÃ&gt; &lt;%_GIẢM&gt; [LƯỢT_DÙNG]</code>\n\n"
            "<i>Ví dụ:</i> <code>/addcode TET2026 20 100</code> (Giảm 20%, tối đa 100 lượt)",
            parse_mode=ParseMode.HTML
        )
        return

    raw_code = ctx.args[0].strip().upper()
    code_list = [c.strip() for c in raw_code.split(",") if len(c.strip()) >= 2]
    if not code_list:
        await update.message.reply_text("❌ Mã giảm giá phải có tối thiểu 2 ký tự.")
        return
    try:
        discount = int(ctx.args[1])
        if not (1 <= discount <= 90):
            raise ValueError()
    except ValueError:
        await update.message.reply_text("❌ % giảm giá phải là số từ 1 đến 90% (tránh giá bị ép về 1.000đ).")
        return

    limit = 0
    if len(ctx.args) > 2:
        try:
            limit = int(ctx.args[2])
        except ValueError:
            pass

    created_items = db.add_codes_batch(code_list, discount, limit)
    limit_text = "Không giới hạn" if limit == 0 else f"{limit} lượt"
    
    if len(created_items) > 1:
        codes_str = ", ".join([f"<code>{it['code']}</code>" for it in created_items])
        await update.message.reply_text(
            f"🏷 <b>ĐÃ TẠO THÀNH CÔNG {len(created_items)} MÃ GIẢM GIÁ!</b>\n\n"
            f"🔖 Danh sách mã: {codes_str}\n"
            f"🎁 Mức giảm: <b>{discount}%</b>\n"
            f"🎯 Giới hạn: <b>{limit_text}</b>",
            parse_mode=ParseMode.HTML
        )
        return

    code = created_items[0]["code"]
    await update.message.reply_text(
        f"🏷 <b>ĐÃ TẠO MÃ GIẢM GIÁ THÀNH CÔNG!</b>\n\n"
        f"🔖 Mã: <code>{code}</code>\n"
        f"🎁 Giảm: <b>{discount}%</b>\n"
        f"🔢 Số lượt sử dụng: <b>{limit_text}</b>",
        parse_mode=ParseMode.HTML
    )


# ── /delcode [code] ───────────────────────────────────────────────────────────

async def delcode_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Xoá mã giảm giá."""
    if not is_admin(update.effective_user.id):
        return

    if not ctx.args:
        await update.message.reply_text("Cú pháp: <code>/delcode &lt;MÃ&gt;</code>", parse_mode=ParseMode.HTML)
        return

    code = ctx.args[0].strip().upper()
    if db.del_code(code):
        await update.message.reply_text(f"🗑 Đã xoá mã giảm giá <code>{code}</code> thành công.", parse_mode=ParseMode.HTML)
    else:
        await update.message.reply_text(f"❌ Không tìm thấy mã giảm giá <code>{code}</code>.", parse_mode=ParseMode.HTML)


# ── /codes (Danh sách mã giảm giá) ───────────────────────────────────────────

async def codes_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Xem danh sách mã giảm giá."""
    if not is_admin(update.effective_user.id):
        return

    codes = db.get_codes()
    if not codes:
        await update.message.reply_text(
            "🏷 Hiện chưa có mã giảm giá nào được tạo.\n\n"
            "Dùng lệnh: <code>/addcode &lt;MÃ&gt; &lt;%_GIẢM&gt; [LƯỢT]</code> để tạo.",
            parse_mode=ParseMode.HTML
        )
        return

    lines = ["🏷 <b>DANH SÁCH MÃ GIẢM GIÁ ĐANG HOẠT ĐỘNG:</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━\n"]
    for code, item in codes.items():
        limit_text = "Không giới hạn" if item.get("max_uses", 0) == 0 else f"{item.get('used_count', 0)}/{item.get('max_uses')}"
        lines.append(f"• Mã: <code>{code}</code> — Giảm: <b>{item.get('discount_pct', 0)}%</b> (Đã dùng: <b>{limit_text}</b>)")
    lines.append("\n💡 <i>Tạo mã: /addcode | Xoá mã: /delcode &lt;MÃ&gt;</i>")
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


# ── /noti & /notistop (Broadcast) ─────────────────────────────────────────────

async def noti_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """
    Broadcast thông báo đa phương tiện tới toàn bộ user.
    Hỗ trợ text, ảnh, video, forward message, Telegram Premium emoji.
    """
    if not is_admin(update.effective_user.id):
        return

    # Nếu truyền văn bản trực tiếp
    if ctx.args:
        content = " ".join(ctx.args)
        await _execute_text_broadcast(update, ctx, content)
        return

    # Nếu chỉ gõ /noti -> Chờ gửi tin nhắn đa phương tiện
    ctx.user_data["admin_action"] = "waiting_broadcast_content"
    await update.message.reply_text(
        "📢 <b>GỬI THÔNG BÁO BROADCAST ĐA PHƯƠNG TIỆN</b>\n\n"
        "Hãy gửi tin nhắn bạn muốn broadcast (Văn bản định dạng HTML/Markdown, Hình ảnh, Video, Voice, Premium emoji...):\n\n"
        "💡 <i>Tin nhắn tiếp theo của bạn sẽ được sao chép nguyên bản tới toàn bộ người dùng trong bot.</i>\n"
        "<i>(Gõ /notistop hoặc /cancel để huỷ)</i>",
        parse_mode=ParseMode.HTML
    )


async def notistop_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Dừng broadcast đang chạy."""
    if not is_admin(update.effective_user.id):
        return

    global is_broadcasting, stop_broadcast_flag
    if not is_broadcasting:
        await update.message.reply_text("ℹ️ Hiện tại không có tiến trình broadcast nào đang chạy.")
        return

    stop_broadcast_flag = True
    await update.message.reply_text("🛑 <b>Đã gửi lệnh dừng Broadcast!</b>\nTiến trình sẽ dừng ngay sau tin nhắn hiện tại.", parse_mode=ParseMode.HTML)


async def _execute_text_broadcast(update: Update, ctx: ContextTypes.DEFAULT_TYPE, text: str):
    global is_broadcasting, stop_broadcast_flag
    if is_broadcasting:
        await update.message.reply_text("⚠️ Đang có một tiến trình broadcast khác đang chạy. Dùng /notistop để dừng trước.")
        return

    is_broadcasting = True
    stop_broadcast_flag = False

    users = db.get_users()
    total = len(users)
    sent = 0
    failed = 0

    status_msg = await update.message.reply_text(f"🚀 Bắt đầu phát sóng tới {total} người dùng…", parse_mode=ParseMode.HTML)

    for uid_str in users.keys():
        if stop_broadcast_flag:
            break
        try:
            await ctx.bot.send_message(int(uid_str), text, parse_mode=ParseMode.HTML)
            sent += 1
            await asyncio.sleep(0.04)  # Tránh spam Telegram limits
        except Exception:
            failed += 1

    is_broadcasting = False
    if stop_broadcast_flag:
        await status_msg.edit_text(
            f"🛑 <b>ĐÃ DỪNG BROADCAST!</b>\n\n"
            f"✅ Đã gửi: <b>{sent}/{total}</b> người dùng.\n"
            f"❌ Thất bại/Chặn bot: <b>{failed}</b> người dùng.",
            parse_mode=ParseMode.HTML
        )
    else:
        await status_msg.edit_text(
            f"🎉 <b>BROADCAST HOÀN TẤT THÀNH CÔNG!</b>\n\n"
            f"✅ Đã gửi: <b>{sent}/{total}</b> người dùng.\n"
            f"❌ Thất bại/Chặn bot: <b>{failed}</b> người dùng.",
            parse_mode=ParseMode.HTML
        )


async def _execute_media_broadcast(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Sao chép toàn bộ tin nhắn đa phương tiện sang tất cả user (copy_message)."""
    global is_broadcasting, stop_broadcast_flag
    if is_broadcasting:
        await update.message.reply_text("⚠️ Đang có một tiến trình broadcast khác đang chạy. Dùng /notistop để dừng trước.")
        return

    is_broadcasting = True
    stop_broadcast_flag = False

    users = db.get_users()
    total = len(users)
    sent = 0
    failed = 0

    from_chat_id = update.effective_chat.id
    message_id = update.message.message_id

    status_msg = await update.message.reply_text(f"🚀 Bắt đầu phát sóng đa phương tiện tới {total} người dùng…", parse_mode=ParseMode.HTML)

    for uid_str in users.keys():
        if stop_broadcast_flag:
            break
        try:
            await ctx.bot.copy_message(
                chat_id=int(uid_str),
                from_chat_id=from_chat_id,
                message_id=message_id
            )
            sent += 1
            await asyncio.sleep(0.05)
        except Exception:
            failed += 1

    is_broadcasting = False
    if stop_broadcast_flag:
        await status_msg.edit_text(
            f"🛑 <b>ĐÃ DỪNG BROADCAST ĐA PHƯƠNG TIỆN!</b>\n\n"
            f"✅ Đã gửi: <b>{sent}/{total}</b> người dùng.\n"
            f"❌ Thất bại/Chặn bot: <b>{failed}</b> người dùng.",
            parse_mode=ParseMode.HTML
        )
    else:
        await status_msg.edit_text(
            f"🎉 <b>BROADCAST ĐA PHƯƠNG TIỆN HOÀN TẤT!</b>\n\n"
            f"✅ Đã gửi: <b>{sent}/{total}</b> người dùng.\n"
            f"❌ Thất bại/Chặn bot: <b>{failed}</b> người dùng.",
            parse_mode=ParseMode.HTML
        )


# ── XỬ LÝ TIN NHẮN TỪ ADMIN KHI ĐANG Ở TRẠNG THÁI CHỜ ─────────────────────────

async def handle_admin_text_input(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Hứng các tin nhắn text hoặc media từ Admin khi có action đang chờ."""
    if not is_admin(update.effective_user.id):
        return

    action = ctx.user_data.get("admin_action")
    if not action:
        return

    # 1. Chờ nội dung broadcast
    if action == "waiting_broadcast_content":
        ctx.user_data.pop("admin_action", None)
        await _execute_media_broadcast(update, ctx)
        return

    text_input = update.message.text.strip() if update.message.text else ""
    ctx.user_data.pop("admin_action", None)

    # 1.1 Chờ nhập giá mới cho gói cước
    if action == "waiting_new_price":
        prod_key = ctx.user_data.pop("price_prod", None)
        plan_key = ctx.user_data.pop("price_plan", None)
        clean_str = text_input.replace(".", "").replace(",", "").replace("đ", "").replace("k", "000").replace("K", "000").strip()
        try:
            new_price = int(clean_str)
            if new_price < 0:
                raise ValueError()
        except Exception:
            await update.message.reply_text("❌ Giá tiền không hợp lệ. Vui lòng nhập số tiền (VD: 50000 hoặc gõ /cancel).")
            return

        ok = db.update_plan_price(prod_key, plan_key, new_price)
        if ok:
            all_pricing = db.get_all_admin_pricing()
            prod_name = all_pricing.get(prod_key, {}).get("name", prod_key)
            plan_label = all_pricing.get(prod_key, {}).get("plans", {}).get(plan_key, {}).get("label", plan_key)
            await update.message.reply_text(
                f"✅ <b>CẬP NHẬT GIÁ THÀNH CÔNG!</b>\n\n"
                f"• Dịch vụ: <b>{prod_name}</b>\n"
                f"• Gói cước: <b>{plan_label}</b>\n"
                f"• Giá mới: <b>{new_price:,}đ</b>\n\n"
                f"⚡ <i>Bảng giá mới đã được áp dụng đồng bộ ngay lập tức cho cả Web AloPremium.Shop và Bot Telegram!</i>",
                parse_mode=ParseMode.HTML,
                reply_markup=admin_prices_plans_kb(prod_key)
            )
        else:
            await update.message.reply_text("❌ Không thể cập nhật giá. Vui lòng thử lại sau.")
        return

    # 1.2 Chờ nhập Username Locket & số lượt Caption VIP cần kiểm tra/cấp
    if action == "waiting_grant_caption":
        parts_gc = [p for p in text_input.split() if p.strip()]
        if not parts_gc:
            await update.message.reply_text("⚠️ Cú pháp: <code>username [so_luot]</code> (VD: <code>camsitup 10</code>)", parse_mode=ParseMode.HTML)
            return
        ctx.args = parts_gc
        await grantcaption_cmd(update, ctx)
        return

    # 2. Chờ từ khoá tìm kiếm
    if action == "waiting_find_query":
        ctx.args = [text_input]
        await find_cmd(update, ctx)
        return

    # 3. Chờ UID reset spotify
    if action == "reset_spotify":
        ctx.args = [text_input]
        await rs_cmd(update, ctx)
        return

    # 4. Chờ tra cứu UID
    if action == "check_uid":
        msg = await update.message.reply_text(f"🔍 Đang tra cứu <code>{text_input}</code>…", parse_mode=ParseMode.HTML)
        try:
            service = "spotify" if ("spotify" in text_input.lower() or len(text_input.strip()) >= 22 and " " not in text_input.strip()) else "locket"
            sp_session_line = ""
            if service == "spotify":
                sp_uid = utils.extract_spotify_uid(text_input) or text_input
                sp_res = api.spotify_check(text_input, force_refresh=True)
                sp = api.parse_spotify_check_data(sp_res)
                uid = sp["uid"] or sp_uid
                username = sp["username"] or uid
                status = sp["status"]
                active = "Đang kích hoạt ✅" if sp["active"] else "Chưa kích hoạt / Hết hạn ❌"
                expires = sp["expires_at"] or "Chưa có"
                is_mine = sp["is_mine"]
                pkg_name = "Spotify Premium" if sp["active"] else "Chưa có gói"
                try:
                    u_res = api.parse_uid_check_data(api.check_uid_details(uid, "spotify", force_refresh=True))
                    if u_res.get("package_name"):
                        pkg_name = u_res["package_name"]
                    if is_mine is None:
                        is_mine = u_res.get("is_mine")
                except Exception:
                    pass
                mine_lbl = "Của shop ✅" if is_mine else ("Thuộc CTV khác ⚠️" if sp["active"] and is_mine is False else "Không rõ")
                bound_lbl = "🔒 Đang khóa IP" if sp["is_bound"] else "🟢 Chưa khóa IP"
                sp_session_line = (
                    f"\n📶 <b>Phiên IP:</b> {bound_lbl}\n"
                    f"📱 <b>Thiết bị:</b> <code>{sp['device_sig'] or 'N/A'}</code> | IP: <code>{sp['client_ip'] or 'N/A'}</code>"
                )
            else:
                clean_lk = utils.clean_input(text_input)
                try:
                    u_res = api.parse_uid_check_data(api.check_uid_details(clean_lk, "locket", force_refresh=True))
                except Exception:
                    r_res = api.locket_resolve(clean_lk, force_refresh=True)
                    dt_r = r_res.get("data", {}) if isinstance(r_res.get("data"), dict) else {}
                    u_res = {
                        "uid": dt_r.get("uid") or clean_lk,
                        "username": dt_r.get("username") or clean_lk,
                        "status": "INACTIVE",
                        "active": False,
                        "expires_at": None,
                        "package_name": "Chưa có gói",
                        "is_mine": None,
                    }
                uid = u_res.get("uid") or clean_lk
                username = u_res.get("username") or clean_lk
                status = u_res.get("status") or "N/A"
                active = "Đang kích hoạt ✅" if u_res.get("active") else "Chưa kích hoạt / Hết hạn ❌"
                expires = u_res.get("expires_at") or "Chưa có"
                pkg_name = u_res.get("package_name") or ("Locket Gold VIP" if u_res.get("active") else "Chưa có gói")
                is_mine = u_res.get("is_mine")
                mine_lbl = "Của shop ✅" if is_mine else ("Thuộc CTV khác ⚠️" if u_res.get("active") and is_mine is False else "Không rõ")

            result_text = (
                f"📋 <b>KẾT QUẢ TRA CỨU HỆ THỐNG:</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"👤 <b>Tài khoản:</b> <code>{username}</code>\n"
                f"🆔 <b>UID:</b> <code>{uid}</code>\n"
                f"🛠 <b>Dịch vụ:</b> <b>{service.upper()}</b>\n"
                f"📦 <b>Gói:</b> <b>{pkg_name}</b>\n"
                f"⚡ <b>Trạng thái:</b> <b>{active}</b> ({status})\n"
                f"🛡 <b>Sở hữu CTV:</b> <b>{mine_lbl}</b>\n"
                f"📅 <b>Hạn dùng:</b> <code>{expires}</code>"
                f"{sp_session_line}\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━"
            )
            await msg.edit_text(result_text, parse_mode=ParseMode.HTML)
        except Exception as e:
            await msg.edit_text(f"❌ Không tìm thấy thông tin hoặc API lỗi: <code>{e}</code>", parse_mode=ParseMode.HTML)


# ── CALLBACK ADMIN MENU ───────────────────────────────────────────────────────

async def cb_admin(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not is_admin(query.from_user.id):
        await query.answer("⛔ Không có quyền!", show_alert=True)
        return

    parts  = query.data.split(":")
    action = parts[1]

    if action == "menu":
        await query.answer()
        text, pending = build_admin_menu_text()
        await query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=admin_kb(pending)
        )

    elif action == "stats":
        await stats_cmd(update, ctx)

    elif action == "recent":
        await orders_cmd(update, ctx, filter_type="all")

    elif action == "orders":
        filter_type = parts[2] if len(parts) > 2 else "all"
        await orders_cmd(update, ctx, filter_type=filter_type)

    elif action == "balance":
        await tokens_cmd(update, ctx)

    elif action == "users_list":
        await users_cmd(update, ctx)

    elif action == "checkbank":
        await checkbank_cmd(update, ctx)

    elif action == "codes":
        await query.answer()
        codes = db.get_codes()
        lines = ["🏷 <b>DANH SÁCH MÃ GIẢM GIÁ HIỆN CÓ:</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━"]
        if not codes:
            lines.append("<i>Chưa có mã giảm giá nào.</i>")
        else:
            for c, d in codes.items():
                limit_str = f"/{d.get('max_uses')}" if d.get('max_uses', 0) > 0 else " (Vô hạn)"
                lines.append(f"• <code>{c}</code>: Giảm <b>{d.get('discount_pct')}%</b> (Đã dùng: {d.get('used_count', 0)}{limit_str})")
        lines.append("\n━━━━━━━━━━━━━━━━━━━━━━━━━")
        lines.append("➕ Tạo mã mới: <code>/addcode &lt;MÃ&gt; &lt;%_GIẢM&gt; [LƯỢT]</code>")
        lines.append("➖ Xoá mã: <code>/delcode &lt;MÃ&gt;</code>")
        await query.edit_message_text("\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=back_admin_kb())

    elif action == "find_menu":
        await query.answer()
        ctx.user_data["admin_action"] = "waiting_find_query"
        await query.edit_message_text(
            "🔍 <b>TÌM KIẾM TRONG HỆ THỐNG</b>\n\n"
            "Gửi từ khoá bạn muốn tìm:\n"
            "<i>(ID, Username, UID hoặc Mã đơn hàng)</i>\n\n"
            "<i>(Gõ /cancel để huỷ)</i>",
            parse_mode=ParseMode.HTML,
            reply_markup=back_admin_kb()
        )

    elif action == "check_uid_menu":
        await query.answer()
        ctx.user_data["admin_action"] = "check_uid"
        await query.edit_message_text(
            "🔍 <b>Tra cứu thông tin gói & trạng thái UID</b>\n\n"
            "Gửi <b>Username Locket</b>, <b>UID</b> hoặc <b>Link Spotify</b> cần kiểm tra:\n\n"
            "<i>(Gõ /cancel để huỷ)</i>",
            parse_mode=ParseMode.HTML,
            reply_markup=back_admin_kb()
        )

    elif action == "reset_menu":
        await query.answer()
        ctx.user_data["admin_action"] = "reset_spotify"
        await query.edit_message_text(
            "🔄 <b>Reset thiết bị Spotify</b>\n\n"
            "Gửi <b>UID Spotify</b> của khách cần reset:\n\n"
            "<i>(Gõ /cancel để huỷ)</i>",
            parse_mode=ParseMode.HTML,
            reply_markup=back_admin_kb()
        )

    elif action == "codes_list":
        await query.answer()
        codes = list(db.get_codes().values())
        if not codes:
            msg = (
                "🎟 <b>QUẢN LÝ MÃ GIẢM GIÁ (COUPONS)</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                "<i>Chưa có mã giảm giá nào đang hoạt động.</i>\n\n"
                "💡 Dùng lệnh: <code>/addcode [MÃ] [%GIẢM] [GIỚI_HẠN]</code>\n"
                "Ví dụ: <code>/addcode TET2026 20 50</code>"
            )
        else:
            lines = ["🎟 <b>DANH SÁCH MÃ GIẢM GIÁ ĐANG HOẠT ĐỘNG</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━"]
            for c in codes:
                limit_str = "Không giới hạn" if c.get("max_uses") == 0 else f"{c.get('used_count', 0)}/{c.get('max_uses')}"
                lines.append(f"🏷 <code>{c['code']}</code>: Giảm <b>{c['discount_pct']}%</b> (Đã dùng: {limit_str})")
            lines.append("\n━━━━━━━━━━━━━━━━━━━━━━━━━\n💡 Dùng lệnh: <code>/delcode [MÃ]</code> để xóa mã.\n💡 Hoặc quản lý trên Web: alopremium.shop/admin")
            msg = "\n".join(lines)
        await query.edit_message_text(msg, parse_mode=ParseMode.HTML, reply_markup=back_admin_kb())

    elif action == "broadcast":
        await query.answer()
        ctx.user_data["admin_action"] = "waiting_broadcast_content"
        await query.edit_message_text(
            "📢 <b>GỬI BROADCAST ĐA PHƯƠNG TIỆN</b>\n\n"
            "Hãy gửi nội dung thông báo (Văn bản, Hình ảnh, Video, Voice...) vào đây:\n\n"
            "<i>(Gõ /cancel để huỷ)</i>",
            parse_mode=ParseMode.HTML,
            reply_markup=back_admin_kb()
        )

    elif action == "edit_prices":
        await query.answer()
        all_pricing = db.get_all_admin_pricing()
        lines = [
            "💰 <b>QUẢN LÝ BẢNG GIÁ DỊCH VỤ (WEB & BOT)</b>",
            "━━━━━━━━━━━━━━━━━━━━━━━━━",
        ]
        for pk, pv in all_pricing.items():
            lines.append(f"<b>{pv.get('emoji', '')} {pv.get('name', pk)}:</b>")
            for pl_k, pl_v in pv.get("plans", {}).items():
                lines.append(f" • <b>{pl_v.get('label', pl_k)}:</b> <code>{pl_v.get('price', 0):,}đ</code>")
            lines.append("")
        lines.append("👇 <i>Chọn dịch vụ cần chỉnh sửa giá bên dưới:</i>")
        await query.edit_message_text("\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=admin_prices_overview_kb())

    elif action == "price_prod":
        await query.answer()
        prod_key = parts[2] if len(parts) > 2 else "locket"
        all_pricing = db.get_all_admin_pricing()
        prod = all_pricing.get(prod_key, {})
        lines = [
            f"✏️ <b>CHỈNH SỬA GIÁ: {prod.get('emoji', '')} {prod.get('name', prod_key)}</b>",
            "━━━━━━━━━━━━━━━━━━━━━━━━━",
        ]
        for pl_k, pl_v in prod.get("plans", {}).items():
            lines.append(f"• <b>{pl_v.get('label', pl_k)}</b> (<code>{pl_k}</code>): <b>{pl_v.get('price', 0):,}đ</b>")
        lines.append("\n👇 <i>Bấm chọn gói muốn đổi giá bên dưới:</i>")
        await query.edit_message_text("\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=admin_prices_plans_kb(prod_key))

    elif action == "setprice":
        await query.answer()
        prod_key = parts[2] if len(parts) > 2 else "locket"
        plan_key = parts[3] if len(parts) > 3 else "test"
        all_pricing = db.get_all_admin_pricing()
        prod = all_pricing.get(prod_key, {})
        plan_obj = prod.get("plans", {}).get(plan_key, {})
        ctx.user_data["admin_action"] = "waiting_new_price"
        ctx.user_data["price_prod"] = prod_key
        ctx.user_data["price_plan"] = plan_key
        await query.edit_message_text(
            f"💵 <b>NHẬP GIÁ MỚI CHO GÓI</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"• Dịch vụ: <b>{prod.get('name', prod_key)}</b>\n"
            f"• Gói cước: <b>{plan_obj.get('label', plan_key)}</b>\n"
            f"• Giá hiện tại: <b>{plan_obj.get('price', 0):,}đ</b>\n\n"
            f"👉 Hãy gửi số tiền mới (VNĐ, VD: <code>55000</code> hoặc <code>55k</code>):\n"
            f"<i>(Gõ /cancel để huỷ)</i>",
            parse_mode=ParseMode.HTML,
            reply_markup=back_admin_kb()
        )

    elif action == "reset_prices_confirm":
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup
        await query.answer()
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("✅ Xác nhận khôi phục", callback_data="admin:reset_prices_do"),
                InlineKeyboardButton("❌ Hủy", callback_data="admin:edit_prices"),
            ]
        ])
        await query.edit_message_text(
            "⚠️ <b>XÁC NHẬN KHÔI PHỤC BẢNG GIÁ MẶC ĐỊNH</b>\n\n"
            "Mọi giá tùy chỉnh (bao gồm cả gói Filter AI & Caption VIP) sẽ trở về giá gốc mặc định.\n"
            "Bạn chắc chắn muốn tiếp tục?",
            parse_mode=ParseMode.HTML,
            reply_markup=kb
        )

    elif action == "reset_prices_do":
        db.reset_default_prices()
        await query.answer("✅ Đã khôi phục bảng giá mặc định!", show_alert=True)
        await query.edit_message_text(
            "🔄 <b>ĐÃ KHÔI PHỤC TOÀN BỘ BẢNG GIÁ VỀ MẶC ĐỊNH!</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=admin_prices_overview_kb()
        )

    elif action == "sync_upstream":
        await query.answer()
        await query.edit_message_text("⏳ Đang quét kiểm tra tính năng, gói cước mới từ web chủ (locket.2707226.xyz)...", parse_mode=ParseMode.HTML)
        from order_service import sync_all_upstream_features
        rep = await asyncio.to_thread(sync_all_upstream_features, True, "", True, False, False)
        kb_rows = []
        if rep.get("pending_approval") or rep.get("has_new"):
            kb_rows.append([InlineKeyboardButton("✅ Duyệt & Áp Dụng Lên Web Ngay", callback_data="admin:approve_upstream_sync")])
            kb_rows.append([InlineKeyboardButton("🔕 Đã xem / Bỏ qua", callback_data="admin:dismiss_upstream_alert")])
        kb_rows.append([InlineKeyboardButton("🔙 Bảng điều khiển Admin", callback_data="admin:back")])
        await query.edit_message_text(
            _format_upstream_sync_tg_summary(rep),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(kb_rows),
        )

    elif action == "approve_upstream_sync":
        await query.answer()
        await query.edit_message_text("⏳ Đang duyệt và áp dụng toàn bộ cập nhật từ web chủ lên website...", parse_mode=ParseMode.HTML)
        from order_service import approve_and_apply_upstream_sync
        rep = await asyncio.to_thread(approve_and_apply_upstream_sync)
        await query.edit_message_text(
            "✅ <b>ĐÃ DUYỆT &amp; ĐỒNG BỘ LÊN WEBSITE THÀNH CÔNG!</b>\n\n" + _format_upstream_sync_tg_summary(rep),
            parse_mode=ParseMode.HTML,
            reply_markup=back_admin_kb(),
        )

    elif action == "dismiss_upstream_alert":
        from order_service import dismiss_upstream_alert
        await asyncio.to_thread(dismiss_upstream_alert)
        await query.answer("🔕 Đã đánh dấu đã xem!", show_alert=False)
        await query.edit_message_text(
            "🔕 <b>Đã đánh dấu đã xem thông báo cập nhật mới từ locket.2707226.xyz.</b>\n"
            "<i>Thông số gói trên shop vẫn được giữ nguyên. Khi nào muốn đồng bộ, hãy dùng lệnh /sync hoặc vào Web Admin.</i>",
            parse_mode=ParseMode.HTML,
            reply_markup=back_admin_kb(),
        )

    elif action == "clear_cache":
        res_c = api.clear_all_caches()
        try:
            db.apply_custom_prices()
        except Exception:
            pass
        cnt_c = res_c.get("cleared_lookups", 0)
        await query.answer(f"✅ Đã xóa cache API ({cnt_c} mục tra cứu)!", show_alert=True)
        await query.edit_message_text(
            f"🧹 <b>ĐÃ XÓA TOÀN BỘ BỘ NHỚ ĐỆM API CTV</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"• Đã làm mới <b>{cnt_c}</b> cache tra cứu UID/Spotify (30s)\n"
            f"• Đã làm mới cache số dư Coin, danh sách UID, Frames, LUTs, Symbols & Bảng giá.",
            parse_mode=ParseMode.HTML,
            reply_markup=back_admin_kb()
        )

    elif action == "grant_caption_menu":
        await query.answer()
        ctx.user_data["admin_action"] = "waiting_grant_caption"
        await query.edit_message_text(
            "🎁 <b>XEM / CẤP THÊM LƯỢT CAPTION VIP</b>\n\n"
            "Hãy gửi <b>Username Locket</b> và tùy chọn <b>số lượt muốn cộng</b>:\n"
            "• Kiểm tra quota hiện tại: <code>camsitup</code>\n"
            "• Cộng thêm 10 lượt VIP: <code>camsitup 10</code>\n\n"
            "<i>(Gõ /cancel để huỷ)</i>",
            parse_mode=ParseMode.HTML,
            reply_markup=back_admin_kb()
        )

    elif action == "toggle_free":
        new_state = not db.is_free_tier_enabled()
        db.set_free_tier_enabled(new_state)
        await query.answer(
            "✅ Đã MỞ gói Locket Gold Free 0đ!" if new_state else "🚫 Đã TẠM ĐÓNG gói Locket Gold Free 0đ!",
            show_alert=True,
        )
        text, pending = build_admin_menu_text()
        await query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=admin_kb(pending),
        )

    elif action == "mm":
        skey = parts[2] if len(parts) > 2 else ""
        from order_service import get_pending_wallet_tx, execute_order_activation
        info = get_pending_wallet_tx(skey)
        if not info:
            await query.answer("⚠️ Giao dịch gợi ý đã hết hạn bộ nhớ tạm, hãy duyệt trong Web Admin → Đối Soát.", show_alert=True)
            return
        oid = info["order_id"]
        od = db.get_order(oid)
        if not od:
            await query.answer("❌ Không tìm thấy đơn hàng.", show_alert=True)
            return
        if od.get("status") == "done":
            await query.answer("✅ Đơn này đã được duyệt trước đó rồi!", show_alert=True)
            await query.edit_message_text(f"✅ Đơn <code>{escape(od.get('order_id') or oid)}</code> đã được kích hoạt.", parse_mode=ParseMode.HTML)
            return
        await query.answer("⏳ Đang duyệt và kích hoạt...")
        db.register_order_payment(oid, info["tx_id"], info["amount"], on_time=True)
        promoted_od = db.get_order(oid) or od
        real_oid = str(promoted_od.get("order_id") or oid)
        ok, act_msg = await execute_order_activation(ctx.bot, real_oid)
        if ok:
            await query.edit_message_text(
                f"✅ <b>ĐÃ KHỚP GIAO DỊCH {escape(info.get('wallet', 'MOMO').upper())} &amp; KÍCH HOẠT THÀNH CÔNG!</b>\n"
                f"• Mã đơn: <code>{escape(real_oid)}</code>\n"
                f"• Số tiền: <b>{utils.fmt_price(int(round(info['amount'])))}</b>",
                parse_mode=ParseMode.HTML,
            )
        else:
            await query.edit_message_text(
                f"⚠️ <b>Đã nhận tiền cho đơn <code>{escape(real_oid)}</code> nhưng kích hoạt gặp lỗi:</b>\n<code>{escape(str(act_msg))}</code>",
                parse_mode=ParseMode.HTML,
                reply_markup=admin_approval_kb(real_oid),
            )

    elif action == "mmx":
        skey = parts[2] if len(parts) > 2 else ""
        from order_service import dismiss_pending_wallet_tx
        info = dismiss_pending_wallet_tx(skey)
        await query.answer("Đã bỏ qua giao dịch gợi ý.")
        amt_txt = utils.fmt_price(int(round(info["amount"]))) if info and info.get("amount") else ""
        await query.edit_message_text(
            f"🗑 <i>Đã bỏ qua gợi ý giao dịch MoMo/Ví {escape(amt_txt)}. Nếu cần đối soát lại, vào Web Admin → Đối Soát Bank.</i>",
            parse_mode=ParseMode.HTML,
        )

    elif action == "close":
        await query.answer()
        await query.edit_message_text("🏠 <i>Đã đóng bảng điều khiển Admin. Gõ /admin để mở lại.</i>", parse_mode=ParseMode.HTML)


# ═══════════════════════════════════════════════════════════════════════════════
#  DUYỆT & TỪ CHỐI ĐƠN HÀNG
# ═══════════════════════════════════════════════════════════════════════════════

async def cb_admin_approve(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not is_admin(query.from_user.id):
        await query.answer("⛔ Bạn không có quyền duyệt!", show_alert=True)
        return
    await query.answer()
    order_id = query.data.split(":")[1]
    order = db.get_order(order_id)
    if not order:
        await query.edit_message_text("❌ Không tìm thấy đơn hàng.")
        return
    if order["status"] == "done":
        await query.answer("Đơn này đã được duyệt rồi!", show_alert=True)
        return

    from order_service import execute_order_activation, resolve_order_product_meta, format_activation_failure_hint
    pv, plnv = resolve_order_product_meta(order)

    memo_code = utils.format_bank_memo(order_id) or f"ORDER_{order_id}"
    await query.edit_message_text(
        f"⏳ Đang kích hoạt gói cho đơn <code>{escape(memo_code)}</code>…",
        parse_mode=ParseMode.HTML
    )

    ok, act_msg = await execute_order_activation(ctx.bot, order_id)
    if ok:
        # Xóa tin nhắn đơn hàng cũ (có nút Duyệt/Từ chối) để tránh nhầm lẫn
        try:
            await query.message.delete()
        except Exception:
            pass
        # Gửi tin nhắn xác nhận mới (không có nút bấm)
        try:
            if order.get("is_all_in_one") and order.get("standalone_app_name"):
                disp_prod_name = str(order.get("standalone_app_name"))
            elif order.get("standalone_app") and order.get("standalone_app_name"):
                disp_prod_name = f"{order.get('standalone_app_name')} (Mua riêng)"
            else:
                disp_prod_name = str(pv["name"])
            price_val = int(order.get("price") or 0)
            price_note = ""
            if price_val <= 0:
                if order.get("discount_code"):
                    price_note = f" (Mã: <code>{escape(str(order.get('discount_code')))}</code>)"
                else:
                    price_note = " (⚠️ Đơn 0đ — kiểm tra giá gói trong Admin)"
            await ctx.bot.send_message(
                chat_id=query.message.chat_id,
                text=(
                    f"✅ <b>ĐÃ DUYỆT ĐƠN HÀNG THÀNH CÔNG!</b>\n\n"
                    f"🧾 Mã đơn: <code>{escape(memo_code)}</code>\n"
                    f"👤 Khách: @{escape(str(order.get('username') or ''))} (ID: <code>{order['user_id']}</code>)\n"
                    f"📦 Gói: {pv['emoji']} {escape(disp_prod_name)} ({escape(str(plnv['label']))})\n"
                    f"🎯 Tài khoản: <b>{escape(str(order.get('display_name') or ''))}</b> (<code>{escape(str(order.get('uid') or ''))}</code>)\n"
                    f"💰 Đã nhận: <b>{utils.fmt_price(price_val)}</b>{price_note}\n\n"
                    f"🎉 <i>Hệ thống đã kích hoạt và gửi đầy đủ cấu hình cho khách!</i>"
                ),
                parse_mode=ParseMode.HTML
            )
        except Exception as e_send:
            logger.warning(f"Could not send activation confirmation: {e_send}")
    else:
        from keyboards import admin_approval_kb
        acc_info = order.get('display_name') or order.get('uid') or 'Không rõ'
        hint_html = format_activation_failure_hint(str(act_msg or ''), order_id)
        await query.edit_message_text(
            f"❌ <b>Duyệt đơn thất bại (Lỗi API)!</b>\n\n"
            f"🧾 Mã đơn: <code>{escape(memo_code)}</code>\n"
            f"👤 Khách: @{escape(str(order.get('username', 'N/A')))} \n"
            f"🎯 Tài khoản khách đã gửi: <code>{escape(str(acc_info))}</code>\n"
            f"⚠️ Chi tiết lỗi: <code>{escape(str(act_msg or ''))}</code>\n\n"
            f"{hint_html}",
            parse_mode=ParseMode.HTML,
            reply_markup=admin_approval_kb(order_id)
        )
    return


async def cb_admin_reject(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not is_admin(query.from_user.id):
        await query.answer("⛔ Bạn không có quyền!", show_alert=True)
        return
    await query.answer()
    order_id = query.data.split(":")[1]
    order = db.get_order(order_id)
    if not order:
        await query.edit_message_text("❌ Không tìm thấy đơn hàng.")
        return

    if not db.update_order(order_id, expected_statuses=db.UNPAID_ORDER_STATUSES, status="rejected"):
        await query.message.reply_text("Đơn đã chuyển trạng thái. Hãy kiểm tra giao dịch trước khi xử lý.")
        return
    memo_code = utils.format_bank_memo(order_id) or f"ORDER_{order_id}"
    await query.edit_message_text(
        f"🚫 Đã <b>TỪ CHỐI</b> đơn hàng <code>{escape(memo_code)}</code> của @{escape(str(order.get('username') or ''))}.",
        parse_mode=ParseMode.HTML
    )

    from config import SUPPORT_USERNAME
    try:
        await ctx.bot.send_message(
            order["user_id"],
            f"🚫 Đơn hàng <code>{escape(memo_code)}</code> chưa được xác nhận thanh toán.\n"
            f"Nếu bạn đã chuyển khoản, vui lòng liên hệ @{SUPPORT_USERNAME} kèm ảnh biên lai để được hỗ trợ.",
            parse_mode=ParseMode.HTML
        )
    except Exception:
        pass


# ── /coin & /balance: Tra cứu số dư Coin CTV ─────────────────────────────────

async def coin_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Tra cứu số dư Coin CTV và trạng thái tài khoản API (GET /api/keys/me)."""
    if not is_admin(update.effective_user.id):
        return

    msg = await update.message.reply_text("⏳ Đang tra cứu số dư tài khoản CTV từ hệ thống API...", parse_mode=ParseMode.HTML)
    try:
        res = api.get_account_info()
        data = res.get("data", res)
        username = data.get("username", "CTV")
        balance = data.get("coinBalance", data.get("balanceCoin", 0))
        is_activated = data.get("isActivated", False)
        dns_slug = str(data.get("dnsSlug") or getattr(config, "DNS_SLUG", "") or "").strip()
        dns_name = str(data.get("dnsName") or "").strip()
        dns_desc = str(data.get("dnsDesc") or "").strip()
        status_text = "🟢 Đã kích hoạt" if is_activated else "🔴 Chưa kích hoạt (HTTP 403)"
        warn_text = ""
        if not is_activated:
            warn_text += "\n🚨 <b>Cảnh báo:</b> Cần nạp tối thiểu 150.000đ trên web chủ để kích hoạt tài khoản CTV!"
        if float(balance or 0) < 15:
            warn_text += "\n⚠️ <b>Cảnh báo:</b> Số dư dưới 15 Coin, hãy nạp thêm Coin để tránh đơn hàng báo lỗi 402!"

        dns_brand_line = ""
        if dns_name or dns_slug:
            dns_brand_line = f"\n🪪 <b>DNS Brand:</b> <code>{dns_name or 'CTV'}</code> (slug: <code>{dns_slug or '---'}</code>)"
        if dns_desc:
            dns_brand_line += f"\n📝 <b>Mô tả DNS:</b> <i>{dns_desc}</i>"

        text = (
            f"🪙 <b>THÔNG TIN TÀI KHOẢN CTV (locket.2707226.xyz)</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 <b>Tên CTV:</b> <code>{username}</code>\n"
            f"💰 <b>Số dư Coin:</b> <b>{balance} Coin</b> ({utils.fmt_price(float(balance or 0) * 1000)})\n"
            f"🛡️ <b>Trạng thái:</b> {status_text}{dns_brand_line}\n"
            f"🌐 <b>API URL:</b> <code>{config.API_BASE_URL}</code>"
            f"{warn_text}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"💡 <i>Mỗi đơn kích hoạt Locket/Spotify sẽ tự động trừ Coin tương ứng. Nếu Coin sắp hết hãy nạp thêm trên Dashboard!</i>"
        )
        await msg.edit_text(text, parse_mode=ParseMode.HTML)
    except Exception as e:
        await msg.edit_text(f"❌ Không thể tra cứu số dư CTV: <code>{e}</code>", parse_mode=ParseMode.HTML)


# ── /packages: Tra cứu danh sách gói từ máy chủ API ──────────────────────────

async def packages_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Tra cứu bảng giá Coin và mã gói cước trực tiếp từ API (GET /api/packages)."""
    if not is_admin(update.effective_user.id):
        return

    msg = await update.message.reply_text("⏳ Đang lấy bảng giá gói cước từ máy chủ API...", parse_mode=ParseMode.HTML)
    try:
        res = api.get_packages("all")
        data = res.get("data", [])
        lines = [
            "📦 <b>DANH SÁCH GÓI CƯỚC & GIÁ COIN TRÊN MÁY CHỦ API</b>",
            "━━━━━━━━━━━━━━━━━━━━━━━━━"
        ]
        for p in data:
            code = p.get("code")
            name = p.get("name")
            days = p.get("durationDays", 0)
            coin = p.get("priceCoin", 0)
            lines.append(f"• <b>{code}</b>: {name} ({days} ngày) ➔ <b>{coin} Coin</b>")
        lines.append("\n💡 <i>Mã gói này tương ứng với cấu hình trong config.py.</i>")
        await msg.edit_text("\n".join(lines), parse_mode=ParseMode.HTML)
    except Exception as e:
        await msg.edit_text(f"❌ Không thể lấy danh sách gói: <code>{e}</code>", parse_mode=ParseMode.HTML)

# ── /duyet: Lệnh duyệt đơn hàng bằng tay cho Admin ───────────────────────────

async def duyet_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Admin duyệt đơn bằng lệnh: /duyet <order_id> [username_mới]"""
    if not is_admin(update.effective_user.id):
        return
    if not ctx.args:
        await update.message.reply_text(
            "⚠️ <b>Cú pháp duyệt đơn:</b>\n"
            "• Duyệt theo mã: <code>/duyet NZ9408B5</code>\n"
            "• Sửa username sai & duyệt lại ngay: <code>/duyet NZ9408B5 username_đúng</code>",
            parse_mode=ParseMode.HTML
        )
        return

    raw_arg = ctx.args[0].strip()
    raw_id = raw_arg if db.get_order(raw_arg) else utils.extract_order_id(raw_arg)
    order = db.get_order(raw_id)
    if not order:
        await update.message.reply_text(f"❌ Không tìm thấy đơn hàng <code>{utils.format_bank_memo(raw_id) or raw_id}</code>.", parse_mode=ParseMode.HTML)
        return

    # Nếu admin truyền kèm username mới để sửa lỗi khách gõ sai
    if len(ctx.args) >= 2:
        raw_acc = ctx.args[1]
        if order.get("product") == "spotify":
            new_acc = utils.extract_spotify_uid(raw_acc) or utils.clean_input(raw_acc)
        else:
            new_acc = utils.clean_input(raw_acc).lstrip("@")
        upd_fields = {
            "uid": new_acc,
            "identifier": new_acc,
            "account_target": new_acc,
            "display_name": new_acc,
        }
        if order.get("product") in ("locket", "combo", "locket_spotify", "locket_ai", "filter_topup", "caption_pack", "studio_caption", "apps_upgrade"):
            upd_fields["locket_username"] = new_acc
        if order.get("product") in ("combo", "locket_spotify") and len(ctx.args) >= 3:
            sp_new = utils.extract_spotify_uid(ctx.args[2]) or utils.clean_input(ctx.args[2])
            upd_fields["spotify_uid"] = sp_new
            upd_fields["spotify_target"] = sp_new
            upd_fields["spotify_username"] = sp_new
        memo_code = utils.format_bank_memo(raw_id) or f"ORDER_{raw_id}"
        db.update_order(raw_id, **upd_fields)
        order.update(upd_fields)
        await update.message.reply_text(f"📝 <b>Đã sửa tài khoản đơn {escape(memo_code)} thành:</b> <code>{escape(str(new_acc))}</code>", parse_mode=ParseMode.HTML)

    memo_code = utils.format_bank_memo(raw_id) or f"ORDER_{raw_id}"
    from order_service import execute_order_activation, format_activation_failure_hint
    msg = await update.message.reply_text(f"⏳ Đang kích hoạt đơn <code>{escape(memo_code)}</code>...", parse_mode=ParseMode.HTML)
    ok, res = await execute_order_activation(ctx.bot, raw_id)
    if ok:
        await msg.edit_text(f"✅ Đã duyệt thành công đơn <code>{escape(memo_code)}</code> cho @{escape(str(order.get('username') or 'khách'))}!", parse_mode=ParseMode.HTML)
    else:
        hint_html = format_activation_failure_hint(str(res or ''), raw_id)
        await msg.edit_text(
            f"❌ <b>Kích hoạt thất bại:</b> <code>{escape(str(res or ''))}</code>\n\n"
            f"{hint_html}",
            parse_mode=ParseMode.HTML
        )


async def setprice_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Lệnh nhanh đổi giá gói cước: /setprice [dịch_vụ] [gói] [giá]"""
    if not is_admin(update.effective_user.id):
        return
    args = ctx.args or []
    if len(args) == 3:
        prod_key, plan_key, price_raw = args[0].lower(), args[1].lower(), args[2]
        clean_str = price_raw.replace(".", "").replace(",", "").replace("đ", "").replace("k", "000").replace("K", "000").strip()
        try:
            new_price = int(clean_str)
            if new_price < 0:
                raise ValueError()
        except Exception:
            await update.message.reply_text("❌ Số tiền không hợp lệ.")
            return

        ok = db.update_plan_price(prod_key, plan_key, new_price)
        if ok:
            await update.message.reply_text(
                f"✅ Đã đổi giá <b>{prod_key.upper()} - {plan_key}</b> thành <b>{new_price:,}đ</b> (Đồng bộ Web & Bot)!",
                parse_mode=ParseMode.HTML
            )
        else:
            await update.message.reply_text(f"❌ Không tìm thấy dịch vụ hoặc gói cước: {prod_key} {plan_key}")
        return

    # Nếu không truyền tham số: Hiển thị bảng giá & menu chọn
    all_pricing = db.get_all_admin_pricing()
    text = (
        "💰 <b>QUẢN LÝ BẢNG GIÁ DỊCH VỤ (WEB & BOT)</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "Bảng giá hiện tại đang áp dụng đồng bộ trên cả Web và Bot:\n\n"
    )
    for pk, pv in all_pricing.items():
        text += f"<b>{pv.get('emoji', '')} {pv.get('name', pk)}:</b>\n"
        for pl_k, pl_v in pv.get("plans", {}).items():
            pkg_note = f" ({pl_v.get('packageCode')})" if pl_v.get("packageCode") else ""
            text += f" • <b>{pl_v.get('label', pl_k)}:</b> <code>{pl_v.get('price', 0):,}đ</code>{pkg_note}\n"
        text += "\n"
    text += (
        "━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "👉 <i>Bấm nút bên dưới để chọn gói cần sửa giá, hoặc gõ nhanh:</i>\n"
        "<code>/setprice locket test 10000</code> hoặc <code>/setprice filter_topup 20 7000</code>"
    )
    await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=admin_prices_overview_kb())


def _format_upstream_sync_tg_summary(rep: dict) -> str:
    cnts = rep.get("counts") or {}
    wn = rep.get("whats_new") or {}
    lines = [
        "✅ <b>ĐỒNG BỘ TOÀN DIỆN WEB CHỦ HOÀN TẤT!</b>\n",
        f"• Tài khoản UID đã đồng bộ: <b>{cnts.get('orders_synced', 0)}</b>",
        f"• Gói cước API: <b>{cnts.get('packages', 0)}</b>",
        f"• Bộ lọc màu LUT: <b>{cnts.get('sample_luts', 0)} mẫu + {cnts.get('custom_filters', 0)} custom</b>",
        f"• SF Symbols: <b>{cnts.get('symbols', 0)}</b> ({cnts.get('symbol_categories', 0)} nhóm)",
        f"• Khung Widget Live: <b>{cnts.get('ctv_frames', 0)}</b> · Brand Captions: <b>{cnts.get('brand_captions', 0)}</b>",
    ]
    if rep.get("has_new"):
        if rep.get("pending_approval"):
            lines.append("\n🔔 <b>PHÁT HIỆN CÁI MỚI (ĐANG CHỜ BẠN XÁC NHẬN TRƯỚC KHI ÁP DỤNG):</b>")
        else:
            lines.append("\n✨ <b>PHÁT HIỆN CÁI MỚI TỪ LOCKET.2707226.XYZ:</b>")
        if wn.get("new_packages"):
            lines.append("• Gói mới: " + ", ".join(f"<code>{p.get('code')}</code>" for p in wn["new_packages"][:8]))
        if wn.get("new_services"):
            lines.append("• Dịch vụ mới: " + ", ".join(str(s) for s in wn["new_services"][:6]))
        if wn.get("new_luts"):
            lines.append(f"• +{len(wn['new_luts'])} bộ lọc màu LUT mới")
        if wn.get("new_symbol_categories"):
            lines.append(f"• +{len(wn['new_symbol_categories'])} nhóm SF Symbol mới")
        if wn.get("new_frames"):
            lines.append(f"• +{len(wn['new_frames'])} khung widget mới")
        if wn.get("new_captions"):
            lines.append(f"• +{len(wn['new_captions'])} Brand Caption mới")
        if wn.get("updated_packages"):
            lines.append(f"• {len(wn['updated_packages'])} gói thay đổi thời hạn / giá Coin")
        lines.append("👉 Bấm nút Duyệt hoặc mở Web Admin → tab <b>API CTV &amp; Coin</b> để xem chi tiết.")
    else:
        lines.append("\n🟢 Hệ thống đang đồng bộ mới nhất với web chủ.")
    return "\n".join(lines)


async def sync_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Admin gõ /sync để quét kiểm tra cái mới & đồng bộ tài khoản từ web chủ"""
    if not is_admin(update.effective_user.id):
        return
    msg = await update.message.reply_text("⏳ Đang quét kiểm tra tính năng, gói cước mới từ web chủ...", parse_mode=ParseMode.HTML)
    from order_service import sync_all_upstream_features
    rep = await asyncio.to_thread(sync_all_upstream_features, True, "", True, False, False)
    kb = None
    if rep.get("pending_approval") or rep.get("has_new"):
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ Duyệt & Áp Dụng Lên Web Ngay", callback_data="admin:approve_upstream_sync")],
            [InlineKeyboardButton("🔕 Đã xem", callback_data="admin:dismiss_upstream_alert")],
        ])
    await msg.edit_text(_format_upstream_sync_tg_summary(rep), parse_mode=ParseMode.HTML, reply_markup=kb)


async def syncapps_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Admin gõ /syncapps để đối chiếu đơn Bot+Web với Web Chính và tự động BẬT đúng app đã mua / TẮT app chưa mua."""
    if not is_admin(update.effective_user.id):
        return
    msg = await update.message.reply_text("⏳ Đang đối chiếu toàn bộ tài khoản (Active + Hết hạn) và trạng thái App trên DNS V2...")
    from order_service import reconcile_all_uid_apps
    rep = await asyncio.to_thread(reconcile_all_uid_apps, True, False)
    lines = [
        "🛡 <b>KẾT QUẢ CHUẨN HÓA BẬT / TẮT APP KHÁCH HÀNG</b>",
        "━━━━━━━━━━━━━━━━━━━━━━━━━",
        f"• Tổng UID đã quét (Active + Hết hạn): <b>{rep.get('checked', 0)}</b>",
        f"• Đã đúng sẵn từ trước: <b>{rep.get('already_ok', 0)}</b>",
        f"• Vừa chuẩn hóa: <b>{rep.get('fixed', 0)}</b> (Hết hạn vừa TẮT: <b>{rep.get('expired_turned_off', 0)}</b>/{rep.get('expired_checked', 0)})",
        f"• Lỗi (nếu có): <b>{rep.get('failed', 0)}</b>",
    ]
    details = rep.get("details") or []
    if details:
        lines.append("\n📋 <b>Một số tài khoản vừa xử lý:</b>")
        for row in details[:12]:
            u_name = escape(str(row.get("username") or row.get("uid") or ""))
            pkg = escape(str(row.get("package") or ""))
            if row.get("status") == "fixed":
                off_txt = ", ".join(row.get("turned_off") or []) or "—"
                if row.get("expired"):
                    lines.append(f"• 🔴 <b>@{u_name}</b> [HẾT HẠN] ({pkg}): đã TẮT [<code>{escape(off_txt)}</code>]")
                else:
                    on_txt = ", ".join(row.get("desired_on") or []) or "—"
                    lines.append(f"• <b>@{u_name}</b> ({pkg}): giữ BẬT [<code>{escape(on_txt)}</code>] · đã TẮT [<code>{escape(off_txt)}</code>]")
            else:
                lines.append(f"• ⚠️ <b>@{u_name}</b>: {escape(str(row.get('error') or 'lỗi'))}")
    await msg.edit_text("\n".join(lines)[:4000], parse_mode=ParseMode.HTML)


async def clearcache_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Admin gõ /clearcache để xóa toàn bộ cache API CTV 30s và làm mới bảng giá."""
    if not is_admin(update.effective_user.id):
        return
    res_c = api.clear_all_caches()
    try:
        db.apply_custom_prices()
    except Exception:
        pass
    await update.message.reply_text(
        f"🧹 <b>ĐÃ XÓA TOÀN BỘ CACHE API & BẢNG GIÁ!</b>\n"
        f"• Số mục lookup vừa xóa: <b>{res_c.get('cleared_lookups', 0)}</b>\n"
        f"• Đã làm mới cache Account Coin, UID list, Frames, LUTs & Symbols.",
        parse_mode=ParseMode.HTML
    )


async def grantcaption_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Admin kiểm tra hoặc cộng lượt Caption VIP: /grantcaption <username_locket> [số_lượt]"""
    if not is_admin(update.effective_user.id):
        return
    args = ctx.args or []
    if not args:
        await update.message.reply_text(
            "🎁 <b>QUẢN LÝ QUOTA CAPTION VIP STUDIO</b>\n"
            "• Kiểm tra quota: <code>/grantcaption camsitup</code>\n"
            "• Cộng thêm lượt: <code>/grantcaption camsitup 10</code>",
            parse_mode=ParseMode.HTML
        )
        return

    raw_ident = utils.clean_input(args[0]).lstrip("@")
    extra_qty = 0
    if len(args) >= 2:
        try:
            extra_qty = int(args[1])
            if not (1 <= extra_qty <= 1000):
                raise ValueError()
        except Exception:
            await update.message.reply_text("❌ Số lượt cộng thêm phải từ 1 đến 1000.")
            return

    msg = await update.message.reply_text(f"⏳ Đang tra cứu Locket <code>@{raw_ident}</code>...", parse_mode=ParseMode.HTML)
    resolved_uid = raw_ident
    resolved_uname = raw_ident
    try:
        u_info = api.parse_uid_check_data(api.check_uid_details(raw_ident, "locket", force_refresh=True))
        if u_info.get("uid"):
            resolved_uid = u_info["uid"]
        if u_info.get("username"):
            resolved_uname = u_info["username"]
    except Exception:
        try:
            r_res = api.locket_resolve(raw_ident, force_refresh=True)
            r_dt = r_res.get("data", {}) if isinstance(r_res.get("data"), dict) else {}
            resolved_uid = str(r_dt.get("uid") or resolved_uid).strip()
            resolved_uname = str(r_dt.get("username") or resolved_uname).strip()
        except Exception:
            pass

    if extra_qty > 0:
        import uuid as _uuid
        q_info = db.add_caption_quota(
            uid=resolved_uid,
            extra_captions=extra_qty,
            username=resolved_uname,
            order_id=f"BOT_ADMIN_{update.effective_user.id}_{_uuid.uuid4().hex[:6]}",
        )
        title = f"✅ <b>ĐÃ CỘNG +{extra_qty} CAPTION VIP!</b>"
    else:
        q_info = db.get_caption_quota_info(resolved_uid, resolved_uname)
        title = "📊 <b>THÔNG TIN QUOTA CAPTION VIP</b>"

    await msg.edit_text(
        f"{title}\n━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 Username: <b>@{resolved_uname}</b>\n"
        f"🆔 UID: <code>{resolved_uid}</code>\n"
        f"🎁 Miễn phí gốc: <b>{q_info.get('free_quota', 5)}</b>\n"
        f"💎 Đã cộng / mua thêm: <b>+{q_info.get('extra_quota', 0)}</b>\n"
        f"📈 Tổng giới hạn: <b>{q_info.get('total_quota', 5)}</b> caption\n"
        f"💡 <i>Ghi nhận bởi Quota Tracker AloPremium</i>",
        parse_mode=ParseMode.HTML
    )

