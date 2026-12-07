"""
Zalo Bot Platform integration (bot-api.zaloplatforms.com).
Cho phép khách hàng xem hướng dẫn cài đặt, khắc phục sự cố, xem bảng giá
và kiểm tra trạng thái gói VIP trực tiếp ngay trong chat Zalo.
"""

from collections import deque
import hmac
import logging
import threading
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
    """Gửi tin nhắn văn bản phản hồi cho người dùng qua Zalo Bot API."""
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
    """Gửi ảnh (ví dụ mã QR nhóm hỗ trợ / QR cài đặt) qua Zalo Bot API."""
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
        return r.status_code == 200
    except Exception as e:
        logger.warning("Zalo sendPhoto error: %s", e)
        return False


def _build_main_menu_text(display_name: str = "") -> str:
    greet = f"Chào {display_name}! " if display_name else "Xin chào! "
    return (
        f"👑 ALOPREMIUM.SHOP — HƯỚNG DẪN NHANH TRÊN ZALO\n"
        f"{greet}Bạn nhắn số hoặc từ khóa bên dưới để xem hướng dẫn ngay tại đây (không cần mở web):\n\n"
        "1️⃣ Nhắn 1 — Hướng dẫn cài đặt Locket Gold & Spotify trên iPhone (3 bước)\n"
        "2️⃣ Nhắn 2 — Cài rồi mà chưa lên Gold / Fix lỗi không nhận VIP\n"
        "3️⃣ Nhắn 3 — Hướng dẫn gói Locket Gold Free 0đ\n"
        "4️⃣ Nhắn 4 — Xem bảng giá gói VIP đang mở bán\n"
        "5️⃣ Nhắn 5 — Cách lấy Username Locket / Link Spotify\n"
        "6️⃣ Nhắn check <tên_tài_khoản> — Kiểm tra hạn VIP & DNS (VD: check minhtruong)\n"
        "7️⃣ Nhắn 7 — Liên hệ Admin & Nhóm hỗ trợ Zalo"
    )


def _build_install_guide_text() -> str:
    web = str(getattr(config, "WEBSITE_URL", "https://alopremium.shop") or "https://alopremium.shop").rstrip("/")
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
        "🔹 BƯỚC 3: Bật Tin cậy chứng chỉ (đối với gói LocketGold)\n"
        "• Vào Cài đặt → Cài đặt chung → Giới thiệu → kéo xuống cuối chọn Cài đặt tin cậy chứng nhận.\n"
        "• Bật XANH mục LocketGold → chọn Tiếp tục.\n\n"
        "🎉 Xong! Tắt hẳn app Locket / Spotify rồi mở lại để nhận VIP.\n"
        f"👉 Nếu lỡ đổi máy / mất link DNS, vào: {web}/#reset hoặc nhắn 2 để xem cách fix lỗi."
    )


def _build_troubleshoot_text() -> str:
    web = str(getattr(config, "WEBSITE_URL", "https://alopremium.shop") or "https://alopremium.shop").rstrip("/")
    return (
        "🛠 CÀI RỒI NHƯNG CHƯA LÊN GOLD / SPOTIFY? LÀM LẦN LƯỢT 5 BƯỚC:\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "1️⃣ Bật Tin cậy chứng nhận:\n"
        "Cài đặt → Cài đặt chung → Giới thiệu → Cài đặt tin cậy chứng nhận → BẬT xanh mục LocketGold.\n\n"
        "2️⃣ Xóa DNS / cấu hình cũ xung đột:\n"
        "Vào Cài đặt → Cài đặt chung → Quản lý VPN & Thiết bị → xóa hết DNS của shop/bên khác, chỉ giữ 1 hồ sơ của AloPremiumShop.\n\n"
        "3️⃣ Tắt các app VPN đang chạy (1.1.1.1 WARP, AdGuard, Shadowrocket, ProtonVPN...).\n\n"
        "4️⃣ Xóa hẳn app Locket (hoặc Spotify) khỏi máy rồi tải lại bản chính chủ từ App Store.\n\n"
        "5️⃣ Kiểm tra gói đã kích hoạt chưa bằng cách nhắn: check <username>\n\n"
        "⚠️ Lưu ý: Máy dính MDM (quản lý từ xa) sẽ không cài được hồ sơ DNS.\n"
        f"🔄 Cần lấy lại link DNS đổi máy: {web}/#reset"
    )


