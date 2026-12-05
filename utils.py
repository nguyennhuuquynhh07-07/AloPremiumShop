"""
utils.py – Các hàm tiện ích dùng chung
"""

import config
import random
import re
import string
import unicodedata
from datetime import datetime

from config import PRODUCTS


def clean_input(raw: str) -> str:
    """Làm sạch Username Locket (loại bỏ ký tự @ và khoảng trắng thừa)."""
    s = (raw or "").strip().lstrip("@")
    return s.strip()


def extract_spotify_uid(raw: str) -> str:
    """Tách UID Spotify từ Link Profile Spotify (https://open.spotify.com/user/...)."""
    import re
    s = (raw or "").strip()
    m_sp = re.search(r"spotify\.com/user/([^/?#&\s]+)", s, re.I)
    if m_sp:
        return m_sp.group(1).strip()
    m_sp_uri = re.search(r"spotify:user:([^/?#&\s:]+)", s, re.I)
    if m_sp_uri:
        return m_sp_uri.group(1).strip()
    return s.strip()


def gen_order_id() -> str:
    """Tạo mã đơn hàng ngẫu nhiên 8 ký tự dễ đọc (loại bỏ 0/O, 1/I/L tránh nhầm khi chuyển khoản)."""
    chars = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
    return "".join(random.choices(chars, k=8))


def fmt_price(price: int) -> str:
    """Định dạng giá tiền VNĐ: 99000 → 99.000đ"""
    return f"{price:,}đ".replace(",", ".")

def check_and_apply_coupon(code: str, original_price: int) -> dict:
    """
    Kiểm tra mã giảm giá (từ DB do Admin tạo qua lệnh /addcode).
    Trả về dict: {"ok": bool, "code": str, "discount_amount": int, "final_price": int, "desc": str, "error": str}
    """
    code_clean = (code or "").strip().upper()
    if not code_clean:
        return {"ok": False, "error": "Vui lòng nhập mã giảm giá."}

    try:
        import database as db
        db_item = db.get_code(code_clean)
        if db_item and db_item.get("active", True):
            max_uses = db_item.get("max_uses", 0)
            used_count = db_item.get("used_count", 0)
            if max_uses > 0 and used_count >= max_uses:
                return {"ok": False, "error": f"Mã '{code_clean}' đã hết số lượt sử dụng."}
            pct = db_item.get("discount_pct", 0)
            discount_amount = int(original_price * (pct / 100.0))
            discount_amount = min(discount_amount, original_price - 1000)
            final_price = max(1000, original_price - discount_amount)
            return {
                "ok": True,
                "code": code_clean,
                "discount_amount": discount_amount,
                "final_price": final_price,
                "desc": f"Giảm {pct}% tổng đơn hàng",
                "is_db": True
            }
    except Exception:
        pass

    return {"ok": False, "error": f"Mã giảm giá '{code_clean}' không tồn tại hoặc đã hết hạn."}



def _is_test_plan_order(order: dict | None) -> bool:
    if not isinstance(order, dict):
        return False
    if str(order.get("plan") or "").strip().lower() == "test":
        return True
    if str(order.get("package_code") or "").strip().upper() in ("LKGT3D", "SPT"):
        return True
    if "TEST" in str(order.get("plan_label") or "").upper():
        return True
    try:
        if int(order.get("duration_days") or order.get("durationDays") or 0) == 3:
            return True
    except (TypeError, ValueError):
        pass
    return False


def has_used_test_trial(
    product_key: str,
    identifiers: list[str] | set[str] | tuple[str, ...],
    orders: dict | None = None,
    exclude_order_id: str = "",
) -> dict | None:
    """Kiểm tra tài khoản đã từng dùng thử gói Test 3 Ngày thành công (1 lần duy nhất) cho dịch vụ này chưa."""
    cand_set = set()
    for raw in identifiers:
        s = str(raw or "").strip()
        if not s:
            continue
        if "spotify.com/user/" in s.lower() or s.lower().startswith("spotify:user:"):
            s = extract_spotify_uid(s)
        norm = s.lower().lstrip("@").strip()
        if norm:
            cand_set.add(norm)
    if not cand_set:
        return None

    if orders is None:
        import database as db
        orders = db.get_orders()

    target_prod = str(product_key or "").strip().lower()
    for oid, od in (orders or {}).items():
        if exclude_order_id and oid == exclude_order_id:
            continue
        if not isinstance(od, dict) or od.get("status") != "done":
            continue
        if target_prod and str(od.get("product") or "").strip().lower() != target_prod:
            continue
        if not _is_test_plan_order(od):
            continue
        od_cands = {
            str(od.get("identifier", "")).lower().lstrip("@").strip(),
            str(od.get("uid", "")).lower().lstrip("@").strip(),
            str(od.get("locket_uid", "")).lower().lstrip("@").strip(),
            str(od.get("display_name", "")).lower().lstrip("@").strip(),
            str(od.get("account_target", "")).lower().lstrip("@").strip(),
            str(od.get("locket_username", "")).lower().lstrip("@").strip(),
            str(od.get("spotify_uid", "")).lower().lstrip("@").strip(),
        }
        od_cands.discard("")
        if cand_set & od_cands:
            return od
    return None


