"""
Zalo Bot Platform integration (bot-api.zaloplatforms.com).
Hỗ trợ cả chat 1-1 lẫn Nhóm Zalo (bóc @mention, nhận diện result.chat/message.chat),
gọi nhanh bằng tiền tố '/', tra cứu VIP, lấy lại QR/link DNS, tạo đơn VietQR ngay trong Zalo,
và phản hồi khi khách gửi ảnh chụp màn hình.
"""

from collections import deque
import hmac
import logging
import re
import threading
import time
import urllib.parse
import httpx

import api_client
import config
import database as db
import utils

logger = logging.getLogger(__name__)

_ZALO_API_BASE = "https://bot-api.zaloplatforms.com"
_zalo_client: httpx.Client | None = None
_zalo_lock = threading.Lock()
_SEEN_MSG_IDS: deque[str] = deque(maxlen=500)
_WATCHING_ZALO_ORDERS: set[str] = set()


def _get_zalo_http_client() -> httpx.Client:
    global _zalo_client
    is_closed = bool(getattr(_zalo_client, "is_closed", False)) if _zalo_client is not None else True
    if _zalo_client is None or is_closed:
        _zalo_client = httpx.Client(
            timeout=10.0,
            limits=httpx.Limits(max_keepalive_connections=4, max_connections=8),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
    return _zalo_client


def verify_webhook_secret(req_secret: str) -> bool:
    """Xác thực header X-Bot-Api-Secret-Token từ Zalo Bot Platform."""
    expected = str(getattr(config, "ZALO_WEBHOOK_SECRET", "") or "").strip()
    provided = str(req_secret or "").strip()
    if not expected or not provided:
        return False
    return hmac.compare_digest(provided, expected)


def send_zalo_message(chat_id: str, text: str) -> bool:
    """Gửi tin nhắn văn bản phản hồi cho người dùng hoặc nhóm qua Zalo Bot API."""
    token = str(getattr(config, "ZALO_BOT_TOKEN", "") or "").strip()
    cid = str(chat_id or "").strip()
    msg_txt = str(text or "").strip()
    if not token or not cid or not msg_txt:
        return False

    url = f"{_ZALO_API_BASE}/bot{token}/sendMessage"
    try:
        r = _get_zalo_http_client().post(url, json={"chat_id": cid, "text": msg_txt[:2000]})
        if r.status_code == 200:
            data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            if not isinstance(data, dict) or data.get("ok", True):
                return True
        logger.warning("Zalo sendMessage non-OK (%s): %s", r.status_code, r.text[:200])
        return False
    except Exception as e:
        logger.warning("Zalo sendMessage error: %s", e)
        return False


def send_zalo_photo(chat_id: str, photo_url: str, caption: str = "") -> bool:
    """Gửi ảnh (VietQR, QR cài DNS, QR nhóm hỗ trợ) qua Zalo Bot API."""
    token = str(getattr(config, "ZALO_BOT_TOKEN", "") or "").strip()
    cid = str(chat_id or "").strip()
    p_url = str(photo_url or "").strip()
    if not token or not cid or not p_url:
        return False

    url = f"{_ZALO_API_BASE}/bot{token}/sendPhoto"
    payload = {"chat_id": cid, "photo": p_url}
    if caption:
        payload["caption"] = str(caption).strip()[:2000]
    try:
        r = _get_zalo_http_client().post(url, json=payload)
        if r.status_code == 200:
            data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            if not isinstance(data, dict) or data.get("ok", True):
                return True
        logger.warning("Zalo sendPhoto non-OK (%s): %s", r.status_code, r.text[:200])
        return False
    except Exception as e:
        logger.warning("Zalo sendPhoto error: %s", e)
        return False


def _web_base() -> str:
    return str(getattr(config, "WEBSITE_URL", "https://alopremium.shop") or "https://alopremium.shop").rstrip("/")


def _qr_image_url(data_str: str) -> str:
    return f"{_web_base()}/api/qr?data={urllib.parse.quote(str(data_str or '').strip(), safe='')}"


def _build_main_menu_text(display_name: str = "", is_group: bool = False) -> str:
    greet = f"Chào {display_name}! " if display_name else "Xin chào! "
    group_note = (
        "\n💡 Trong nhóm Zalo: hãy Trả lời (Reply) tin nhắn này hoặc tag @AloPremiumShop + lệnh `/`."
        if is_group else ""
    )
    return (
        f"👑 ALOPREMIUM.SHOP — MENU LỆNH NHANH (/)\n"
        f"{greet}Chỉ cần nhắn `/` hoặc chọn các lệnh bên dưới ngay tại Zalo (không cần vào web):\n\n"
        "• /1 hoặc /guide — Hướng dẫn cài đặt Locket Gold & Spotify (3 bước Safari)\n"
        "• /2 hoặc /fix — Khắc phục lỗi cài rồi chưa lên Gold / không bật được DNS\n"
        "• /3 hoặc /free — Nhận Locket Gold Free 0đ (kèm QR quét Camera)\n"
        "• /4 hoặc /gia — Xem bảng giá gói VIP hiện hành\n"
        "• /5 hoặc /uid — Cách lấy @username Locket / link Spotify\n"
        "• /check <username> — Kiểm tra gói VIP & ngày hết hạn\n"
        "• /dns <username hoặc mã_đơn> — Lấy lại link & QR cài DNS\n"
        "• /mua <locket|spotify|combo> <test|6m|1y|ltm> <username> — Tạo đơn & nhận VietQR ngay trong Zalo\n"
        "• /7 hoặc /admin — Liên hệ Admin & Nhóm hỗ trợ Zalo"
        f"{group_note}"
    )


def _build_install_guide_text() -> str:
    web = _web_base()
    return (
        "📲 HƯỚNG DẪN CÀI ĐẶT CẤU HÌNH TRÊN IPHONE (3 BƯỚC)\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "🔹 BƯỚC 1: Tải hồ sơ qua Safari (BẮT BUỘC dùng Safari)\n"
        "• Copy link cài DNS shop gửi sau khi kích hoạt đơn.\n"
        "• Mở trình duyệt Safari trên iPhone → dán link → bấm Đi (Go).\n"
        "• Safari hỏi 'Trang web đang cố tải về hồ sơ cấu hình' → bấm Cho phép (Allow) → bấm Đóng.\n"
        "(KHÔNG dùng trình duyệt trong Zalo/TikTok/Facebook để mở link DNS.)\n\n"
        "🔹 BƯỚC 2: Cài đặt hồ sơ vào iPhone\n"
        "• Mở Cài đặt (Settings) trên iPhone.\n"
        "• Ngay dòng đầu dưới tên iCloud → chọn Đã tải về hồ sơ (Profile Downloaded) [AloPremiumShop].\n"
        "• Bấm Cài đặt (góc phải) → nhập mật khẩu iPhone → bấm Cài đặt lần nữa.\n\n"
        "🔹 BƯỚC 3: Bật Tin cậy chứng chỉ (đối với LocketGold)\n"
        "• Vào Cài đặt → Cài đặt chung → Giới thiệu → kéo xuống cuối chọn Cài đặt tin cậy chứng nhận.\n"
        "• Bật XANH mục LocketGold → chọn Tiếp tục.\n\n"
        "🎉 Xong! Tắt hẳn app Locket / Spotify rồi mở lại để nhận VIP.\n"
        f"👉 Gõ /2 nếu chưa lên Gold, hoặc /dns <username> để lấy lại link DNS ({web}/#reset)."
    )


def _build_troubleshoot_text() -> str:
    web = _web_base()
    return (
        "🛠 CÀI RỒI NHƯNG CHƯA LÊN GOLD / SPOTIFY? LÀM LẦN LƯỢT 5 BƯỚC:\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "1️⃣ Bật Tin cậy chứng nhận:\n"
        "Cài đặt → Cài đặt chung → Giới thiệu → Cài đặt tin cậy chứng nhận → BẬT xanh mục LocketGold.\n\n"
        "2️⃣ Xóa DNS / cấu hình cũ xung đột:\n"
        "Vào Cài đặt → Cài đặt chung → Quản lý VPN & Thiết bị → xóa hết DNS của shop/bên khác, chỉ giữ 1 hồ sơ của AloPremiumShop.\n\n"
        "3️⃣ Tắt các app VPN đang chạy (1.1.1.1 WARP, AdGuard, Shadowrocket, ProtonVPN...).\n\n"
        "4️⃣ Xóa hẳn app Locket (hoặc Spotify) khỏi máy rồi tải lại bản chính chủ từ App Store.\n\n"
        "5️⃣ Kiểm tra gói đã kích hoạt chưa bằng cách nhắn: /check <username>\n\n"
        "⚠️ Lưu ý: Máy dính MDM (quản lý từ xa) sẽ không cài được hồ sơ DNS.\n"
        f"🔄 Cần lấy lại link DNS đổi máy: nhắn /dns <username> hoặc mở {web}/#reset"
    )


def _build_free_guide_reply() -> tuple[str, str | None, str]:
    web = _web_base()
    if db.is_free_tier_enabled():
        free_url = f"{web}/Free.mobileconfig"
        txt = (
            "🎁 HƯỚNG DẪN NHẬN LOCKET GOLD FREE (0Đ)\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "• Cách 1: Dùng Camera iPhone quét ảnh QR bên trên → chạm mở trong Safari.\n"
            f"• Cách 2: Copy link sau dán vào trình duyệt Safari:\n👉 {free_url}\n"
            "• Chọn Cho phép → vào Cài đặt → Đã tải về hồ sơ → Cài đặt → bật Tin cậy chứng nhận (LocketGold).\n\n"
            "⚠️ Phải mở bằng Safari, không bấm mở trực tiếp trong trình duyệt Zalo."
        )
        return txt, _qr_image_url(free_url), "📷 Quét bằng Camera iPhone để cài Locket Gold Free (mở bằng Safari)"
    return (
        "ℹ️ HIỆN GÓI LOCKET GOLD FREE 0Đ ĐANG TẠM ĐÓNG ĐỂ BẢO TRÌ DNS\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "Bạn có thể trải nghiệm các gói VIP bản quyền chính chủ giá cực rẻ:\n"
        "• Gói Test 3 Ngày: chỉ 5.000đ\n"
        "• Các gói 6 Tháng / 1 Năm / Vĩnh Viễn ổn định không văng.\n"
        "👉 Nhắn /4 để xem bảng giá đầy đủ hoặc /mua locket test <username> để đặt nhanh."
    ), None, ""


def _build_pricing_text() -> str:
    try:
        db.apply_custom_prices()
    except Exception:
        pass
    cfg = db.get_system_settings()
    dis_prods = set(cfg.get("disabled_products") or [])
    dis_plans = set(cfg.get("disabled_plans") or [])
    lines = ["💎 BẢNG GIÁ DỊCH VỤ ALOPREMIUM.SHOP", "━━━━━━━━━━━━━━━━━━━━"]
    for pk, pv in config.PRODUCTS.items():
        if pk in dis_prods:
            continue
        plan_lines = []
        for plk, plv in (pv.get("plans") or {}).items():
            if f"{pk}:{plk}" in dis_plans:
                continue
            p_val = int(plv.get("price") or 0)
            p_str = "Miễn phí" if p_val == 0 else utils.fmt_price(p_val)
            plan_lines.append(f"  • {plv.get('label', plk)} (mã: {plk}): {p_str}")
        if plan_lines:
            cmd_alias = "combo" if pk == "locket_spotify" else pk
            lines.append(f"{pv.get('emoji', '📦')} {pv.get('name', pk)} (lệnh: {cmd_alias}):")
            lines.extend(plan_lines)
    lines.append("")
    lines.append("🛒 Mua nhanh ngay tại Zalo:")
    lines.append("   /mua locket 1y <username>")
    lines.append(f"🌐 Hoặc đặt trên Web: {_web_base()}")
    return "\n".join(lines)


def _build_uid_guide_text() -> str:
    return (
        "🪪 CÁCH LẤY USERNAME LOCKET & LINK SPOTIFY\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "💛 Với Locket:\n"
        "• Mở app Locket → chạm vào biểu tượng Hồ sơ cá nhân (góc trên bên trái).\n"
        "• Ngay dưới tên của bạn có chữ @username (ví dụ: @nguyenquynh) → lấy phần tên này.\n\n"
        "🎵 Với Spotify:\n"
        "• Mở app Spotify → Cài đặt / Hồ sơ → bấm Chia sẻ (Share) → Sao chép liên kết.\n"
        "• Link có dạng open.spotify.com/user/... → gửi nguyên link đó cho shop.\n\n"
        "💡 Muốn kiểm tra tài khoản đã có VIP chưa, nhắn: /check <username>"
    )


def _find_done_order_by_query(target_raw: str) -> dict | None:
    q_raw = str(target_raw or "").strip()
    if not q_raw:
        return None
    q_clean = utils.clean_input(q_raw).lower().lstrip("@")
    q_oid = utils.extract_order_id(q_raw) or q_raw.upper()
    orders = db.get_orders()
    if q_oid in orders and orders[q_oid].get("status") == "done":
        return orders[q_oid]
    best = None
    best_ts = ""
    for od in orders.values():
        if od.get("status") != "done":
            continue
        cands = {
            str(od.get("order_id") or "").lower(),
            str(od.get("uid") or "").lower().lstrip("@"),
            str(od.get("account_target") or "").lower().lstrip("@"),
            str(od.get("display_name") or "").lower().lstrip("@"),
            str(od.get("locket_username") or "").lower().lstrip("@"),
            str(od.get("identifier") or "").lower().lstrip("@"),
        }
        if q_clean and q_clean in cands:
            ts = str(od.get("done_at") or od.get("created_at") or "")
            if ts >= best_ts:
                best = od
                best_ts = ts
    return best


def _build_check_account_text(target_raw: str) -> str:
    clean = utils.clean_input(target_raw).lstrip("@").strip()
    if len(clean) < 2:
        return "⚠️ Cú pháp: /check <tên_tài_khoản>\nVí dụ: /check minhtruong"

    lines = [f"🔍 KẾT QUẢ KIỂM TRA: @{clean}", "━━━━━━━━━━━━━━━━━━━━"]
    found_any = False
    for svc, svc_name in (("locket", "Locket Gold"), ("spotify", "Spotify Premium")):
        try:
            target = utils.extract_spotify_uid(target_raw) if svc == "spotify" else clean
            if not target:
                continue
            raw = api_client.check_uid_details(target, svc)
            parsed = api_client.parse_uid_check_data(raw)
            if parsed.get("active"):
                found_any = True
                exp = utils.fmt_datetime(parsed.get("expires_at")) if parsed.get("expires_at") else "Vĩnh viễn / Không rõ"
                pkg = parsed.get("package_name") or "VIP"
                lines.append(f"✅ {svc_name}: ĐANG HOẠT ĐỘNG ({pkg})\n   ⏰ Hạn dùng: {exp}")
            elif parsed.get("uid"):
                lines.append(f"⚪ {svc_name}: Tìm thấy tài khoản nhưng chưa kích hoạt VIP.")
        except Exception:
            pass

    if not found_any:
        done_od = _find_done_order_by_query(target_raw)
        if done_od:
            found_any = True
            lines.append(
                f"✅ Đơn {utils.format_bank_memo(done_od.get('order_id', ''))}: "
                f"{done_od.get('plan_label') or done_od.get('plan')} (Đã kích hoạt)"
            )

    if not found_any:
        lines.append("❌ Chưa thấy gói VIP đang hoạt động cho tài khoản này.")
        lines.append("💡 Kiểm tra lại chính tả username hoặc nhắn /7 để gặp Admin.")
    else:
        lines.append("📲 Muốn lấy lại link & QR cài DNS, nhắn: /dns " + clean)
    return "\n".join(lines)


def _build_dns_lookup_reply(target_raw: str) -> tuple[str, str | None, str]:
    clean = utils.clean_input(target_raw).lstrip("@").strip()
    if len(clean) < 2:
        return "⚠️ Cú pháp lấy lại DNS: /dns <username hoặc mã_đơn>\nVí dụ: /dns minhtruong", None, ""

    od = _find_done_order_by_query(target_raw)
    if od:
        prod_k = str(od.get("product") or "locket").lower()
        if prod_k in ("locket_ai", "filter_topup", "caption_pack", "studio_caption"):
            return (
                f"ℹ️ Đơn {utils.format_bank_memo(od.get('order_id', ''))} thuộc gói không dùng cấu hình DNS rời. "
                "Vui lòng nhắn /7 để Admin hỗ trợ trực tiếp."
            ), None, ""
        dl_url = f"{_web_base()}/api/download_profile?order_id={od['order_id']}"
        txt = (
            f"📲 LINK CÀI ĐẶT DNS CHO @{od.get('display_name') or od.get('uid') or clean}\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"• Mã đơn: {utils.format_bank_memo(od['order_id'])}\n"
            f"• Link Safari: {dl_url}\n\n"
            "📌 Mở link bằng trình duyệt Safari trên iPhone (hoặc quét ảnh QR bằng Camera iPhone), sau đó vào Cài đặt → Đã tải về hồ sơ → Cài đặt → Tin cậy chứng nhận (LocketGold)."
        )
        return txt, _qr_image_url(dl_url), f"📷 Quét bằng Camera iPhone để cài DNS cho đơn {utils.format_bank_memo(od['order_id'])}"

    # Fallback kiểm tra trực tiếp trên server CTV (/api/uid/list -> /api/uid/check)
    for svc in ("locket", "spotify"):
        try:
            target = utils.extract_spotify_uid(target_raw) if svc == "spotify" else clean
            looked = api_client.lookup_dns_v2_for_customer(target, svc)
            if looked and looked.get("uid"):
                dns_url = f"{_web_base()}/api/download_profile?username={urllib.parse.quote(clean)}"
                txt = (
                    f"📲 LINK CÀI ĐẶT DNS V2 CHO @{looked.get('username') or clean}\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    f"• Link Safari: {dns_url}\n"
                    "📌 Mở link bằng trình duyệt Safari (hoặc quét QR bằng Camera iPhone), rồi vào Cài đặt cài hồ sơ & bật Tin cậy LocketGold."
                )
                return txt, _qr_image_url(dns_url), f"📷 Quét bằng Camera iPhone để cài DNS V2 cho @{clean}"
            res = api_client.check_uid_details(target, svc)
            dt = res.get("data", {}) if isinstance(res, dict) else {}
            if (dt.get("active") is True or dt.get("status") == "ACTIVE") and dt.get("isMine") is True:
                dns_url = f"{_web_base()}/api/download_profile?username={urllib.parse.quote(clean)}"
                txt = (
                    f"📲 LINK CÀI ĐẶT DNS CHO @{dt.get('username') or clean}\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    f"• Link Safari: {dns_url}\n"
                    "📌 Mở link bằng trình duyệt Safari (hoặc quét QR bằng Camera iPhone), rồi vào Cài đặt cài hồ sơ & bật Tin cậy LocketGold."
                )
                return txt, _qr_image_url(dns_url), f"📷 Quét bằng Camera iPhone để cài DNS cho @{clean}"
        except Exception:
            pass

    return (
        f"❌ Chưa tìm thấy đơn VIP đã thanh toán cho '{clean}'.\n"
        "💡 Kiểm tra lại tên tài khoản bằng /check <username> hoặc nhắn /7 để gặp Admin."
    ), None, ""


def _watch_zalo_order_activation(order_id: str, chat_id: str) -> None:
    """Theo dõi đơn hàng tạo từ Zalo và tự động gửi link + QR cài đặt khi kích hoạt thành công."""
    with _zalo_lock:
        if order_id in _WATCHING_ZALO_ORDERS:
            return
        _WATCHING_ZALO_ORDERS.add(order_id)
    try:
        deadline_ts = time.time() + 360.0
        while time.time() < deadline_ts:
            time.sleep(3.0)
            od = db.get_order(order_id)
            if not od:
                return
            st = od.get("status")
            if st == "done":
                dl_url = f"{_web_base()}/api/download_profile?order_id={order_id}"
                prod_k = str(od.get("product") or "locket").lower()
                if prod_k in ("locket_ai", "filter_topup", "caption_pack", "studio_caption"):
                    send_zalo_message(
                        chat_id,
                        f"🎉 ĐÃ KÍCH HOẠT THÀNH CÔNG ĐƠN {utils.format_bank_memo(order_id)}!\n"
                        f"• Tài khoản: @{od.get('display_name') or od.get('uid')}\n"
                        "👉 Nhắn /7 nếu bạn cần Admin hướng dẫn thêm.",
                    )
                else:
                    send_zalo_photo(
                        chat_id,
                        _qr_image_url(dl_url),
                        f"🎉 KÍCH HOẠT THÀNH CÔNG ĐƠN {utils.format_bank_memo(order_id)}! Quét QR bằng Camera iPhone để cài DNS.",
                    )
                    send_zalo_message(
                        chat_id,
                        f"🎉 THANH TOÁN & KÍCH HOẠT THÀNH CÔNG!\n"
                        f"• Mã đơn: {utils.format_bank_memo(order_id)}\n"
                        f"• Tài khoản: @{od.get('display_name') or od.get('uid')}\n"
                        f"• Link cài Safari: {dl_url}\n\n"
                        "👉 Gõ /1 để xem hướng dẫn cài 3 bước trên iPhone.",
                    )
                return
            if st in ("rejected", "failed"):
                send_zalo_message(
                    chat_id,
                    f"⚠️ Đơn {utils.format_bank_memo(order_id)} hiện cần kiểm tra thủ công (trạng thái: {st}). Nhắn /7 để gặp Admin ngay.",
                )
                return
    finally:
        with _zalo_lock:
            _WATCHING_ZALO_ORDERS.discard(order_id)


def _handle_zalo_buy_command(arg_str: str, chat_id: str, sender_name: str = "") -> tuple[str, str | None, str]:
    usage = (
        "🛒 CÚ PHÁP TẠO ĐƠN & NHẬN VIETQR NGAY TRONG ZALO:\n"
        "• /mua <dịch_vụ> <gói> <tên_tài_khoản>\n\n"
        "Ví dụ:\n"
        "• /mua locket test minhtruong  (Test 3 Ngày)\n"
        "• /mua locket 1y minhtruong    (Locket Gold 1 Năm)\n"
        "• /mua locket 6m minhtruong    (Locket Gold 6 Tháng)\n"
        "• /mua locket ltm minhtruong   (Locket Gold Vĩnh Viễn)\n"
        "• /mua spotify 1y https://open.spotify.com/user/...\n\n"
        "👉 Nhắn /4 để xem đầy đủ mã gói & giá."
    )
    parts = str(arg_str or "").strip().split()
    if len(parts) < 3:
        return usage, None, ""

    sys_cfg = db.get_system_settings()
    if not sys_cfg.get("payments_enabled", True) or sys_cfg.get("maintenance_mode", False):
        return "🔧 Hệ thống thanh toán đang bảo trì tạm thời. Vui lòng thử lại sau hoặc nhắn /7 gặp Admin.", None, ""

    prod_alias = {
        "locket": "locket",
        "lk": "locket",
        "spotify": "spotify",
        "sp": "spotify",
        "combo": "locket_spotify",
        "locket_spotify": "locket_spotify",
        "cb": "locket_spotify",
    }
    product = prod_alias.get(parts[0].lower())
    if not product or product not in config.PRODUCTS:
        return f"❌ Dịch vụ '{parts[0]}' không hợp lệ.\n\n{usage}", None, ""

    plan_alias = {
        "test": "test",
        "3d": "test",
        "3ngay": "test",
        "6m": "6m",
        "6thang": "6m",
        "1y": "1y",
        "1nam": "1y",
        "ltm": "ltm",
        "vv": "ltm",
        "vinhvien": "ltm",
    }
    plan = plan_alias.get(parts[1].lower(), parts[1].lower())
    try:
        db.apply_custom_prices()
    except Exception:
        pass
    pv = config.PRODUCTS.get(product, {})
    plnv = (pv.get("plans") or {}).get(plan)
    dis_prods = set(sys_cfg.get("disabled_products") or [])
    dis_plans = set(sys_cfg.get("disabled_plans") or [])
    if not plnv or product in dis_prods or f"{product}:{plan}" in dis_plans:
        return f"❌ Gói '{parts[1]}' hiện chưa mở bán hoặc không tồn tại.\n\n{usage}", None, ""

    target_raw = " ".join(parts[2:]).strip()
    if product == "spotify":
        identifier = utils.extract_spotify_uid(target_raw) or utils.clean_input(target_raw)
    else:
        identifier = utils.clean_input(target_raw).lstrip("@")
    if len(identifier) < 2:
        return "❌ Tên tài khoản / UID không hợp lệ.", None, ""

    price = int(plnv.get("price") or 0)
    if price <= 0:
        return "🎁 Gói này miễn phí (0đ), nhắn /3 để nhận hướng dẫn cài đặt.", None, ""

    order_id = utils.gen_order_id()
    db.create_order(
        order_id=order_id,
        user_id=0,
        username=f"zalo_{(sender_name or identifier)[:18]}",
        product=product,
        plan=plan,
        price=price,
        uid=identifier,
        display_name=identifier,
        source="zalo",
        account_target=identifier,
        locket_username=identifier if product in ("locket", "combo", "locket_spotify") else "",
        spotify_uid=identifier if product == "spotify" else "",
        zalo_chat_id=str(chat_id),
    )

    try:
        import web_server
        web_server.dispatch_admin_order_alert(order_id, pv, plnv, identifier, identifier, price, price, "", 0)
    except Exception as e_adm:
        logger.warning("Zalo order admin alert failed: %s", e_adm)

    memo = utils.format_bank_memo(order_id)
    qr_url = f"{_web_base()}{utils.get_vietqr_url(amount=price, add_info=memo)}"
    threading.Thread(target=_watch_zalo_order_activation, args=(order_id, str(chat_id)), daemon=True).start()

    txt = (
        f"💳 ĐƠN HÀNG VIETQR #{memo}\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"• Dịch vụ: {pv.get('name', product)} ({plnv.get('label', plan)})\n"
        f"• Tài khoản: @{identifier}\n"
        f"• Số tiền: {utils.fmt_price(price)}\n"
        f"• Ngân hàng: {getattr(config, 'BANK_NAME', 'ACB') or 'ACB'} - {getattr(config, 'ACCOUNT_NO', '')}\n"
        f"• Chủ TK: {getattr(config, 'ACCOUNT_NAME', '')}\n"
        f"• Nội dung CK bắt buộc: {memo}\n\n"
        "⏳ Quét mã VietQR ở ảnh đính kèm để thanh toán. Sau khi chuyển khoản đúng nội dung, hệ thống sẽ tự động gửi link & QR cài DNS về đây!"
    )
    return txt, qr_url, f"💳 VietQR thanh toán {utils.fmt_price(price)} — Nội dung: {memo}"


def _build_support_reply() -> tuple[str, str | None, str]:
    phone = str(getattr(config, "SUPPORT_PHONE", "0345222802") or "0345222802").strip()
    zalo_url = str(getattr(config, "ZALO_GROUP_URL", "") or "").strip()
    web = _web_base()
    parts = [
        "📞 HỖ TRỢ TRỰC TIẾP ALOPREMIUM.SHOP",
        "━━━━━━━━━━━━━━━━━━━━",
        f"• Zalo / Hotline Admin: {phone}",
    ]
    if zalo_url:
        parts.append(f"• Nhóm cộng đồng Zalo: {zalo_url}")
    parts.append(f"• Website & Tra cứu đơn: {web}")
    parts.append("• Nếu lỗi đơn hàng, vui lòng gửi kèm Mã đơn (VD: ORDER...) và @username Locket của bạn.")
    qr_url = f"{web}/zalo_group_qr.png?v=2"
    return "\n".join(parts), qr_url, "👥 Quét QR để tham gia Nhóm Hỗ Trợ Zalo AloPremium.Shop"


def _strip_bot_mention_and_slash(raw_text: str) -> str:
    """Loại bỏ @TênBot đầu tin nhắn trong nhóm Zalo và chuẩn hóa lệnh bắt đầu bằng '/'."""
    orig = str(raw_text or "").strip()
    txt = re.sub(r"^(?:@\S+\s*)+", "", orig).strip()
    if orig.startswith("@") and txt and not txt.startswith("/"):
        m = re.search(r"(?:^|\s)(/(?:$|\s*$|[a-z0-9_]+.*))$", txt, flags=re.I)
        if m:
            txt = m.group(1).strip()
    return txt


def route_user_text(
    raw_text: str,
    display_name: str = "",
    *,
    is_group: bool = False,
    chat_id: str = "",
) -> tuple[str, str | None, str]:
    """
    Điều hướng tin nhắn chữ sang phản hồi (text, optional_photo_url, photo_caption).
    Hỗ trợ gọi ngắn chỉ bằng '/', VD: '/', '/1', '/fix', '/check user', '/dns user', '/mua ...'.
    """
    cleaned = _strip_bot_mention_and_slash(raw_text)
    if not cleaned:
        return _build_main_menu_text(display_name, is_group=is_group), None, ""

    low_full = cleaned.lower().strip()
    if low_full == "/":
        return _build_main_menu_text(display_name, is_group=is_group), None, ""

    # Cho phép gõ có hoặc không có '/' đều chạy thống nhất
    norm = cleaned[1:].strip() if cleaned.startswith("/") else cleaned
    low = norm.lower().strip()

    if low in ("", "menu", "start", "help", "hi", "hello", "0", "bot"):
        return _build_main_menu_text(display_name, is_group=is_group), None, ""
    if low in ("1", "cai dat", "cài đặt", "huong dan", "hướng dẫn", "locket", "spotify", "ios", "guide", "hd"):
        return _build_install_guide_text(), None, ""
    if low in ("2", "fix", "loi", "lỗi", "chua len gold", "chưa lên gold", "khong len", "không lên"):
        return _build_troubleshoot_text(), None, ""
    if low in ("3", "free", "mien phi", "miễn phí", "locket free"):
        return _build_free_guide_reply()
    if low in ("4", "gia", "giá", "bang gia", "bảng giá", "goi", "gói"):
        return _build_pricing_text(), None, ""
    if low in ("5", "uid", "username", "lay uid", "lấy uid"):
        return _build_uid_guide_text(), None, ""
    if low in ("7", "admin", "support", "hotro", "hỗ trợ", "cskh", "zalo"):
        return _build_support_reply()

    if low.startswith(("check ", "kt ", "kiem tra ", "kiểm tra ")):
        arg = norm.split(None, 1)[1] if len(norm.split(None, 1)) > 1 else ""
        return _build_check_account_text(arg), None, ""
    if low in ("6", "check", "kt"):
        return "💡 Để kiểm tra gói VIP, bạn nhắn:\n/check <tên_tài_khoản>\nVí dụ: /check nguyenquynh", None, ""

    if low.startswith(("dns ", "link ", "tai ", "tải ")):
        arg = norm.split(None, 1)[1] if len(norm.split(None, 1)) > 1 else ""
        return _build_dns_lookup_reply(arg)
    if low in ("dns", "link", "tai", "tải"):
        return "💡 Để lấy lại link & QR cài DNS, bạn nhắn:\n/dns <username hoặc mã_đơn>", None, ""

    if low == "mua":
        return _handle_zalo_buy_command("", chat_id=chat_id, sender_name=display_name)
    if low.startswith(("mua ", "dat ", "đặt ")):
        arg = norm.split(None, 1)[1] if len(norm.split(None, 1)) > 1 else ""
        return _handle_zalo_buy_command(arg, chat_id=chat_id, sender_name=display_name)

    if any(k in low for k in ("chưa lên", "chua len", "tin cậy", "tin cay", "xóa tải lại", "mdm")):
        return _build_troubleshoot_text(), None, ""
    if any(k in low for k in ("cài", "cai ", "hướng dẫn", "huong dan", "safari")):
        return _build_install_guide_text(), None, ""
    if any(k in low for k in ("giá", "bao nhiêu", "bao nhieu", "gói")):
        return _build_pricing_text(), None, ""

    return _build_main_menu_text(display_name, is_group=is_group), None, ""


def _extract_zalo_context(data: dict) -> tuple[str, str, str, bool]:
    """Lấy (msg_id, chat_id, display_name, is_group) tương thích cả payload chat 1-1 & Nhóm Zalo."""
    msg = data.get("message") if isinstance(data.get("message"), dict) else {}
    chat_obj = data.get("chat") if isinstance(data.get("chat"), dict) else {}
    if not chat_obj and isinstance(msg.get("chat"), dict):
        chat_obj = msg.get("chat")
    sender_obj = data.get("sender") if isinstance(data.get("sender"), dict) else {}
    if not sender_obj and isinstance(msg.get("from"), dict):
        sender_obj = msg.get("from")

    msg_id = str(msg.get("message_id") or data.get("message_id") or "").strip()
    chat_id = str(chat_obj.get("id") or sender_obj.get("id") or "").strip()
    display_name = str(sender_obj.get("display_name") or (msg.get("from") or {}).get("display_name") or "").strip()
    chat_type = str(chat_obj.get("chat_type") or chat_obj.get("type") or "").strip().lower()
    is_group = chat_type == "group"
    return msg_id, chat_id, display_name, is_group


def handle_zalo_event(payload: dict) -> None:
    """Xử lý bất đồng bộ sự kiện webhook gửi về từ Zalo Bot Platform."""
    try:
        if not isinstance(payload, dict):
            return
        data = payload.get("result") if isinstance(payload.get("result"), dict) else payload
        event_name = str(data.get("event_name") or "").strip()
        if not event_name:
            return

        msg_id, chat_id, display_name, is_group = _extract_zalo_context(data)
        if not chat_id:
            return

        if msg_id:
            with _zalo_lock:
                if msg_id in _SEEN_MSG_IDS:
                    return
                _SEEN_MSG_IDS.append(msg_id)

        if event_name == "message.text.received":
            msg = data.get("message") if isinstance(data.get("message"), dict) else {}
            raw_text = str(msg.get("text") or "").strip()
            if not raw_text:
                return
            reply_txt, photo_url, photo_cap = route_user_text(
                raw_text,
                display_name=display_name,
                is_group=is_group,
                chat_id=chat_id,
            )
            if photo_url:
                send_zalo_photo(chat_id, photo_url, caption=photo_cap)
            if reply_txt:
                send_zalo_message(chat_id, reply_txt)
        elif event_name == "message.image.received":
            send_zalo_message(
                chat_id,
                "📸 Shop đã nhận được ảnh của bạn!\n"
                "• Nếu ảnh chụp lỗi chưa lên Gold: nhắn /2 để xem 5 bước xử lý nhanh.\n"
                "• Nếu cần kiểm tra gói VIP: nhắn /check <username>.\n"
                "• Nếu gửi bill chuyển khoản cần hỗ trợ: nhắn kèm Mã đơn (ORDER...) hoặc gõ /7 để gặp Admin.",
            )
    except Exception as e:
        logger.warning("handle_zalo_event failed: %s", e)
