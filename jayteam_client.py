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
    ("credits", "/api/v1/credits"),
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
    {"id": "ctv2", "name": "Hóa đơn & Quản lý CTV2 cấp dưới", "via_api": False, "note": "Cần đăng nhập trực tiếp tại locket.jayteam.click/ctv (phiên web)."},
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


def get_activation_quote(
    username: str = "",
    package: str = "30d",
    service_tier: str = "4in1",
    merge_apps: bool = True,
) -> dict:
    from urllib.parse import urlencode
    qs = urlencode({
        "username": str(username or "").strip().lstrip("@"),
        "package": str(package or "30d").strip(),
        "service_tier": str(service_tier or "4in1").strip(),
        "merge_apps": "true" if merge_apps else "false",
    })
    ok, code, data, err = fetch_json(f"/api/ctv/activation-quote?{qs}")
    if not ok:
        return {"ok": False, "status": code, "error": err or "Không lấy được báo giá"}
    return {"ok": True, "status": code, "data": data}


def _extract_dns_link(obj) -> str:
    """Tìm URL cài DNS / profile từ phản hồi kích hoạt của Jayteam."""
    if not isinstance(obj, dict):
        return ""
    candidate_keys = (
        "dns_url",
        "profile_url",
        "download_url",
        "mobileconfig_url",
        "install_url",
        "dns_link",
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
    package: str = "30d",
    service_tier: str = "4in1",
    merge_apps: bool = True,
    timeout: int = 20,
) -> dict:
    """Kích hoạt gói VIP cho khách qua Partner API POST /api/v1/dns/activate."""
    key = _get_api_key()
    if not key:
        return {"ok": False, "status": 0, "error": "Chưa cấu hình JAYTEAM_API_KEY"}
    clean_user = str(username or "").strip().lstrip("@")
    if not clean_user:
        return {"ok": False, "status": 0, "error": "Thiếu username Locket của khách"}
    base = _get_base_url()
    selected = [str(a).strip().lower() for a in (apps or []) if str(a or "").strip()]
    body_obj = {
        "username": clean_user,
        "package": str(package or "30d").strip(),
        "service_tier": str(service_tier or "4in1").strip(),
        "merge_apps": bool(merge_apps),
    }
    if selected:
        body_obj["apps"] = selected
    req = urllib.request.Request(
        f"{base}/api/v1/dns/activate",
        data=json.dumps(body_obj).encode("utf-8"),
        headers={
            "X-API-Key": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "AloPremiumShop-Backend/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
            data = json.loads(raw) if raw else {}
            safe = sanitize_sensitive(data, key)
            ok_flag = True
            if isinstance(safe, dict) and (safe.get("ok") is False or safe.get("success") is False):
                ok_flag = False
            dns_link = _extract_dns_link(safe)
            err_msg = ""
            if not ok_flag and isinstance(safe, dict):
                err_msg = str(safe.get("message") or safe.get("error") or "Jayteam từ chối kích hoạt")[:220]
            return {
                "ok": ok_flag,
                "status": int(resp.status),
                "dns_link": dns_link,
                "data": safe,
                "error": err_msg,
            }
    except urllib.error.HTTPError as e:
        err_msg = f"HTTP {e.code}"
        try:
            body = e.read().decode("utf-8", errors="ignore")
            parsed = json.loads(body) if body else {}
            if isinstance(parsed, dict) and (parsed.get("message") or parsed.get("error")):
                err_msg = f"HTTP {e.code}: {str(parsed.get('message') or parsed.get('error'))[:200]}"
        except Exception:
            pass
        return {"ok": False, "status": int(e.code), "dns_link": "", "error": err_msg}
    except Exception as e:
        return {"ok": False, "status": 0, "dns_link": "", "error": f"Lỗi kết nối ({type(e).__name__})"}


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

    with ThreadPoolExecutor(max_workers=7) as pool:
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