def fmt_datetime(iso: str | None) -> str:
    if not iso:
        return "—"
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone()
        return dt.strftime("%d/%m/%Y %H:%M")
    except Exception:
        return str(iso)


def get_dynamic_products() -> dict:
    try:
        from order_service import trigger_upstream_package_sync_bg
        trigger_upstream_package_sync_bg()
    except Exception:
        pass
    try:
        import database as db
        if hasattr(db, "apply_custom_prices"):
            db.apply_custom_prices()
        return PRODUCTS
    except Exception:
        return PRODUCTS


def product_info(product_key: str) -> dict:
    prods = get_dynamic_products()
    return prods.get(product_key, PRODUCTS.get(product_key, {}))


def plan_info(product_key: str, plan_key: str) -> dict:
    prods = get_dynamic_products()
    return prods.get(product_key, PRODUCTS.get(product_key, {})).get("plans", {}).get(plan_key, {})


def build_product_menu_text() -> str:
    prods = get_dynamic_products()
    banner_line = ""
    try:
        import database as db
        b = db.get_banner_config()
        if b and b.get("enabled", True) and b.get("text"):
            badge = b.get("tag") or b.get("badge") or "✨ UY TÍN"
            banner_line = f"🎉 <b>[{badge}]</b> {b.get('text')}\n━━━━━━━━━━━━━━━━━━━━━━━━━\n"
    except Exception:
        pass

    lines = [
        "✨ <b>HỆ THỐNG ALOPREMIUM.SHOP TỰ ĐỘNG</b> ✨",
        "━━━━━━━━━━━━━━━━━━━━━━━━━",
        banner_line + "⚡ <b>Kích hoạt siêu tốc qua DNS Profile</b>",
        "🛡 <b>Bảo hành trọn gói — Không cần mật khẩu</b>",
        "💎 <b>Ổn định, mượt mà trên mọi thiết bị iOS</b>",
        f"🌐 <b>Website chính thức:</b> <a href='{getattr(config, 'WEBSITE_URL', 'https://alopremium.shop')}'>AloPremium.Shop</a>",
        "━━━━━━━━━━━━━━━━━━━━━━━━━\n",
        "🛒 <b>DANH SÁCH DỊCH VỤ NỔI BẬT:</b>\n"
    ]
    for pk, pv in prods.items():
        lines.append(f"{pv['emoji']} <b>{pv['name'].upper()}</b>")
        lines.append(f"   └ <i>{pv['description']}</i>\n")
    lines.append("👇 <i>Chọn dịch vụ bạn muốn đăng ký hoặc mở Website bên dưới:</i>")
    return "\n".join(lines)


def build_plan_text(product_key: str) -> str:
    prods = get_dynamic_products()
    pv = prods.get(product_key, PRODUCTS[product_key])
    lines = [
        f"{pv['emoji']} <b>BẢNG GIÁ {pv['name'].upper()}</b>",
        "━━━━━━━━━━━━━━━━━━━━━━━━━",
        f"📋 <i>{pv['description']}</i>\n",
        "💎 <b>CÁC GÓI ĐANG MỞ BÁN:</b>"
    ]
    for pk, pln in pv["plans"].items():
        lines.append(f"  • <b>{pln['label']:10s}</b> ➔ <code>{fmt_price(pln['price'])}</code>")
    lines.extend([
        "\n━━━━━━━━━━━━━━━━━━━━━━━━━",
        "🔒 <b>Cam kết:</b> Bảo hành 1 đổi 1 trong suốt thời gian sử dụng.",
        "👇 <i>Chọn gói thời hạn bạn muốn mua bên dưới:</i>"
    ])
    return "\n".join(lines)