def _build_free_guide_text() -> str:
    web = str(getattr(config, "WEBSITE_URL", "https://alopremium.shop") or "https://alopremium.shop").rstrip("/")
    if db.is_free_tier_enabled():
        return (
            "🎁 HƯỚNG DẪN NHẬN LOCKET GOLD FREE (0Đ)\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "• Mở trình duyệt Safari trên iPhone và truy cập link tải trực tiếp:\n"
            f"👉 {web}/Free.mobileconfig\n"
            "• Chọn Cho phép → vào Cài đặt → Đã tải về hồ sơ → Cài đặt → bật Tin cậy chứng nhận (LocketGold).\n\n"
            "⚠️ Lưu ý: Phải mở bằng Safari, không bấm mở trực tiếp trong trình duyệt Zalo."
        )
    return (
        "ℹ️ HIỆN GÓI LOCKET GOLD FREE 0Đ ĐANG TẠM ĐÓNG ĐỂ BẢO TRÌ DNS\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "Bạn có thể trải nghiệm các gói VIP bản quyền chính chủ giá cực rẻ:\n"
        "• Gói Test 3 Ngày: chỉ 5.000đ\n"
        "• Các gói 6 Tháng / 1 Năm / Vĩnh Viễn ổn định không văng.\n"
        "👉 Nhắn 4 để xem bảng giá đầy đủ hoặc nhắn 7 để gặp Admin."
    )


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
            plan_lines.append(f"  • {plv.get('label', plk)}: {p_str}")
        if plan_lines:
            lines.append(f"{pv.get('emoji', '📦')} {pv.get('name', pk)}:")
            lines.extend(plan_lines)
    web = str(getattr(config, "WEBSITE_URL", "https://alopremium.shop") or "https://alopremium.shop").rstrip("/")
    lines.append("")
    lines.append(f"🌐 Đặt đơn tự động VietQR 24/7 tại: {web}")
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
        "💡 Muốn kiểm tra tài khoản đã có VIP chưa, nhắn ngay: check <username>"
    )


def _build_check_account_text(target_raw: str) -> str:
    clean = utils.clean_input(target_raw).lstrip("@").strip()
    if len(clean) < 2:
        return "⚠️ Vui lòng nhập đúng tên tài khoản. Ví dụ: check minhtruong"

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
        clean_low = clean.lower()
        for od in db.get_orders().values():
            if od.get("status") != "done":
                continue
            cands = {
                str(od.get("uid") or "").lower().lstrip("@"),
                str(od.get("account_target") or "").lower().lstrip("@"),
                str(od.get("display_name") or "").lower().lstrip("@"),
                str(od.get("locket_username") or "").lower().lstrip("@"),
            }
            if clean_low in cands:
                found_any = True
                lines.append(
                    f"✅ Đơn {utils.format_bank_memo(od.get('order_id', ''))}: "
                    f"{od.get('plan_label') or od.get('plan')} (Đã kích hoạt)"
                )
                break

    if not found_any:
        lines.append("❌ Chưa thấy gói VIP đang hoạt động cho tài khoản này.")
        lines.append("💡 Kiểm tra lại chính tả username hoặc nhắn 7 để liên hệ Admin.")
    return "\n".join(lines)


