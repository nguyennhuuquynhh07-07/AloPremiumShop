"""
jayteam_client.py – Client đọc cấu hình & thông số từ API phụ Jayteam CTV (https://locket.jayteam.click).
Chỉ đọc (read-only), hỗ trợ che kín toàn bộ API key/token/secret trước khi trả về Admin UI.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import threading
import time
import urllib.error
import urllib.request

import config

_CACHE_LOCK = threading.Lock()
_CACHE_TTL_SEC = 30.0
_cached_overview: dict | None = None
_cached_at: float = 0.0

_SENSITIVE_KEY_PARTS = (
    "secret",
    "password",
    "checksum",
    "token",
    "api_key",
    "apikey",
    "login_key",
    "ctv_key",
    "private_key",
)

_OVERVIEW_ENDPOINTS = (
    ("key_info", "/api/v1/key-info"),
    ("credits", "/api/v1/credits"),
    ("packages", "/api/v1/packages"),
    ("wallet", "/api/ctv/wallet-summary"),
    ("app_pricing", "/api/ctv/app-pricing"),
    ("daily_report", "/api/ctv/daily-report"),
    ("daily_settlements", "/api/ctv/daily-settlements?days=14"),
    ("monthly_billing", "/api/ctv/monthly-billing"),
    ("studio_catalog", "/api/ctv/studio/catalog"),
)

_PORTAL_MODULES = (
    {"id": "quick_activate", "name": "Kích hoạt nhanh & Báo giá", "via_api": True, "note": "Có API báo giá (activation-quote) & kích hoạt (activate). Khung này chỉ xem trước báo giá, chưa tự kích hoạt."},
    {"id": "lookup_customer", "name": "Tra cứu hồ sơ khách DNS", "via_api": True, "note": "Tra cứu từng khách cụ thể qua /api/v1/dns/lookup?username=... (API không cho tải hàng loạt)."},
    {"id": "packages_pricing", "name": "Gói cước & Bảng giá 10 App", "via_api": True, "note": "Đang hiển thị đầy đủ giá sỉ, giá lẻ, trần combo & hệ số thời hạn."},
    {"id": "billing_reports", "name": "Báo cáo & Đối soát 14 ngày / tháng", "via_api": True, "note": "Đang hiển thị từ daily-report, daily-settlements & monthly-billing."},
    {"id": "studio_catalog", "name": "Kho Khung Studio (Widget & Photobooth)", "via_api": True, "note": "Đang hiển thị danh sách khung Widget & Photobooth từ studio/catalog."},
    {"id": "sub_keys", "name": "Key phụ / Sub-keys", "via_api": False, "note": "Cần đăng nhập trực tiếp tại locket.jayteam.click/ctv (phiên web)."},
    {"id": "ctv2", "name": "Hóa đơn & Quản lý CTV2 cấp dưới", "via_api": False, "note": "API JayTeam chưa mở endpoint CTV2 ra ngoài (chỉ có trên phiên web locket.jayteam.click/ctv). Shop đã tích hợp sẵn hệ thống CTV2 nội bộ bên dưới (/ctv2)."},
    {"id": "whitelabel", "name": "White-label / Tên miền phụ / Bank / PayOS", "via_api": False, "note": "Cần đăng nhập trực tiếp tại locket.jayteam.click/ctv (phiên web)."},
)


def _get_base_url() -> str:
    return (getattr(config, "JAYTEAM_API_BASE_URL", "https://locket.jayteam.click") or "https://locket.jayteam.click").strip().rstrip("/")


def _get_api_key() -> str:
    return (getattr(config, "JAYTEAM_API_KEY", "") or "").strip()


def mask_key(raw: str) -> str:
    val = str(raw or "").strip()
    if not val:
        return ""
    if len(val) <= 8:
        return "****"
    return f"{val[:4]}****{val[-4:]}"


def sanitize_sensitive(obj, secret_key: str = ""):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(part in kl for part in _SENSITIVE_KEY_PARTS) and isinstance(v, str) and v.strip():
                out[k] = mask_key(v)
            else:
                out[k] = sanitize_sensitive(v, secret_key)
        return out
    if isinstance(obj, list):
        return [sanitize_sensitive(item, secret_key) for item in obj]
    if isinstance(obj, str) and secret_key and secret_key in obj:
        return obj.replace(secret_key, mask_key(secret_key))
    return obj


def is_configured() -> bool:
    return bool(_get_api_key())


def fetch_json(path: str, timeout: int = 12) -> tuple[bool, int, dict | list | None, str]:
    key = _get_api_key()
    if not key:
        return False, 0, None, "Chưa cấu hình JAYTEAM_API_KEY"
    base = _get_base_url()
    rel = path if path.startswith("/") else f"/{path}"
    req = urllib.request.Request(
        f"{base}{rel}",
        headers={
            "X-API-Key": key,
            "Authorization": f"Bearer {key}",
            "Accept": "application/json",
            "User-Agent": "AloPremiumShop-Admin/1.0",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
            data = json.loads(raw) if raw else {}
            return True, int(resp.status), sanitize_sensitive(data, key), ""
    except urllib.error.HTTPError as e:
        err_msg = f"HTTP {e.code}"
        try:
            body = e.read().decode("utf-8", errors="ignore")
            parsed = json.loads(body) if body else {}
            if isinstance(parsed, dict) and (parsed.get("message") or parsed.get("error")):
                err_msg = f"HTTP {e.code}: {str(parsed.get('message') or parsed.get('error'))[:160]}"
        except Exception:
            pass
        return False, int(e.code), None, err_msg
    except Exception as e:
        return False, 0, None, f"Lỗi kết nối ({type(e).__name__})"


def _build_studio_summary(raw_catalog) -> dict:
    if not isinstance(raw_catalog, dict):
        return {
            "frames_count": 0,
            "photobooth_count": 0,
            "total_frames": 0,
            "categories": {},
            "frames_preview": [],
            "photobooth_preview": [],
            "extra_counts": {},
        }
    frames = raw_catalog.get("frames") if isinstance(raw_catalog.get("frames"), list) else []
    pb_frames = raw_catalog.get("photobooth_frames") if isinstance(raw_catalog.get("photobooth_frames"), list) else []
    cat_counts: dict[str, int] = {}
    for fr in frames:
        if isinstance(fr, dict):
            cat = str(fr.get("category") or "other").strip().lower()
            cat_counts[cat] = cat_counts.get(cat, 0) + 1
    pb_cat_counts: dict[str, int] = {}
    for fr in pb_frames:
        if isinstance(fr, dict):
            cat = str(fr.get("category") or "photobooth").strip().lower()
            pb_cat_counts[cat] = pb_cat_counts.get(cat, 0) + 1

    def _slim(items: list, limit: int = 18) -> list[dict]:
        return [
            {
                "id": fr.get("id"),
                "uid": fr.get("uid"),
                "name": fr.get("name"),
                "tag": fr.get("tag"),
                "category": fr.get("category"),
                "url": fr.get("url"),
            }
            for fr in items[:limit]
            if isinstance(fr, dict)
        ]

    extra_counts = {}
    for k, v in raw_catalog.items():
        if k in ("ok", "success", "frames", "photobooth_frames"):
            continue
        if isinstance(v, (list, dict)):
            extra_counts[k] = len(v)
    return {
        "frames_count": len(frames),
        "photobooth_count": len(pb_frames),
        "total_frames": len(frames) + len(pb_frames),
        "categories": cat_counts,
        "photobooth_categories": pb_cat_counts,
        "frames_preview": _slim(frames, 18),
        "photobooth_preview": _slim(pb_frames, 18),
        "extra_counts": extra_counts,
    }


def lookup_customer(username: str) -> dict:
    from urllib.parse import quote
    clean = str(username or "").strip().lstrip("@")
    if not clean:
        return {"ok": False, "error": "Vui lòng nhập username cần tra cứu"}
    ok, code, data, err = fetch_json(f"/api/v1/dns/lookup?username={quote(clean)}")
    if not ok:
        return {"ok": False, "status": code, "error": err or "Không tìm thấy khách hàng"}
    return {"ok": True, "status": code, "data": data}


def _post_json(
    path: str,
    payload: dict,
    idempotency_key: str = "",
    timeout: int = 25,
) -> tuple[bool, int, dict | list | None, str]:
    key = _get_api_key()
    if not key:
        return False, 0, None, "Chưa cấu hình JAYTEAM_API_KEY"
    base = _get_base_url()
    rel = path if path.startswith("/") else f"/{path}"
    headers = {
        "X-API-KEY": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
        "User-Agent": "AloPremiumShop-Backend/2.0",
    }
    if idempotency_key:
        headers["X-Idempotency-Key"] = str(idempotency_key).strip()[:120]
    req = urllib.request.Request(
        f"{base}{rel}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
            data = json.loads(raw) if raw else {}
            safe = sanitize_sensitive(data, key)
            ok_flag = True
            err_msg = ""
            if isinstance(safe, dict) and (safe.get("ok") is False or safe.get("success") is False):
                ok_flag = False
                err_msg = str(safe.get("message") or safe.get("error") or "Yêu cầu bị từ chối")[:220]
            return ok_flag, int(resp.status), safe, err_msg
    except urllib.error.HTTPError as e:
        err_msg = f"HTTP {e.code}"
        try:
            body = e.read().decode("utf-8", errors="ignore")
            parsed = json.loads(body) if body else {}
            if isinstance(parsed, dict) and (parsed.get("message") or parsed.get("error")):
                err_msg = f"HTTP {e.code}: {str(parsed.get('message') or parsed.get('error'))[:200]}"
        except Exception:
            pass
        return False, int(e.code), None, err_msg
    except Exception as e:
        return False, 0, None, f"Lỗi kết nối ({type(e).__name__})"


def get_activation_quote(
    username: str = "",
    package: str = "30d",
    service_tier: str = "4in1",
    merge_apps: bool = True,
    platform: str = "ios",
    allowed_apps: list[str] | None = None,
    action_mode: str = "auto",
) -> dict:
    """Xem trước báo giá kích hoạt qua Partner API v2.0 POST /api/ctv/activation-quote."""
    plat = str(platform or "ios").strip().lower()
    pkg_raw = str(package or "VIP_1MONTH").strip()
    ios_map = getattr(config, "JAYTEAM_IOS_PACKAGE_MAP", {}) or {}
    pkg_code = ios_map.get(pkg_raw.lower(), pkg_raw)
    if plat == "android" or pkg_code.upper().startswith("ANDROID_"):
        plat = "android"
        apps_clean = ["locket"]
    else:
        apps_clean = [str(a).strip().lower() for a in (allowed_apps or []) if str(a or "").strip()]
        if not apps_clean:
            apps_clean = list(getattr(config, "JAYTEAM_BASE_4_APPS", ("locket", "youtube", "spotify", "soundcloud")))
    payload = {
        "username": str(username or "").strip().lstrip("@"),
        "platform": plat,
        "package_code": pkg_code,
        "allowed_apps": apps_clean,
        "merge_apps": bool(merge_apps),
        "action_mode": str(action_mode or "auto").strip(),
    }
    ok, code, data, err = _post_json("/api/ctv/activation-quote", payload, timeout=15)
    if not ok:
        return {"ok": False, "status": code, "error": err or "Không lấy được báo giá"}
    return {"ok": True, "status": code, "data": data}


def _extract_dns_link(obj) -> str:
    """Tìm URL cài DNS iOS hoặc APK Android từ phản hồi kích hoạt JayTeam v2.0."""
    if not isinstance(obj, dict):
        return ""
    candidate_keys = (
        "apk_download_url",
        "download_url",
        "dns_link",
        "dns_url",
        "profile_url",
        "mobileconfig_url",
        "install_url",
        "profile_link",
        "link",
        "url",
    )
    for scope in (obj, obj.get("data") if isinstance(obj.get("data"), dict) else None):
        if not isinstance(scope, dict):
            continue
        for k in candidate_keys:
            val = scope.get(k)
            if isinstance(val, str) and val.strip().startswith(("http://", "https://")):
                return val.strip()
    return ""


def activate_customer(
    username: str,
    apps: list[str] | None = None,
    package: str = "VIP_1MONTH",
    service_tier: str = "",
    merge_apps: bool = False,
    platform: str = "ios",
    allow_ai: bool = True,
    action_mode: str = "auto",
    idempotency_key: str = "",
    timeout: int = 25,
) -> dict:
    """Kích hoạt VIP iOS 9-App hoặc Locket Android APK qua Partner API v2.0 POST /api/v1/activate."""
    clean_user = str(username or "").strip().lstrip("@")
    plat = str(platform or "ios").strip().lower()
    pkg_raw = str(package or "VIP_1MONTH").strip()
    ios_map = getattr(config, "JAYTEAM_IOS_PACKAGE_MAP", {}) or {}
    pkg_code = ios_map.get(pkg_raw.lower(), pkg_raw)
    is_android = plat == "android" or pkg_code.upper().startswith("ANDROID_")

    if is_android:
        plat = "android"
        allowed_apps = ["locket"]
        tier = "locket"
        if not clean_user:
            return {"ok": False, "status": 0, "dns_link": "", "error": "Thiếu username Locket của khách"}
    else:
        plat = "ios"
        allowed_apps = [str(a).strip().lower() for a in (apps or []) if str(a or "").strip()]
        if not allowed_apps:
            allowed_apps = list(getattr(config, "JAYTEAM_BASE_4_APPS", ("locket", "youtube", "spotify", "soundcloud")))
        if "locket" in allowed_apps and not clean_user:
            return {"ok": False, "status": 0, "dns_link": "", "error": "Thiếu username Locket của khách"}
        tier = str(service_tier or "").strip()
        if not tier:
            tier = "4in1" if len(allowed_apps) in (4, 9) else "custom"

    body_obj = {
        "username": clean_user,
        "package": pkg_code,
        "platform": plat,
        "allowed_apps": allowed_apps,
        "service_tier": tier,
        "merge_apps": bool(merge_apps),
        "action_mode": str(action_mode or "auto").strip(),
        "allow_ai": bool(allow_ai),
    }
    idem = str(idempotency_key or "").strip()
    if idem:
        body_obj["idempotency_key"] = idem

    ok_flag, code, safe, err_msg = _post_json("/api/v1/activate", body_obj, idempotency_key=idem, timeout=timeout)
    d_obj = safe if isinstance(safe, dict) else {}
    inner = d_obj.get("data") if isinstance(d_obj.get("data"), dict) else {}
    res_is_android = bool(d_obj.get("is_android") or inner.get("is_android") or is_android)
    apk_url = str(d_obj.get("apk_download_url") or inner.get("apk_download_url") or "").strip()
    dl_url = str(d_obj.get("download_url") or d_obj.get("dns_link") or inner.get("download_url") or "").strip()
    install_url = (apk_url or dl_url) if res_is_android else (dl_url or _extract_dns_link(d_obj))
    return {
        "ok": ok_flag,
        "status": code,
        "platform": "android" if res_is_android else "ios",
        "is_android": res_is_android,
        "dns_link": install_url,
        "apk_download_url": apk_url,
        "download_url": dl_url or install_url,
        "allowed_apps": d_obj.get("allowed_apps") or inner.get("allowed_apps") or allowed_apps,
        "apps_label": str(d_obj.get("apps_label") or ""),
        "expires_at": str(inner.get("expires_at") or d_obj.get("expires_at") or ""),
        "charge_mode": str(d_obj.get("charge_mode") or ""),
        "monthly_fee_vnd": d_obj.get("monthly_fee_vnd", 0),
        "idempotent": bool(d_obj.get("idempotent")),
        "requires_profile_reinstall": bool(d_obj.get("requires_profile_reinstall")),
        "data": safe,
        "error": err_msg,
    }


def lookup_order(idempotency_key: str = "", username: str = "") -> dict:
    """Tra cứu đơn theo mã idempotency_key hoặc username qua GET /api/v1/orders/lookup."""
    from urllib.parse import urlencode
    params = {}
    if str(idempotency_key or "").strip():
        params["idempotency_key"] = str(idempotency_key).strip()
    elif str(username or "").strip():
        params["username"] = str(username).strip().lstrip("@")
    else:
        return {"ok": False, "error": "Cần nhập mã đơn hoặc username"}
    ok, code, data, err = fetch_json(f"/api/v1/orders/lookup?{urlencode(params)}")
    if not ok:
        return {"ok": False, "status": code, "error": err or "Không tìm thấy đơn"}
    return {"ok": True, "status": code, "data": data}


def transfer_customer_id(old_username: str, new_username: str, keep_studio: bool = True) -> dict:
    """Đổi ID khách hàng miễn phí 0đ / 0 lượt qua POST /api/ctv/customers/{old}/transfer-id."""
    from urllib.parse import quote
    old_u = str(old_username or "").strip().lstrip("@")
    new_u = str(new_username or "").strip().lstrip("@")
    if not old_u or not new_u:
        return {"ok": False, "status": 0, "error": "Vui lòng nhập đầy đủ username cũ và mới"}
    ok, code, data, err = _post_json(
        f"/api/ctv/customers/{quote(old_u)}/transfer-id",
        {"new_username": new_u, "keep_studio": bool(keep_studio)},
        timeout=20,
    )
    if not ok:
        return {"ok": False, "status": code, "error": err or "Không đổi được ID"}
    return {"ok": True, "status": code, "data": data}


def list_ctv_users(search: str = "", page: int = 1, limit: int = 25) -> dict:
    """Lấy danh sách khách đang quản lý qua Partner API v2.0 GET /api/ctv/users."""
    from urllib.parse import urlencode
    qs = urlencode({
        "search": str(search or "").strip(),
        "page": max(1, int(page or 1)),
        "limit": max(1, min(100, int(limit or 25))),
    })
    ok, code, data, err = fetch_json(f"/api/ctv/users?{qs}")
    if not ok:
        return {"ok": False, "status": code, "error": err or "Không tải được danh sách khách"}
    return {"ok": True, "status": code, "data": data}


def toggle_user(username: str, action: str = "disable") -> dict:
    """Tạm khóa / mở lại tài khoản khách qua POST /api/v1/users/toggle."""
    u = str(username or "").strip().lstrip("@")
    act = "enable" if str(action or "").strip().lower() in ("enable", "active", "open") else "disable"
    if not u:
        return {"ok": False, "status": 0, "error": "Thiếu username"}
    ok, code, data, err = _post_json("/api/v1/users/toggle", {"username": u, "action": act})
    if not ok:
        return {"ok": False, "status": code, "error": err or "Không cập nhật được trạng thái khách"}
    return {"ok": True, "status": code, "data": data}


def delete_user(username: str) -> dict:
    """Xóa vĩnh viễn tài khoản khách qua POST /api/v1/users/delete."""
    u = str(username or "").strip().lstrip("@")
    if not u:
        return {"ok": False, "status": 0, "error": "Thiếu username"}
    ok, code, data, err = _post_json("/api/v1/users/delete", {"username": u})
    if not ok:
        return {"ok": False, "status": code, "error": err or "Không xóa được tài khoản khách"}
    return {"ok": True, "status": code, "data": data}


def renew_customer(username: str, package: str = "VIP_1MONTH", days: int | None = None) -> dict:
    """Gia hạn tài khoản khách qua POST /api/ctv/customers/{username}/renew."""
    from urllib.parse import quote
    u = str(username or "").strip().lstrip("@")
    if not u:
        return {"ok": False, "status": 0, "error": "Thiếu username khách cần gia hạn"}
    pkg_raw = str(package or "VIP_1MONTH").strip()
    ios_map = getattr(config, "JAYTEAM_IOS_PACKAGE_MAP", {}) or {}
    pkg_code = ios_map.get(pkg_raw.lower(), pkg_raw)
    payload: dict = {"package": pkg_code, "package_code": pkg_code}
    if days is not None:
        try:
            d_int = int(days)
            if d_int > 0:
                payload["days"] = d_int
        except (ValueError, TypeError):
            pass
    ok, code, data, err = _post_json(f"/api/ctv/customers/{quote(u)}/renew", payload, timeout=20)
    if not ok:
        return {"ok": False, "status": code, "error": err or "Không gia hạn được tài khoản khách"}
    return {"ok": True, "status": code, "data": data}


def get_user_status(username: str) -> dict:
    """Kiểm tra trạng thái chi tiết 1 tài khoản khách qua GET /api/v1/users/status?username=..."""
    from urllib.parse import quote
    u = str(username or "").strip().lstrip("@")
    if not u:
        return {"ok": False, "status": 0, "error": "Thiếu username"}
    ok, code, data, err = fetch_json(f"/api/v1/users/status?username={quote(u)}")
    if not ok:
        return {"ok": False, "status": code, "error": err or "Không lấy được trạng thái khách"}
    return {"ok": True, "status": code, "data": data}


def update_user_apps(
    username: str,
    allowed_apps: list[str],
    package: str = "VIP_1MONTH",
    merge_apps: bool = True,
) -> dict:
    """Cập nhật danh sách ứng dụng DNS cho khách iOS qua Partner API v2.0."""
    u = str(username or "").strip().lstrip("@")
    if not u:
        return {"ok": False, "status": 0, "error": "Thiếu username khách"}
    apps_clean = [str(a).strip().lower() for a in (allowed_apps or []) if str(a or "").strip()]
    if not apps_clean:
        return {"ok": False, "status": 0, "error": "Cần chọn ít nhất 1 ứng dụng"}
    return activate_customer(
        username=u,
        apps=apps_clean,
        package=package or "VIP_1MONTH",
        platform="ios",
        merge_apps=bool(merge_apps),
        action_mode="auto",
        idempotency_key=f"ADMIN_APPS_{u}_{int(time.time())}",
    )


def list_ctv_frames() -> dict:
    """Lấy danh sách đầy đủ khung đơn & Photobooth qua GET /api/v1/ctv/frames (fallback studio/catalog)."""
    ok, code, data, err = fetch_json("/api/v1/ctv/frames", timeout=15)
    if not ok or not isinstance(data, (dict, list)):
        ok2, code2, data2, err2 = fetch_json("/api/ctv/studio/catalog", timeout=15)
        if not ok2:
            return {"ok": False, "status": code or code2, "error": err or err2 or "Không tải được kho khung JayTeam"}
        data = data2
        code = code2
    raw_obj = data if isinstance(data, dict) else {"frames": data}
    inner = raw_obj.get("data") if isinstance(raw_obj.get("data"), dict) else raw_obj
    frames = inner.get("frames") if isinstance(inner.get("frames"), list) else (raw_obj.get("frames") if isinstance(raw_obj.get("frames"), list) else [])
    pb = inner.get("photobooth_frames") if isinstance(inner.get("photobooth_frames"), list) else (raw_obj.get("photobooth_frames") if isinstance(raw_obj.get("photobooth_frames"), list) else [])

    def _norm(items: list, default_cat: str) -> list[dict]:
        out = []
        for fr in items:
            if not isinstance(fr, dict):
                continue
            out.append({
                "id": fr.get("id") or fr.get("uid") or "",
                "uid": fr.get("uid") or fr.get("id") or "",
                "name": str(fr.get("name") or fr.get("title") or fr.get("uid") or "Khung"),
                "tag": str(fr.get("tag") or ""),
                "category": str(fr.get("category") or default_cat),
                "url": str(fr.get("url") or fr.get("image_url") or fr.get("preview_url") or ""),
            })
        return out

    wf = _norm(frames, "widget")
    pf = _norm(pb, "photobooth")
    return {
        "ok": True,
        "status": code,
        "frames": wf,
        "photobooth_frames": pf,
        "total_frames": len(wf) + len(pf),
    }


def public_lookup_customer(username: str) -> dict:
    """Tra cứu an toàn cho trang khách ngoài web (chỉ trả thông tin cài đặt, không lộ key/công nợ)."""
    res = lookup_customer(username)
    if not res.get("ok"):
        return {"ok": False, "found": False, "error": res.get("error") or "Không tìm thấy tài khoản"}
    raw = res.get("data") if isinstance(res.get("data"), dict) else {}
    inner = raw.get("data") if isinstance(raw.get("data"), dict) else raw
    is_android = bool(raw.get("is_android") or inner.get("is_android") or str(inner.get("platform") or raw.get("platform") or "").lower() == "android")
    apk_url = str(raw.get("apk_download_url") or inner.get("apk_download_url") or "").strip()
    dl_url = str(raw.get("download_url") or raw.get("dns_link") or inner.get("download_url") or inner.get("dns_link") or _extract_dns_link(raw) or "").strip()
    u_name = str(inner.get("username") or raw.get("username") or str(username).strip().lstrip("@"))
    allowed = inner.get("allowed_apps") or raw.get("allowed_apps") or []
    return {
        "ok": True,
        "found": True,
        "username": u_name,
        "platform": "android" if is_android else "ios",
        "is_android": is_android,
        "package_code": str(inner.get("package_code") or raw.get("package_code") or ""),
        "package_name": str(inner.get("package") or raw.get("package_name") or ""),
        "expires_at": str(inner.get("expires_at") or raw.get("expires_at") or ""),
        "status": str(inner.get("status") or raw.get("status") or "ACTIVE"),
        "allowed_apps": list(allowed) if isinstance(allowed, list) else [],
        "download_url": dl_url,
        "apk_download_url": apk_url,
    }


def get_full_overview(force_refresh: bool = False) -> dict:
    global _cached_overview, _cached_at
    key = _get_api_key()
    base = _get_base_url()
    if not key:
        return {
            "ok": True,
            "configured": False,
            "base_url": base,
            "masked_key": "",
            "message": "Chưa cấu hình biến môi trường JAYTEAM_API_KEY (trong .env local hoặc Render Environment).",
            "endpoints": {},
            "errors": {},
        }

    now = time.time()
    if not force_refresh:
        with _CACHE_LOCK:
            if _cached_overview is not None and (now - _cached_at) < _CACHE_TTL_SEC:
                return _cached_overview

    results: dict = {}
    errors: dict[str, str] = {}
    statuses: dict[str, int] = {}

    with ThreadPoolExecutor(max_workers=9) as pool:
        futs = {pool.submit(fetch_json, path): (name, path) for name, path in _OVERVIEW_ENDPOINTS}
        for fut in as_completed(futs):
            name, path = futs[fut]
            try:
                ok, code, data, err = fut.result()
            except Exception as e:
                ok, code, data, err = False, 0, None, f"Lỗi ({type(e).__name__})"
            statuses[name] = code
            if ok and data is not None:
                results[name] = data
            else:
                errors[name] = err or f"Không đọc được {path}"

    key_info_obj = results.get("key_info") or {}
    key_info_data = key_info_obj.get("data") if isinstance(key_info_obj.get("data"), dict) else key_info_obj
    packages_obj = results.get("packages") or {}
    packages_inner = packages_obj.get("data") if isinstance(packages_obj.get("data"), dict) else packages_obj
    live_packages = packages_inner.get("packages") if isinstance(packages_inner.get("packages"), list) else []
    credits_obj = results.get("credits") or {}
    credits_data = credits_obj.get("data") if isinstance(credits_obj.get("data"), dict) else credits_obj
    wallet = results.get("wallet") or {}
    pricing_wrap = results.get("app_pricing") or {}
    pricing = pricing_wrap.get("pricing") if isinstance(pricing_wrap.get("pricing"), dict) else {}
    daily = results.get("daily_report") or {}
    daily_billing = daily.get("billing") if isinstance(daily.get("billing"), dict) else {}
    monthly = results.get("monthly_billing") or {}
    monthly_partner = monthly.get("partner") if isinstance(monthly.get("partner"), dict) else {}
    settlements = results.get("daily_settlements") or {}
    studio_summary = _build_studio_summary(results.get("studio_catalog"))

    # Loại bỏ mảng frames lớn trong bản raw JSON trả về trình duyệt cho nhẹ băng thông
    raw_trimmed = dict(results)
    if isinstance(raw_trimmed.get("studio_catalog"), dict):
        sc_copy = dict(raw_trimmed["studio_catalog"])
        if isinstance(sc_copy.get("frames"), list):
            sc_copy["frames"] = f"[{len(sc_copy['frames'])} frames - xem tóm tắt ở thẻ Studio]"
        if isinstance(sc_copy.get("photobooth_frames"), list):
            sc_copy["photobooth_frames"] = f"[{len(sc_copy['photobooth_frames'])} photobooth_frames - xem tóm tắt ở thẻ Studio]"
        raw_trimmed["studio_catalog"] = sc_copy

    payload = {
        "ok": True,
        "configured": True,
        "connected": bool(results),
        "base_url": base,
        "masked_key": mask_key(key),
        "fetched_at": int(now),
        "endpoint_statuses": statuses,
        "errors": errors,
        "summary": {
            "partner_id": wallet.get("partner_id") or daily_billing.get("partner_id") or monthly_partner.get("partner_id"),
            "username": wallet.get("username") or daily_billing.get("username") or monthly_partner.get("username") or "",
            "brand_name": wallet.get("brand_name") or credits_data.get("partner_name") or daily_billing.get("brand_name") or "",
            "tier_level": daily_billing.get("tier_level") or monthly_partner.get("tier_level") or "",
            "wallet_mode": wallet.get("wallet_mode") or daily_billing.get("wallet_mode") or "",
            "skip_credit_deduction": bool(wallet.get("skip_credit_deduction")),
            "balance_vnd": wallet.get("balance_vnd", 0),
            "credits_remaining": credits_data.get("remaining_credits"),
            "credits_used": credits_data.get("used_credits"),
            "is_unlimited": bool(credits_data.get("is_unlimited")),
            "ai_supported": bool(key_info_data.get("ai_supported", False)),
            "total_granted_users": key_info_data.get("total_granted_users", 0),
            "active_users": key_info_data.get("active_users", 0),
            "disabled_users": key_info_data.get("disabled_users", 0),
            "last_used_at": str(key_info_data.get("last_used_at") or ""),
            "live_packages": [
                {
                    "code": p.get("code"),
                    "name": p.get("name"),
                    "platform": p.get("platform"),
                    "duration_days": p.get("duration_days"),
                    "price": p.get("price"),
                    "service_tier": p.get("service_tier"),
                }
                for p in live_packages
                if isinstance(p, dict)
            ],
            "can_activate": bool(credits_data.get("can_activate", True)),
            "status": credits_data.get("status") or "",
            "block_reason": credits_data.get("block_reason"),
            "ctv_rank": wallet.get("ctv_rank") or daily_billing.get("ctv_rank") or "",
            "rank_spec": wallet.get("rank_spec") or {},
            "next_rank": wallet.get("next_rank") or {},
            "today_date": wallet.get("today_date") or daily.get("report_date_display") or "",
            "today_activations": wallet.get("today_activations", 0),
            "today_due_vnd": wallet.get("today_due_vnd", 0),
            "today_paid_vnd": wallet.get("today_paid_vnd", 0),
            "today_remaining_vnd": wallet.get("today_remaining_vnd", 0),
            "today_status": wallet.get("today_status") or "",
            "unpaid_days_count": wallet.get("unpaid_days_count", 0),
            "total_unpaid_days_vnd": wallet.get("total_unpaid_days_vnd", 0),
            "is_debt_locked": bool(daily_billing.get("is_debt_locked", False)),
            "daily_credit_limit_vnd": daily_billing.get("daily_credit_limit_vnd", 0),
            "orders_count": daily_billing.get("orders_count", monthly_partner.get("total_count", 0)),
            "active_now_count": monthly_partner.get("active_now_count", 0),
            "month_count": monthly_partner.get("month_count", 0),
            "month_due_vnd": monthly_partner.get("amount_due_vnd", 0),
            "month_remaining_vnd": monthly_partner.get("remaining_vnd", 0),
            "month_payment_label": monthly_partner.get("payment_label") or "",
            "domain_status": daily_billing.get("domain_status") or monthly_partner.get("domain_status") or "NONE",
            "pricing_rules": daily.get("pricing_rules") or monthly.get("pricing_rules") or {},
            "app_pricing": pricing,
            "settlements": {
                "items": settlements.get("items") if isinstance(settlements.get("items"), list) else [],
                "totals": settlements.get("totals") if isinstance(settlements.get("totals"), dict) else {},
            },
            "studio": studio_summary,
            "portal_modules": list(_PORTAL_MODULES),
        },
        "raw": raw_trimmed,
    }

    if results:
        with _CACHE_LOCK:
            _cached_overview = payload
            _cached_at = now
    return payload