def status_emoji(status: str) -> str:
    return {
        "waiting_payment":  "💳",
        "pending_approval": "⏳",
        "paid_review":      "🧾",
        "pending":          "⏳",
        "done":             "✅",
        "failed":           "❌",
        "rejected":         "🚫",
        "cancelled":        "🚫",
    }.get(status, "❓")

import io
import uuid
from urllib.parse import quote


_VIETQR_BANK_BINS = {
    "TPB": "970423",
    "TPBANK": "970423",
    "MB": "970422",
    "MBBANK": "970422",
    "VCB": "970436",
    "VIETCOMBANK": "970436",
    "TCB": "970407",
    "TECHCOMBANK": "970407",
    "ACB": "970416",
    "BIDV": "970418",
    "ICB": "970415",
    "VIETINBANK": "970415",
    "VPB": "970432",
    "VPBANK": "970432",
    "VIB": "970441",
    "STB": "970403",
    "SACOMBANK": "970403",
    "SHB": "970443",
    "OCB": "970448",
    "MSB": "970426",
    "HDB": "970437",
    "SCB": "970429",
    "CAKE": "546034",
    "TIMO": "963388",
}


def _tlv(tag: str, val: str) -> str:
    return f"{tag}{len(val):02d}{val}"


def _crc16_ccitt(data: bytes) -> str:
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if (crc & 0x8000) else (crc << 1)
            crc &= 0xFFFF
    return f"{crc:04X}"


def sanitize_vietqr_memo(text: str, max_len: int = 50) -> str:
    """Chuẩn hóa nội dung chuyển khoản VietQR (chỉ ASCII A-Z a-z 0-9 và khoảng trắng, không gạch dưới/ký tự đặc biệt)."""
    s = str(text or "").replace("Đ", "D").replace("đ", "d")
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    # Gỡ gạch dưới và dấu gạch nối để app ngân hàng (Techcombank, VCB...) không báo lỗi ký tự đặc biệt
    s = s.replace("_", "").replace("-", "")
    s = re.sub(r"[^A-Za-z0-9 ]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:max(1, int(max_len or 50))].strip() if s else ""


def extract_order_id(raw: str) -> str:
    """Tách mã đơn gốc từ chuỗi người dùng/admin nhập (ORDERABC12345, ORDER_ABC12345 hoặc ABC12345)."""
    s = str(raw or "").strip().upper()
    return re.sub(r"^ORDER[_\s-]*", "", s).strip()


def format_bank_memo(order_id: str) -> str:
    """Tạo nội dung chuyển khoản chuẩn mọi ngân hàng VN (chữ + số không gạch dưới: ORDER<ID>)."""
    oid = extract_order_id(order_id)
    if not oid:
        return ""
    return sanitize_vietqr_memo(f"ORDER{oid}", max_len=50)


def build_vietqr_emv_payload(amount: int, add_info: str = "") -> str:
    """Tạo chuỗi QR chuẩn NAPAS VietQR EMVCo CRC-16 (hỗ trợ mọi app ngân hàng VN)."""
    bank_id = str(getattr(config, "BANK_ID", "TPB") or "TPB").strip().upper()
    account_no = re.sub(r"\s+", "", str(getattr(config, "ACCOUNT_NO", "") or "").strip())
    bank_bin = _VIETQR_BANK_BINS.get(bank_id, bank_id if bank_id.isdigit() and len(bank_id) == 6 else "970423")

    beneficiary = _tlv("00", bank_bin) + _tlv("01", account_no)
    nai = _tlv("00", "A000000727") + _tlv("01", beneficiary) + _tlv("02", "QRIBFTTA")
    amt_int = max(0, int(amount or 0))
    payload = (
        _tlv("00", "01")
        + _tlv("01", "12" if amt_int > 0 else "11")
        + _tlv("38", nai)
        + _tlv("53", "704")
    )
    if amt_int > 0:
        payload += _tlv("54", str(amt_int))
    payload += _tlv("58", "VN")
    clean_memo = sanitize_vietqr_memo(add_info, max_len=50)
    if clean_memo:
        payload += _tlv("62", _tlv("08", clean_memo))
    payload += "6304"
    return payload + _crc16_ccitt(payload.encode("utf-8"))


def generate_vietqr_png(amount: int, add_info: str = "") -> io.BytesIO:
    """Tạo ảnh PNG VietQR trực tiếp trong RAM bằng EMVCo NAPAS (không phụ thuộc cổng ngoài)."""
    payload = build_vietqr_emv_payload(amount, add_info)
    buf = generate_qr_code(payload)
    buf.name = "vietqr.png"
    return buf


def get_vietqr_url(amount: int, add_info: str) -> str:
    """Trả đường dẫn ảnh VietQR nội bộ (chuẩn hóa nội dung chuyển khoản không ký tự đặc biệt)."""
    amt = max(0, int(amount or 0))
    clean_info = sanitize_vietqr_memo(add_info, max_len=50)
    return f"/api/vietqr?amount={amt}&des={quote(clean_info)}"


def generate_qr_code(data: str) -> io.BytesIO:
    """Tạo ảnh QR Code định dạng PNG từ một URL hoặc chuỗi dữ liệu bất kỳ"""
    try:
        import qrcode
        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=10,
            border=2,
        )
        qr.add_data(data)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        bio = io.BytesIO()
        img.save(bio, format="PNG")
        bio.seek(0)
        bio.name = "qrcode.png"
        return bio
    except Exception as e:
        import requests
        # Fallback qua API nếu có vấn đề thư viện
        api_url = f"https://api.qrserver.com/v1/create-qr-code/?size=350x350&data={quote(data)}"
        r = requests.get(api_url, timeout=10)
        bio = io.BytesIO(r.content)
        bio.name = "qrcode.png"
        return bio


