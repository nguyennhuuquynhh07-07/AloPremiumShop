import math
import os

# Tự động nạp file .env nếu tồn tại (hỗ trợ cả môi trường Local và Render /etc/secrets/.env)
candidate_env_paths = [
    os.path.join(os.path.dirname(__file__), ".env"),
    os.path.join(os.getcwd(), ".env"),
    "/etc/secrets/.env",
]
for env_path in candidate_env_paths:
    if os.path.exists(env_path):
        try:
            with open(env_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        key, val = line.split("=", 1)
                        key = key.strip()
                        val = val.strip().strip('"').strip("'")
                        if key and key not in os.environ:
                            os.environ[key] = val
        except Exception:
            pass


# ============================================================
#  1. CẤU HÌNH BOT TELEGRAM & ADMIN
# ============================================================
def _required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Thiếu biến môi trường bắt buộc: {name}")
    return value


BOT_TOKEN = _required_env("TELEGRAM_BOT_TOKEN")
admin_ids_raw = os.getenv("ADMIN_IDS", os.getenv("ADMIN_ID", "")).strip()
if not admin_ids_raw:
    raise RuntimeError("Thiếu biến môi trường bắt buộc: ADMIN_IDS hoặc ADMIN_ID")
ADMIN_IDS = [int(x.strip()) for x in admin_ids_raw.split(",") if x.strip()]
SUPPORT_PHONE = os.getenv("SUPPORT_PHONE", "")
SUPPORT_TELEGRAM = os.getenv("SUPPORT_TELEGRAM", "")
SUPPORT_USERNAME = os.getenv("SUPPORT_USERNAME", "")
WEBSITE_URL = os.getenv("WEBSITE_URL", "https://alopremium.shop").strip()
ZALO_GROUP_URL = os.getenv("ZALO_GROUP_URL", "").strip()
ZALO_GROUP_QR = os.getenv("ZALO_GROUP_QR", "zalo_group_qr.png").strip()
ZALO_BOT_TOKEN = os.getenv("ZALO_BOT_TOKEN", "").strip()
ZALO_WEBHOOK_SECRET = os.getenv("ZALO_WEBHOOK_SECRET", "").strip()
ADMIN_PIN = _required_env("ADMIN_PIN")
SUPER_ADMIN_USERNAME = os.getenv("SUPER_ADMIN_USERNAME", "").strip().lower()
SUPER_ADMIN_PASSWORD = os.getenv("SUPER_ADMIN_PASSWORD", "").strip()

# ============================================================
#  2. CẤU HÌNH THANH TOÁN (VIETQR & THUEAPIBANK)
# ============================================================
BANK_ID = (os.getenv("BANK_CODE", "ACB") or "ACB").strip()
BANK_CODE = BANK_ID
BANK_NAME = (os.getenv("BANK_NAME", "ACB") or "ACB").strip()
ACCOUNT_NO = (os.getenv("BANK_ACCOUNT", "8030720258") or "8030720258").strip()
BANK_ACCOUNT = ACCOUNT_NO
ACCOUNT_NAME = (os.getenv("ACCOUNT_HOLDER", "NGUYEN NHU QUYNH") or "NGUYEN NHU QUYNH").strip()
ACCOUNT_HOLDER = ACCOUNT_NAME
PRICE_VND = int(os.getenv("PRICE_VND", "200000"))
AUTO_APPROVE = os.getenv("AUTO_APPROVE", "False").lower() in ("true", "1", "yes")
THUEAPIBANK_TOKEN = os.getenv("THUEAPIBANK_TOKEN", "").strip()
_DEFAULT_BANK_API_URL = (
    "https://thueapibank.vn/historyapitpbv2"
    if BANK_ID.upper() in ("TPB", "TPBANK", "970423")
    else "https://thueapibank.vn/historyapiacb"
)
THUEAPIBANK_API_URL = (
    os.getenv("THUEAPIBANK_API_URL", _DEFAULT_BANK_API_URL)
    or _DEFAULT_BANK_API_URL
).strip().rstrip("/")

# ============================================================
#  3. CẤU HÌNH API CTV (locket.2707226.xyz) - GÓI LOCKET & SPOTIFY
# ============================================================
SECRET_KEY = _required_env("SECRET_KEY")
PUBLIC_KEY = _required_env("PUBLIC_KEY")
API_KEY = SECRET_KEY
API_BASE_URL = (os.getenv("API_BASE_URL", "https://locket.2707226.xyz") or "https://locket.2707226.xyz").strip().rstrip("/")

DNS_BASE_URL = os.getenv("DNS_BASE_URL", "").strip()
DNS_SLUG = os.getenv("DNS_SLUG", "").strip()
DNS_COMBO_URL = os.getenv("DNS_COMBO_URL", f"{DNS_BASE_URL}/{DNS_SLUG}" if DNS_BASE_URL and DNS_SLUG else "https://doh.2707226.xyz/alopremiumshop").strip()

# ============================================================
#  4. DANH SÁCH DỊCH VỤ & BẢNG GIÁ (LOCKET & SPOTIFY)
# ============================================================
PRODUCTS = {
    "locket": {
        "name": "Locket Gold VIP",
        "emoji": "💛",
        "service": "locket",
        "description": "Mở khoá toàn bộ tính năng Locket Gold – Widget ảnh live trên màn hình chính.",
        "plans": {
            "test": {"label": "Test 3 Ngày", "packageCode": "LKGT3D",   "price": 5000, "durationDays": 3},
            "6m":   {"label": "6 Tháng",     "packageCode": "LKG6M",    "price": 40000, "badge": "🔥 Phổ biến nhất"},
            "1y":   {"label": "1 Năm",       "packageCode": "LKG1Y",    "price": 60000, "badge": "🔥 Tiết kiệm hơn"},
            "ltm":  {"label": "Vĩnh Viễn",   "packageCode": "LKGVV",    "price": 160000},
        },
    },
    "spotify": {
        "name": "Spotify Premium",
        "emoji": "🎵",
        "service": "spotify",
        "description": "Nghe nhạc không giới hạn, không quảng cáo, tải nhạc offline – Spotify Premium DNS.",
        "plans": {
            "test": {"label": "Test 3 Ngày", "packageCode": "SPT",      "price": 5000, "durationDays": 3},
            "6m":   {"label": "6 Tháng",     "packageCode": "SP6M",     "price": 40000, "badge": "🔥 Phổ biến nhất"},
            "1y":   {"label": "1 Năm",       "packageCode": "SPOTIFY1Y", "price": 60000, "badge": "🔥 Tiết kiệm hơn"},
            "ltm":  {"label": "Vĩnh Viễn",   "packageCode": "SPVV",      "price": 180000},
        },
    },
    "locket_spotify": {
        "name": "Combo Duo VIP (Locket + Spotify)",
        "emoji": "👑",
        "service": "combo",
        "description": "Trọn bộ Locket Gold VIP & Spotify Premium – Tiết kiệm tới 81.000đ, kích hoạt đồng thời cả hai dịch vụ.",
        "plans": {
            "6m":   {"label": "6 Tháng",     "packageCode": "COMBO6M",  "price": 65000, "badge": "🔥 Phổ biến nhất"},
            "1y":   {"label": "1 Năm",       "packageCode": "COMBO1Y",  "price": 99000, "badge": "🔥 Tiết kiệm hơn"},
            "ltm":  {"label": "Vĩnh Viễn",   "packageCode": "COMBOVV",  "price": 259000},
        },
    },
    "locket_ai": {
        "name": "VIP ALL-IN-ONE (Locket Gold & AI Filters)",
        "emoji": "✨",
        "service": "locket_ai",
        "description": "Gói Vĩnh Viễn All-in-One: Locket Gold, AI Filters, Spotify, SoundCloud Go+, YouTube Premium.",
        "plans": {
            "ltm":  {"label": "Vĩnh Viễn",   "packageCode": "VIP_ALLINONE", "price": 250000},
        },
    },
}

VIP_DOWNLOAD_URL = "https://locket.jayteam.click/download.php?token=jt_8b08db1702f75cc06d1c4516989913a0&server=1"
STUDIO_CAPTION_BASE_URL = "https://locket.jayteam.click/caption.html?u="
STUDIO_CAPTION_PRICE = 10000
JAYTEAM_API_BASE_URL = (os.getenv("JAYTEAM_API_BASE_URL", "https://locket.jayteam.click") or "https://locket.jayteam.click").strip().rstrip("/")
JAYTEAM_API_KEY = (os.getenv("JAYTEAM_API_KEY", "") or "").strip()
JAYTEAM_BASE_4_APPS = ("locket", "youtube", "spotify", "soundcloud")
JAYTEAM_ADDON_5_APPS = ("duolingo", "wink", "camscanner", "elsa", "alightmotion", "meitu")
JAYTEAM_EXT_APPS = (
    {"id": "locket", "label": "Locket Gold VIP", "short": "Locket Gold", "emoji": "💛", "group": "base", "default_price": 0, "desc": "Viền vàng · Video 60s · AI Filter"},
    {"id": "youtube", "label": "YouTube VIP (NoAds & PiP)", "short": "YouTube VIP", "emoji": "▶️", "group": "base", "default_price": 0, "desc": "Chặn quảng cáo · Phát nền PiP"},
    {"id": "spotify", "label": "Spotify Premium VIP", "short": "Spotify VIP", "emoji": "🎵", "group": "base", "default_price": 0, "desc": "Nghe nhạc không Ads · Chọn bài"},
    {"id": "soundcloud", "label": "SoundCloud Go+", "short": "SoundCloud", "emoji": "🎧", "group": "base", "default_price": 0, "desc": "Nhạc chất lượng cao · Không Ads"},
    {"id": "duolingo", "label": "Duolingo Super / Max", "short": "Duolingo VIP", "emoji": "🦉", "group": "addon", "default_price": 5000, "desc": "Tim vô hạn · Giải thích AI Max"},
    {"id": "wink", "label": "Wink Video VIP", "short": "Wink VIP", "emoji": "✨", "group": "addon", "default_price": 5000, "desc": "Làm đẹp & nét video AI 4K"},
    {"id": "camscanner", "label": "CamScanner Pro (SVIP)", "short": "CamScanner", "emoji": "📄", "group": "addon", "default_price": 5000, "desc": "Scan tài liệu HD · Xóa watermark"},
    {"id": "elsa", "label": "ELSA Speak Pro", "short": "ELSA Pro", "emoji": "🗣️", "group": "addon", "default_price": 5000, "desc": "Luyện phát âm tiếng Anh AI"},
    {"id": "alightmotion", "label": "Alight Motion Pro", "short": "Alight Motion", "emoji": "🎬", "group": "addon", "default_price": 5000, "desc": "Edit Motion Pro · Xuất 4K/XML"},
    {"id": "meitu", "label": "Meitu VIP", "short": "Meitu VIP", "emoji": "🪄", "group": "addon", "default_price": 5000, "desc": "Bộ lọc ảnh & makeup AI VIP"},
)
JAYTEAM_STANDALONE_DEFAULT_PRICES = {
    "7d": 15000,
    "30d": 29000,
    "90d": 49000,
    "180d": 59000,
    "365d": 79000,
    "lifetime": 119000,
}
JAYTEAM_EXT_APP_MAP = {item["id"]: item for item in JAYTEAM_EXT_APPS}
JAYTEAM_IOS_PACKAGE_MAP = {
    "7d": "VIP_7DAYS",
    "30d": "VIP_1MONTH",
    "90d": "VIP_3MONTHS",
    "180d": "VIP_6MONTHS",
    "365d": "VIP_1YEAR",
    "lifetime": "VIP_LIFETIME",
}
JAYTEAM_ANDROID_PACKAGES = (
    {"id": "ANDROID_1M", "label": "Locket Android 1 Tháng", "days": 30, "default_price": 49000, "default_enabled": False},
    {"id": "ANDROID_180D", "label": "Locket Android 6 Tháng", "days": 180, "default_price": 69000, "default_enabled": True},
    {"id": "ANDROID_365D", "label": "Locket Android 1 Năm", "days": 365, "default_price": 99000, "default_enabled": True},
    {"id": "ANDROID_LIFETIME", "label": "Locket Android Vĩnh Viễn", "days": 0, "default_price": 199000, "default_enabled": False},
)
JAYTEAM_ANDROID_PACKAGE_MAP = {item["id"]: item for item in JAYTEAM_ANDROID_PACKAGES}
JAYTEAM_EXT_DEFAULT_CONFIG = {
    "enabled": True,
    "auto_activate_enabled": True,
    "android_enabled": True,
    "allow_ai_default": True,
    "merge_apps_default": True,
    "tab_label": "Gói Mở Rộng",
    "title": "VIP Đa Ứng Dụng iOS & Locket Android",
    "subtitle": "iOS 4in1 nền + 6 App chọn thêm (DNS) · Locket Gold Android (APK) · Quét QR tự duyệt",
    "badge": "API v2.0 · iOS & Android",
    "min_order_price": 10000,
    "combo_cap_30d": 0,
    "legacy_migration_enabled": True,
    "legacy_migration_fee": 10000,
    "legacy_upgrade_fees": {
        "7d": 0,
        "30d": 10000,
        "90d": 15000,
        "180d": 20000,
        "365d": 30000,
        "lifetime": 50000,
    },
    "ios_base_4in1_price_30d": 29000,
    "ios_locket_only_price_30d": 19000,
    "ios_addon_price": 5000,
    "app_prices": {item["id"]: int(item["default_price"]) for item in JAYTEAM_EXT_APPS},
    "standalone_apps": {
        item["id"]: {
            "enabled": True,
            "prices": dict(JAYTEAM_STANDALONE_DEFAULT_PRICES),
        }
        for item in JAYTEAM_EXT_APPS
    },
    "durations": {
        "7d": {"label": "7 Ngày", "days": 7, "enabled": False, "multiplier": 0.4, "package_code": "VIP_7DAYS"},
        "30d": {"label": "1 Tháng", "days": 30, "enabled": False, "multiplier": 1.0, "package_code": "VIP_1MONTH"},
        "90d": {"label": "3 Tháng", "days": 90, "enabled": False, "multiplier": 2.5, "package_code": "VIP_3MONTHS"},
        "180d": {"label": "6 Tháng", "days": 180, "enabled": True, "multiplier": 4.5, "package_code": "VIP_6MONTHS"},
        "365d": {"label": "1 Năm", "days": 365, "enabled": True, "multiplier": 8.0, "package_code": "VIP_1YEAR"},
        "lifetime": {"label": "Vĩnh Viễn", "days": 0, "enabled": True, "multiplier": 15.0, "package_code": "VIP_LIFETIME"},
    },
    "android_packages": {
        item["id"]: {
            "id": item["id"],
            "label": item["label"],
            "days": item["days"],
            "enabled": bool(item.get("default_enabled", True)),
            "price": item["default_price"],
        }
        for item in JAYTEAM_ANDROID_PACKAGES
    },
}
_DEFAULT_APPS_ADDON_CATALOG = (
    {
        "id": "youtube",
        "label": "YouTube Premium",
        "short": "YouTube",
        "icon": "🎬",
        "price": int(os.getenv("ADDON_PRICE_YOUTUBE", "30000") or 30000),
    },
    {
        "id": "wink",
        "label": "Wink VIP",
        "short": "Wink VIP",
        "icon": "✨",
        "price": int(os.getenv("ADDON_PRICE_WINK", "0") or 0),
        "is_gift": True,
    },
    {
        "id": "meitu",
        "label": "Meitu VIP",
        "short": "Meitu VIP",
        "icon": "🪄",
        "price": int(os.getenv("ADDON_PRICE_MEITU", "50000") or 50000),
    },
    {
        "id": "spotify",
        "label": "Spotify Premium",
        "short": "Spotify",
        "icon": "🎵",
        "price": int(os.getenv("ADDON_PRICE_SPOTIFY", "10000") or 10000),
    },
    {
        "id": "duolingo",
        "label": "Duolingo Super",
        "short": "Duolingo",
        "icon": "🦉",
        "price": int(os.getenv("ADDON_PRICE_DUOLINGO", "10000") or 10000),
    },
)
APPS_ADDON_CATALOG = [dict(it) for it in _DEFAULT_APPS_ADDON_CATALOG]
APPS_ADDON_MAP = {item["id"]: item for item in APPS_ADDON_CATALOG}
APPS_ADDON_PRICE = int(os.getenv("APPS_ADDON_PRICE", "20000") or 20000)
APPS_ADDON_IDS = ("wink", "duolingo", "spotify")
APPS_ADDON_LABEL = "Wink VIP + Duolingo + Spotify"

_DEFAULT_LOCKET_BUNDLE_PLANS = {
    "meitu": {
        "id": "meitu",
        "name": "Meitu VIP",
        "full_name": "Meitu VIP (Mua riêng)",
        "emoji": "🪄",
        "badge": "Làm đẹp AI",
        "plans": {
            "6m":  {"label": "6 Tháng",   "price": 49000,  "packageCode": "BUNDLE_MEITU_6M"},
            "1y":  {"label": "1 Năm",     "price": 90000,  "packageCode": "BUNDLE_MEITU_1Y"},
            "ltm": {"label": "Vĩnh Viễn", "price": 199000, "packageCode": "BUNDLE_MEITU_VV"},
        },
    },
    "wink": {
        "id": "wink",
        "name": "Wink VIP",
        "full_name": "Wink VIP (Mua riêng)",
        "emoji": "✨",
        "badge": "Video 4K AI",
        "plans": {
            "6m":  {"label": "6 Tháng",   "price": 49000,  "packageCode": "BUNDLE_WINK_6M"},
            "1y":  {"label": "1 Năm",     "price": 90000,  "packageCode": "BUNDLE_WINK_1Y"},
            "ltm": {"label": "Vĩnh Viễn", "price": 189000, "packageCode": "BUNDLE_WINK_VV"},
        },
    },
    "youtube": {
        "id": "youtube",
        "name": "YouTube Premium",
        "full_name": "YouTube Premium (Mua riêng)",
        "emoji": "▶️",
        "badge": "Không Ads",
        "plans": {
            "6m":  {"label": "6 Tháng",   "price": 49000,  "packageCode": "BUNDLE_YOUTUBE_6M"},
            "1y":  {"label": "1 Năm",     "price": 90000,  "packageCode": "BUNDLE_YOUTUBE_1Y"},
            "ltm": {"label": "Vĩnh Viễn", "price": 189000, "packageCode": "BUNDLE_YOUTUBE_VV"},
        },
    },
    "spotify": {
        "id": "spotify",
        "name": "Spotify Premium",
        "full_name": "Spotify Premium (Mua kèm)",
        "emoji": "🎵",
        "badge": "Lossless",
        "plans": {
            "6m":  {"label": "6 Tháng",   "price": 40000,  "packageCode": "BUNDLE_SPOTIFY_6M"},
            "1y":  {"label": "1 Năm",     "price": 60000,  "packageCode": "BUNDLE_SPOTIFY_1Y"},
            "ltm": {"label": "Vĩnh Viễn", "price": 180000, "packageCode": "BUNDLE_SPOTIFY_VV"},
        },
    },
    "duolingo": {
        "id": "duolingo",
        "name": "Duolingo Super",
        "full_name": "Duolingo Super (Mua riêng / Kèm)",
        "emoji": "🦉",
        "badge": "Ngoại Ngữ",
        "plans": {
            "6m":  {"label": "6 Tháng",   "price": 25000,  "packageCode": "BUNDLE_DUOLINGO_6M"},
            "1y":  {"label": "1 Năm",     "price": 45000,  "packageCode": "BUNDLE_DUOLINGO_1Y"},
            "ltm": {"label": "Vĩnh Viễn", "price": 90000,  "packageCode": "BUNDLE_DUOLINGO_VV"},
        },
    },
}


def _copy_default_locket_bundles() -> dict:
    return {
        bid: {
            **bdata,
            "plans": {pk: dict(pv) for pk, pv in (bdata.get("plans") or {}).items()},
        }
        for bid, bdata in _DEFAULT_LOCKET_BUNDLE_PLANS.items()
    }


LOCKET_BUNDLE_PLANS = _copy_default_locket_bundles()

DEFAULT_LOCKET_PAIR_BUNDLE_PRICES = {
    "6m": 80000,   # Locket 6m (40k) + 1 app 6m (40k) = 80k
    "1y": 135000,  # Locket 1y (60k) + 1 app 1y (75k) = 135k
    "ltm": 340000, # Locket VV (160k) + 1 app VV (180k) = 340k
}

VIP_INFO_PACKAGES = (
    {
        "id": "meitu",
        "name": "Meitu VIP",
        "subtitle": "Chỉnh sửa ảnh và làm đẹp",
        "emoji": "🪄",
        "badge": "Làm đẹp AI",
        "accent": "pink",
        "addon_id": "meitu",
        "features": (
            "Mở khóa hơn 1.000+ tài nguyên VIP (tùy khu vực).",
            "Bộ lọc màu ảnh cao cấp.",
            "Sticker, khung ảnh và hiệu ứng độc quyền.",
            "Makeup ảo, trang điểm và làm đẹp khuôn mặt.",
            "Chỉnh sửa mắt, răng và nếp nhăn.",
            "Chỉnh tóc mái và các chi tiết chân dung.",
            "Chỉnh sửa ảnh bằng AI.",
            "Hiệu ứng camera AR.",
            "Chỉnh sửa video và làm đẹp khuôn mặt trong video.",
            "Không quảng cáo.",
            "Xuất ảnh không watermark theo quyền lợi gói.",
        ),
    },
    {
        "id": "wink",
        "name": "Wink VIP",
        "subtitle": "Chỉnh sửa và nâng cấp chất lượng ảnh/video",
        "emoji": "✨",
        "badge": "Video 4K AI",
        "accent": "violet",
        "addon_id": "wink",
        "features": (
            "Nâng cấp video lên 4K không giới hạn theo quyền lợi VIP.",
            "AI làm nét video.",
            "Khử nhiễu hình ảnh.",
            "Làm đẹp khuôn mặt trong video.",
            "AI chỉnh sửa chân dung.",
            "Phục hồi ảnh cũ.",
            "Tăng độ phân giải ảnh.",
            "Xóa vật thể bằng AI.",
            "Xóa watermark bằng AI.",
            "Tăng cường màu sắc.",
            "Cải thiện video ban đêm.",
            "Hiệu ứng AI và bộ lọc độc quyền.",
            "Tạo ảnh động và hiệu ứng chuyển động.",
            "Ưu tiên tốc độ xử lý.",
            "Xuất video không watermark.",
        ),
    },
    {
        "id": "capcut",
        "name": "CapCut Pro",
        "subtitle": "Chỉnh sửa video Pro & công cụ AI",
        "emoji": "🎬",
        "badge": "Edit Pro",
        "accent": "sky",
        "addon_id": "capcut",
        "features": (
            "Hiệu ứng video Pro độc quyền",
            "Filter màu cao cấp",
            "Transition Pro",
            "Font, kiểu chữ, hiệu ứng chữ VIP",
            "Tài nguyên âm thanh cao cấp",
            "Tạo phụ đề tự động",
            "Công cụ chỉnh sửa video AI",
            "Retouch khuôn mặt, hiệu ứng cơ thể",
            "Camera tracking",
            "Hỗ trợ xuất 4K/60FPS tùy thiết bị",
            "Tùy chọn xuất không watermark",
            "Cloud storage",
            "Thư viện template cao cấp",
        ),
    },
    {
        "id": "youtube",
        "name": "YouTube Premium",
        "subtitle": "Xem video & nghe nhạc không quảng cáo",
        "emoji": "▶️",
        "badge": "Không Ads",
        "accent": "rose",
        "addon_id": "youtube",
        "features": (
            "Xem video không quảng cáo của YouTube",
            "Phát video khi tắt màn hình",
            "Xem video cửa sổ nổi",
            "Tải video xem ngoại tuyến",
            "Nghe nhạc không quảng cáo",
            "Nghe nhạc không cần phát hình",
            "Tự động tải nội dung đề xuất",
            "Tiếp tục xem từ vị trí đã dừng",
            "Thêm video vào danh sách chờ",
            "Chuyển nhanh đến đoạn đáng xem",
            "Chất lượng hình ảnh 1080p nâng cao trên video hỗ trợ",
            "Chất lượng âm thanh nâng cao trên nội dung hỗ trợ",
        ),
    },
)
VIP_INFO_PACKAGES_MAP = {item["id"]: item for item in VIP_INFO_PACKAGES}


def sync_addon_catalog(items: list[dict]) -> list[dict]:
    """Cập nhật động danh sách App đi kèm dùng chung trên toàn hệ thống (không làm mất reference)."""
    cleaned: list[dict] = []
    seen: set[str] = set()
    for raw in (items or []):
        if not isinstance(raw, dict):
            continue
        aid = str(raw.get("id") or "").strip().lower()
        if not aid or aid in seen:
            continue
        seen.add(aid)
        entry = {
            "id": aid,
            "label": str(raw.get("label") or aid).strip()[:80],
            "short": str(raw.get("short") or raw.get("label") or aid).strip()[:32],
            "icon": str(raw.get("icon") or "📱").strip()[:8] or "📱",
            "price": max(0, int(raw.get("price") or 0)),
        }
        if raw.get("original_price"):
            try:
                op = int(raw["original_price"])
                if op > 0:
                    entry["original_price"] = op
            except (ValueError, TypeError):
                pass
        if raw.get("is_custom"):
            entry["is_custom"] = True
        cleaned.append(entry)
    APPS_ADDON_CATALOG[:] = cleaned
    APPS_ADDON_MAP.clear()
    for item in APPS_ADDON_CATALOG:
        APPS_ADDON_MAP[item["id"]] = item
    return APPS_ADDON_CATALOG


def is_test_trial_plan(plan: str = "", package_code: str = "") -> bool:
    """Kiểm tra gói có phải gói Test 3 Ngày dùng thử hay không."""
    p_low = str(plan or "").strip().lower()
    pkg_up = str(package_code or "").strip().upper()
    return p_low == "test" or pkg_up in ("LKGT3D", "SPT")


def normalize_addon_apps(
    raw_apps=None,
    product: str = "locket",
    legacy_has_addon: bool = False,
    plan: str = "",
    package_code: str = "",
    excluded_apps=None,
) -> list[str]:
    """Chuẩn hóa danh sách appId đi kèm hợp lệ theo đúng thứ tự catalog và sản phẩm."""
    prod = str(product or "").strip().lower()
    if prod not in ("locket", "combo", "locket_spotify", "apps_upgrade"):
        return []
    if prod != "apps_upgrade" and is_test_trial_plan(plan, package_code):
        if isinstance(raw_apps, (list, tuple, set)):
            has_w = any(str(x or "").strip().lower() == "wink" for x in raw_apps)
        elif isinstance(raw_apps, str):
            has_w = any(str(x or "").strip().lower() == "wink" for x in raw_apps.split(","))
        else:
            has_w = False
        ex_set = {str(x or "").strip().lower() for x in (excluded_apps or []) if str(x or "").strip()}
        return ["wink"] if (has_w and "wink" in APPS_ADDON_MAP and "wink" not in ex_set) else []
    excluded = {"spotify"} if prod in ("combo", "locket_spotify") else set()
    if excluded_apps:
        excluded |= {str(x or "").strip().lower() for x in excluded_apps if str(x or "").strip()}
    chosen: set[str] = set()
    if isinstance(raw_apps, (list, tuple, set)):
        for x in raw_apps:
            aid = str(x or "").strip().lower()
            if aid in APPS_ADDON_MAP and aid not in excluded:
                chosen.add(aid)
    elif isinstance(raw_apps, str) and raw_apps.strip():
        for x in raw_apps.split(","):
            aid = str(x or "").strip().lower()
            if aid in APPS_ADDON_MAP and aid not in excluded:
                chosen.add(aid)
    elif legacy_has_addon and prod == "locket":
        for aid in APPS_ADDON_IDS:
            if aid in APPS_ADDON_MAP and aid not in excluded:
                chosen.add(aid)
    return [item["id"] for item in APPS_ADDON_CATALOG if item["id"] in chosen]


def resolve_locket_bundle(bundle_id: str, plan: str = "", package_code: str = "") -> tuple[str, dict | None, dict | None]:
    """Trả về (bundle_id, bundle_meta, plan_meta) nếu chọn gói Locket trọn bộ hoặc Spotify qua UserLocket hợp lệ."""
    bid = str(bundle_id or "").strip().lower()
    if not bid or is_test_trial_plan(plan, package_code):
        return "", None, None
    pl_key = str(plan or "").strip().lower()
    if bid == "spotify":
        sp_prod = PRODUCTS.get("spotify")
        if not isinstance(sp_prod, dict):
            return "", None, None
        sp_plans = sp_prod.get("plans") or {}
        pl_obj = sp_plans.get(pl_key)
        if not isinstance(pl_obj, dict) or is_test_trial_plan(pl_key, str(pl_obj.get("packageCode") or "")):
            return "", None, None
        sp_meta = {
            "id": "spotify",
            "name": "Spotify Premium",
            "full_name": "Spotify Premium (Mua riêng)",
            "emoji": "🎵",
            "badge": "Chỉ bật Spotify",
            "plans": {k: v for k, v in sp_plans.items() if k != "test"},
        }
        return "spotify", sp_meta, pl_obj
    b_obj = LOCKET_BUNDLE_PLANS.get(bid)
    if not isinstance(b_obj, dict):
        return "", None, None
    pl_obj = (b_obj.get("plans") or {}).get(pl_key)
    if not isinstance(pl_obj, dict):
        return "", None, None
    return bid, b_obj, pl_obj


def resolve_bundle_discount_percent(num_apps: int, combo_cfg: dict | None = None) -> int:
    """Tính % giảm giá ẩn khi gộp nhiều app: mặc định 2 app = 8%, >= 3 app = 12%."""
    cfg = combo_cfg if isinstance(combo_cfg, dict) else {}
    if not bool(cfg.get("enabled", False)):
        return 0
    try:
        min_apps = max(2, int(cfg.get("min_apps", 2) or 2))
    except (ValueError, TypeError):
        min_apps = 2
    if num_apps < min_apps:
        return 0
    try:
        base_pct = max(0, min(80, int(cfg.get("discount_percent", 0) or 0)))
    except (ValueError, TypeError):
        base_pct = 0
    if num_apps >= 3:
        raw_p = cfg.get("three_apps_percent")
    else:
        raw_p = cfg.get("two_apps_percent")
    if raw_p is None:
        return base_pct
    try:
        return max(0, min(80, int(raw_p)))
    except (ValueError, TypeError):
        return base_pct


def get_locket_pair_addon_price(
    app_id: str,
    addon_plan_key: str,
    locket_plan_key: str,
    pair_cfg: dict | None = None,
    locket_base_price: int | None = None,
) -> int | None:
    """
    Tính giá cộng thêm của 1 app (Meitu / Wink / YouTube) khi mua KÈM Locket CÙNG thời hạn:
    add_on = max(0, pair_total[plan] - locket_base_price[plan]).
    Trả về None nếu không áp dụng (khác thời hạn, ngoài 3 app bundle, hoặc đang tắt).
    """
    aid = str(app_id or "").strip().lower()
    ap_k = str(addon_plan_key or "").strip().lower()
    lk_k = str(locket_plan_key or "").strip().lower()
    if aid not in LOCKET_BUNDLE_PLANS or aid in ("spotify", "duolingo"):
        return None
    if not ap_k or not lk_k or lk_k == "test" or ap_k != lk_k:
        return None
    cfg = pair_cfg if isinstance(pair_cfg, dict) else {}
    if cfg.get("enabled") is False:
        return None
    prices_map = cfg.get("prices") if isinstance(cfg.get("prices"), dict) else DEFAULT_LOCKET_PAIR_BUNDLE_PRICES
    raw_pair = prices_map.get(lk_k) if lk_k in prices_map else DEFAULT_LOCKET_PAIR_BUNDLE_PRICES.get(lk_k)
    if raw_pair is None:
        return None
    try:
        pair_total = max(0, int(raw_pair))
    except (ValueError, TypeError):
        return None
    if locket_base_price is None:
        locket_plans = (PRODUCTS.get("locket") or {}).get("plans") or {}
        if lk_k not in locket_plans:
            return None
        locket_base_price = max(0, int(locket_plans[lk_k].get("price") or 0))
    return max(0, pair_total - max(0, int(locket_base_price)))


def calc_addon_bundle_pricing(
    addon_ids: list[str] | tuple[str, ...],
    product: str = "locket",
    plan: str = "",
    package_code: str = "",
    combo_cfg: dict | None = None,
    excluded_apps=None,
    addon_plans: dict | None = None,
    default_plan: str = "6m",
    use_bundle_tiers: bool | None = None,
    pair_cfg: dict | None = None,
    apply_combo_discount: bool | None = None,
) -> dict:
    """Tính giá gốc, giảm giá gộp combo (nếu áp dụng) và giá cuối cùng cho danh sách app đi kèm."""
    prod_low = str(product or "").strip().lower()
    use_tiers = bool(use_bundle_tiers) if use_bundle_tiers is not None else (prod_low == "apps_upgrade")
    apply_locket_pair = (prod_low == "locket") and use_tiers
    norm_plans: dict[str, str] = {}
    item_prices: dict[str, int] = {}
    if use_tiers:
        norm, norm_plans, item_prices = resolve_upgrade_addon_selection(
            addon_ids,
            addon_plans=addon_plans,
            default_plan=default_plan,
            excluded_apps=excluded_apps,
            product=prod_low or "locket",
            plan=plan,
            package_code=package_code,
            pair_cfg=pair_cfg,
            apply_locket_pair_pricing=apply_locket_pair,
        )
        raw_price = sum(int(item_prices.get(aid, 0)) for aid in norm)
    else:
        norm = normalize_addon_apps(
            addon_ids,
            product=product,
            plan=plan,
            package_code=package_code,
            excluded_apps=excluded_apps,
        )
        raw_price = sum(int(APPS_ADDON_MAP[aid]["price"]) for aid in norm)
        item_prices = {aid: int(APPS_ADDON_MAP[aid]["price"]) for aid in norm}
    cfg = combo_cfg if isinstance(combo_cfg, dict) else {}
    try:
        min_apps = max(2, int(cfg.get("min_apps", 2) or 2))
    except (ValueError, TypeError):
        min_apps = 2
    use_combo_disc = bool(apply_combo_discount) if apply_combo_discount is not None else (not apply_locket_pair)
    pct = resolve_bundle_discount_percent(len(norm), cfg) if use_combo_disc else 0

    discount_amount = 0
    if pct > 0 and raw_price > 0 and len(norm) >= min_apps:
        raw_disc = raw_price * pct / 100.0
        if raw_price >= 2000:
            discount_amount = int(math.floor(raw_disc / 1000.0 + 0.5)) * 1000
            if discount_amount == 0 and raw_disc >= 500:
                discount_amount = 1000
        else:
            discount_amount = int(math.floor(raw_disc + 0.5))
        discount_amount = max(0, min(raw_price, discount_amount))

    final_price = max(0, raw_price - discount_amount)
    combo_applied = discount_amount > 0
    return {
        "apps": norm,
        "plans": norm_plans,
        "item_prices": item_prices,
        "raw_price": raw_price,
        "discount_amount": discount_amount,
        "final_price": final_price,
        "combo_applied": combo_applied,
        "discount_percent": pct if combo_applied else 0,
        "min_apps": min_apps,
        "hide_from_customer": bool(cfg.get("hide_from_customer", True)),
    }


UPGRADE_DURATION_ORDER = ("6m", "1y", "ltm")
UPGRADE_DURATION_LABELS = {
    "6m": "6 Tháng",
    "1y": "1 Năm",
    "ltm": "Vĩnh Viễn",
}

ALL_IN_ONE_SELECTABLE_APPS = ("locket", "meitu", "youtube", "spotify", "duolingo")
ALL_IN_ONE_APP_META = {
    "locket":   {"id": "locket",   "name": "Locket Gold VIP", "short": "Locket",   "emoji": "💛", "badge": "Viền vàng · 4K · 60s"},
    "meitu":    {"id": "meitu",    "name": "Meitu VIP",       "short": "Meitu",    "emoji": "🪄", "badge": "Làm đẹp AI"},
    "youtube":  {"id": "youtube",  "name": "YouTube Premium", "short": "YouTube",  "emoji": "▶️", "badge": "Không Ads · Phát nền"},
    "spotify":  {"id": "spotify",  "name": "Spotify Premium", "short": "Spotify",  "emoji": "🎵", "badge": "Lossless 0 Ads"},
    "duolingo": {"id": "duolingo", "name": "Duolingo Super",  "short": "Duolingo", "emoji": "🦉", "badge": "Không giới hạn tim"},
}


def get_all_in_one_app_plan_obj(app_id: str, plan: str) -> dict | None:
    """Lấy thông tin gói thời hạn (6m/1y/ltm) của từng app trong hệ sinh thái locket.2707226.xyz."""
    aid = str(app_id or "").strip().lower()
    pk = str(plan or "").strip().lower()
    if pk not in UPGRADE_DURATION_ORDER:
        return None
    if aid == "locket":
        pl = ((PRODUCTS.get("locket") or {}).get("plans") or {}).get(pk)
        return dict(pl) if isinstance(pl, dict) else None
    if aid == "spotify":
        pl = ((PRODUCTS.get("spotify") or {}).get("plans") or {}).get(pk)
        if not isinstance(pl, dict):
            pl = ((LOCKET_BUNDLE_PLANS.get("spotify") or {}).get("plans") or {}).get(pk)
        return dict(pl) if isinstance(pl, dict) else None
    if aid in LOCKET_BUNDLE_PLANS:
        pl = ((LOCKET_BUNDLE_PLANS.get(aid) or {}).get("plans") or {}).get(pk)
        return dict(pl) if isinstance(pl, dict) else None
    return None


def build_all_in_one_public_catalog(is_enabled_fn=None) -> list[dict]:
    """Dựng danh sách app tự chọn cho gói ALL IN ONE trả về qua /api/packages."""
    items: list[dict] = []
    for aid in ALL_IN_ONE_SELECTABLE_APPS:
        meta = ALL_IN_ONE_APP_META.get(aid, {})
        plans_out: dict[str, dict] = {}
        for pk in UPGRADE_DURATION_ORDER:
            if callable(is_enabled_fn) and not is_enabled_fn(aid, pk):
                continue
            pl = get_all_in_one_app_plan_obj(aid, pk)
            if not isinstance(pl, dict):
                continue
            price_val = max(0, int(pl.get("price", 0) or 0))
            if price_val <= 0:
                continue
            entry = {
                "label": str(pl.get("label") or UPGRADE_DURATION_LABELS.get(pk, pk)),
                "price": price_val,
            }
            if pl.get("original_price") and int(pl["original_price"]) > price_val:
                entry["original_price"] = int(pl["original_price"])
            plans_out[pk] = entry
        if plans_out:
            items.append({
                "id": aid,
                "name": meta.get("name", aid),
                "short": meta.get("short", aid),
                "emoji": meta.get("emoji", "✨"),
                "badge": meta.get("badge", ""),
                "plans": plans_out,
            })
    return items


def calc_all_in_one_pricing(
    selected_apps,
    plan: str = "6m",
    combo_cfg: dict | None = None,
    is_enabled_fn=None,
) -> dict:
    """Tính giá cho gói ALL IN ONE (chọn tự do bất kỳ tổ hợp app nào của locket.2707226.xyz + tặng kèm Wink 0đ)."""
    pk = str(plan or "").strip().lower()
    if pk not in UPGRADE_DURATION_ORDER:
        return {"ok": False, "error": "Thời hạn gói ALL IN ONE không hợp lệ (chỉ hỗ trợ 6 Tháng, 1 Năm, Vĩnh Viễn)."}

    if isinstance(selected_apps, str):
        raw_list = [x.strip().lower() for x in selected_apps.split(",") if x.strip()]
    elif isinstance(selected_apps, (list, tuple, set)):
        raw_list = [str(x or "").strip().lower() for x in selected_apps if str(x or "").strip()]
    else:
        raw_list = []

    req_set = set(raw_list)
    chosen: list[str] = []
    item_prices: dict[str, int] = {}
    avail_count = 0
    for aid in ALL_IN_ONE_SELECTABLE_APPS:
        if callable(is_enabled_fn) and not is_enabled_fn(aid, pk):
            continue
        pl = get_all_in_one_app_plan_obj(aid, pk)
        p_val = max(0, int((pl or {}).get("price", 0) or 0))
        if p_val <= 0:
            continue
        avail_count += 1
        if aid in req_set:
            chosen.append(aid)
            item_prices[aid] = p_val

    if not chosen:
        return {"ok": False, "error": "Vui lòng tích chọn ít nhất 1 ứng dụng trong gói ALL IN ONE!"}

    raw_price = sum(item_prices[a] for a in chosen)
    cfg = combo_cfg if isinstance(combo_cfg, dict) else {}
    combo_on = cfg.get("enabled") is not False
    n = len(chosen)
    pct = 0
    if combo_on and n >= 2:
        try:
            p2 = max(0, min(80, int(cfg.get("two_apps_percent", 8) if cfg.get("two_apps_percent") is not None else 8)))
        except (TypeError, ValueError):
            p2 = 8
        try:
            p3 = max(0, min(80, int(cfg.get("three_apps_percent", 12) if cfg.get("three_apps_percent") is not None else 12)))
        except (TypeError, ValueError):
            p3 = 12
        if n >= 5 or (avail_count >= 4 and n >= avail_count):
            pct = max(15, p3)
        elif n >= 3:
            pct = p3
        else:
            pct = p2

    discount_amount = 0
    if pct > 0 and raw_price > 0:
        raw_disc = raw_price * pct / 100.0
        if raw_price >= 2000:
            discount_amount = int(math.floor(raw_disc / 1000.0 + 0.5)) * 1000
            if discount_amount == 0 and raw_disc >= 500:
                discount_amount = 1000
        else:
            discount_amount = int(math.floor(raw_disc + 0.5))
        discount_amount = max(0, min(raw_price - 1000, discount_amount))

    final_price = max(1000, raw_price - discount_amount)

    # Nếu khách chọn đúng cặp Locket + Spotify thì ưu đãi không bao giờ cao hơn gói Combo Duo VIP
    if set(chosen) == {"locket", "spotify"}:
        if not callable(is_enabled_fn) or is_enabled_fn("locket_spotify", pk):
            combo_pl = ((PRODUCTS.get("locket_spotify") or {}).get("plans") or {}).get(pk)
            combo_p = max(0, int((combo_pl or {}).get("price", 0) or 0))
            if 0 < combo_p < final_price:
                final_price = combo_p
                discount_amount = max(0, raw_price - final_price)
                pct = int(round(discount_amount * 100.0 / raw_price)) if raw_price > 0 else 0

    includes_locket = "locket" in chosen
    all_enabled = list(chosen)
    if "wink" in APPS_ADDON_MAP and "wink" not in all_enabled:
        all_enabled.append("wink")

    is_full = avail_count >= 4 and n >= avail_count
    short_names = [ALL_IN_ONE_APP_META.get(a, {}).get("short", a) for a in chosen]
    display_name = "ALL IN ONE (Full Tất Cả App)" if is_full else f"ALL IN ONE ({' + '.join(short_names)})"

    return {
        "ok": True,
        "plan": pk,
        "plan_label": UPGRADE_DURATION_LABELS.get(pk, pk),
        "chosen_apps": chosen,
        "all_enabled_apps": all_enabled,
        "includes_locket": includes_locket,
        "is_full_all": is_full,
        "item_prices": item_prices,
        "raw_price": raw_price,
        "discount_amount": discount_amount,
        "discount_percent": pct if discount_amount > 0 else 0,
        "final_price": final_price,
        "display_name": display_name,
        "short_summary": " + ".join(short_names),
    }


def get_upgrade_app_plans(app_id: str) -> dict[str, dict]:
    """Trả về bảng giá các mức thời hạn (6 Tháng / 1 Năm / Vĩnh Viễn) cho app nâng cấp sau Locket."""
    aid = str(app_id or "").strip().lower()
    source_plans = None
    if aid in LOCKET_BUNDLE_PLANS:
        source_plans = LOCKET_BUNDLE_PLANS[aid].get("plans") or {}
    elif aid == "spotify" and "spotify" in PRODUCTS:
        sp_plans = PRODUCTS["spotify"].get("plans") or {}
        source_plans = {k: sp_plans[k] for k in UPGRADE_DURATION_ORDER if k in sp_plans}
    if not isinstance(source_plans, dict) or not source_plans:
        return {}
    ordered_keys = [k for k in UPGRADE_DURATION_ORDER if k in source_plans]
    ordered_keys.extend(k for k in source_plans if k not in ordered_keys)
    out: dict[str, dict] = {}
    for pk in ordered_keys:
        pl = source_plans.get(pk)
        if not isinstance(pl, dict):
            continue
        entry = {
            "label": str(pl.get("label") or UPGRADE_DURATION_LABELS.get(pk, pk)),
            "price": max(0, int(pl.get("price", 0) or 0)),
        }
        if pl.get("original_price"):
            try:
                op = int(pl["original_price"])
                if op > entry["price"]:
                    entry["original_price"] = op
            except (ValueError, TypeError):
                pass
        out[pk] = entry
    return out


def resolve_upgrade_addon_selection(
    raw_apps=None,
    addon_plans: dict | None = None,
    default_plan: str = "6m",
    excluded_apps=None,
    product: str = "apps_upgrade",
    plan: str = "",
    package_code: str = "",
    pair_cfg: dict | None = None,
    apply_locket_pair_pricing: bool = False,
) -> tuple[list[str], dict[str, str], dict[str, int]]:
    """Chuẩn hóa danh sách app & mức thời hạn (6m/1y/ltm) + giá từng app cho đơn gộp đa thời hạn."""
    plans_req: dict[str, str] = {}
    if isinstance(addon_plans, dict):
        for k, v in addon_plans.items():
            ak = str(k or "").strip().lower()
            pv = str(v or "").strip().lower()
            if ak and pv:
                plans_req[ak] = pv
    raw_ids: list[str] = []
    if isinstance(raw_apps, (list, tuple, set)):
        for item in raw_apps:
            if isinstance(item, dict):
                ak = str(item.get("id") or item.get("app_id") or "").strip().lower()
                pv = str(item.get("plan") or item.get("duration") or "").strip().lower()
                if ak:
                    raw_ids.append(ak)
                    if pv and ak not in plans_req:
                        plans_req[ak] = pv
            else:
                ak = str(item or "").strip().lower()
                if ak:
                    raw_ids.append(ak)
    else:
        raw_ids = raw_apps

    ordered_ids = normalize_addon_apps(
        raw_ids,
        product=product or "apps_upgrade",
        plan=plan,
        package_code=package_code,
        excluded_apps=excluded_apps,
    )
    def_pk = str(default_plan or "6m").strip().lower() or "6m"
    resolved_plans: dict[str, str] = {}
    resolved_prices: dict[str, int] = {}
    for aid in ordered_ids:
        app_plans = get_upgrade_app_plans(aid)
        if app_plans:
            picked_pk = plans_req.get(aid) or def_pk
            if picked_pk not in app_plans:
                picked_pk = "6m" if "6m" in app_plans else next(iter(app_plans))
            resolved_plans[aid] = picked_pk
            picked_price = int(app_plans[picked_pk]["price"])
            if apply_locket_pair_pricing:
                pair_addon_price = get_locket_pair_addon_price(
                    aid,
                    picked_pk,
                    plan or default_plan,
                    pair_cfg=pair_cfg,
                )
                if pair_addon_price is not None:
                    picked_price = pair_addon_price
            if aid == "wink" and str(product or "").strip().lower() in ("locket", "spotify", "combo", "locket_spotify"):
                picked_price = 0
            resolved_prices[aid] = picked_price
        else:
            p_def = int((APPS_ADDON_MAP.get(aid) or {}).get("price", 0) or 0)
            if aid == "wink" and str(product or "").strip().lower() in ("locket", "spotify", "combo", "locket_spotify"):
                p_def = 0
            resolved_prices[aid] = p_def
    return ordered_ids, resolved_plans, resolved_prices


def format_upgrade_addon_label(
    addon_ids: list[str] | tuple[str, ...],
    addon_plans: dict | None = None,
    use_short: bool = False,
) -> str:
    """Format tên các app nâng cấp kèm thời hạn, ví dụ: 'Wink VIP (1 Năm), Meitu VIP (6 Tháng)'."""
    key = "short" if use_short else "label"
    pmap = addon_plans if isinstance(addon_plans, dict) else {}
    parts: list[str] = []
    for aid in addon_ids:
        if aid not in APPS_ADDON_MAP:
            continue
        base_name = APPS_ADDON_MAP[aid][key]
        pk = str(pmap.get(aid) or "").strip().lower()
        app_plans = get_upgrade_app_plans(aid) if pk else {}
        if pk and pk in app_plans:
            parts.append(f"{base_name} ({app_plans[pk]['label']})")
        elif pk and pk in UPGRADE_DURATION_LABELS:
            parts.append(f"{base_name} ({UPGRADE_DURATION_LABELS[pk]})")
        else:
            parts.append(base_name)
    return ", ".join(parts)


def calc_addon_apps_price(
    addon_ids: list[str] | tuple[str, ...],
    product: str = "locket",
    plan: str = "",
    package_code: str = "",
    combo_cfg: dict | None = None,
    excluded_apps=None,
) -> int:
    """Tính tổng tiền cộng thêm (VNĐ) sau giảm giá combo cho danh sách app đi kèm đã chọn."""
    return calc_addon_bundle_pricing(
        addon_ids,
        product=product,
        plan=plan,
        package_code=package_code,
        combo_cfg=combo_cfg,
        excluded_apps=excluded_apps,
    )["final_price"]


def format_addon_apps_label(addon_ids: list[str] | tuple[str, ...], use_short: bool = False) -> str:
    """Trả về chuỗi tên các app đi kèm đẹp để hiển thị trên hóa đơn/thông báo."""
    key = "short" if use_short else "label"
    names = [APPS_ADDON_MAP[aid][key] for aid in addon_ids if aid in APPS_ADDON_MAP]
    return ", ".join(names)
FILTER_TOPUP_PACKS = {
    "20":  {"label": "Gói 20 Lượt Filter AI",  "turns": 20,  "price": 7000},
    "50":  {"label": "Gói 50 Lượt Filter AI",  "turns": 50,  "price": 17000},
    "100": {"label": "Gói 100 Lượt Filter AI", "turns": 100, "price": 33000},
}
FREE_CAPTION_QUOTA = 5
CAPTION_TOPUP_PACKS = {
    "10": {"label": "Gói +10 Caption VIP", "captions": 10, "price": 5000},
    "30": {"label": "Gói +30 Caption VIP", "captions": 30, "price": 10000},
}

# ============================================================
#  6. ĐƯỜNG DẪN DỮ LIỆU (UNIFIED DATA_DIR FOR RENDER DISK)
# ============================================================
import shutil as _shutil

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_DATA_DIR = os.path.join(BASE_DIR, "data")


def resolve_data_dir() -> str:
    """Xác định thư mục DATA_DIR thống nhất.

    Ưu tiên:
    1. Biến môi trường DATA_DIR (ví dụ /var/data trên Render Persistent Disk).
    2. Tự động nhận diện /var/data nếu thực sự được mount disk.
    3. Fallback về thư mục data/ trong repo.
    """
    env_dir = (os.getenv("DATA_DIR") or "").strip()
    if env_dir:
        return os.path.abspath(env_dir)
    if os.name != "nt" and os.path.ismount("/var/data"):
        return "/var/data"
    return _REPO_DATA_DIR


DATA_DIR = resolve_data_dir()


def ensure_data_dir_seeded(target_dir: str | None = None) -> str:
    """Đảm bảo thư mục DATA_DIR tồn tại và seed file .json mặc định còn thiếu (không ghi đè)."""
    dest = os.path.abspath(target_dir or DATA_DIR)
    os.makedirs(dest, exist_ok=True)
    os.makedirs(os.path.join(dest, "backups"), exist_ok=True)

    # Non-destructive seed: chỉ chép file cấu hình/tài nguyên .json từ repo data/ nếu đích chưa có
    if os.path.isdir(_REPO_DATA_DIR) and os.path.abspath(_REPO_DATA_DIR) != dest:
        for fname in os.listdir(_REPO_DATA_DIR):
            if not fname.endswith(".json"):
                continue
            src_file = os.path.join(_REPO_DATA_DIR, fname)
            dst_file = os.path.join(dest, fname)
            if os.path.isfile(src_file) and not os.path.exists(dst_file):
                try:
                    _shutil.copy2(src_file, dst_file)
                except Exception:
                    pass
    return dest


ensure_data_dir_seeded(DATA_DIR)

# Đồng bộ kéo dữ liệu từ PostgreSQL Cloud (nếu cấu hình DATABASE_URL) trước khi nạp các module dữ liệu
try:
    import pg_sync as _pg_sync
    _pg_sync.bootstrap_pull_to_dir(DATA_DIR)
except Exception:
    pass

DB_ORDERS = os.path.join(DATA_DIR, "orders.json")
DB_STATS  = os.path.join(DATA_DIR, "stats.json")