def _build_support_text() -> str:
    phone = str(getattr(config, "SUPPORT_PHONE", "0345222802") or "0345222802").strip()
    zalo_url = str(getattr(config, "ZALO_GROUP_URL", "") or "").strip()
    web = str(getattr(config, "WEBSITE_URL", "https://alopremium.shop") or "https://alopremium.shop").rstrip("/")
    parts = [
        "📞 HỖ TRỢ TRỰC TIẾP ALOPREMIUM.SHOP",
        "━━━━━━━━━━━━━━━━━━━━",
        f"• Zalo / Hotline Admin: {phone}",
    ]
    if zalo_url:
        parts.append(f"• Nhóm cộng đồng Zalo: {zalo_url}")
    parts.append(f"• Website & Tra cứu đơn: {web}")
    parts.append("• Nếu lỗi đơn hàng, vui lòng gửi kèm Mã đơn (VD: ORDER...) và @username Locket của bạn.")
    return "\n".join(parts)


def route_user_text(raw_text: str, display_name: str = "") -> str:
    """Điều hướng tin nhắn chữ từ người dùng sang câu trả lời hướng dẫn phù hợp."""
    txt = str(raw_text or "").strip()
    low = txt.lower().strip()

    if low in ("1", "cai dat", "cài đặt", "huong dan", "hướng dẫn", "locket", "spotify", "ios", "/guide", "guide"):
        return _build_install_guide_text()
    if low in ("2", "fix", "/fix", "loi", "lỗi", "chua len gold", "chưa lên gold", "khong len", "không lên"):
        return _build_troubleshoot_text()
    if low in ("3", "free", "mien phi", "miễn phí", "locket free"):
        return _build_free_guide_text()
    if low in ("4", "gia", "giá", "bang gia", "bảng giá", "goi", "gói", "mua"):
        return _build_pricing_text()
    if low in ("5", "uid", "username", "lay uid", "lấy uid"):
        return _build_uid_guide_text()
    if low in ("7", "admin", "support", "hotro", "hỗ trợ", "cskh", "zalo", "/zalo"):
        return _build_support_text()
    if low.startswith(("check ", "/check ", "kt ", "kiem tra ", "kiểm tra ")):
        arg = txt.split(None, 1)[1] if len(txt.split(None, 1)) > 1 else ""
        return _build_check_account_text(arg)
    if low in ("6", "check", "/check"):
        return "💡 Để kiểm tra gói VIP, bạn nhắn theo cú pháp:\ncheck <tên_tài_khoản>\nVí dụ: check nguyenquynh"
    if any(k in low for k in ("chưa lên", "chua len", "tin cậy", "tin cay", "xóa tải lại", "mdm", "dns")):
        return _build_troubleshoot_text()
    if any(k in low for k in ("cài", "cai ", "hướng dẫn", "huong dan", "safari")):
        return _build_install_guide_text()
    if any(k in low for k in ("giá", "bao nhiêu", "bao nhieu", "gói")):
        return _build_pricing_text()

    return _build_main_menu_text(display_name)


def handle_zalo_event(payload: dict) -> None:
    """Xử lý bất đồng bộ sự kiện webhook gửi về từ Zalo Bot Platform."""
    try:
        if not isinstance(payload, dict):
            return
        data = payload.get("result") if isinstance(payload.get("result"), dict) else payload
        event_name = str(data.get("event_name") or "").strip()
        if event_name != "message.text.received":
            return

        msg = data.get("message") or {}
        if not isinstance(msg, dict):
            return
        msg_id = str(msg.get("message_id") or "").strip()
        if msg_id:
            with _zalo_lock:
                if msg_id in _SEEN_MSG_IDS:
                    return
                _SEEN_MSG_IDS.append(msg_id)

        chat_id = str((msg.get("chat") or {}).get("id") or (msg.get("from") or {}).get("id") or "").strip()
        raw_text = str(msg.get("text") or "").strip()
        display_name = str((msg.get("from") or {}).get("display_name") or "").strip()
        if not chat_id or not raw_text:
            return

        reply_txt = route_user_text(raw_text, display_name=display_name)
        send_zalo_message(chat_id, reply_txt)
    except Exception as e:
        logger.warning("handle_zalo_event failed: %s", e)