def get_qr_image_url(data: str) -> str:
    """Tạo URL ảnh QR code nhanh qua API (dùng cho web hoặc fallback)"""
    return f"https://api.qrserver.com/v1/create-qr-code/?size=300x300&data={quote(data)}"


ROOT_CA_CERT_B64 = (
    "MIIDNTCCAh2gAwIBAgIUOQqYkU7yWPiIWMNdvcQ5vM1NKgQwDQYJKoZIhvcNAQEL"
    "BQAwKjETMBEGA1UECgwKTG9ja2V0R29sZDETMBEGA1UEAwwKTG9ja2V0R29sZDAe"
    "Fw0yNjA5MzAxNDI5MDhaFw0zNjA5MjcxNDI5MDhaMCoxEzARBgNVBAoMCkxvY2tl"
    "dEdvbGQxEzARBgNVBAMMCkxvY2tldEdvbGQwggEiMA0GCSqGSIb3DQEBAQUAA4IB"
    "DwAwggEKAoIBAQCSgDJzEKZDUijfA1HYVGAIc9e2LVUsDk82iubefLGBXp6Ia5/F"
    "zGCn7RI4kkM6B4Gzdqcj52nZ2mQkh2hlftsE4SyKGlqnL/+50GnNRV8FkrIWb0UU"
    "I8SK22evSa/SW70CXTtTsezAXT5wodUcOzDZvhI6pxKzySEujg7WxRzYsfq1vr8t"
    "2yGJoV5NP0tqZShWq4RxZ7Tj4HyISHFE9+Upvy/8N2KQMKvMkSEphhxpk645dl+t"
    "F0Q37VV6bqZGVNEO/MdGaPzqMld8V3qbrv5eebIrOZBfZU5hRiTHiqK19FPuvvGx"
    "AjPsKGx27tx6+UoAGRlbQAyNBj7vKNMT6n0tAgMBAAGjUzBRMB0GA1UdDgQWBBT5"
    "dQfm6Eu5mNz5Od9cch7UlizH+jAfBgNVHSMEGDAWgBT5dQfm6Eu5mNz5Od9cch7U"
    "lizH+jAPBgNVHRMBAf8EBTADAQH/MA0GCSqGSIb3DQEBCwUAA4IBAQAXwYJMRJ9n"
    "PpRmS7IVWF0PcuLB9z5q3qanc/x+xOQOH4urgm8NAvHGkHNg7rE64wsMkA1O7GTU"
    "T+NP2pdEDu2/zfocfflvsN1l3Gu3Z193bWhcpvr8q8YgLJ4rP6relyFLIxEQ5FkD"
    "XsXqZFf5QOn6+KgdwdIwqos7knp5quBAKqHZbXXVWWxZgOILe4+8uRBAkG2ppZrZ"
    "E9hocAQ8HlcQOX+FsDQZ74vKCPx+mS9szHJJigHNnJRXHD8Ys1oIOjvDUT2nfMGM"
    "Kk5v1hO2IlF1wsGtaWn3ulMsmth4MVHtEtf5wJq48yc7UBXjaq/h9jnO81d9yyI2"
    "RAYZ52CqMLYR"
)


def generate_mobileconfig(service_name: str, display_name: str, dns_link: str = "") -> io.BytesIO:
    """
    Tạo file cấu hình iOS chuẩn Apple .mobileconfig tích hợp đầy đủ 2 thành phần bắt buộc:
    1. Chứng chỉ bảo mật ROOT CA (com.apple.security.root) để iOS tin cậy xác thực máy chủ.
    2. Cấu hình DoH DNS (com.apple.dnsSettings.managed) định tuyến HTTPS qua máy chủ cấp quyền.
    """
    clean_name = (display_name or "VIP").replace(" ", "_")
    uuid_top = str(uuid.uuid4())
    uuid_ca = str(uuid.uuid4())
    uuid_dns = str(uuid.uuid4())

    locket_domains = [
        "api.revenuecat.com",
        "firebaseremoteconfig.googleapis.com",
        "api.locketcamera.com",
        "us-central1-locket-4252a.cloudfunctions.net",
    ]
    spotify_domains = [
        "spclient.wg.spotify.com",
        "spclient.spotify.com",
        "dealer.spotify.com",
        "apresolve.spotify.com",
        "spotify.com",
    ]

    s_lower = (service_name or "").lower()
    if "spotify" in s_lower and "locket" not in s_lower and "combo" not in s_lower and "duo" not in s_lower:
        match_domains = spotify_domains
    elif "locket" in s_lower and "spotify" not in s_lower and "combo" not in s_lower and "duo" not in s_lower:
        match_domains = locket_domains
    else:
        # Combo / Duo VIP: Kích hoạt đồng thời cả Locket & Spotify
        match_domains = locket_domains + spotify_domains

    domains_xml = "\n".join(f"                    <string>{d}</string>" for d in match_domains)

    xml_content = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>PayloadContent</key>
    <array>
        <dict>
            <key>PayloadCertificateFileName</key>
            <string>LocketGold Root CA</string>
            <key>PayloadContent</key>
            <data>{ROOT_CA_CERT_B64}</data>
            <key>PayloadDescription</key>
            <string>Adds a CA root certificate</string>
            <key>PayloadDisplayName</key>
            <string>LocketGold CA</string>
            <key>PayloadIdentifier</key>
            <string>com.apple.security.root.{uuid_ca}</string>
            <key>PayloadType</key>
            <string>com.apple.security.root</string>
            <key>PayloadUUID</key>
            <string>{uuid_ca}</string>
            <key>PayloadVersion</key>
            <integer>1</integer>
        </dict>
        <dict>
            <key>DNSSettings</key>
            <dict>
                <key>DNSProtocol</key>
                <string>HTTPS</string>
                <key>ServerURL</key>
                <string>https://doh.2707226.xyz/dns-query/alopremiumshop</string>
                <key>ServerAddresses</key>
                <array>
                    <string>103.211.207.247</string>
                </array>
                <key>SupplementalMatchDomains</key>
                <array>
{domains_xml}
                </array>
            </dict>
            <key>PayloadDescription</key>
            <string>DNS-over-HTTPS via AloPremiumShop</string>
            <key>PayloadDisplayName</key>
            <string>AloPremiumShop DNS</string>
            <key>PayloadIdentifier</key>
            <string>com.apple.dnsSettings.managed.{uuid_dns}</string>
            <key>PayloadType</key>
            <string>com.apple.dnsSettings.managed</string>
            <key>PayloadUUID</key>
            <string>{uuid_dns}</string>
            <key>PayloadVersion</key>
            <integer>1</integer>
        </dict>
    </array>
    <key>PayloadDescription</key>
    <string>Uy Tín -Nhanh Gọn - Chất Lượng (Xem Video hướng ẩn trong Web-Bot)</string>
    <key>PayloadDisplayName</key>
    <string>AloPremiumShop</string>
    <key>PayloadIdentifier</key>
    <string>com.alopremiumshop.profile</string>
    <key>PayloadRemovalDisallowed</key>
    <false/>
    <key>PayloadType</key>
    <string>Configuration</string>
    <key>PayloadUUID</key>
    <string>{uuid_top}</string>
    <key>PayloadVersion</key>
    <integer>1</integer>
</dict>
</plist>"""
    buf = io.BytesIO(xml_content.encode("utf-8"))
    buf.name = "AloPremiumShop.mobileconfig"
    buf.seek(0)
    return buf




