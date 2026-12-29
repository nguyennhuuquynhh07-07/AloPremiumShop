"""
web_server.py – Máy chủ Web & API Cổng Thanh Toán VIP Duo (Locket & Spotify)
Phục vụ:
1. Giao diện Web App bán hàng Responsive siêu đẹp cho Safari iPhone & Desktop.
2. Tải trực tiếp file .mobileconfig vào Cài đặt iOS (Content-Type: application/x-apple-aspen-config).
3. API Kiểm tra tài khoản Locket & Spotify trực tiếp trước khi mua.
4. API Tạo đơn hàng & sinh mã QR VietQR tự động (TPBank).
5. API Tra cứu trạng thái đơn & tự động kích hoạt khi nhận tiền (Polling ThueAPIBank.vn TPBank).
6. API Reset thiết bị Spotify & Tra cứu lịch sử đơn hàng.
"""

import os
import sys
import json
import gzip
import base64
import uuid
import hashlib
import ipaddress
import socket
import logging
import threading
import asyncio
import time
from datetime import datetime, timedelta, timezone
from html import escape as html_escape
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import ThreadingMixIn
from urllib.parse import urlparse, parse_qs
import urllib.parse
import urllib.request
import httpx

import config
import database as db
import api_client as api
import utils
import admin_security as adm_sec
import admin_api

adm_sec.install_system_log_handler()

logger = logging.getLogger("web_server")

BOT_INSTANCE = None
BOT_LOOP = None

def set_bot_context(bot, loop):
    global BOT_INSTANCE, BOT_LOOP
    BOT_INSTANCE = bot
    BOT_LOOP = loop


def _get_frames_library_paths() -> tuple[str, str]:
    base_dir = getattr(config, "DATA_DIR", os.path.join(os.path.dirname(__file__), "data"))
    return os.path.join(base_dir, "frames.json"), os.path.join(base_dir, "frames.backup.json")


def _log_admin_activation_coin(res_obj, svc_name: str, pkg_code: str, target_hint: str, note_text: str, source: str = "manual_admin"):
    """Ghi nhận biến động Coin khi Admin kích hoạt thủ công hoặc cấp Slot 3 ngày."""
    try:
        res_data = res_obj.get("data") if isinstance(res_obj, dict) and isinstance(res_obj.get("data"), dict) else (res_obj if isinstance(res_obj, dict) else {})
        u_obj = res_data.get("uid") if isinstance(res_data.get("uid"), dict) else {}
        o_obj = res_data.get("order") if isinstance(res_data.get("order"), dict) else {}
        code_up = str(o_obj.get("packageCode") or pkg_code or "").strip().upper()
        pkg_meta = {}
        try:
            pkg_meta = (api.get_package_map().get(code_up) if code_up else None) or {}
        except Exception:
            pkg_meta = {}
        raw_coin = o_obj.get("priceCoin")
        if raw_coin is None:
            raw_coin = pkg_meta.get("priceCoin")
        coin_num = float(raw_coin or 0)
        uid_val = str(u_obj.get("uidString") or u_obj.get("uid") or u_obj.get("id") or "").strip()
        uname_val = str(u_obj.get("username") or target_hint or "").strip()
        db.record_coin_tx(
            action="deduct" if coin_num > 0 else "free",
            coin_delta=-coin_num if coin_num > 0 else 0,
            service=str(svc_name or "locket").strip().lower(),
            package_code=code_up,
            package_name=str(pkg_meta.get("name") or code_up or "").strip(),
            uid=uid_val,
            username=uname_val,
            source=source,
            note=note_text,
            tx_id=f"{source}:{int(time.time() * 1000)}:{svc_name}:{uid_val or uname_val}:{code_up}",
        )
    except Exception as e_log:
        logger.warning("_log_admin_activation_coin skipped (%s/%s): %s", svc_name, target_hint, e_log)


def _parse_order_ts_ms(val) -> int | None:
    if val is None or val == "" or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        if val > 1e12:
            return int(val)
        if val > 1e9:
            return int(val * 1000)
        return None
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            return int(dt.timestamp() * 1000)
        except Exception:
            try:
                num = float(s)
                if num > 1e12:
                    return int(num)
                if num > 1e9:
                    return int(num * 1000)
            except Exception:
                return None
    return None


def _mask_customer_name(raw_name: str) -> str:
    s = str(raw_name or "").strip().lstrip("@").strip()
    if not s:
        s = "khach"
    if len(s) <= 4:
        return s[0] + "***"
    return s[:2] + "**" + s[-2:]


def _mask_uid_preview(raw_uid: str) -> str:
    s = str(raw_uid or "").strip().lstrip("@").strip()
    if not s or len(s) < 10:
        return ""
    return s[:5] + "..." + s[-4:]


# Dữ liệu đơn hàng thực tế đã kích hoạt trên CTV locket.2707226.xyz (quynh28) làm nguồn hiển thị chuẩn
_REAL_CTV_RECENT_PURCHASES_SEED = [
    {
        "raw_user": "clong75",
        "uid": "hrCcTpL0PxUnn5KMGWqJdJMJBjj1",
        "product": "locket",
        "plan_label": "6 Tháng",
        "offset_min": 8,
        "avatar": "https://cdn2.locketcamera.com/v0/b/locket-img/o/users%2FhrCcTpL0PxUnn5KMGWqJdJMJBjj1%2Fpublic%2Fprofile_pic.webp?alt=media&token=2ddcfa58-152d-4a47-b42d-4d74ddacca8d",
    },
    {
        "raw_user": "hungnguyen0307",
        "uid": "y52NFBqhDQSlgKngDYAkp0a1rrA2",
        "product": "locket",
        "plan_label": "6 Tháng",
        "offset_min": 19,
        "avatar": "https://cdn2.locketcamera.com/v0/b/locket-img/o/users%2Fy52NFBqhDQSlgKngDYAkp0a1rrA2%2Fpublic%2Fprofile_pic.webp?alt=media&token=5967ce4a-c351-4d55-8daa-84dd2f5494ee",
    },
    {
        "raw_user": "ngocdung_jqk",
        "uid": "a1UAN9nzDteZDvDal0VrFKZDEDk2",
        "product": "locket",
        "plan_label": "6 Tháng",
        "offset_min": 24,
        "avatar": "https://firebasestorage.googleapis.com/v0/b/locket-img/o/users%2Fa1UAN9nzDteZDvDal0VrFKZDEDk2%2Fpublic%2Fprofile_pic.webp?alt=media&token=f133569a-58fb-4c06-9f26-30b9663df8c7",
    },
    {
        "raw_user": "Nhyiuoii",
        "uid": "ik4B5R84qaQ4nuedCvHhl3ZmYp42",
        "product": "locket",
        "plan_label": "6 Tháng",
        "offset_min": 37,
        "avatar": "https://cdn2.locketcamera.com/v0/b/locket-img/o/users%2Fik4B5R84qaQ4nuedCvHhl3ZmYp42%2Fpublic%2Fprofile_pic.webp?alt=media&token=be22bbdc-5a79-4bac-a846-7ee40845f2bf",
    },
    {
        "raw_user": "ttd_gold",
        "uid": "ttdPcNMyujbpkZMrFLn4WxkAhcC3",
        "product": "locket",
        "plan_label": "6 Tháng",
        "offset_min": 52,
        "avatar": "",
    },
    {
        "raw_user": "ntttienn",
        "uid": "YuKBxM3UOOTFy7qri7rsmC2QW2D3",
        "product": "locket",
        "plan_label": "Test 3 Ngày",
        "offset_min": 68,
        "avatar": "https://cdn2.locketcamera.com/v0/b/locket-img/o/users%2FYuKBxM3UOOTFy7qri7rsmC2QW2D3%2Fpublic%2Fprofile_pic.webp?alt=media&token=4369b9ef-4e8b-4b7a-87b7-41d232c7f701",
    },
    {
        "raw_user": "wnilos_lk",
        "uid": "wnILOSUZqpd8Se3C8sgJAGZNCrk1",
        "product": "locket",
        "plan_label": "1 Năm",
        "offset_min": 85,
        "avatar": "https://cdn2.locketcamera.com/v0/b/locket-img/o/users%2FwnILOSUZqpd8Se3C8sgJAGZNCrk1%2Fpublic%2Fprofile_pic.webp?alt=media&token=37b07404-85c2-4c42-aa8e-75646867efa4",
    },
    {
        "raw_user": "oinp0v_vip",
        "uid": "oInP0V0mi3aXaU4dv94jwuv20JL2",
        "product": "locket",
        "plan_label": "1 Năm",
        "offset_min": 110,
        "avatar": "https://cdn2.locketcamera.com/v0/b/locket-img/o/users%2FoInP0V0mi3aXaU4dv94jwuv20JL2%2Fpublic%2Fprofile_pic.webp?alt=media&token=de1c08bc-1c8a-4be9-9049-ecda277f8236",
    },
    {
        "raw_user": "Chammie",
        "uid": "31wnfxtj5ci25cnwqb7sraiaykz4",
        "product": "spotify",
        "plan_label": "1 Năm",
        "offset_min": 135,
        "avatar": "https://i.scdn.co/image/ab6775700000ee854032d514f64668a38db02d34",
    },
    {
        "raw_user": "baobeiaaa",
        "uid": "iy1SvIjH2OaI5dYPHoX2fHiupe63",
        "product": "locket",
        "plan_label": "1 Năm",
        "offset_min": 150,
        "avatar": "https://cdn2.locketcamera.com/v0/b/locket-img/o/users%2Fiy1SvIjH2OaI5dYPHoX2fHiupe63%2Fpublic%2Fprofile_pic.webp?alt=media&token=056bc422-decf-4297-9f95-64b0cf14994d",
    },
    {
        "raw_user": "neccfr_lk",
        "uid": "nEcCFRxY3NeiDKnMcFZfSzjdgNc2",
        "product": "locket",
        "plan_label": "1 Năm",
        "offset_min": 175,
        "avatar": "",
    },
    {
        "raw_user": "nnq_music",
        "uid": "317tljy67skfuy26bv3maxr7rnta",
        "product": "spotify",
        "plan_label": "Vĩnh Viễn",
        "offset_min": 210,
        "avatar": "https://i.scdn.co/image/ab6775700000ee85de90085f6a11453e40d96468",
    },
    {
        "raw_user": "conlaigii",
        "uid": "gK2sKMrdHXQ8QXyiEgoTTwFEIM02",
        "product": "locket",
        "plan_label": "Vĩnh Viễn",
        "offset_min": 240,
        "avatar": "https://firebasestorage.googleapis.com/v0/b/locket-img/o/users%2FgK2sKMrdHXQ8QXyiEgoTTwFEIM02%2Fpublic%2Fprofile_pic.jpg?alt=media&token=07a7240e-2030-44ed-a6d8-aa5b43a97289",
    },
    {
        "raw_user": "lquyn_08",
        "uid": "swHmhf6xwLXvVwilNyYIJmEiWOo1",
        "product": "locket",
        "plan_label": "Test 3 Ngày",
        "offset_min": 280,
        "avatar": "https://cdn2.locketcamera.com/v0/b/locket-img/o/users%2FswHmhf6xwLXvVwilNyYIJmEiWOo1%2Fpublic%2Fprofile_pic.webp?alt=media&token=26e2a5a3-73b8-4b9e-b9f2-5be8c7fbb09f",
    },
    {
        "raw_user": "NguyenTrung",
        "uid": "31bau6t2v4fr2txbuzhss4mno2iu",
        "product": "spotify",
        "plan_label": "6 Tháng",
        "offset_min": 330,
        "avatar": "https://i.scdn.co/image/ab6775700000ee85b073fbcb5541a9cda2e713fd",
    },
    {
        "raw_user": "panbeo",
        "uid": "31iljzrnmwynmcjaqlq3j2tlma2u",
        "product": "spotify",
        "plan_label": "6 Tháng",
        "offset_min": 390,
        "avatar": "https://i.scdn.co/image/ab6775700000ee8527edc5761219ef19d3704394",
    },
]


def _build_recent_purchases(orders: dict | None, limit: int = 16) -> list:
    if not isinstance(orders, dict):
        orders = {}
    allowed_products = ("locket", "spotify", "combo", "locket_spotify", "locket_ai", "apps_upgrade")
    short_names = {
        "locket": "Locket Gold VIP",
        "spotify": "Spotify Premium",
        "combo": "Combo Duo VIP",
        "locket_spotify": "Combo Duo VIP",
        "locket_ai": "VIP All-in-One",
        "apps_upgrade": "App Đi Kèm DNS",
    }
    product_icons = {
        "locket": "💛",
        "spotify": "🎵",
        "combo": "💎",
        "locket_spotify": "💎",
        "locket_ai": "👑",
        "apps_upgrade": "📱",
    }
    try:
        prods = getattr(utils, "get_dynamic_products", lambda: config.PRODUCTS)()
    except Exception:
        prods = getattr(config, "PRODUCTS", {})
    bundle_plans = getattr(config, "LOCKET_BUNDLE_PLANS", {}) or {}
    addon_plan_labels = {"6m": "6T", "1y": "1N", "ltm": "VV", "test": "3N"}

    matched = []
    seen_uids = set()
    for od in orders.values():
        if not isinstance(od, dict):
            continue
        if od.get("status") != "done":
            continue
        prod = str(od.get("product") or "").strip()
        if prod not in allowed_products:
            continue

        ts_ms = (
            _parse_order_ts_ms(od.get("activated_at"))
            or _parse_order_ts_ms(od.get("done_at"))
            or _parse_order_ts_ms(od.get("created_at"))
        )
        sort_fallback = str(od.get("activated_at") or od.get("done_at") or od.get("created_at") or "")
        matched.append((ts_ms or 0, sort_fallback, od, ts_ms))

    matched.sort(key=lambda item: (item[0], item[1]), reverse=True)

    purchases = []
    for _, _, od, ts_ms in matched:
        if len(purchases) >= limit:
            break
        prod = str(od.get("product") or "").strip()
        plan_key = str(od.get("plan") or "").strip()
        raw_user = (
            od.get("locket_username")
            or od.get("display_name")
            or od.get("username")
            or "khach"
        )
        raw_uid = str(od.get("uid") or od.get("spotify_uid") or "").strip()
        dedup_k = (raw_uid or str(raw_user)).lower().strip()
        if dedup_k and dedup_k in seen_uids:
            continue
        if dedup_k:
            seen_uids.add(dedup_k)

        plan_label = str(od.get("plan_label") or "").strip()
        if not plan_label:
            plan_label = str(
                prods.get(prod, {}).get("plans", {}).get(plan_key, {}).get("label")
                or getattr(config, "PRODUCTS", {}).get(prod, {}).get("plans", {}).get(plan_key, {}).get("label")
                or ""
            ).strip()
        # Chuẩn hóa nhãn gói ngắn gọn
        for prefix in ("Locket Gold ", "Spotify Premium ", "Combo Duo VIP "):
            if plan_label.startswith(prefix):
                plan_label = plan_label[len(prefix):].strip()

        standalone_app = str(od.get("standalone_app") or "").strip().lower()
        is_aio_od = bool(od.get("is_all_in_one"))
        addons_out = []
        if is_aio_od and od.get("standalone_app_name"):
            prod_display = str(od.get("standalone_app_name")).strip()
            prod_icon = "🔥"
        elif standalone_app:
            meta_addon = config.APPS_ADDON_MAP.get(standalone_app) or {}
            meta_bundle = bundle_plans.get(standalone_app) or {}
            prod_display = str(
                od.get("standalone_app_name")
                or meta_addon.get("label")
                or meta_bundle.get("name")
                or standalone_app
            ).strip()
            prod_icon = str(meta_addon.get("icon") or meta_bundle.get("icon") or "✨")
        else:
            prod_display = short_names.get(prod, prod)
            prod_icon = product_icons.get(prod, "💛")
            od_addons = config.normalize_addon_apps(
                od.get("apps_addon_apps"),
                product=prod or "locket",
                legacy_has_addon=bool(od.get("has_apps_addon") and not od.get("apps_addon_apps")),
                plan=plan_key,
                package_code=str(od.get("package_code") or ""),
            )
            raw_addon_plans = od.get("apps_addon_plans") if isinstance(od.get("apps_addon_plans"), dict) else {}
            for aid in od_addons:
                meta_addon = config.APPS_ADDON_MAP.get(aid) or {}
                meta_bundle = bundle_plans.get(aid) or {}
                full_name = str(meta_addon.get("label") or meta_bundle.get("name") or aid).strip()
                short_name = str(meta_addon.get("short") or full_name).strip()
                icon = str(meta_addon.get("icon") or meta_bundle.get("icon") or "✨")
                per_dur = str(raw_addon_plans.get(aid) or "").strip().lower()
                dur_tag = addon_plan_labels.get(per_dur, "") if (prod == "apps_upgrade" or (per_dur and per_dur != plan_key)) else ""
                addons_out.append({
                    "id": aid,
                    "name": full_name,
                    "short": f"{short_name} ({dur_tag})" if dur_tag else short_name,
                    "icon": icon,
                })
            if od.get("has_studio") and prod in ("locket", "combo", "locket_spotify", "locket_ai"):
                addons_out.append({
                    "id": "studio",
                    "name": "Studio Caption",
                    "short": "Studio",
                    "icon": "🎨",
                })

        if prod == "spotify":
            svc_type = "spotify"
        elif prod in ("combo", "locket_spotify"):
            svc_type = "locket_spotify"
        else:
            svc_type = "locket"

        avt_raw = str(od.get("avatar") or "").strip()
        purchases.append({
            "user": _mask_customer_name(raw_user),
            "uid_masked": _mask_uid_preview(raw_uid),
            "service": svc_type,
            "product": prod_display,
            "product_icon": prod_icon,
            "standalone_app": standalone_app,
            "plan": plan_label or "VIP",
            "addons": addons_out,
            "avatar": _proxy_media_url(avt_raw) if avt_raw else "",
            "time": ts_ms,
            "verified": True,
        })

    # Bổ sung từ danh sách đơn thực tế đã kích hoạt trên CTV nếu chưa đủ limit (làm tròn theo phút để ổn định ETag/304)
    now_ms = (int(time.time()) // 60) * 60 * 1000
    for seed in _REAL_CTV_RECENT_PURCHASES_SEED:
        if len(purchases) >= limit:
            break
        s_uid = seed["uid"]
        if s_uid.lower() in seen_uids or seed["raw_user"].lower() in seen_uids:
            continue
        seen_uids.add(s_uid.lower())
        prod = seed["product"]
        svc_type = "spotify" if prod == "spotify" else "locket"
        avt_raw = seed.get("avatar") or ""
        purchases.append({
            "user": _mask_customer_name(seed["raw_user"]),
            "uid_masked": _mask_uid_preview(s_uid),
            "service": svc_type,
            "product": short_names.get(prod, prod),
            "product_icon": product_icons.get(prod, "💛"),
            "standalone_app": "",
            "plan": seed["plan_label"],
            "addons": [],
            "avatar": _proxy_media_url(avt_raw) if avt_raw else "",
            "time": now_ms - int(seed["offset_min"] * 60 * 1000),
            "verified": True,
        })

    return purchases

class ThreadedHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

import time
import hmac
import re
from collections import defaultdict

_RATE_LIMIT_LOCK = threading.Lock()
_IP_REQUESTS = defaultdict(list)
_IP_BANNED = {}
_ADMIN_PIN_FAILS = defaultdict(list)
_ADMIN_PIN_BANNED = {}
_UPLOAD_REQUESTS = defaultdict(list)
DB_AUTH_BRUTEFORCE = os.path.join(getattr(config, "DATA_DIR", os.path.join(os.path.dirname(__file__), "data")), "auth_bruteforce.json")
_AUTH_BF_CACHE_KEY: tuple[str, float] | None = None

_MEDIA_SECRET_SEED = (
    str(getattr(config, "SECRET_KEY", "") or "")
    + "|"
    + str(getattr(config, "API_KEY", "") or "")
    + "|"
    + str(getattr(config, "ADMIN_PIN", "") or "")
)
_MEDIA_SECRET = (
    hashlib.sha256(_MEDIA_SECRET_SEED.encode("utf-8")).digest()
    if _MEDIA_SECRET_SEED.strip("|")
    else os.urandom(32)
)
_MEDIA_CACHE_LOCK = threading.Lock()
_MEDIA_CACHE: dict[str, tuple[float, str, bytes]] = {}


def _encode_media_token(raw_url: str) -> str:
    raw = str(raw_url or "").strip().encode("utf-8")
    if not raw:
        return ""
    # Nonce cố định theo (_MEDIA_SECRET, URL) để trình duyệt/CDN cache được /api/media?m=... mà vẫn ẩn 100% domain gốc
    nonce = hmac.new(_MEDIA_SECRET, b"media-nonce:" + raw, hashlib.sha256).digest()[:8]
    ks = hashlib.sha256(_MEDIA_SECRET + nonce).digest()
    enc = bytes(b ^ ks[i % len(ks)] for i, b in enumerate(raw))
    tag = hmac.new(_MEDIA_SECRET, nonce + enc, hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(nonce + tag + enc).decode("ascii").rstrip("=")


def _decode_media_token(token: str) -> str:
    t = str(token or "").strip()
    if not t or len(t) > 2048:
        return ""
    try:
        pad = "=" * ((4 - len(t) % 4) % 4)
        blob = base64.urlsafe_b64decode((t + pad).encode("ascii"))
        if len(blob) <= 24:
            return ""
        nonce, tag, enc = blob[:8], blob[8:24], blob[24:]
        expected = hmac.new(_MEDIA_SECRET, nonce + enc, hashlib.sha256).digest()[:16]
        if not hmac.compare_digest(tag, expected):
            return ""
        ks = hashlib.sha256(_MEDIA_SECRET + nonce).digest()
        dec = bytes(b ^ ks[i % len(ks)] for i, b in enumerate(enc))
        return dec.decode("utf-8")
    except Exception:
        return ""


_CUSTOMER_AVATAR_CACHE_LOCK = threading.Lock()
_CUSTOMER_AVATAR_CACHE: dict[str, tuple[float, str]] = {}


def _is_valid_customer_avatar(raw_url: str | None) -> bool:
    s = str(raw_url or "").strip()
    if not s or s.lower() in ("none", "null", "undefined", "logo.png", "/logo.png"):
        return False
    if s.lower().endswith("/logo.png"):
        return False
    return s.startswith("https://") or s.startswith("http://") or s.startswith("/api/media?") or s.startswith("/")


def _build_order_avatar_map() -> dict[str, str]:
    """Lập bảng ánh xạ uid/username -> avatar thật đã lưu trong orders.json."""
    out: dict[str, str] = {}
    try:
        orders = db.get_orders()
    except Exception:
        return out
    for od in sorted(orders.values(), key=lambda x: str((x or {}).get("created_at") or ""), reverse=True):
        if not isinstance(od, dict):
            continue
        av = str(od.get("avatar") or "").strip()
        if not _is_valid_customer_avatar(av):
            continue
        for k in (
            od.get("uid"),
            od.get("locket_uid"),
            od.get("upstream_uid"),
            od.get("locket_username"),
            od.get("account_target"),
            od.get("display_name"),
            od.get("identifier"),
            od.get("username"),
        ):
            kl = str(k or "").strip().lower().lstrip("@")
            if kl and not kl.startswith("web_") and kl not in out:
                out[kl] = av
    return out


def _resolve_customer_avatar_url(
    uid: str = "",
    username: str = "",
    service: str = "locket",
    existing_avatar: str = "",
    order_avatar_map: dict[str, str] | None = None,
    allow_live_resolve: bool = False,
) -> tuple[str, str]:
    """
    Trả về (proxied_avatar_url, raw_avatar_url) cho khách hàng, tránh rơi về logo shop.
    Ưu tiên: existing_avatar -> orders.json -> cache 1h -> gọi API resolve live (nếu bật).
    """
    raw_av = str(existing_avatar or "").strip()
    if _is_valid_customer_avatar(raw_av):
        resolved = api._resolve_upstream_asset_url(raw_av)
        return (_proxy_media_url(resolved) or resolved), resolved

    svc = "spotify" if str(service or "").strip().lower() == "spotify" else "locket"
    cands = []
    for cand in (username, uid):
        c = str(cand or "").strip().lstrip("@")
        if c and c not in ("---", "none", "null") and not c.startswith("web_") and c not in cands:
            cands.append(c)

    if order_avatar_map:
        for c in cands:
            hit = order_avatar_map.get(c.lower())
            if _is_valid_customer_avatar(hit):
                resolved = api._resolve_upstream_asset_url(hit)
                return (_proxy_media_url(resolved) or resolved), resolved

    now_ts = time.time()
    for c in cands:
        ck = f"{svc}:{c.lower()}"
        with _CUSTOMER_AVATAR_CACHE_LOCK:
            ent = _CUSTOMER_AVATAR_CACHE.get(ck)
        if ent and now_ts < ent[0]:
            cached_raw = ent[1]
            if _is_valid_customer_avatar(cached_raw):
                return (_proxy_media_url(cached_raw) or cached_raw), cached_raw

    if allow_live_resolve and cands:
        target = cands[0]
        ck = f"{svc}:{target.lower()}"
        with _CUSTOMER_AVATAR_CACHE_LOCK:
            ent = _CUSTOMER_AVATAR_CACHE.get(ck)
        if not ent or now_ts >= ent[0]:
            live_raw = ""
            try:
                r_res = api.resolve_uid(target, svc)
                r_dt = r_res.get("data") if isinstance(r_res, dict) and isinstance(r_res.get("data"), dict) else r_res
                if isinstance(r_dt, dict):
                    live_raw = str(r_dt.get("avatar") or r_dt.get("avatarUrl") or r_dt.get("image") or "").strip()
            except Exception:
                live_raw = ""
            if _is_valid_customer_avatar(live_raw):
                live_resolved = api._resolve_upstream_asset_url(live_raw)
                ttl = 3600.0
            else:
                live_resolved = ""
                ttl = 600.0
            with _CUSTOMER_AVATAR_CACHE_LOCK:
                if len(_CUSTOMER_AVATAR_CACHE) >= 1000:
                    _CUSTOMER_AVATAR_CACHE.clear()
                _CUSTOMER_AVATAR_CACHE[ck] = (now_ts + ttl, live_resolved)
            if live_resolved:
                return (_proxy_media_url(live_resolved) or live_resolved), live_resolved

    return "", ""


def _proxy_media_url(raw_url: str | None) -> str | None:
    if not raw_url:
        return raw_url
    s = str(raw_url).strip()
    if not s:
        return s
    if s.startswith("/api/media?m=") or not (s.startswith("http://") or s.startswith("https://")):
        return s
    try:
        p = urlparse(s)
        base_host = urlparse(getattr(config, "WEBSITE_URL", "https://alopremium.shop")).netloc.lower()
        if p.hostname and p.hostname.lower() == base_host.split(":")[0]:
            return (p.path or "/") + (f"?{p.query}" if p.query else "")
    except Exception:
        pass
    tok = _encode_media_token(s)
    return f"/api/media?m={tok}" if tok else s


def _unwrap_media_url(raw_url: str) -> str:
    s = str(raw_url or "").strip()
    if "/api/media?" in s:
        try:
            q = parse_qs(urlparse(s).query)
            tok = q.get("m", [""])[0].strip()
            decoded = _decode_media_token(tok)
            if decoded:
                return decoded
        except Exception:
            pass
    return s


def _resolve_frame_url(raw_url: str) -> str:
    """Giải mã token media proxy và quy đổi đường dẫn nội bộ /assets/... thành https:// đầy đủ."""
    resolved = _unwrap_media_url(raw_url)
    if resolved.startswith("/") and not resolved.startswith("//"):
        base_web = getattr(config, "WEBSITE_URL", "https://alopremium.shop").rstrip("/")
        if base_web.startswith("http://"):
            base_web = "https://" + base_web[len("http://"):]
        return f"{base_web}{resolved}"
    return resolved


def _get_masked_vietqr_url(amount: int, add_info: str) -> str:
    return utils.get_vietqr_url(amount=amount, add_info=add_info)


def _get_bank_public_info() -> dict:
    """Thông tin tài khoản ngân hàng công khai cho VietQR / giao diện Web & Admin."""
    return {
        "bank_id": str(getattr(config, "BANK_ID", "") or "ACB").strip(),
        "bank_name": str(getattr(config, "BANK_NAME", "") or getattr(config, "BANK_ID", "") or "ACB").strip(),
        "bank_account": str(getattr(config, "ACCOUNT_NO", "") or getattr(config, "BANK_ACCOUNT", "") or "8030720258").strip(),
        "account_holder": str(getattr(config, "ACCOUNT_NAME", "") or getattr(config, "ACCOUNT_HOLDER", "") or "NGUYEN NHU QUYNH").strip(),
    }


def _get_safe_bank_gateway_label() -> str:
    url = str(getattr(config, "THUEAPIBANK_API_URL", "https://thueapibank.vn/historyapiacb") or "https://thueapibank.vn/historyapiacb").strip().rstrip("/")
    tok = str(getattr(config, "THUEAPIBANK_TOKEN", "") or "").strip()
    if tok and url.endswith(f"/{tok}"):
        url = url[: -len(tok) - 1].rstrip("/")
    return url


_spotify_reset_lock = threading.Lock()
_spotify_reset_cooldowns: dict[str, float] = {}


def _mask_client_ip(ip_str: str) -> str:
    s = str(ip_str or "").strip()
    if not s:
        return ""
    if "." in s:
        parts = s.split(".")
        if len(parts) == 4:
            return f"{parts[0]}.{parts[1]}.***.{parts[3]}"
    if ":" in s:
        parts = s.split(":")
        if len(parts) >= 3:
            return f"{parts[0]}:***:{parts[-1]}"
    return s


def _format_expiry_vn(exp_str: str | None) -> str:
    if not exp_str:
        return ""
    s = str(exp_str).strip()
    if not s:
        return ""
    if s.startswith("2099") or s.startswith("2100"):
        return "Vĩnh viễn"
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.year >= 2090:
            return "Vĩnh viễn"
        if dt.tzinfo is not None:
            dt = dt.astimezone()
        return dt.strftime("%d/%m/%Y")
    except Exception:
        return s[:10]


def _inspect_upstream_uid_status(ident: str, service: str) -> tuple[str | None, dict]:
    """Kiểm tra trạng thái gói & quyền sở hữu isMine trên API CTV để chặn sớm lỗi HTTP 409 trước khi khách thanh toán."""
    if not ident:
        return None, {}
    try:
        res = api.check_uid_details(ident, service)
        info = api.parse_uid_check_data(res)
        if info.get("active") and info.get("is_mine") is False:
            exp_vn = _format_expiry_vn(info.get("expires_at"))
            exp_note = f" (hạn tới {exp_vn})" if exp_vn else ""
            svc_label = "Spotify Premium" if service == "spotify" else "Locket Gold"
            return (
                f"⛔ Tài khoản {svc_label} này đang được kích hoạt bởi đại lý/CTV khác{exp_note}. "
                "Hệ thống tạm chặn mua mới để tránh lỗi giao dịch (HTTP 409) — vui lòng đợi hết hạn cũ hoặc nhắn Admin hỗ trợ!",
                info,
            )
        return None, info
    except Exception:
        return None, {}


def _is_safe_public_url(url: str) -> bool:
    try:
        p = urlparse(url)
        if p.scheme not in ("http", "https") or not p.hostname:
            return False
        host = p.hostname.lower()
        if host in ("localhost", "127.0.0.1", "0.0.0.0", "::1"):
            return False
        infos = socket.getaddrinfo(host, p.port or (443 if p.scheme == "https" else 80), type=socket.SOCK_STREAM)
        if not infos:
            return False
        for info in infos:
            ip_str = info[4][0].split("%")[0]
            ip_obj = ipaddress.ip_address(ip_str)
            if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_reserved:
                return False
        return True
    except Exception:
        return False


def _protect_html_response(html_text: str) -> bytes:
    """Ẩn comment HTML và mã hóa runtime các thẻ <script data-protected="1"> trước khi trả về trình duyệt."""
    script_re = re.compile(r'(<script\b[^>]*>[\s\S]*?</script>|<style\b[^>]*>[\s\S]*?</style>)', re.I)
    protected_re = re.compile(r'^<script\b([^>]*\bdata-protected=["\']?1["\']?[^>]*)>([\s\S]*?)</script>$', re.I)
    parts = script_re.split(html_text)
    out = []
    for idx, part in enumerate(parts):
        if idx % 2 == 0:
            out.append(re.sub(r'<!--(?!\[if)[\s\S]*?-->', '', part))
        else:
            m = protected_re.match(part)
            if not m:
                out.append(part)
                continue
            js_bytes = m.group(2).encode("utf-8")
            # Khóa cố định theo nội dung JS để tạo ETag ổn định và tái sử dụng cache RAM/304
            key = hashlib.sha256(js_bytes).digest()[:16]
            xored = bytes(b ^ key[i % 16] for i, b in enumerate(js_bytes))
            b64_payload = base64.b64encode(xored).decode("ascii")
            key_arr = ",".join(str(b) for b in key)
            loader = (
                "<script>"
                "(function(){"
                "if(window.__AP_DEVTOOLS_LOCKED__){if(window.__apTriggerSecurityError)window.__apTriggerSecurityError('LOCKED');return;}"
                f"var _k=[{key_arr}],_r=atob('{b64_payload}'),_n=_r.length,_u=new Uint8Array(_n),_i=0;"
                "for(;_i<_n;_i++){_u[_i]=_r.charCodeAt(_i)^_k[_i%_k.length];}"
                "var _c=new TextDecoder('utf-8').decode(_u);"
                "(0,eval)(_c);"
                "})();"
                "</script>"
            )
            out.append(loader)
    return "".join(out).encode("utf-8")


def _maybe_gzip_bytes(body: bytes, accept_encoding: str | None) -> tuple[bytes, bool]:
    """Nén gzip nếu trình duyệt hỗ trợ và payload đủ lớn (>= 1KB)."""
    if not body or len(body) < 1024:
        return body, False
    ae = str(accept_encoding or "").lower()
    if "gzip" not in ae:
        return body, False
    try:
        compressed = gzip.compress(body, compresslevel=6)
        if len(compressed) < len(body):
            return compressed, True
    except Exception:
        pass
    return body, False


_HTML_PAGE_CACHE: dict[str, tuple[str, bytes, bytes]] = {}
_HTML_CACHE_LOCK = threading.Lock()
_SEO_CACHE_KEYS = (
    "website_enabled", "maintenance_mode", "seo_title", "seo_description",
    "footer_text", "hero_notice", "brand_logo_url", "og_image_url",
    "og_title", "og_description",
)


def _rewrite_media_cdn(text: str) -> str:
    """Chuyển link media/video nặng sang MEDIA_CDN_URL (vd Cloudflare Pages/R2) nếu được cấu hình."""
    cdn_base = str(os.getenv("MEDIA_CDN_URL", "") or "").strip().rstrip("/")
    if not cdn_base:
        return text
    text = text.replace('"/huong_dan_cai_dat.mp4"', f'"{cdn_base}/huong_dan_cai_dat.mp4"')
    text = text.replace('"/huong%20dan%20image/', f'"{cdn_base}/huong%20dan%20image/')
    return text


def _get_cached_index_payload(index_path: str, sys_cfg: dict) -> tuple[str, bytes, bytes]:
    """Cache bản HTML đã bảo vệ + gzip theo (mtime, SEO, MEDIA_CDN_URL) để tiết kiệm CPU và trả 304."""
    try:
        mtime = int(os.path.getmtime(index_path) * 1000)
    except OSError:
        mtime = 0
    cdn_base = str(os.getenv("MEDIA_CDN_URL", "") or "").strip().rstrip("/")
    seo_sig = json.dumps({k: sys_cfg.get(k) for k in _SEO_CACHE_KEYS}, sort_keys=True, ensure_ascii=False)
    cache_key = f"idx:{mtime}:{cdn_base}:{hashlib.sha256(seo_sig.encode('utf-8')).hexdigest()[:16]}"
    with _HTML_CACHE_LOCK:
        hit = _HTML_PAGE_CACHE.get(cache_key)
        if hit:
            return hit
    with open(index_path, "r", encoding="utf-8") as f:
        raw_idx = admin_api.apply_website_seo_to_html(f.read(), sys_cfg)
        raw_idx = _rewrite_media_cdn(raw_idx)
        plain_bytes = _protect_html_response(raw_idx)
    gzip_bytes = gzip.compress(plain_bytes, compresslevel=6)
    etag = f'"idx-{hashlib.sha256(plain_bytes).hexdigest()[:16]}"'
    entry = (etag, plain_bytes, gzip_bytes if len(gzip_bytes) < len(plain_bytes) else plain_bytes)
    with _HTML_CACHE_LOCK:
        if len(_HTML_PAGE_CACHE) >= 8:
            _HTML_PAGE_CACHE.clear()
        _HTML_PAGE_CACHE[cache_key] = entry
    return entry


def _get_cached_static_page(file_path: str, *, rewrite_cdn: bool = False) -> tuple[str, bytes, bytes]:
    """Cache trang HTML/SEO tĩnh kèm bản nén gzip và ETag ổn định."""
    try:
        mtime = int(os.path.getmtime(file_path) * 1000)
    except OSError:
        mtime = 0
    cdn_base = str(os.getenv("MEDIA_CDN_URL", "") or "").strip().rstrip("/") if rewrite_cdn else ""
    cache_key = f"pg:{file_path}:{mtime}:{cdn_base}"
    with _HTML_CACHE_LOCK:
        hit = _HTML_PAGE_CACHE.get(cache_key)
        if hit:
            return hit
    with open(file_path, "rb") as f:
        plain_bytes = f.read()
    if rewrite_cdn and cdn_base:
        plain_bytes = _rewrite_media_cdn(plain_bytes.decode("utf-8", errors="replace")).encode("utf-8")
    gzip_bytes = gzip.compress(plain_bytes, compresslevel=6) if len(plain_bytes) >= 1024 else plain_bytes
    etag = f'"pg-{hashlib.sha256(plain_bytes).hexdigest()[:16]}"'
    entry = (etag, plain_bytes, gzip_bytes if len(gzip_bytes) < len(plain_bytes) else plain_bytes)
    with _HTML_CACHE_LOCK:
        if len(_HTML_PAGE_CACHE) >= 16:
            _HTML_PAGE_CACHE.clear()
        _HTML_PAGE_CACHE[cache_key] = entry
    return entry


def _get_admin_pin() -> str:
    return str(getattr(config, "ADMIN_PIN", "") or "").strip()


def _sync_bruteforce_state_locked(now: float) -> None:
    global _AUTH_BF_CACHE_KEY
    try:
        mtime = os.path.getmtime(DB_AUTH_BRUTEFORCE) if os.path.exists(DB_AUTH_BRUTEFORCE) else -1.0
    except OSError:
        mtime = -1.0
    key = (DB_AUTH_BRUTEFORCE, mtime)
    if _AUTH_BF_CACHE_KEY != key:
        _ADMIN_PIN_FAILS.clear()
        _ADMIN_PIN_BANNED.clear()
        try:
            with open(DB_AUTH_BRUTEFORCE, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            data = {}
        if isinstance(data, dict):
            fails = data.get("fails") or {}
            banned = data.get("banned") or {}
            if isinstance(fails, dict):
                for ip_k, ts_list in fails.items():
                    if isinstance(ts_list, list):
                        valid = [float(t) for t in ts_list if now - float(t) < 900]
                        if valid:
                            _ADMIN_PIN_FAILS[str(ip_k)] = valid
            if isinstance(banned, dict):
                for ip_k, until_ts in banned.items():
                    try:
                        if float(until_ts) > now:
                            _ADMIN_PIN_BANNED[str(ip_k)] = float(until_ts)
                    except Exception:
                        pass
        _AUTH_BF_CACHE_KEY = key


def _save_bruteforce_state_locked(now: float) -> None:
    global _AUTH_BF_CACHE_KEY
    import tempfile
    parent = os.path.dirname(DB_AUTH_BRUTEFORCE)
    if parent:
        os.makedirs(parent, exist_ok=True)
    clean_fails = {
        k: [t for t in v if now - t < 900]
        for k, v in _ADMIN_PIN_FAILS.items()
        if any(now - t < 900 for t in v)
    }
    clean_banned = {k: v for k, v in _ADMIN_PIN_BANNED.items() if v > now}
    _ADMIN_PIN_FAILS.clear()
    _ADMIN_PIN_FAILS.update(clean_fails)
    _ADMIN_PIN_BANNED.clear()
    _ADMIN_PIN_BANNED.update(clean_banned)
    payload = {"fails": clean_fails, "banned": clean_banned}
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=parent or ".", delete=False) as tf:
            tmp = tf.name
            try:
                json.dump(payload, tf, ensure_ascii=False, indent=2)
                tf.close()
                os.replace(tmp, DB_AUTH_BRUTEFORCE)
            finally:
                if not tf.closed:
                    tf.close()
                if os.path.exists(tmp):
                    os.unlink(tmp)
        _AUTH_BF_CACHE_KEY = (DB_AUTH_BRUTEFORCE, os.path.getmtime(DB_AUTH_BRUTEFORCE))
    except Exception:
        _AUTH_BF_CACHE_KEY = None


def check_ip_rate_limit(ip: str, max_requests: int = 60, window_secs: int = 60) -> tuple[bool, str]:
    now = time.time()
    with _RATE_LIMIT_LOCK:
        if ip in _IP_BANNED:
            remaining = int(_IP_BANNED[ip] - now)
            if remaining > 0:
                return False, f"IP bị tạm khóa do gửi yêu cầu quá nhanh. Vui lòng thử lại sau {remaining} giây."
            del _IP_BANNED[ip]

        timestamps = [t for t in _IP_REQUESTS[ip] if now - t < window_secs]
        timestamps.append(now)
        _IP_REQUESTS[ip] = timestamps
        if len(_IP_REQUESTS) > 500:
            stale = [k for k, v in _IP_REQUESTS.items() if not v or (now - v[-1] > 300)]
            for k in stale:
                del _IP_REQUESTS[k]
        if len(_IP_BANNED) > 500:
            stale_b = [k for k, v in _IP_BANNED.items() if v <= now]
            for k in stale_b:
                del _IP_BANNED[k]
        if len(timestamps) > max_requests:
            _IP_BANNED[ip] = now + 900
            return False, "Tần suất yêu cầu bất thường. IP của bạn đã bị tạm khóa 15 phút để đảm bảo an toàn."

        return True, ""


def clear_ip_rate_limit(ip: str) -> None:
    """Gỡ khóa tạm rate-limit cho IP (dùng khi Admin đăng nhập hợp lệ)."""
    if not ip:
        return
    with _RATE_LIMIT_LOCK:
        _IP_BANNED.pop(ip, None)
        _IP_REQUESTS.pop(ip, None)
        for prefix in ("admin_ui:", "admin_api:", "admin_post:", "admin_login:", "media:"):
            _IP_BANNED.pop(f"{prefix}{ip}", None)
            _IP_REQUESTS.pop(f"{prefix}{ip}", None)


def check_admin_pin_bruteforce(ip: str) -> tuple[bool, str]:
    now = time.time()
    with _RATE_LIMIT_LOCK:
        _sync_bruteforce_state_locked(now)
        ban_until = _ADMIN_PIN_BANNED.get(ip, 0)
        if ban_until > now:
            rem = int(ban_until - now)
            return False, f"Bạn đã nhập sai thông tin đăng nhập quá nhiều lần. Vui lòng thử lại sau {rem} giây."
        if ip in _ADMIN_PIN_BANNED:
            del _ADMIN_PIN_BANNED[ip]
            _save_bruteforce_state_locked(now)
        return True, ""


def record_admin_pin_result(ip: str, success: bool) -> None:
    now = time.time()
    with _RATE_LIMIT_LOCK:
        _sync_bruteforce_state_locked(now)
        if success:
            changed = (ip in _ADMIN_PIN_FAILS) or (ip in _ADMIN_PIN_BANNED)
            _ADMIN_PIN_FAILS.pop(ip, None)
            _ADMIN_PIN_BANNED.pop(ip, None)
            if changed:
                _save_bruteforce_state_locked(now)
            return
        fails = [t for t in _ADMIN_PIN_FAILS[ip] if now - t < 900]
        fails.append(now)
        _ADMIN_PIN_FAILS[ip] = fails
        if len(fails) >= 5:
            _ADMIN_PIN_BANNED[ip] = now + 900
            _ADMIN_PIN_FAILS.pop(ip, None)
        _save_bruteforce_state_locked(now)


def check_upload_rate_limit(ip: str, max_uploads: int = 12, window_secs: int = 600) -> tuple[bool, str]:
    now = time.time()
    with _RATE_LIMIT_LOCK:
        times = [t for t in _UPLOAD_REQUESTS[ip] if now - t < window_secs]
        if len(times) >= max_uploads:
            return False, "Bạn đã tải lên quá nhiều ảnh trong thời gian ngắn. Vui lòng thử lại sau ít phút."
        times.append(now)
        _UPLOAD_REQUESTS[ip] = times
        if len(_UPLOAD_REQUESTS) > 500:
            stale_u = [k for k, v in _UPLOAD_REQUESTS.items() if not v or (now - v[-1] > window_secs)]
            for k in stale_u:
                del _UPLOAD_REQUESTS[k]
        return True, ""


_RECENT_DISPATCHED_ALERTS = {}  # order_id -> (timestamp, price)

def _extract_addon_bundle(
    body: dict,
    product: str,
    plan: str = "",
    package_code: str = "",
    excluded_apps=None,
) -> dict:
    """Chuẩn hóa app đi kèm & tính giá (gồm chế độ gộp 2 app -8% / 3 app -12% & đa thời hạn Locket)."""
    empty = {
        "apps": [],
        "plans": {},
        "raw_price": 0,
        "discount_amount": 0,
        "final_price": 0,
        "combo_applied": False,
        "discount_percent": 0,
        "min_apps": 2,
        "has_apps_addon": False,
    }
    if not isinstance(body, dict) or config.is_test_trial_plan(plan, package_code):
        return empty
    try:
        db.apply_custom_prices()
    except Exception:
        pass
    combo_cfg = db.get_addon_combo_config()
    has_explicit_list = "addon_apps" in body or "apps_addon_apps" in body
    raw_plans_map = body.get("addon_plans") if isinstance(body.get("addon_plans"), dict) else {}
    tier_mode = str(body.get("addon_tier_mode") or "").strip().lower()
    use_bundle_tiers = (str(product or "").strip().lower() == "locket") and bool(raw_plans_map or tier_mode == "bundle")

    if has_explicit_list:
        raw_list = body.get("addon_apps") if "addon_apps" in body else body.get("apps_addon_apps")
        if use_bundle_tiers:
            norm_ids, norm_plans, _ = config.resolve_upgrade_addon_selection(
                raw_list,
                addon_plans=raw_plans_map,
                default_plan=str(plan or "6m"),
                excluded_apps=excluded_apps,
                product=product,
                plan=plan,
                package_code=package_code,
            )
            allowed_ids: list[str] = []
            allowed_plans: dict[str, str] = {}
            bundle_map = getattr(config, "LOCKET_BUNDLE_PLANS", {}) or {}
            for aid in norm_ids:
                if aid in bundle_map:
                    pk = norm_plans.get(aid) or str(plan or "6m").strip().lower() or "6m"
                    if db.is_product_enabled(f"locket_bundle_{aid}") and db.is_plan_enabled(f"locket_bundle_{aid}", pk):
                        allowed_ids.append(aid)
                        allowed_plans[aid] = pk
                elif db.is_plan_enabled("apps_addon", aid):
                    allowed_ids.append(aid)
            res = config.calc_addon_bundle_pricing(
                allowed_ids,
                product=product,
                plan=plan,
                package_code=package_code,
                combo_cfg=combo_cfg,
                excluded_apps=excluded_apps,
                addon_plans=allowed_plans,
                default_plan=str(plan or "6m"),
                use_bundle_tiers=True,
                pair_cfg=db.get_locket_pair_bundle_config(),
                apply_combo_discount=False,
            )
            res["has_apps_addon"] = bool(res["apps"])
            return res

        norm = [
            aid for aid in config.normalize_addon_apps(
                raw_list,
                product=product,
                plan=plan,
                package_code=package_code,
                excluded_apps=excluded_apps,
            )
            if db.is_plan_enabled("apps_addon", aid)
        ]
        res = config.calc_addon_bundle_pricing(
            norm,
            product=product,
            plan=plan,
            package_code=package_code,
            combo_cfg=combo_cfg,
            excluded_apps=excluded_apps,
        )
        res["has_apps_addon"] = bool(res["apps"])
        return res
    legacy_flag = bool(product == "locket" and body.get("has_apps_addon", False))
    if legacy_flag:
        norm = config.normalize_addon_apps(
            None,
            product=product,
            legacy_has_addon=True,
            plan=plan,
            package_code=package_code,
            excluded_apps=excluded_apps,
        )
        p_leg = int(getattr(config, "APPS_ADDON_PRICE", 20000) or 20000)
        return {
            **empty,
            "apps": norm,
            "raw_price": p_leg,
            "final_price": p_leg,
            "has_apps_addon": bool(norm),
        }
    return empty


def _is_aio_component_enabled(app_id: str, plan_key: str) -> bool:
    aid = str(app_id or "").strip().lower()
    pk = str(plan_key or "").strip().lower()
    if aid == "locket":
        return db.is_product_enabled("locket") and db.is_plan_enabled("locket", pk)
    if aid == "spotify":
        return db.is_product_enabled("spotify") and db.is_plan_enabled("spotify", pk)
    if aid in ("combo", "locket_spotify"):
        return db.is_product_enabled("locket_spotify") and db.is_plan_enabled("locket_spotify", pk)
    return db.is_product_enabled(f"locket_bundle_{aid}") and db.is_plan_enabled(f"locket_bundle_{aid}", pk)


def _resolve_order_pricing_and_addons(body: dict, product: str, plan: str) -> tuple[dict | None, str]:
    """Tính giá gốc gói (+ chế độ ALL IN ONE / mua riêng Meitu/YouTube/Spotify) và app đi kèm dùng chung cho /api/check_coupon & /api/create_order."""
    try:
        db.apply_custom_prices()
    except Exception:
        pass
    is_aio_req = bool((body or {}).get("all_in_one")) or str(product or "").strip().lower() == "all_in_one"
    eff_product = "locket" if is_aio_req else product
    pv = config.PRODUCTS.get(eff_product)
    if not pv or plan not in pv.get("plans", {}):
        return None, "Gói cước không hợp lệ"
    plnv = pv["plans"][plan]
    pkg_code = str(plnv.get("packageCode") or "")

    if is_aio_req:
        if config.is_test_trial_plan(plan, pkg_code):
            return None, "Gói ALL IN ONE chỉ áp dụng cho thời hạn 6 Tháng, 1 Năm hoặc Vĩnh Viễn."
        raw_aio_apps = (body or {}).get("all_in_one_apps")
        if raw_aio_apps is None:
            raw_aio_apps = (body or {}).get("selected_apps")
        aio_res = config.calc_all_in_one_pricing(
            raw_aio_apps,
            plan=plan,
            combo_cfg=db.get_addon_combo_config(),
            is_enabled_fn=_is_aio_component_enabled,
        )
        if not aio_res.get("ok"):
            return None, str(aio_res.get("error") or "Gói ALL IN ONE không hợp lệ.")
        chosen_apps = list(aio_res["chosen_apps"])
        includes_locket = bool(aio_res["includes_locket"])
        aio_standalone = "" if includes_locket else chosen_apps[0]
        extra_non_locket = [a for a in chosen_apps if a != "locket"]
        apps_with_gift = list(extra_non_locket)
        if "wink" in getattr(config, "APPS_ADDON_MAP", {}) and "wink" not in apps_with_gift:
            apps_with_gift.append("wink")
        all_apps_norm = config.normalize_addon_apps(
            apps_with_gift,
            product="locket",
            plan=plan,
            package_code=pkg_code,
        ) or apps_with_gift
        final_p = int(aio_res["final_price"])
        aio_bundle_meta = {
            "apps": extra_non_locket,
            "raw_price": int(aio_res["raw_price"]),
            "discount_amount": int(aio_res["discount_amount"]),
            "final_price": final_p,
            "combo_applied": int(aio_res["discount_amount"]) > 0,
            "discount_percent": int(aio_res["discount_percent"]),
            "min_apps": 2,
            "has_apps_addon": True,
        }
        return {
            "pv": pv,
            "plnv": plnv,
            "is_all_in_one": True,
            "all_in_one_apps": chosen_apps,
            "standalone_app": aio_standalone,
            "standalone_obj": None,
            "base_price": final_p,
            "addon_bundle": aio_bundle_meta,
            "extra_apps": extra_non_locket,
            "all_apps": all_apps_norm,
            "addon_plans": {},
            "apps_addon_price": 0,
            "has_apps_addon": True,
            "orig_price": final_p,
            "product_display_name": str(aio_res["display_name"]),
            "extra_apps_label": config.format_addon_apps_label(all_apps_norm),
        }, ""

    raw_standalone = str((body or {}).get("standalone_app") or "").strip().lower()

    standalone_app = ""
    standalone_obj = None
    standalone_plan_obj = None
    if raw_standalone and product == "locket" and not config.is_test_trial_plan(plan, pkg_code):
        standalone_app, standalone_obj, standalone_plan_obj = config.resolve_locket_bundle(
            raw_standalone, plan=plan, package_code=pkg_code
        )
        if not standalone_app or not standalone_obj or not standalone_plan_obj:
            return None, "Gói ứng dụng riêng này không hợp lệ."
        if standalone_app == "spotify":
            if not db.is_product_enabled("spotify") or not db.is_plan_enabled("spotify", plan):
                return None, "Gói ứng dụng riêng này hiện đang tạm ngưng phục vụ."
        elif not db.is_plan_enabled(f"locket_bundle_{standalone_app}", plan):
            return None, "Gói ứng dụng riêng này hiện đang tạm ngưng phục vụ."

    if standalone_app and standalone_plan_obj and standalone_obj:
        base_price = int(standalone_plan_obj["price"])
        if base_price <= 0:
            st_lbl = str(standalone_obj.get("name") or standalone_app)
            return None, f"Gói {st_lbl} chỉ được tặng miễn phí khi mua kèm gói chính (Locket / Spotify / Combo). Không hỗ trợ mua riêng 0đ!"
        empty_addon = {
            "apps": [],
            "raw_price": 0,
            "discount_amount": 0,
            "final_price": 0,
            "combo_applied": False,
            "discount_percent": 0,
            "min_apps": 3,
            "has_apps_addon": False,
        }
        all_apps_to_enable = config.normalize_addon_apps(
            [standalone_app],
            product=product,
            plan=plan,
            package_code=pkg_code,
        ) or [standalone_app]
        if "wink" in getattr(config, "APPS_ADDON_MAP", {}) and "wink" not in all_apps_to_enable:
            all_apps_to_enable.append("wink")
        return {
            "pv": pv,
            "plnv": plnv,
            "standalone_app": standalone_app,
            "standalone_obj": standalone_obj,
            "base_price": base_price,
            "addon_bundle": empty_addon,
            "extra_apps": [],
            "all_apps": all_apps_to_enable,
            "addon_plans": {},
            "apps_addon_price": 0,
            "has_apps_addon": True,
            "orig_price": base_price,
            "product_display_name": str(standalone_obj.get("name") or standalone_app),
            "extra_apps_label": "",
        }, ""

    addon_bundle = _extract_addon_bundle(body, product, plan=plan, package_code=pkg_code)
    extra_apps = list(addon_bundle["apps"])
    addon_plans = dict(addon_bundle.get("plans") or {})
    apps_addon_price = int(addon_bundle["final_price"])
    base_price = int(plnv.get("price", 0))
    extra_lbl = (
        config.format_upgrade_addon_label(extra_apps, addon_plans)
        if addon_plans
        else config.format_addon_apps_label(extra_apps)
    )
    all_apps_list = list(extra_apps)
    if (
        product in ("locket", "spotify", "combo", "locket_spotify")
        and "wink" in getattr(config, "APPS_ADDON_MAP", {})
        and "wink" not in all_apps_list
    ):
        all_apps_list.append("wink")
    return {
        "pv": pv,
        "plnv": plnv,
        "standalone_app": "",
        "standalone_obj": None,
        "base_price": base_price,
        "addon_bundle": addon_bundle,
        "extra_apps": extra_apps,
        "all_apps": all_apps_list,
        "addon_plans": addon_plans,
        "apps_addon_price": apps_addon_price,
        "has_apps_addon": bool(addon_bundle["has_apps_addon"]),
        "orig_price": base_price + apps_addon_price,
        "product_display_name": str(pv.get("name") or product),
        "extra_apps_label": extra_lbl,
    }, ""


def _extract_addon_selection(body: dict, product: str, plan: str = "", package_code: str = "") -> tuple[list[str], int, bool]:
    """Chuẩn hóa danh sách app đi kèm & tổng tiền từ payload web (không áp dụng cho gói Test 3 Ngày)."""
    b = _extract_addon_bundle(body, product, plan=plan, package_code=package_code)
    return b["apps"], int(b["final_price"]), bool(b["has_apps_addon"])


def dispatch_admin_order_alert(order_id: str, pv: dict, plnv: dict, display_name: str, identifier: str, price: int, orig_price: int, applied_code: str = "", discount_amount: int = 0, has_apps_addon: bool = False, addon_apps: list | None = None, addon_price: int = 0, product_name_override: str = "", standalone_app: str = ""):
    """Gửi thông báo đơn hàng mới từ Web sang Bot Telegram siêu tốc (< 0.2s, đa kênh dự phòng, chống spam tin nhắn trùng mã đơn)"""
    import time
    now = time.time()
    # Chống spam thông báo trùng: Nếu mã đơn này đã gửi trong vòng 5 phút (300s) với cùng giá tiền -> bỏ qua
    last_alert = _RECENT_DISPATCHED_ALERTS.get(order_id)
    if last_alert:
        last_time, last_price = last_alert
        if (now - last_time < 300) and (last_price == price):
            logger.info(f"Skipping duplicate admin order alert for order {order_id} (already alerted {int(now - last_time)}s ago)")
            return

    _RECENT_DISPATCHED_ALERTS[order_id] = (now, price)

    def _worker():
        from html import escape as _html_esc
        if applied_code and discount_amount > 0:
            price_line = (
                f"• Giá niêm yết: <s>{utils.fmt_price(orig_price)}</s>\n"
                f"• Mã giảm giá: <code>{_html_esc(str(applied_code))}</code> (-{utils.fmt_price(discount_amount)})\n"
                f"• Cần thanh toán: <b>{utils.fmt_price(price)}</b>"
            )
        else:
            price_line = f"• Số tiền: <b>{utils.fmt_price(price)}</b>"

        svc_key = pv.get("service", "locket")
        norm_addons = config.normalize_addon_apps(addon_apps, product=svc_key, legacy_has_addon=bool(has_apps_addon and not addon_apps))
        if standalone_app:
            app_lbl = config.format_addon_apps_label(norm_addons or [standalone_app]) or standalone_app
            addon_line = f"\n• Chế độ DNS: <b>✨ Chỉ bật {_html_esc(app_lbl)} (Tắt Locket Gold)</b>"
        elif norm_addons:
            lbl_str = config.format_addon_apps_label(norm_addons) or "App VIP"
            addon_line = f"\n• Kèm App VIP: <b>✨ {_html_esc(lbl_str)} (+{utils.fmt_price(addon_price or config.calc_addon_apps_price(norm_addons))})</b>"
        elif has_apps_addon:
            addon_line = "\n• Kèm App VIP: <b>✨ Wink + Duolingo + Spotify (+20k)</b>"
        else:
            addon_line = ""
        svc_title = product_name_override or str(pv.get('name', 'Gói VIP'))
        msg_admin = (
            f"🛒 <b>[ĐƠN HÀNG WEB MỚI]</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"• Mã đơn: <code>{utils.format_bank_memo(order_id)}</code>\n"
            f"• Dịch vụ: <b>{_html_esc(svc_title)} - {_html_esc(str(plnv.get('label', '')))}</b>{addon_line}\n"
            f"• Khách: {_html_esc(str(display_name or ''))} (<code>@{_html_esc(str(identifier or ''))}</code>)\n"
            f"{price_line}\n"
            f"• Đang chờ chuyển khoản VietQR..."
        )
        from keyboards import admin_approval_kb
        kb = admin_approval_kb(order_id)
        sent_refs = []

        # 1. Thử gửi qua Telegram Bot loop nếu có
        sent_any = False
        if BOT_INSTANCE and BOT_LOOP and BOT_LOOP.is_running():
            for aid in config.ADMIN_IDS:
                try:
                    fut = asyncio.run_coroutine_threadsafe(
                        BOT_INSTANCE.send_message(
                            chat_id=aid,
                            text=msg_admin,
                            parse_mode="HTML",
                            reply_markup=kb
                        ),
                        BOT_LOOP
                    )
                    sent_msg = fut.result(timeout=4.0)
                    if sent_msg and getattr(sent_msg, "message_id", None):
                        sent_refs.append({"chat_id": aid, "message_id": sent_msg.message_id})
                    sent_any = True
                except Exception as e_bot:
                    logger.warning(f"Bot loop send failed: {e_bot}")

        # 2. Dự phòng: Gửi thẳng qua Telegram HTTP API không bao giờ nghẽn
        if not sent_any:
            try:
                import httpx
                bot_token = getattr(config, "BOT_TOKEN", "")
                if bot_token:
                    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
                    kb_dict = kb.to_dict() if hasattr(kb, "to_dict") else {}
                    with httpx.Client(timeout=4.0) as client:
                        for aid in config.ADMIN_IDS:
                            r = client.post(url, json={
                                "chat_id": aid,
                                "text": msg_admin,
                                "parse_mode": "HTML",
                                "reply_markup": kb_dict
                            })
                            try:
                                mid = r.json().get("result", {}).get("message_id")
                                if mid:
                                    sent_refs.append({"chat_id": aid, "message_id": mid})
                            except Exception:
                                pass
            except Exception as e_http:
                logger.warning(f"Telegram HTTP direct notification failed: {e_http}")

        if sent_refs:
            try:
                db.update_order(order_id, admin_alert_messages=sent_refs)
            except Exception:
                pass

    threading.Thread(target=_worker, daemon=True).start()


def _build_upgrade_catalog_item(item: dict) -> dict:
    """Chuẩn hóa thông tin app nâng cấp kèm bảng giá 6 Tháng / 1 Năm / Vĩnh Viễn (ưu tiên LOCKET_BUNDLE_PLANS)."""
    aid = str(item.get("id") or "").strip().lower()
    raw_plans = config.get_upgrade_app_plans(aid) if hasattr(config, "get_upgrade_app_plans") else {}
    enabled_plans = {
        pk: pl for pk, pl in raw_plans.items()
        if db.is_upgrade_app_plan_enabled(aid, pk)
    }
    if enabled_plans:
        def_pk = "6m" if "6m" in enabled_plans else next(iter(enabled_plans))
        def_plan_obj = enabled_plans[def_pk]
        disp_price = int(def_plan_obj.get("price", 0) or 0)
        orig_price = def_plan_obj.get("original_price")
    else:
        def_pk = ""
        disp_price = int(item.get("price", 0) or 0)
        orig_price = item.get("original_price")
    out = {
        "id": aid,
        "label": item.get("label", aid),
        "short": item.get("short", item.get("label", aid)),
        "icon": item.get("icon", "📱"),
        "price": disp_price,
        "plans": enabled_plans,
        "default_plan": def_pk,
    }
    if orig_price and int(orig_price) > disp_price:
        out["original_price"] = int(orig_price)
    return out


class WebAppHandler(BaseHTTPRequestHandler):
    server_version = "ProtectedServer/2.0"
    sys_version = ""

    def _get_client_ip(self) -> str:
        forwarded = self.headers.get("X-Forwarded-For")
        if forwarded:
            return forwarded.split(",")[0].strip()
        cf_ip = self.headers.get("CF-Connecting-IP")
        if cf_ip:
            return cf_ip.strip()
        return self.client_address[0] if self.client_address else "127.0.0.1"

    def _is_admin_route(self) -> bool:
        try:
            req_path = urlparse(getattr(self, "path", "") or "").path or ""
        except Exception:
            req_path = ""
        return req_path == "/api/admin" or req_path.startswith("/api/admin/")

    def _resolve_allowed_admin_origin(self) -> str:
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return ""
        try:
            p = urlparse(origin)
        except Exception:
            return ""
        if p.scheme not in ("http", "https") or not p.netloc:
            return ""
        host_only = p.hostname.lower() if p.hostname else ""
        netloc_l = p.netloc.lower()

        req_host = (self.headers.get("Host") or "").strip().lower()
        if req_host and netloc_l == req_host:
            return origin

        base_web = str(getattr(config, "WEBSITE_URL", "") or "").strip()
        if base_web:
            try:
                web_p = urlparse(base_web)
                web_host = (web_p.hostname or "").lower()
                if web_host and (host_only == web_host or host_only == f"www.{web_host}" or f"www.{host_only}" == web_host):
                    return origin
            except Exception:
                pass

        extra = str(os.getenv("ALLOWED_ADMIN_ORIGINS", "") or "").strip()
        if extra:
            for item in extra.split(","):
                it = item.strip().rstrip("/")
                if it and origin.rstrip("/").lower() == it.lower():
                    return origin

        if host_only in ("localhost", "127.0.0.1") or host_only.endswith(".onrender.com"):
            return origin
        return ""

    def _send_cors_headers(self, frame_options: str = "DENY"):
        if self._is_admin_route():
            allowed_origin = self._resolve_allowed_admin_origin()
            if allowed_origin:
                self.send_header("Access-Control-Allow-Origin", allowed_origin)
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Credentials", "true")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS, HEAD")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-Requested-With, X-CSRF-Token")
        else:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS, HEAD")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-Requested-With, X-CSRF-Token, X-Locket-User")
        self.send_header("X-Content-Type-Options", "nosniff")
        if frame_options:
            self.send_header("X-Frame-Options", frame_options)
        self.send_header("X-XSS-Protection", "1; mode=block")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        self.send_header("Permissions-Policy", "geolocation=(), camera=(), microphone=(), payment=()")

    def _extract_admin_pin(self, params: dict | None = None, body: dict | None = None, explicit_pin: str = "") -> str:
        # Không cho phép truyền PIN qua query string, body JSON hoặc header cho API quản trị (trừ /api/admin/login)
        return ""

    def _is_valid_admin_pin(self, pin: str) -> bool:
        expected = _get_admin_pin()
        if not expected or not pin:
            return False
        return hmac.compare_digest(pin.encode("utf-8"), expected.encode("utf-8"))

    def _has_valid_admin_session(self) -> bool:
        """Kiểm tra request có Bearer Admin Session Token hợp lệ (dùng để miễn rate limit gắt cho Admin)."""
        auth_hdr = (self.headers.get("Authorization") or "").strip()
        if not auth_hdr.lower().startswith("bearer "):
            return False
        tok = auth_hdr[7:].strip()
        if not tok:
            return False
        try:
            ok_tok, actor, _ = adm_sec.verify_session_token(tok)
            return bool(ok_tok and actor)
        except Exception:
            return False

    def _authenticate_admin_request(
        self,
        params: dict | None = None,
        body: dict | None = None,
        explicit_pin: str = "",
        silent: bool = False,
    ) -> dict | None:
        client_ip = self._get_client_ip()
        allowed, reason = check_admin_pin_bruteforce(client_ip)
        if not allowed:
            if not silent:
                self._send_json(429, {"ok": False, "error": reason})
            return None

        auth_hdr = (self.headers.get("Authorization") or "").strip()
        if auth_hdr.lower().startswith("bearer "):
            tok = auth_hdr[7:].strip()
            ok_tok, actor, err_tok = adm_sec.verify_session_token(tok)
            if ok_tok and actor:
                actor["auth_type"] = "session"
                self._current_admin_actor = actor
                return actor
            if not silent:
                self._send_json(401, {"ok": False, "error": err_tok or "Phiên đăng nhập hết hạn hoặc đã bị thu hồi."})
            return None

        if not silent:
            self._send_json(401, {"ok": False, "error": "Yêu cầu xác thực Bearer Session Token hợp lệ."})
        return None

    def _require_permission(
        self,
        module: str,
        params: dict | None = None,
        body: dict | None = None,
        explicit_pin: str = "",
        require_csrf: bool = False,
    ) -> dict | None:
        actor = self._authenticate_admin_request(params=params, body=body, explicit_pin=explicit_pin)
        if not actor:
            return None
        if require_csrf:
            csrf_hdr = (self.headers.get("X-CSRF-Token") or "").strip()
            expected_csrf = str(actor.get("csrf") or "")
            if not expected_csrf or not csrf_hdr or not hmac.compare_digest(csrf_hdr.encode("utf-8"), expected_csrf.encode("utf-8")):
                adm_sec.record_audit_log(
                    actor=actor["username"], role=actor["role"], action="csrf_rejected",
                    module=module, result="denied", ip=self._get_client_ip(),
                )
                self._send_json(403, {"ok": False, "error": "Thiếu hoặc sai X-CSRF-Token bảo mật. Vui lòng tải lại trang."})
                return None
        if module and not adm_sec.has_permission(actor, module):
            adm_sec.record_audit_log(
                actor=actor["username"], role=actor["role"], action="permission_denied",
                module=module, result="denied", ip=self._get_client_ip(),
            )
            self._send_json(403, {"ok": False, "error": f"Tài khoản ({actor['role']}) không có quyền truy cập chức năng '{module}'."})
            return None
        return actor

    def _require_admin(self, params: dict | None = None, body: dict | None = None, explicit_pin: str = "", module: str = "") -> bool:
        return bool(self._require_permission(module, params=params, body=body, explicit_pin=explicit_pin))

    def _audit_admin(self, action: str, module: str = "", target: str = "", details=None, result: str = "ok") -> None:
        actor = getattr(self, "_current_admin_actor", None) or {"username": "superadmin", "role": "SUPER_ADMIN"}
        adm_sec.record_audit_log(
            actor=actor.get("username", "superadmin"),
            role=actor.get("role", "SUPER_ADMIN"),
            action=action,
            module=module,
            target=target,
            details=details,
            result=result,
            ip=self._get_client_ip(),
        )

    def _require_vip_or_admin(self, params: dict | None = None) -> bool:
        auth_hdr = (self.headers.get("Authorization") or "").strip()
        if auth_hdr.lower().startswith("bearer "):
            return self._require_admin(params=params)
        ident = ""
        if isinstance(params, dict):
            ident = str(
                params.get("identifier", [""])[0]
                or params.get("username", [""])[0]
                or params.get("uid", [""])[0]
                or ""
            ).strip()
        if not ident:
            ident = (self.headers.get("X-Locket-User") or "").strip()
        if not ident:
            self._send_json(403, {"ok": False, "error": "Vui lòng kết nối tài khoản Locket Gold VIP để sử dụng tính năng này."})
            return False
        is_vip, info = self._verify_customer_locket_vip(ident)
        if not is_vip:
            self._send_json(403, {"ok": False, "error": info.get("error") or "Tài khoản chưa kích hoạt Locket Gold VIP tại cửa hàng."})
            return False
        return True

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def _write_body(self, payload: bytes) -> None:
        if getattr(self, "command", "GET") != "HEAD" and payload:
            self.wfile.write(payload)

    def _matches_if_none_match(self, etag: str) -> bool:
        inm = str(self.headers.get("If-None-Match") or "").strip()
        if not inm or not etag:
            return False
        if inm == "*":
            return True
        norm_target = etag.removeprefix("W/").strip().strip('"')
        for part in inm.split(","):
            tok = part.strip().removeprefix("W/").strip().strip('"')
            if tok == "*" or (tok and tok == norm_target):
                return True
        return False

    def _send_not_modified(self, etag: str, cache_control: str, *, vary_encoding: bool = False) -> None:
        self.send_response(304)
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", cache_control)
        if vary_encoding:
            self.send_header("Vary", "Accept-Encoding")
        self._send_cors_headers()
        self.end_headers()

    def _send_json(self, status_code: int, data: dict, *, cache_control: str | None = None, support_etag: bool = False):
        raw_body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        etag = ""
        if support_etag and status_code == 200:
            etag = f'"j-{hashlib.sha256(raw_body).hexdigest()[:16]}"'
            if self._matches_if_none_match(etag):
                self._send_not_modified(etag, cache_control or "public, max-age=30, must-revalidate", vary_encoding=True)
                return
        body, is_gzip = _maybe_gzip_bytes(raw_body, self.headers.get("Accept-Encoding"))
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if is_gzip:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        if cache_control and status_code == 200:
            if etag:
                self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache_control)
        else:
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
            self.send_header("Pragma", "no-cache")
            self.send_header("Expires", "0")
        self._send_cors_headers()
        self.end_headers()
        self._write_body(body)

    def _read_json_body(self) -> dict:
        try:
            content_length = int(self.headers.get("Content-Length", 0))
            if content_length <= 0:
                return {}
            if content_length > 28 * 1024 * 1024:
                return {}
            raw_data = self.rfile.read(content_length).decode("utf-8")
            return json.loads(raw_data)
        except Exception as e:
            logger.warning(f"Failed to parse JSON body: {e}")
            return {}

    def _read_multipart_form(self) -> tuple[dict, bytes, str]:
        """Đọc multipart/form-data an toàn (tối đa 22MB cho file 3D LUT .cube 20MB)."""
        ctype = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in ctype.lower():
            return {}, b"", ""
        try:
            content_length = int(self.headers.get("Content-Length", 0))
        except (ValueError, TypeError):
            content_length = 0
        if content_length <= 0 or content_length > 22 * 1024 * 1024:
            raise ValueError("Kích thước dữ liệu tải lên không hợp lệ (tối đa 20MB).")
        raw_body = self.rfile.read(content_length)

        from email.parser import BytesParser
        from email.policy import default as email_policy
        header_bytes = f"Content-Type: {ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1")
        msg = BytesParser(policy=email_policy).parsebytes(header_bytes + raw_body)

        fields = {}
        file_bytes = b""
        filename = ""
        if msg.is_multipart():
            for part in msg.iter_parts():
                name = part.get_param("name", header="Content-Disposition")
                fname = part.get_filename()
                payload = part.get_payload(decode=True) or b""
                if fname:
                    if len(payload) <= 20 * 1024 * 1024:
                        file_bytes = payload
                        filename = os.path.basename(fname)
                    else:
                        raise ValueError("Dung lượng file vượt quá giới hạn 20MB.")
                elif name:
                    fields[name] = payload.decode("utf-8", errors="replace").strip()
        return fields, file_bytes, filename

    def _verify_customer_locket_vip(self, raw_identifier: str) -> tuple[bool, dict]:
        """Kiểm tra tài khoản Locket có đang active VIP trên locket.2707226.xyz hoặc có đơn hoàn tất tại shop."""
        cleaned = utils.clean_input(raw_identifier)
        if not cleaned or len(cleaned) < 2 or " " in cleaned:
            return False, {"error": "Username hoặc UID Locket không hợp lệ!"}

        uid = ""
        username = cleaned
        avatar = ""
        package_name = ""
        expires_at = None
        is_active = False

        try:
            res = api.check_uid_details(cleaned, "locket")
            dt = res.get("data", {}) if isinstance(res, dict) and isinstance(res.get("data"), dict) else (res if isinstance(res, dict) else {})
            if dt:
                uid = str(dt.get("uid") or dt.get("id") or "").strip()
                username = str(dt.get("username") or cleaned).strip()
                avatar = dt.get("avatarUrl") or dt.get("avatar") or ""
                pkg = dt.get("package") or {}
                if isinstance(pkg, dict):
                    package_name = pkg.get("name") or pkg.get("code") or ""
                expires_at = dt.get("expiresAt")
                if (dt.get("active") is True or dt.get("status") == "ACTIVE") and (dt.get("isMine") is True):
                    is_active = True
        except Exception:
            pass

        if not uid:
            try:
                r_res = api.locket_resolve(cleaned)
                r_dt = r_res.get("data", {}) if isinstance(r_res, dict) and isinstance(r_res.get("data"), dict) else (r_res if isinstance(r_res, dict) else {})
                uid = str(r_dt.get("uid") or r_dt.get("id") or "").strip()
                username = str(r_dt.get("username") or username).strip()
                avatar = avatar or r_dt.get("avatar") or r_dt.get("avatarUrl") or ""
            except Exception:
                pass

        has_paid_order = False
        cleaned_l = cleaned.lower().lstrip("@")
        uid_l = uid.lower()
        uname_l = username.lower().lstrip("@")
        for od in db.get_orders().values():
            if od.get("status") == "done" and od.get("product") in ("locket", "combo", "locket_spotify", "locket_ai") and not od.get("standalone_app"):
                cand = [
                    str(od.get("identifier", "")).lower().lstrip("@"),
                    str(od.get("uid", "")).lower(),
                    str(od.get("display_name", "")).lower().lstrip("@"),
                    str(od.get("account_target", "")).lower().lstrip("@"),
                    str(od.get("locket_username", "")).lower().lstrip("@"),
                ]
                if cleaned_l in cand or (uid_l and uid_l in cand) or (uname_l and uname_l in cand):
                    has_paid_order = True
                    if not package_name:
                        package_name = od.get("plan_label") or od.get("plan") or "Locket Gold VIP"
                    break

        is_vip = bool(is_active or has_paid_order)
        if not uid and not is_vip:
            return False, {"error": f"Không tìm thấy tài khoản Locket '@{cleaned}' trên hệ thống!"}

        return is_vip, {
            "uid": uid or cleaned,
            "username": username,
            "avatar": avatar or "logo.png",
            "is_vip": is_vip,
            "active_on_server": is_active,
            "has_shop_order": has_paid_order,
            "package_name": (package_name or "Locket Gold VIP") if is_vip else "Chưa mua gói VIP tại cửa hàng",
            "expires_at": expires_at,
        }

    def _ensure_order_dns_v2(self, order: dict, force_refresh: bool = False) -> tuple[str, str, str]:
        """Lấy (official_dns_url, dns_v2_token, uid_for_profile) theo chuẩn DNS V2, tự tra cứu /api/uid/list khi thiếu hoặc cần làm mới."""
        prod_k = str(order.get("product") or "locket").lower()
        svc_chk = "spotify" if (prod_k == "spotify" and not order.get("standalone_app")) else "locket"
        uid_for_profile = str(
            order.get("spotify_uid") if svc_chk == "spotify"
            else (order.get("locket_uid") or order.get("upstream_uid") or order.get("uid") or order.get("locket_username") or order.get("account_target") or order.get("display_name") or "")
        ).strip().lstrip("@")
        if " | " in uid_for_profile:
            uid_for_profile = str(order.get("locket_uid") or order.get("locket_username") or order.get("account_target") or "").strip().lstrip("@")

        tok = str(order.get("dns_v2_token") or "").strip()
        raw_dns = str(order.get("dns_link") or "").strip()
        if not tok and "/combo-profile/" in raw_dns:
            m_tok = re.search(r"/combo-profile/([A-Za-z0-9_-]+)", raw_dns)
            if m_tok:
                tok = m_tok.group(1).strip()

        if (not tok or force_refresh) and (uid_for_profile or order.get("locket_username") or order.get("account_target")):
            try:
                lookup_q = str(order.get("locket_username") or order.get("account_target") or order.get("display_name") or uid_for_profile).strip().lstrip("@")
                looked = api.lookup_dns_v2_for_customer(lookup_q or uid_for_profile, svc_chk, force_refresh=force_refresh)
                if not looked and uid_for_profile and uid_for_profile != lookup_q:
                    looked = api.lookup_dns_v2_for_customer(uid_for_profile, svc_chk, force_refresh=force_refresh)
                if looked:
                    if looked.get("uid"):
                        uid_for_profile = str(looked["uid"]).strip()
                    if looked.get("dns_v2_token"):
                        tok = str(looked["dns_v2_token"]).strip()
                    if looked.get("dns_v2_profile_url"):
                        raw_dns = str(looked["dns_v2_profile_url"]).strip()
                    oid = str(order.get("order_id") or "").strip()
                    if oid and db.get_order(oid):
                        upd = {}
                        if uid_for_profile and svc_chk == "locket":
                            upd["locket_uid"] = uid_for_profile
                        if tok:
                            upd["dns_v2_token"] = tok
                        if raw_dns and "/combo-profile/" in raw_dns:
                            upd["dns_link"] = raw_dns
                        if upd:
                            db.update_order(oid, **upd)
                elif svc_chk == "locket" and lookup_q:
                    r_res = api.locket_resolve(lookup_q)
                    r_dt = r_res.get("data") if isinstance(r_res, dict) and isinstance(r_res.get("data"), dict) else (r_res if isinstance(r_res, dict) else {})
                    r_uid = str((r_dt or {}).get("uid") or (r_dt or {}).get("id") or "").strip()
                    if r_uid:
                        uid_for_profile = r_uid
            except Exception:
                pass

        official_url = api.build_dns_v2_url(tok, raw_dns if "/combo-profile/" in raw_dns else "", fallback_url=raw_dns)
        return official_url, tok, uid_for_profile

    def _build_lookup_addon_meta(
        self,
        prod_k: str,
        plan_val: str,
        is_done: bool,
        ident_cands: list[str],
        uid_str: str = "",
        od_addons: list[str] | None = None,
        apps_enabled: list[str] | None = None,
        legacy_has_addon: bool = False,
        dns_v2_token: str = "",
        extra_test_hint: str = "",
        fetch_upstream_apps: bool = False,
    ) -> tuple[list[dict], bool, str]:
        """Tính badges app đã bật, cờ cho phép mua thêm Wink/Meitu/YouTube & target dùng chung cho /api/lookup."""
        addon_list = list(od_addons or [])
        prior_set: set[str] = set()
        if is_done and prod_k in ("locket", "combo", "locket_spotify"):
            try:
                from order_service import _customer_prior_app_privileges
                prior_set = _customer_prior_app_privileges(ident_cands, uid_str)
            except Exception:
                prior_set = set()
            if fetch_upstream_apps and (uid_str or dns_v2_token):
                try:
                    up_state = api.get_uid_apps(uid_string=uid_str, token=dns_v2_token)
                    for a_it in (up_state.get("apps") or []):
                        if isinstance(a_it, dict) and a_it.get("enabled"):
                            aid_k = str(a_it.get("appId") or "").strip().lower()
                            if aid_k:
                                prior_set.add(aid_k)
                except Exception:
                    pass
        if legacy_has_addon and not addon_list:
            for aid_l in getattr(config, "APPS_ADDON_IDS", ()):
                prior_set.add(aid_l)

        enabled_set = prior_set | set(addon_list) | {str(x or "").strip().lower() for x in (apps_enabled or [])}
        enabled_badges = [
            {
                "id": it["id"],
                "label": it["label"],
                "short": it.get("short", it["label"]),
                "icon": it.get("icon", "📱"),
            }
            for it in getattr(config, "APPS_ADDON_CATALOG", ())
            if it["id"] in enabled_set
        ]
        enabled_ids = {b["id"] for b in enabled_badges}
        upgradeable_cnt = sum(
            1 for it in getattr(config, "APPS_ADDON_CATALOG", ())
            if db.is_upgrade_app_enabled(it["id"])
            and it["id"] not in enabled_ids
            and not (prod_k in ("combo", "locket_spotify") and it["id"] == "spotify")
        )
        hint_up = f"{plan_val} {extra_test_hint}".strip().upper()
        is_trial = config.is_test_trial_plan(plan_val, hint_up) or ("3 NGÀY" in hint_up) or ("3DAY" in hint_up)
        can_up = bool(
            is_done
            and prod_k in ("locket", "combo", "locket_spotify")
            and not is_trial
            and db.is_feature_enabled("apps_upgrade")
            and upgradeable_cnt > 0
        )
        target_clean = next((str(x or "").strip().lstrip("@") for x in ident_cands if str(x or "").strip()), "") or uid_str.lstrip("@")
        return enabled_badges, can_up, target_clean

    def _upsert_ctv_lookup_order(
        self,
        ret_oid: str,
        product: str,
        plan_name: str,
        ret_user: str,
        ret_uid: str,
        created_at: str | None,
        expires_at: str | None,
        avatar: str | None,
        dns_v2_token: str = "",
        dns_v2_url: str = "",
    ) -> dict:
        """Đồng bộ đơn CTV vào DB nội bộ khi tra cứu và trả về bản ghi hiển thị."""
        from order_service import _infer_plan_key_from_pkg, _resolve_synced_plan_pricing
        created_str = created_at or datetime.now().isoformat()
        dns_str = api.build_dns_v2_url(dns_v2_token, dns_v2_url)
        inferred_plan = _infer_plan_key_from_pkg("", plan_name)
        est_price, est_coin = _resolve_synced_plan_pricing(product, inferred_plan)
        existing_od = db.get_order(ret_oid)
        resolved_av_raw = str(avatar or "").strip()
        if not _is_valid_customer_avatar(resolved_av_raw):
            existing_av = str((existing_od or {}).get("avatar") or "").strip()
            if _is_valid_customer_avatar(existing_av):
                resolved_av_raw = existing_av
            else:
                _, resolved_av_raw = _resolve_customer_avatar_url(
                    uid=ret_uid,
                    username=ret_user,
                    service=product,
                    allow_live_resolve=True,
                )

        fields_ctv = {
            "user_id": 0,
            "username": ret_user,
            "display_name": ret_user,
            "account_target": ret_user,
            "uid": ret_uid,
            "product": product,
            "plan": inferred_plan or plan_name,
            "plan_label": plan_name,
            "status": "done",
            "created_at": created_str,
            "done_at": created_str,
            "expires_at": expires_at,
            "dns_link": dns_str,
            "dns_v2_token": str(dns_v2_token or "").strip(),
            "source": "web_chu",
        }
        if _is_valid_customer_avatar(resolved_av_raw):
            fields_ctv["avatar"] = resolved_av_raw
        if not existing_od or int(existing_od.get("price") or 0) <= 0:
            if est_price > 0:
                fields_ctv["price"] = est_price
                fields_ctv["price_estimated"] = True
        if (not existing_od or existing_od.get("ctv_cost_coin") is None) and est_coin is not None:
            fields_ctv["ctv_cost_coin"] = est_coin
        if not db.update_order(ret_oid, **fields_ctv):
            fields_ctv.setdefault("price", est_price)
            db.create_order(order_id=ret_oid, **fields_ctv)

        tok_clean = str(dns_v2_token or "").strip()
        enabled_badges, can_up, upgrade_target = self._build_lookup_addon_meta(
            prod_k=str(product or "locket").lower(),
            plan_val=inferred_plan or str(plan_name or ""),
            is_done=True,
            ident_cands=[ret_user, ret_uid],
            uid_str=str(ret_uid or ""),
            dns_v2_token=tok_clean,
            extra_test_hint=str(plan_name or ""),
            fetch_upstream_apps=True,
        )
        masked_avatar = _proxy_media_url(resolved_av_raw) if _is_valid_customer_avatar(resolved_av_raw) else ""
        return {
            "order_id": ret_oid,
            "product": product,
            "plan": plan_name,
            "price": 0,
            "status": "done",
            "uid": ret_uid,
            "display_name": ret_user,
            "avatar": masked_avatar,
            "expires_at": expires_at,
            "created_at": created_str,
            "dns_v2_token": tok_clean,
            "dns_v2_url": dns_str if "/combo-profile/" in dns_str else None,
            "download_url": f"/api/download_profile?order_id={ret_oid}&mode=file",
            "direct_safari_url": f"/api/download_profile?order_id={ret_oid}",
            "apps_addon_apps": [b["id"] for b in enabled_badges],
            "apps_addon_badges": enabled_badges,
            "can_upgrade_apps": can_up,
            "upgrade_target": upgrade_target or str(ret_user or "").lstrip("@"),
        }

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        raw_path = urllib.parse.unquote(path)
        params = parse_qs(parsed.query)
        client_ip = self._get_client_ip()

        # 0. Chặn Path Traversal và các ký tự nguy hiểm
        if ".." in raw_path or "%2e" in self.path.lower() or "\\." in raw_path:
            self._send_json(403, {"ok": False, "error": "Access denied"})
            return

        # 0.1 Chặn tuyệt đối truy cập các file nhạy cảm (.py, .json, .env, .bat, .sh, .git, v.v.)
        lower_raw = raw_path.lower()
        forbidden_exts = (".py", ".json", ".env", ".bat", ".sh", ".git", ".yaml", ".yml", ".md", ".lock")
        if any(lower_raw.endswith(ext) or (ext + "/") in lower_raw for ext in forbidden_exts):
            self._send_json(403, {"ok": False, "error": "Access denied"})
            return

        # Kiểm tra Rate Limit (tách giới hạn rộng cho proxy ảnh/asset và ping)
        static_exts_check = (
            ".png", ".jpg", ".jpeg", ".ico", ".svg", ".webp", ".mp4",
            ".js", ".css", ".woff", ".woff2", ".ttf", ".webmanifest", ".mobileconfig"
        )
        if path in ("/api/media", "/api/donate_qr", "/api/default_symbol"):
            allowed, reason = check_ip_rate_limit(f"media:{client_ip}", max_requests=600, window_secs=60)
            if not allowed:
                self._send_json(429, {"ok": False, "error": reason})
                return
        elif path in ("/admin", "/admin.html"):
            allowed, reason = check_ip_rate_limit(f"admin_ui:{client_ip}", max_requests=180, window_secs=60)
            if not allowed:
                self._send_json(429, {"ok": False, "error": reason})
                return
        elif path.startswith("/api/admin/") and self._has_valid_admin_session():
            allowed, reason = check_ip_rate_limit(f"admin_api:{client_ip}", max_requests=600, window_secs=60)
            if not allowed:
                self._send_json(429, {"ok": False, "error": reason})
                return
        elif not path.startswith(("/health", "/ping")) and not lower_raw.endswith(static_exts_check):
            try:
                rl_get = int(db.get_system_settings().get("rate_limit_get_per_min", 60) or 60)
            except Exception:
                rl_get = 60
            allowed, reason = check_ip_rate_limit(client_ip, max_requests=rl_get, window_secs=60)
            if not allowed:
                self._send_json(429, {"ok": False, "error": reason})
                return

        # 0.2 Proxy ảnh/SVG/QR same-origin để ẩn 100% domain nguồn khỏi DevTools Sources
        if path == "/api/media":
            token = params.get("m", [""])[0].strip()
            target_url = _decode_media_token(token)
            if not target_url:
                self._send_json(403, {"ok": False, "error": "Invalid or expired media token"})
                return
            now = time.time()
            with _MEDIA_CACHE_LOCK:
                cached = _MEDIA_CACHE.get(target_url)
                if cached and (now - cached[0]) < 86400:
                    c_type, c_bytes = cached[1], cached[2]
                    etag_m = f'"med-{hashlib.sha256(c_bytes).hexdigest()[:16]}"'
                    if self._matches_if_none_match(etag_m):
                        self._send_not_modified(etag_m, "public, max-age=86400")
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", c_type)
                    self.send_header("Content-Length", str(len(c_bytes)))
                    self.send_header("ETag", etag_m)
                    self.send_header("Cache-Control", "public, max-age=86400")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    if "svg" in c_type.lower():
                        self.send_header("Content-Security-Policy", "sandbox")
                    self._send_cors_headers()
                    self.end_headers()
                    self._write_body(c_bytes)
                    return

            if not _is_safe_public_url(target_url):
                self._send_json(403, {"ok": False, "error": "Disallowed media target"})
                return
            try:
                req = urllib.request.Request(target_url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    c_type = (resp.headers.get("Content-Type") or "image/png").split(";")[0].strip().lower()
                    data = resp.read(4 * 1024 * 1024 + 1)
                if len(data) > 4 * 1024 * 1024:
                    self._send_json(413, {"ok": False, "error": "Media too large"})
                    return
                if not c_type.startswith("image/") and c_type not in ("application/octet-stream",):
                    self._send_json(403, {"ok": False, "error": "Unsupported media type"})
                    return
                if c_type == "application/octet-stream":
                    c_type = "image/svg+xml" if target_url.lower().endswith(".svg") else "image/png"
                if "svg" in c_type:
                    c_type = "image/svg+xml; charset=utf-8"
                with _MEDIA_CACHE_LOCK:
                    if len(_MEDIA_CACHE) >= 300:
                        _MEDIA_CACHE.pop(next(iter(_MEDIA_CACHE)))
                    _MEDIA_CACHE[target_url] = (now, c_type, data)
                etag_m = f'"med-{hashlib.sha256(data).hexdigest()[:16]}"'
                self.send_response(200)
                self.send_header("Content-Type", c_type)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("ETag", etag_m)
                self.send_header("Cache-Control", "public, max-age=86400")
                self.send_header("X-Content-Type-Options", "nosniff")
                if "svg" in c_type.lower():
                    self.send_header("Content-Security-Policy", "sandbox")
                self._send_cors_headers()
                self.end_headers()
                self._write_body(data)
            except urllib.error.HTTPError as e_http:
                low_url = target_url.lower()
                if e_http.code in (403, 404) and (
                    "locketcamera.com" in low_url or "firebasestorage.googleapis.com" in low_url
                ) and "profile_pic" in low_url:
                    svg_fb = (
                        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">'
                        '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
                        '<stop offset="0%" stop-color="#FDE047"/><stop offset="100%" stop-color="#F59E0B"/>'
                        '</linearGradient></defs>'
                        '<rect width="128" height="128" rx="64" fill="url(#g)"/>'
                        '<circle cx="64" cy="48" r="22" fill="#FFFBEB"/>'
                        '<path d="M24 108c4-22 20-34 40-34s36 12 40 34" fill="#FFFBEB"/>'
                        '</svg>'
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
                    self.send_header("Content-Length", str(len(svg_fb)))
                    self.send_header("Cache-Control", "public, max-age=300")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Content-Security-Policy", "sandbox")
                    self._send_cors_headers()
                    self.end_headers()
                    self._write_body(svg_fb)
                    return
                self._send_json(502, {"ok": False, "error": f"Media unavailable: {e_http}"})
            except Exception as e_media:
                self._send_json(502, {"ok": False, "error": f"Media unavailable: {e_media}"})
            return

        if path == "/api/vietqr":
            try:
                amount_v = max(0, int(float(params.get("amount", ["0"])[0] or 0)))
            except (TypeError, ValueError):
                amount_v = 0
            memo_v = utils.sanitize_vietqr_memo(params.get("des", [""])[0] or "", max_len=50)
            etag_vqr = f'"vqr-{hashlib.sha256(f"{amount_v}:{memo_v}".encode("utf-8")).hexdigest()[:16]}"'
            if self._matches_if_none_match(etag_vqr):
                self._send_not_modified(etag_vqr, "public, max-age=3600")
                return
            try:
                png_bytes = utils.generate_vietqr_png(amount_v, memo_v).getvalue()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_bytes)))
                self.send_header("ETag", etag_vqr)
                self.send_header("Cache-Control", "public, max-age=3600")
                self.send_header("X-Content-Type-Options", "nosniff")
                self._send_cors_headers()
                self.end_headers()
                self._write_body(png_bytes)
            except Exception as e_qr:
                self._send_json(500, {"ok": False, "error": f"VietQR error: {e_qr}"})
            return

        if path == "/api/donate_qr":
            etag_dn = '"donate-qr-v1"'
            if self._matches_if_none_match(etag_dn):
                self._send_not_modified(etag_dn, "public, max-age=86400")
                return
            try:
                png_bytes = utils.generate_vietqr_png(0, "UNG HO SHOP").getvalue()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_bytes)))
                self.send_header("ETag", etag_dn)
                self.send_header("Cache-Control", "public, max-age=86400")
                self.send_header("X-Content-Type-Options", "nosniff")
                self._send_cors_headers()
                self.end_headers()
                self._write_body(png_bytes)
            except Exception as e_dn:
                self._send_json(500, {"ok": False, "error": f"Donate QR error: {e_dn}"})
            return

        if path == "/api/default_symbol":
            sym_name = params.get("name", ["wind"])[0].strip() or "wind"
            if not re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", sym_name):
                self._send_json(400, {"ok": False, "error": "Invalid symbol name"})
                return
            upstream_base = getattr(config, "API_BASE_URL", "https://locket.2707226.xyz").rstrip("/")
            target_url = f"{upstream_base}/assets/sf-symbols/{sym_name}.svg"
            now = time.time()
            with _MEDIA_CACHE_LOCK:
                cached = _MEDIA_CACHE.get(target_url)
                if cached and (now - cached[0]) < 86400:
                    c_type, c_bytes = cached[1], cached[2]
                    etag_sym = f'"sym-{hashlib.sha256(c_bytes).hexdigest()[:16]}"'
                    if self._matches_if_none_match(etag_sym):
                        self._send_not_modified(etag_sym, "public, max-age=86400")
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", c_type)
                    self.send_header("Content-Length", str(len(c_bytes)))
                    self.send_header("ETag", etag_sym)
                    self.send_header("Cache-Control", "public, max-age=86400")
                    self.send_header("Content-Security-Policy", "sandbox")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self._send_cors_headers()
                    self.end_headers()
                    self._write_body(c_bytes)
                    return
            try:
                req = urllib.request.Request(target_url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=8) as resp:
                    data = resp.read(512 * 1024)
                c_type = "image/svg+xml; charset=utf-8"
                with _MEDIA_CACHE_LOCK:
                    _MEDIA_CACHE[target_url] = (now, c_type, data)
                etag_sym = f'"sym-{hashlib.sha256(data).hexdigest()[:16]}"'
                self.send_response(200)
                self.send_header("Content-Type", c_type)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("ETag", etag_sym)
                self.send_header("Cache-Control", "public, max-age=86400")
                self.send_header("Content-Security-Policy", "sandbox")
                self.send_header("X-Content-Type-Options", "nosniff")
                self._send_cors_headers()
                self.end_headers()
                self._write_body(data)
            except Exception:
                self._send_json(404, {"ok": False, "error": "Symbol unavailable"})
            return

        # 1. Health check & Render keep-alive
        if path in ("/health", "/ping"):
            hb = b"Bot Locket Gold + Spotify is running 24/7!"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(hb)))
            self.send_header("Cache-Control", "no-store")
            self._send_cors_headers()
            self.end_headers()
            self._write_body(hb)
            return

        # 1.1 Phục vụ /Free.mobileconfig khi Admin bật gói Free; trả 410 Gone khi tạm đóng
        if raw_path in ("/Free.mobileconfig", "/LocketNgon.mobileconfig"):
            if not db.is_free_tier_enabled():
                self._send_json(410, {
                    "ok": False,
                    "error": "Gói Locket Gold Free đã tạm ngưng phát hành. Vui lòng chọn gói VIP từ 5.000đ!"
                })
                return
            cfg_name = "Free.mobileconfig"
            cfg_path = os.path.join(os.path.dirname(__file__), cfg_name)
            if os.path.exists(cfg_path) and os.path.isfile(cfg_path):
                with open(cfg_path, "rb") as f:
                    cfg_data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "application/x-apple-aspen-config")
                self.send_header("Content-Disposition", f'attachment; filename="{cfg_name}"')
                self.send_header("Content-Length", str(len(cfg_data)))
                self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
                self._send_cors_headers()
                self.end_headers()
                self._write_body(cfg_data)
            else:
                self._send_json(404, {"ok": False, "error": f"{cfg_name} not found"})
            return

        # 1.15 Phục vụ robots.txt & sitemap.xml chuẩn SEO
        if raw_path in ("/robots.txt", "/sitemap.xml"):
            seo_file = "robots.txt" if raw_path == "/robots.txt" else "sitemap.xml"
            seo_path = os.path.join(os.path.dirname(__file__), seo_file)
            if os.path.exists(seo_path) and os.path.isfile(seo_path):
                etag_seo, plain_seo, gz_seo = _get_cached_static_page(seo_path)
                if self._matches_if_none_match(etag_seo):
                    self._send_not_modified(etag_seo, "public, max-age=86400", vary_encoding=True)
                    return
                use_gz = ("gzip" in str(self.headers.get("Accept-Encoding") or "").lower()) and (gz_seo is not plain_seo)
                seo_bytes = gz_seo if use_gz else plain_seo
                ctype_seo = "text/plain; charset=utf-8" if seo_file.endswith(".txt") else "application/xml; charset=utf-8"
                self.send_response(200)
                self.send_header("Content-Type", ctype_seo)
                self.send_header("Content-Length", str(len(seo_bytes)))
                self.send_header("ETag", etag_seo)
                if use_gz:
                    self.send_header("Content-Encoding", "gzip")
                    self.send_header("Vary", "Accept-Encoding")
                self.send_header("Cache-Control", "public, max-age=86400")
                self._send_cors_headers()
                self.end_headers()
                self._write_body(seo_bytes)
                return
            self._send_json(404, {"ok": False, "error": f"{seo_file} not found"})
            return

        # 1.2 Phục vụ trang Hướng dẫn cài đặt DNS (Clean URL)
        if raw_path in ("/huong-dan", "/huong-dan.html", "/cai-dns", "/cai-dns.html"):
            guide_path = os.path.join(os.path.dirname(__file__), "huong-dan.html")
            if not os.path.exists(guide_path):
                guide_path = os.path.join(os.path.dirname(__file__), "cai-dns.html")
            if os.path.exists(guide_path) and os.path.isfile(guide_path):
                etag_hd, plain_hd, gz_hd = _get_cached_static_page(guide_path, rewrite_cdn=True)
                if self._matches_if_none_match(etag_hd):
                    self._send_not_modified(etag_hd, "public, max-age=3600, must-revalidate", vary_encoding=True)
                    return
                use_gz = ("gzip" in str(self.headers.get("Accept-Encoding") or "").lower()) and (gz_hd is not plain_hd)
                guide_bytes = gz_hd if use_gz else plain_hd
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(guide_bytes)))
                self.send_header("ETag", etag_hd)
                if use_gz:
                    self.send_header("Content-Encoding", "gzip")
                    self.send_header("Vary", "Accept-Encoding")
                self.send_header("Cache-Control", "public, max-age=3600, must-revalidate")
                self._send_cors_headers(frame_options="SAMEORIGIN")
                self.end_headers()
                self._write_body(guide_bytes)
                return
            else:
                self._send_json(404, {"ok": False, "error": "huong-dan.html not found"})
                return

        # 1.25 Phục vụ Ảnh Mẫu Kho Tính Năng Locket (lưu bền vững trong DATA_DIR, chỉ-đọc)
        if raw_path.startswith("/api/showcase_media/"):
            fname = os.path.basename(raw_path[len("/api/showcase_media/"):])
            fpath = db.resolve_safe_showcase_media_path(fname)
            if not fpath:
                self._send_json(404, {"ok": False, "error": "Showcase image not found"})
                return
            ext = os.path.splitext(fpath)[1].lower()
            ctype = {
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".webp": "image/webp",
                ".gif": "image/gif",
            }.get(ext, "application/octet-stream")
            try:
                st_sc = os.stat(fpath)
                etag_sc = f'"sc-{st_sc.st_size:x}-{int(st_sc.st_mtime)}"'
                if self._matches_if_none_match(etag_sc):
                    self._send_not_modified(etag_sc, "public, max-age=604800")
                    return
                with open(fpath, "rb") as f_sc:
                    img_bytes = f_sc.read()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(img_bytes)))
                self.send_header("ETag", etag_sc)
                self.send_header("Cache-Control", "public, max-age=604800")
                self._send_cors_headers()
                self.end_headers()
                self._write_body(img_bytes)
            except Exception as e_sc:
                self._send_json(500, {"ok": False, "error": str(e_sc)})
            return

        # 1.3 Phục vụ Static Files trong danh sách thư mục cho phép (Bảo mật Whitelist & Path Traversal)
        ALLOWED_STATIC_DIRS = ("_next", "fonts", "assets", "huong dan image", "seo")
        ALLOWED_ROOT_FILES = (
            "favicon.ico", "favicon.png", "site.webmanifest", "robots.txt", "vip-custom.css",
            "logo.png", "spotify-icon.png", "locket-icon.png", "zalo_group_qr.png", "huong_dan_cai_dat.mp4"
        )
        STATIC_EXTENSIONS = (
            ".png", ".jpg", ".jpeg", ".ico", ".svg", ".webp", ".mp4",
            ".js", ".css", ".woff", ".woff2", ".ttf", ".webmanifest"
        )

        clean_rel = raw_path.lstrip("/").replace("\\", "/")
        is_static_ext = any(lower_raw.endswith(ext) for ext in STATIC_EXTENSIONS)

        if is_static_ext:
            base_dir = os.path.abspath(os.path.dirname(__file__))
            file_path = os.path.abspath(os.path.join(base_dir, clean_rel))

            # Chặn Path Traversal
            try:
                if os.path.commonpath([base_dir, file_path]) != base_dir:
                    self._send_json(403, {"ok": False, "error": "Access denied"})
                    return
            except Exception:
                self._send_json(403, {"ok": False, "error": "Access denied"})
                return

            # Kiểm tra Whitelist thư mục cho phép hoặc file gốc cho phép
            rel_parts = clean_rel.split("/", 1)
            is_permitted = False
            if len(rel_parts) > 1 and rel_parts[0] in ALLOWED_STATIC_DIRS:
                is_permitted = True
            elif len(rel_parts) == 1 and rel_parts[0] in ALLOWED_ROOT_FILES:
                is_permitted = True

            if not is_permitted:
                self._send_json(403, {"ok": False, "error": "Access to this path is not permitted"})
                return

            if os.path.exists(file_path) and os.path.isfile(file_path):
                file_name = os.path.basename(file_path)
                ext = file_name.rsplit(".", 1)[-1].lower() if "." in file_name else ""

                mime_map = {
                    "mp4": "video/mp4",
                    "ico": "image/x-icon",
                    "svg": "image/svg+xml",
                    "png": "image/png",
                    "jpg": "image/jpeg",
                    "jpeg": "image/jpeg",
                    "webp": "image/webp",
                    "js": "application/javascript; charset=utf-8",
                    "css": "text/css; charset=utf-8",
                    "woff": "font/woff",
                    "woff2": "font/woff2",
                    "ttf": "font/ttf",
                    "webmanifest": "application/manifest+json; charset=utf-8"
                }
                mime = mime_map.get(ext, "application/octet-stream")

                st_f = os.stat(file_path)
                file_size = st_f.st_size
                etag_st = f'"st-{file_size:x}-{int(st_f.st_mtime)}"'
                range_header = self.headers.get("Range")
                if not range_header and self._matches_if_none_match(etag_st):
                    self._send_not_modified(etag_st, "public, max-age=604800")
                    return
                if range_header and ext == "mp4":
                    try:
                        range_val = range_header.replace("bytes=", "").strip()
                        parts = range_val.split("-")
                        start = int(parts[0]) if parts[0] else 0
                        end = int(parts[1]) if parts[1] else file_size - 1
                        length = end - start + 1
                        self.send_response(206)
                        self.send_header("Content-Type", mime)
                        self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
                        self.send_header("Content-Length", str(length))
                        self.send_header("Accept-Ranges", "bytes")
                        self.send_header("ETag", etag_st)
                        self.send_header("Cache-Control", "public, max-age=604800")
                        self._send_cors_headers()
                        self.end_headers()
                        if self.command != "HEAD":
                            with open(file_path, "rb") as f:
                                f.seek(start)
                                self.wfile.write(f.read(length))
                        return
                    except Exception:
                        pass

                with open(file_path, "rb") as f:
                    data = f.read()
                is_gzip = False
                if ext in ("js", "css", "svg", "webmanifest"):
                    data, is_gzip = _maybe_gzip_bytes(data, self.headers.get("Accept-Encoding"))
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                if is_gzip:
                    self.send_header("Content-Encoding", "gzip")
                    self.send_header("Vary", "Accept-Encoding")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("ETag", etag_st)
                self.send_header("Cache-Control", "public, max-age=604800")
                self._send_cors_headers()
                self.end_headers()
                self._write_body(data)
                return
            else:
                self._send_json(404, {"ok": False, "error": f"File not found: {clean_rel}"})
                return

        # 2. API Cấu hình ngân hàng & thông tin hệ thống
        if path == "/api/config":
            self._send_json(200, {
                "ok": True,
                **_get_bank_public_info(),
                "support_username": getattr(config, "SUPPORT_USERNAME", "nguyennhuquynh28"),
                "support_phone": getattr(config, "SUPPORT_PHONE", "0345222802"),
                "support_telegram": getattr(config, "SUPPORT_TELEGRAM", "https://t.me/nguyennhuquynh28"),
                "server_url": getattr(config, "SERVER_BASE_URL", ""),
            })
            return

        # 3. API Danh sách gói cước & bảng giá (kèm cấu hình Banner, Sản phẩm tắt/mở & Cờ hệ thống)
        if path == "/api/locket_showcase":
            raw_items = db.get_locket_showcase(include_inactive=False)
            public_items = [
                {
                    "id": it.get("id", ""),
                    "title": it.get("title", ""),
                    "category": it.get("category", "Tính năng nổi bật"),
                    "description": it.get("description", ""),
                    "image_url": it.get("image_url", ""),
                    "order": it.get("order", 1),
                }
                for it in raw_items
            ]
            self._send_json(200, {"ok": True, "items": public_items})
            return

        if path == "/api/packages":
            try:
                from order_service import trigger_upstream_package_sync_bg
                trigger_upstream_package_sync_bg()
            except Exception:
                pass
            try:
                db.apply_custom_prices()
            except Exception:
                pass
            sys_cfg = db.get_system_settings()
            disabled_prods = set(sys_cfg.get("disabled_products") or [])
            disabled_plans = set(sys_cfg.get("disabled_plans") or [])
            visible_products = {}
            for pk, pv in config.PRODUCTS.items():
                if pk == "locket_ai" or pk in disabled_prods:
                    continue
                p_copy = dict(pv)
                plans_copy = {
                    plk: plv for plk, plv in (pv.get("plans") or {}).items()
                    if f"{pk}:{plk}" not in disabled_plans
                }
                if plans_copy:
                    p_copy["plans"] = plans_copy
                    visible_products[pk] = p_copy

            self._send_json(200, {
                "ok": True,
                "products": visible_products,
                "filter_topup_packs": getattr(config, "FILTER_TOPUP_PACKS", {}),
                "caption_topup_packs": getattr(config, "CAPTION_TOPUP_PACKS", {}),
                "apps_addon_catalog": (
                    []
                    if "apps_addon" in disabled_prods
                    else [
                        dict(item) for item in getattr(config, "APPS_ADDON_CATALOG", ())
                        if f"apps_addon:{item['id']}" not in disabled_plans
                    ]
                ),
                "apps_upgrade_catalog": (
                    []
                    if not db.is_feature_enabled("apps_upgrade")
                    else [
                        _build_upgrade_catalog_item(item) for item in getattr(config, "APPS_ADDON_CATALOG", ())
                        if db.is_upgrade_app_enabled(item["id"])
                    ]
                ),
                "addon_combo_discount": db.get_addon_combo_config(),
                "all_in_one_catalog": config.build_all_in_one_public_catalog(_is_aio_component_enabled),
                "locket_pair_bundle_prices": db.get_locket_pair_bundle_config(),
                "locket_bundles": {
                    bid: {
                        "id": bdata["id"],
                        "name": bdata["name"],
                        "full_name": bdata.get("full_name") or f"Locket Gold + {bdata['name']}",
                        "emoji": bdata.get("emoji", "✨"),
                        "badge": bdata.get("badge", ""),
                        "plans": {
                            plk: dict(plv)
                            for plk, plv in (bdata.get("plans") or {}).items()
                            if db.is_plan_enabled(f"locket_bundle_{bid}", plk)
                        },
                    }
                    for bid, bdata in getattr(config, "LOCKET_BUNDLE_PLANS", {}).items()
                    if db.is_product_enabled(f"locket_bundle_{bid}")
                    and any(db.is_plan_enabled(f"locket_bundle_{bid}", plk) for plk in (bdata.get("plans") or {}))
                },
                "product_cards": db.get_product_cards_content(),
                "jayteam_ext": db.get_jayteam_ext_config(public_only=True),
                "vip_info_packages": [
                    {
                        "id": item["id"],
                        "name": item["name"],
                        "subtitle": item["subtitle"],
                        "emoji": item["emoji"],
                        "badge": item["badge"],
                        "accent": item["accent"],
                        "addon_id": item["addon_id"],
                        "features": list(item.get("features") or ()),
                        "in_locket_addon": (
                            item.get("addon_id") in getattr(config, "APPS_ADDON_MAP", {})
                            and db.is_product_enabled("apps_addon")
                            and db.is_plan_enabled("apps_addon", str(item.get("addon_id") or ""))
                        ),
                    }
                    for item in db.get_vip_info_packages_merged()
                ],
                "apps_addon_price": int(getattr(config, "APPS_ADDON_PRICE", 20000) or 20000),
                "apps_addon_label": getattr(config, "APPS_ADDON_LABEL", "Wink VIP + Duolingo + Spotify"),
                "free_caption_quota": int(getattr(config, "FREE_CAPTION_QUOTA", 5) or 5),
                "free_enabled": db.is_free_tier_enabled(),
                "banner": db.get_banner_config(),
                "public_coupons": db.get_public_coupons() if db.is_feature_enabled("coupon") else [],
                "website_meta": {
                    "website_enabled": bool(sys_cfg.get("website_enabled", True)),
                    "maintenance_mode": bool(sys_cfg.get("maintenance_mode", False)),
                    "payments_enabled": bool(sys_cfg.get("payments_enabled", True)),
                    "seo_title": sys_cfg.get("seo_title", ""),
                    "seo_description": sys_cfg.get("seo_description", ""),
                    "footer_text": sys_cfg.get("footer_text", ""),
                    "hero_notice": sys_cfg.get("hero_notice", ""),
                    "menu_links": sys_cfg.get("menu_links", []),
                    "disabled_products": sys_cfg.get("disabled_products", []),
                    "disabled_features": sys_cfg.get("disabled_features", []),
                    "kb_locket": sys_cfg.get("kb_locket", {"label": "KB Locket", "url": "", "qr_url": ""}),
                    "brand_logo_url": sys_cfg.get("brand_logo_url", ""),
                    "og_image_url": sys_cfg.get("og_image_url", ""),
                    "og_title": sys_cfg.get("og_title", ""),
                    "og_description": sys_cfg.get("og_description", ""),
                    "welcome_popup": sys_cfg.get("welcome_popup", {"enabled": False, "title": "", "content": "", "start_at": "", "end_at": "", "buttons": []}),
                    "customer_tab_frames_enabled": "customer_frames" not in (sys_cfg.get("disabled_features") or []),
                    "customer_tab_captions_enabled": "customer_captions" not in (sys_cfg.get("disabled_features") or []),
                },
                "zalo_group_url": getattr(config, "ZALO_GROUP_URL", "").strip(),
                "zalo_group_qr": "/zalo_group_qr.png?v=2",
                "support_phone": getattr(config, "SUPPORT_PHONE", "0345222802"),
                "support_telegram": getattr(config, "SUPPORT_TELEGRAM", "https://t.me/nguyennhuquynh28"),
                **_get_bank_public_info(),
            }, cache_control="public, max-age=15, must-revalidate", support_etag=True)
            return

        # 3.0 API Đồng bộ đơn hàng từ máy chủ CTV (Chỉ Admin có quyền api_ops)
        if path == "/api/sync_upstream":
            if not self._require_permission("api_ops", params=params):
                return
            from order_service import sync_upstream_orders
            cnt = sync_upstream_orders()
            self._audit_admin("sync_upstream", "api_ops", "locket.2707226.xyz", {"synced_count": cnt})
            self._send_json(200, {
                "ok": True,
                "message": f"Đã đồng bộ {cnt} tài khoản từ máy chủ CTV thành công!",
                "synced_count": cnt
            })
            return

        # 3.01 API Danh sách Khung Widget Locket (Chỉ dành cho khách VIP hoặc Admin)
        if path == "/api/frames":
            if not self._require_vip_or_admin(params=params):
                return
            force_ref = params.get("refresh", [""])[0].strip() in ("1", "true", "yes")
            all_frames = []
            seen_urls = set()

            # 1. Lấy khung Live CTV dành cho ALL (ẩn hoàn toàn UID cá nhân của khách khác)
            ctv_connected = False
            try:
                ctv_res = api.ctv_get_frames(force_refresh=force_ref)
                if isinstance(ctv_res, dict) and ctv_res.get("ok"):
                    ctv_connected = True
                    for fr in ctv_res.get("frames", []):
                        if not isinstance(fr, dict) or not fr.get("active", True):
                            continue
                        t_uid = str(fr.get("targetUid") or "").strip().upper()
                        t_uids = [str(u).strip().upper() for u in (fr.get("targetUids") or [])]
                        if t_uid == "ALL" or "ALL" in t_uids:
                            u_img = str(fr.get("url") or "").strip()
                            if u_img and u_img not in seen_urls:
                                seen_urls.add(u_img)
                                masked_img = _proxy_media_url(u_img)
                                all_frames.append({
                                    "id": fr.get("id") or f"ctv_{len(all_frames)}",
                                    "name": fr.get("name") or "Khung Độc Quyền VIP",
                                    "category": "Khung Nổi Bật",
                                    "group": "ctv_live",
                                    "image": masked_img,
                                    "rawImage": masked_img,
                                    "badge": "Nổi Bật",
                                    "source": "ctv_live",
                                })
            except Exception as e_ctv_fr:
                logger.warning(f"Fetch CTV live frames failed: {e_ctv_fr}")

            # 2. Nạp thêm Kho Khung Mẫu Dùng Chung từ data/frames.json
            frames_path, _ = _get_frames_library_paths()
            synced_at = ""
            lib_source = "legacy"
            _grp_labels = {
                "anime": "Anime",
                "cyber": "Anime & Game",
                "sanrio": "Sanrio",
                "shin": "Shin Bút Chì",
                "cute": "Dễ Thương",
                "holiday": "Lễ Hội",
                "luxury": "VIP Bá Khí",
                "community": "Khung VIP",
            }
            if os.path.exists(frames_path):
                try:
                    with open(frames_path, "r", encoding="utf-8") as f:
                        f_data = json.load(f)
                    synced_at = str(f_data.get("syncedAt") or "")
                    lib_source = str(f_data.get("source") or "legacy")
                    for fr in f_data.get("frames", []):
                        raw_u = str(fr.get("rawImage") or fr.get("image") or "").strip()
                        if raw_u and raw_u not in seen_urls:
                            seen_urls.add(raw_u)
                            fr_copy = dict(fr)
                            fr_copy.pop("author", None)
                            fr_copy.pop("usedCount", None)
                            grp_lbl = _grp_labels.get(str(fr_copy.get("group") or "").lower(), "Khung VIP")
                            if not fr_copy.get("category") or str(fr_copy.get("category", "")).strip().startswith("@"):
                                fr_copy["category"] = grp_lbl
                            if not fr_copy.get("badge") or str(fr_copy.get("badge", "")).strip().startswith("@"):
                                fr_copy["badge"] = grp_lbl
                            if fr_copy.get("image"):
                                fr_copy["image"] = _proxy_media_url(fr_copy["image"])
                            if fr_copy.get("rawImage"):
                                fr_copy["rawImage"] = _proxy_media_url(fr_copy["rawImage"])
                            all_frames.append(fr_copy)
                except Exception as e_f:
                    logger.warning(f"Error reading data/frames.json: {e_f}")

            self._send_json(200, {
                "ok": True,
                "success": True,
                "ctv_connected": ctv_connected,
                "count": len(all_frames),
                "library_source": lib_source,
                "synced_at": synced_at,
                "frames": all_frames,
            }, cache_control="no-cache, no-store, must-revalidate")
            return

        # 3.02 API Thư viện 449 Apple SF Symbols (Yêu cầu VIP/Admin)
        if path == "/api/features/symbols":
            if not self._require_vip_or_admin(params=params):
                return
            category = params.get("category", ["all"])[0].strip()
            q_kw = params.get("q", [""])[0].strip()
            force_ref = params.get("refresh", [""])[0].strip() in ("1", "true", "yes")
            try:
                sym_data = api.ctv_get_symbols(category=category, q=q_kw, force_refresh=force_ref)
                if isinstance(sym_data, dict) and isinstance(sym_data.get("symbols"), list):
                    sym_copy = dict(sym_data)
                    masked_syms = []
                    for s in sym_data["symbols"]:
                        if isinstance(s, dict):
                            sc = dict(s)
                            if sc.get("previewUrl"):
                                sc["previewUrl"] = _proxy_media_url(sc["previewUrl"])
                            if sc.get("url"):
                                sc["url"] = _proxy_media_url(sc["url"])
                            masked_syms.append(sc)
                        else:
                            masked_syms.append(s)
                    sym_copy["symbols"] = masked_syms
                    sym_data = sym_copy
                self._send_json(200, sym_data)
            except Exception as e_sym:
                self._send_json(502, {"ok": False, "error": f"Không tải được kho SF Symbols từ máy chủ Locket: {e_sym}"})
            return

        # 3.03 API Bộ Lọc Màu 3D LUT (Yêu cầu VIP/Admin)
        if path == "/api/features/filters":
            if not self._require_vip_or_admin(params=params):
                return
            force_ref = params.get("refresh", [""])[0].strip() in ("1", "true", "yes")
            try:
                flt_data = api.ctv_get_filters(force_refresh=force_ref)
            except Exception as e_flt:
                logger.warning(f"Upstream ctv_get_filters failed, using standard 28 Vietnamese LUTs fallback: {e_flt}")
                flt_data = {"sampleLuts": getattr(api, "STANDARD_SAMPLE_LUTS_VN", []), "customFilters": []}

            sample_luts = []
            for it in (flt_data.get("sampleLuts", []) or []):
                if isinstance(it, dict) and it.get("enabled", True) is not False:
                    itc = dict(it)
                    if itc.get("iconUrl"):
                        itc["iconUrl"] = _proxy_media_url(itc["iconUrl"])
                    if itc.get("icon"):
                        itc["icon"] = _proxy_media_url(itc["icon"])
                    sample_luts.append(itc)
            custom_luts = []
            for cf in (flt_data.get("customFilters", []) or []):
                if isinstance(cf, dict) and cf.get("enabled", True) is not False:
                    cfc = dict(cf)
                    raw_icon_u = cfc.get("iconUrl") or cfc.get("icon")
                    if raw_icon_u:
                        proxied_u = _proxy_media_url(raw_icon_u)
                        cfc["iconUrl"] = proxied_u
                        cfc["icon"] = proxied_u
                    custom_luts.append(cfc)
            self._send_json(200, {
                "ok": True,
                "sampleLuts": sample_luts,
                "customFilters": custom_luts,
                "total": len(sample_luts) + len(custom_luts),
            })
            return

        # 3.04 API Brand Captions đang hoạt động của Shop (Yêu cầu VIP/Admin)
        if path == "/api/features/brand_captions":
            if not self._require_vip_or_admin(params=params):
                return
            try:
                cap_res = api.ctv_get_captions()
                public_caps = []
                for cp in (cap_res.get("captions", []) or []):
                    if not isinstance(cp, dict) or not cp.get("active", True):
                        continue
                    t_uid = str(cp.get("targetUid") or "").strip().upper()
                    t_uids = [str(u).strip().upper() for u in (cp.get("targetUids") or [])]
                    if t_uid == "ALL" or "ALL" in t_uids:
                        public_caps.append({
                            "id": cp.get("id"),
                            "text": cp.get("text", ""),
                            "icon": cp.get("icon", ""),
                            "iconType": cp.get("iconType", "emoji"),
                            "symbolName": cp.get("symbolName"),
                            "symbolPreviewUrl": _proxy_media_url(cp.get("symbolPreviewUrl")),
                            "colors": cp.get("colors") or ["#FFB800", "#FF8008"],
                            "groupName": cp.get("groupName", ""),
                        })
                self._send_json(200, {"ok": True, "captions": public_caps, "total": len(public_caps)})
            except Exception as e_bc:
                self._send_json(502, {"ok": False, "error": str(e_bc)})
            return

        # 3.1 API Danh sách đơn hàng vừa kích hoạt thành công (Lấy từ đơn thật & đồng bộ CTV, che tên/UID bảo mật)
        if path == "/api/recent_purchases":
            try:
                all_orders = db.get_orders()
                done_cnt = sum(1 for o in all_orders.values() if isinstance(o, dict) and o.get("status") == "done")
                purchases = _build_recent_purchases(all_orders, limit=16)
                self._send_json(200, {
                    "ok": True,
                    "total_activated": max(146, done_cnt),
                    "avg_speed_sec": 15,
                    "purchases": purchases,
                }, cache_control="public, max-age=30, must-revalidate", support_etag=True)
            except Exception:
                self._send_json(200, {"ok": True, "total_activated": 146, "avg_speed_sec": 15, "purchases": []})
            return

        if path == "/api/order_status":
            raw_oid = params.get("order_id", [""])[0].strip()
            force_check = params.get("force", ["0"])[0].strip() == "1"
            if not raw_oid:
                self._send_json(400, {"ok": False, "error": "Thiếu mã đơn hàng order_id"})
                return
            order_id = raw_oid if db.get_order(raw_oid) else utils.extract_order_id(raw_oid)
            order = db.get_order(order_id)
            if not order:
                self._send_json(404, {"ok": False, "error": "Không tìm thấy đơn hàng"})
                return

            from order_service import payment_deadline, auto_activate_deadline, check_bank_payments
            auto_dl = auto_activate_deadline(order)
            if (
                (
                    order.get("status") in (*db.UNPAID_ORDER_STATUSES, "cancelled")
                    or (force_check and order.get("status") == "rejected")
                )
                and getattr(config, "THUEAPIBANK_TOKEN", "")
                and (force_check or (auto_dl is not None and time.time() < auto_dl))
            ):
                try:
                    if BOT_LOOP and BOT_LOOP.is_running():
                        fut = asyncio.run_coroutine_threadsafe(
                            check_bank_payments(BOT_INSTANCE, order_id=order_id, force_refresh=force_check),
                            BOT_LOOP,
                        )
                        fut.result(timeout=10)
                    else:
                        asyncio.run(check_bank_payments(BOT_INSTANCE, order_id=order_id, force_refresh=force_check))
                except Exception as e_chk:
                    logger.warning(f"On-demand ThueAPIBank check for {order_id} error: {e_chk}")
                order = db.get_order(order_id) or order
            actual_oid = str(order.get("order_id") or order_id)

            deadline = payment_deadline(order)
            status = order.get("status", "waiting_payment")
            if status in ("pending", "waiting_payment") and deadline is not None and time.time() >= deadline:
                status = "expired"
            elif status == "cancelled" and order.get("cancel_reason"):
                status = "expired"

            is_done = order.get("status") == "done"
            prod_key = order.get("product")
            is_locket_ai = (prod_key == "locket_ai")
            is_filter_topup = (prod_key == "filter_topup")
            is_caption_pack = (prod_key == "caption_pack")
            is_apps_upgrade = (prod_key == "apps_upgrade")
            is_jayteam_ext = (prod_key == "jayteam_ext")
            is_combo = prod_key in ("combo", "locket_spotify")
            has_studio = order.get("has_studio", False) or (prod_key == "studio_caption")
            studio_url = "/#section_features" if has_studio else None

            if is_locket_ai or is_filter_topup or is_caption_pack:
                download_url = None
                safari_url = None
                v2_url = None
            elif is_jayteam_ext:
                jt_raw_url = str(order.get("dns_link") or order.get("apk_download_url") or "").strip()
                safari_url = jt_raw_url if (is_done and jt_raw_url) else None
                download_url = jt_raw_url if (is_done and jt_raw_url) else None
                v2_url = jt_raw_url if (is_done and jt_raw_url) else None
            else:
                safari_url = f"/api/download_profile?order_id={actual_oid}" if is_done else None
                download_url = f"/api/download_profile?order_id={actual_oid}&mode=file" if is_done else None
                raw_dns_od = str(order.get("dns_link") or "").strip()
                v2_url = raw_dns_od if (is_done and "/combo-profile/" in raw_dns_od) else None

            od_all_addons = config.normalize_addon_apps(
                order.get("apps_addon_apps"),
                product=order.get("product") or "locket",
                legacy_has_addon=bool(order.get("has_apps_addon") and not order.get("apps_addon_apps")),
            )
            od_standalone = str(order.get("standalone_app") or "").strip().lower()
            od_extra = [] if od_standalone else od_all_addons

            self._send_json(200, {
                "ok": True,
                "order_id": actual_oid,
                "memo": utils.format_bank_memo(actual_oid),
                "status": status,
                "is_paid": is_done,
                "expires_at_ms": int(deadline * 1000) if deadline is not None else None,
                "product": order.get("product"),
                "product_name": order.get("standalone_app_name") or (config.PRODUCTS.get(prod_key, {}) or {}).get("name"),
                "standalone_app": od_standalone,
                "plan": order.get("plan"),
                "plan_label": order.get("plan_label"),
                "price": order.get("price"),
                "momo_exact_amount": int(order.get("momo_exact_amount") or 0),
                "uid": order.get("uid"),
                "display_name": order.get("display_name"),
                "download_url": download_url,
                "dns_link": safari_url,
                "direct_safari_url": safari_url,
                "dns_v2_token": (order.get("dns_v2_token") or "") if is_done else "",
                "dns_v2_url": v2_url,
                "created_at": order.get("created_at"),
                "is_locket_ai": is_locket_ai,
                "is_caption_pack": is_caption_pack,
                "is_apps_upgrade": is_apps_upgrade,
                "is_jayteam_ext": is_jayteam_ext,
                "is_android": bool(order.get("is_android") or order.get("jayteam_platform") == "android") if is_jayteam_ext else False,
                "jayteam_platform": str(order.get("jayteam_platform") or "ios") if is_jayteam_ext else "",
                "apk_download_url": (str(order.get("apk_download_url") or "") if is_done else "") if is_jayteam_ext else "",
                "jayteam_apps": list(order.get("jayteam_apps") or []) if is_jayteam_ext else [],
                "jayteam_expires_at": (str(order.get("jayteam_expires_at") or "") if is_done else "") if is_jayteam_ext else "",
                "contact_admin": is_locket_ai or is_filter_topup,
                "has_studio": has_studio,
                "has_apps_addon": bool(order.get("has_apps_addon", False) or order.get("apps_addon_apps")),
                "apps_addon_apps": od_all_addons,
                "apps_addon_extra_apps": od_extra,
                "apps_addon_price": int(order.get("apps_addon_price") or 0),
                "addon_combo_discount": int(order.get("addon_combo_discount") or 0),
                "apps_addon_label": config.format_addon_apps_label(od_all_addons),
                "apps_extra_label": config.format_addon_apps_label(od_extra),
                "apps_addon_activated": bool(order.get("apps_addon_synced", False)) if (order.get("has_apps_addon") or order.get("apps_addon_apps")) else False,
                "apps_enabled": order.get("apps_enabled", []) if is_done else [],
                "studio_url": studio_url if is_done else None,
                "vip_download_url": None,
                "gift_coupon": order.get("gift_coupon") if is_done else None,
            })
            return

        # 5. API Tải file .mobileconfig (BẢO VỆ CHẶT CHẼ: CHỈ CHO ĐƠN ĐÃ THANH TOÁN THẬT)
        if path == "/api/download_profile" or (path.endswith(".mobileconfig") and not path.endswith("Free.mobileconfig") and not path.endswith("LocketNgon.mobileconfig")):
            order_id = params.get("order_id", [""])[0].strip()
            username = params.get("username", [""])[0].strip() or params.get("uid", [""])[0].strip()

            order = None
            if order_id:
                o_check = db.get_order(order_id)
                if o_check and o_check.get("status") == "done":
                    order = o_check

            if not order and username:
                clean_u = utils.clean_input(username).lower().lstrip("@")
                resolved_u_uid = ""
                resolved_u_name = ""
                try:
                    r_res = api.locket_resolve(clean_u)
                    r_dt = r_res.get("data") if isinstance(r_res, dict) and isinstance(r_res.get("data"), dict) else (r_res if isinstance(r_res, dict) else {})
                    if isinstance(r_dt, dict):
                        resolved_u_uid = str(r_dt.get("uid") or r_dt.get("id") or "").strip().lower()
                        resolved_u_name = str(r_dt.get("username") or "").strip().lower().lstrip("@")
                except Exception:
                    pass
                search_keys = {k for k in (clean_u, resolved_u_uid, resolved_u_name) if k}

                fallback_order = None
                for _, od in reversed(list(db.get_orders().items())):
                    if od.get("status") != "done":
                        continue
                    pk_od = str(od.get("product") or "").lower()
                    if pk_od in ("locket_ai", "filter_topup", "caption_pack", "studio_caption"):
                        continue
                    u_list = {
                        str(od.get("identifier", "")).lower().lstrip("@"),
                        str(od.get("uid", "")).lower(),
                        str(od.get("locket_uid", "")).lower(),
                        str(od.get("upstream_uid", "")).lower(),
                        str(od.get("display_name", "")).lower().lstrip("@"),
                        str(od.get("username", "")).lower().lstrip("@"),
                        str(od.get("account_target", "")).lower().lstrip("@"),
                        str(od.get("locket_username", "")).lower().lstrip("@"),
                    }
                    u_list.discard("")
                    if search_keys & u_list:
                        if pk_od != "apps_upgrade":
                            order = od
                            break
                        if not fallback_order:
                            fallback_order = od
                if not order and fallback_order:
                    order = fallback_order

                # Fallback: kiểm tra trực tiếp trên máy chủ API CTV (/api/uid/list + /api/uid/check)
                if not order and len(clean_u) >= 2:
                    for svc_try in ("locket", "spotify"):
                        try:
                            looked_v2 = api.lookup_dns_v2_for_customer(clean_u, svc_try, force_refresh=True)
                            if not looked_v2 and resolved_u_uid and svc_try == "locket":
                                looked_v2 = api.lookup_dns_v2_for_customer(resolved_u_uid, "locket", force_refresh=True)
                            if looked_v2 and (looked_v2.get("uid") or looked_v2.get("dns_v2_token")):
                                order = {
                                    "order_id": f"CTV_{clean_u.upper()}",
                                    "product": svc_try,
                                    "display_name": looked_v2.get("username") or clean_u,
                                    "uid": looked_v2.get("uid") or resolved_u_uid or clean_u,
                                    "locket_uid": looked_v2.get("uid") or resolved_u_uid or "",
                                    "locket_username": looked_v2.get("username") or clean_u,
                                    "dns_v2_token": looked_v2.get("dns_v2_token") or "",
                                    "dns_link": looked_v2.get("dns_v2_profile_url") or "",
                                    "status": "done",
                                }
                                break
                            for q_chk in ([clean_u, resolved_u_uid] if svc_try == "locket" and resolved_u_uid else [clean_u]):
                                ctv_info = api.check_uid_details(q_chk, svc_try, force_refresh=True)
                                dt = ctv_info.get("data", {}) if isinstance(ctv_info, dict) else {}
                                if (dt.get("active") is True or dt.get("status") == "ACTIVE") and (dt.get("isMine") is True):
                                    order = {
                                        "order_id": f"CTV_{clean_u.upper()}",
                                        "product": dt.get("service") or svc_try,
                                        "display_name": dt.get("username") or clean_u,
                                        "uid": dt.get("uid") or resolved_u_uid or clean_u,
                                        "locket_uid": dt.get("uid") or resolved_u_uid or "",
                                        "locket_username": dt.get("username") or clean_u,
                                        "dns_v2_token": "",
                                        "dns_link": "",
                                        "status": "done",
                                    }
                                    break
                            if order:
                                break
                        except Exception:
                            continue

            # Nếu không tìm thấy đơn hàng ĐÃ THANH TOÁN (status == done) -> TỪ CHỐI TẢI
            if not order:
                self._send_json(403, {
                    "ok": False,
                    "error": "⛔ Không thể tải cấu hình: Đơn hàng chưa thanh toán hoặc chưa kích hoạt thành công!"
                })
                return

            product_key = order.get("product", "locket")
            if product_key == "jayteam_ext":
                jt_target = str(order.get("dns_link") or order.get("apk_download_url") or "").strip()
                if jt_target.startswith(("http://", "https://")):
                    self.send_response(302)
                    self.send_header("Location", jt_target)
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    return
                self._send_json(404, {"ok": False, "error": "Chưa có link cài DNS / APK cho đơn hàng này. Vui lòng liên hệ Admin hỗ trợ!"})
                return
            if product_key in ("locket_ai", "filter_topup", "caption_pack", "studio_caption"):
                self._send_json(403, {
                    "ok": False,
                    "error": "Gói này không sử dụng file tải DNS mặc định. Vui lòng xem hướng dẫn hoặc liên hệ Admin hỗ trợ!"
                })
                return

            official_dns_url, dns_v2_tok, uid_for_profile = self._ensure_order_dns_v2(order)
            force_redirect = params.get("redirect", [""])[0].strip() == "1"
            if not force_redirect:
                profile_bytes = api.download_profile_v2(uid=uid_for_profile, token=dns_v2_tok)
                if not profile_bytes:
                    # Tự làm mới token & UID mới nhất trên web chủ nếu token cũ đã hết hạn / đổi trên doh.2707226.xyz
                    official_dns_url, dns_v2_tok, uid_for_profile = self._ensure_order_dns_v2(order, force_refresh=True)
                    profile_bytes = api.download_profile_v2(uid=uid_for_profile, token=dns_v2_tok)
                if profile_bytes:
                    safe_name = re.sub(
                        r"[^A-Za-z0-9._-]+",
                        "_",
                        str(order.get("display_name") or order.get("uid") or order.get("order_id") or "VIP"),
                    ).strip("_") or "VIP"
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-apple-aspen-config")
                    self.send_header("Content-Disposition", f'attachment; filename="AloPremiumShop_{safe_name}.mobileconfig"')
                    self.send_header("Content-Length", str(len(profile_bytes)))
                    self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
                    self._send_cors_headers()
                    self.end_headers()
                    self._write_body(profile_bytes)
                    return

                # Tuyệt đối không redirect thẳng sang doh.2707226.xyz khi link chết/không tải được file để tránh lỗi JSON trắng
                disp_safe = html_escape(str(order.get("display_name") or order.get("uid") or "VIP"))
                oid_safe = html_escape(str(order.get("order_id") or ""))
                err_html = f"""<!doctype html>
<html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Chưa tải được hồ sơ DNS - AloPremiumShop</title>
<style>body{{font-family:-apple-system,system-ui,sans-serif;background:#FFF9ED;color:#1E1B18;margin:0;padding:24px;display:flex;justify-content:center}}
.card{{max-width:420px;width:100%;background:#fff;border:2px solid #FFB800;border-radius:24px;padding:24px;box-shadow:0 12px 30px rgba(0,0,0,.08);text-align:center}}
.btn{{display:block;width:100%;box-sizing:border-box;padding:14px 16px;border-radius:14px;font-weight:800;text-decoration:none;margin-top:10px}}
.btn-y{{background:#FFB800;color:#1E1B18}}.btn-b{{background:#0068FF;color:#fff}}</style></head>
<body><div class="card"><div style="font-size:36px">⚠️</div><h2 style="margin:8px 0">Chưa lấy được hồ sơ DNS cho @{disp_safe}</h2>
<p style="font-size:14px;color:#6E6659;line-height:1.5">Link DNS của tài khoản trên máy chủ vừa được làm mới hoặc gói đã hết hạn ({oid_safe}). Vui lòng bấm Thử lại hoặc nhắn Admin Zalo để cấp lại ngay sau 10 giây.</p>
<a class="btn btn-y" href="javascript:location.reload()">🔄 Thử tải lại DNS</a>
<a class="btn btn-b" href="https://zalo.me/0345222802">💬 Nhắn Zalo Hỗ Trợ (0345.222.802)</a>
</div></body></html>""".encode("utf-8")
                self.send_response(502)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(err_html)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self._write_body(err_html)
                return

            self.send_response(302)
            self.send_header("Location", official_dns_url)
            self._send_cors_headers()
            self.end_headers()
            return

        # 6. API Tra cứu đơn hàng & Lịch sử mua DNS (Khớp Order ID, Username Locket/Spotify hoặc UID)
        if path == "/api/lookup":
            q = params.get("q", [""])[0].strip()
            if len(q) < 3:
                self._send_json(400, {"ok": False, "error": "Vui lòng nhập tối thiểu 3 ký tự (Mã đơn hoặc Username)!"})
                return

            orders = db.get_orders()
            results = []
            q_clean = utils.clean_input(q).lower().lstrip("@")
            q_raw = q.lower().strip()
            q_no_order = q_raw.replace("order_", "").strip()
            q_extracted = utils.extract_order_id(q).lower()

            for oid, od in orders.items():
                oid_lower = oid.lower()
                o_user = str(od.get("username", "")).lower().lstrip("@")
                o_ident = str(od.get("identifier", "")).lower().lstrip("@")
                o_disp = str(od.get("display_name", "")).lower().lstrip("@")
                o_target = str(od.get("account_target", "")).lower().lstrip("@")
                o_uid = str(od.get("uid", "")).lower()

                match = (
                    oid_lower == q_raw or
                    oid_lower == q_no_order or
                    (bool(q_extracted) and oid_lower == q_extracted) or
                    (bool(q_clean) and (
                        o_user == q_clean or
                        o_ident == q_clean or
                        o_disp == q_clean or
                        o_target == q_clean or
                        o_uid == q_clean
                    ))
                )

                if match:
                    is_done = od.get("status") == "done"
                    if not is_done:
                        # Chỉ hiển thị tài khoản/đơn đã kích hoạt trên Web Tra Cứu; đơn chờ thanh toán chỉ hiện trong Bot/Admin
                        continue
                    prod_k = od.get("product") or "locket"
                    is_ai = (prod_k == "locket_ai")
                    is_filter = (prod_k == "filter_topup")
                    is_cap = (prod_k == "caption_pack")
                    is_upgrade = (prod_k == "apps_upgrade")
                    u_disp = od.get("display_name") or od.get("username") or od.get("identifier") or "Khách VIP"
                    u_clean = utils.clean_input(str(u_disp)).lstrip("@")
                    if is_ai or is_filter or is_cap:
                        exact_safari = None
                        exact_dl = None
                    elif prod_k == "jayteam_ext":
                        jt_url = str(od.get("dns_link") or od.get("apk_download_url") or "").strip()
                        exact_safari = jt_url if (is_done and jt_url) else None
                        exact_dl = jt_url if (is_done and jt_url) else None
                    else:
                        exact_safari = f"/api/download_profile?order_id={oid}" if is_done else None
                        exact_dl = f"/api/download_profile?order_id={oid}&mode=file" if is_done else None

                    exp_val = od.get("expires_at") or (od.get("jayteam_expires_at") if prod_k == "jayteam_ext" else None)
                    if is_done and not exp_val and (
                        prod_k in ("locket", "spotify", "combo", "locket_spotify", "all_in_one", "apps_upgrade")
                        or od.get("is_all_in_one")
                        or od.get("standalone_app")
                    ):
                        chk_svc = "spotify" if (prod_k == "spotify" and not od.get("standalone_app")) else "locket"
                        chk_target = (
                            str(od.get("spotify_uid") or od.get("uid") or "").strip()
                            if chk_svc == "spotify"
                            else str(od.get("locket_username") or od.get("account_target") or od.get("display_name") or od.get("uid") or "").strip().lstrip("@")
                        )
                        if chk_target and " | " not in chk_target:
                            try:
                                up_info = api.parse_uid_check_data(api.check_uid_details(chk_target, chk_svc))
                                if up_info.get("active") and up_info.get("expires_at"):
                                    exp_val = up_info["expires_at"]
                            except Exception:
                                pass

                    od_addons = config.normalize_addon_apps(
                        od.get("apps_addon_apps"),
                        product=prod_k,
                        legacy_has_addon=bool(od.get("has_apps_addon") and not od.get("apps_addon_apps")),
                        plan=str(od.get("plan") or ""),
                    )
                    enabled_addons_for_card, can_up, upgrade_target_str = self._build_lookup_addon_meta(
                        prod_k=prod_k,
                        plan_val=str(od.get("plan") or ""),
                        is_done=is_done,
                        ident_cands=[u_clean, str(od.get("account_target") or ""), str(od.get("uid") or "")],
                        uid_str=str(od.get("locket_uid") or od.get("upstream_uid") or ""),
                        od_addons=od_addons,
                        apps_enabled=list(od.get("apps_enabled") or []),
                        legacy_has_addon=bool(od.get("has_apps_addon") and not od.get("apps_addon_apps")),
                        dns_v2_token=str(od.get("dns_v2_token") or ""),
                        extra_test_hint=str(od.get("plan_label") or ""),
                        fetch_upstream_apps=bool(is_done and not od.get("standalone_app")),
                    )
                    if od.get("standalone_app"):
                        can_up = False

                    if not _is_valid_customer_avatar(od.get("avatar")):
                        lk_proxied, lk_raw = _resolve_customer_avatar_url(
                            uid=str(od.get("locket_uid") or od.get("upstream_uid") or od.get("uid") or ""),
                            username=str(od.get("locket_username") or od.get("account_target") or u_clean),
                            service="spotify" if (prod_k == "spotify" and not od.get("standalone_app")) else "locket",
                            allow_live_resolve=(len(results) < 5),
                        )
                        if lk_raw:
                            db.update_order(oid, avatar=lk_raw)
                        lookup_avatar = lk_proxied
                    else:
                        lookup_avatar = _proxy_media_url(od.get("avatar"))

                    results.append({
                        "order_id": oid,
                        "memo": utils.format_bank_memo(oid),
                        "product": prod_k,
                        "standalone_app": od.get("standalone_app") or "",
                        "standalone_app_name": od.get("standalone_app_name") or "",
                        "plan": od.get("plan") or "VIP",
                        "plan_label": od.get("plan_label"),
                        "price": od.get("price", 0),
                        "status": od.get("status"),
                        "uid": od.get("uid"),
                        "display_name": u_disp,
                        "avatar": lookup_avatar,
                        "created_at": od.get("created_at"),
                        "expires_at": exp_val,
                        "dns_v2_token": (od.get("dns_v2_token") or "") if is_done else "",
                        "dns_v2_url": od.get("dns_link") if (is_done and "/combo-profile/" in str(od.get("dns_link") or "")) else None,
                        "download_url": exact_dl,
                        "direct_safari_url": exact_safari,
                        "dns_link": exact_safari,
                        "studio_url": None,
                        "contact_admin": is_ai or is_filter,
                        "is_jayteam_ext": prod_k == "jayteam_ext",
                        "is_android": bool(od.get("is_android") or od.get("jayteam_platform") == "android") if prod_k == "jayteam_ext" else False,
                        "jayteam_platform": str(od.get("jayteam_platform") or "ios") if prod_k == "jayteam_ext" else "",
                        "apk_download_url": (str(od.get("apk_download_url") or "") if is_done else "") if prod_k == "jayteam_ext" else "",
                        "jayteam_apps": list(od.get("jayteam_apps") or []) if prod_k == "jayteam_ext" else [],
                        "apps_addon_apps": od_addons,
                        "apps_addon_badges": enabled_addons_for_card,
                        "can_upgrade_apps": can_up,
                        "upgrade_target": upgrade_target_str,
                    })

            # Nếu chưa thấy trong database local nhưng tài khoản đã kích hoạt trên máy chủ API CTV (web chủ)
            if len(results) == 0 and len(q_clean) >= 3:
                # 1. Tra cứu trực tiếp theo query qua GET /api/uid/list?q=... (lấy kèm dnsV2Token)
                for svc in ("locket", "spotify"):
                    try:
                        matched_v2 = api.lookup_dns_v2_for_customer(q_clean, svc)
                        if matched_v2 and matched_v2.get("uid"):
                            pkg_it = matched_v2.get("package") or {}
                            it_uid = str(matched_v2.get("uid") or q_clean)
                            it_u = str(matched_v2.get("username") or q_clean)
                            safe_suffix = (it_uid[:8] if len(it_uid) >= 8 else it_u[:8]).upper()
                            oid_it = f"CTV_{safe_suffix}"
                            results.append(self._upsert_ctv_lookup_order(
                                ret_oid=oid_it,
                                product=svc,
                                plan_name=pkg_it.get("name") or "VIP",
                                ret_user=it_u,
                                ret_uid=it_uid,
                                created_at=None,
                                expires_at=matched_v2.get("expires_at"),
                                avatar=matched_v2.get("avatar_url") or "",
                                dns_v2_token=matched_v2.get("dns_v2_token") or "",
                                dns_v2_url=matched_v2.get("dns_v2_profile_url") or "",
                            ))
                            break
                    except Exception:
                        pass

                # 2. Quét danh sách UIDs đã kích hoạt từ web chủ (cache/phân trang)
                if len(results) == 0:
                    try:
                        uids = api.get_activated_uids()
                        for it in uids:
                            if it.get("isMine") is False:
                                continue
                            it_u = str(it.get("username", "")).lower().lstrip("@")
                            it_uid = str(it.get("uidString", "")).lower()
                            if q_clean == it_u or q_clean == it_uid:
                                pkg_it = it.get("package") or {}
                                svc_it = it.get("service") or "locket"
                                v2_tok, v2_url = api.extract_dns_v2_from_response(it)
                                safe_suffix = (it_uid[:8] if len(it_uid) >= 8 else it_u[:8]).upper()
                                oid_it = f"CTV_{safe_suffix}"
                                results.append(self._upsert_ctv_lookup_order(
                                    ret_oid=oid_it,
                                    product=svc_it,
                                    plan_name=pkg_it.get("name") or "VIP",
                                    ret_user=it.get("username") or it_u or q_clean,
                                    ret_uid=it.get("uidString") or q_clean,
                                    created_at=it.get("createdAt"),
                                    expires_at=it.get("expiresAt"),
                                    avatar=it.get("avatarUrl"),
                                    dns_v2_token=v2_tok,
                                    dns_v2_url=v2_url,
                                ))
                                break
                    except Exception as e_q_uids:
                        logger.warning(f"Error checking active UIDs during lookup: {e_q_uids}")

                # 3. Nếu vẫn chưa có, gọi tra cứu chi tiết UID (cả Locket và Spotify)
                if len(results) == 0:
                    for svc in ("locket", "spotify"):
                        try:
                            ctv_res = api.check_uid_details(q_clean, svc)
                            dt = ctv_res.get("data", {}) if isinstance(ctv_res, dict) else {}
                            if (dt.get("active") is True or dt.get("status") == "ACTIVE") and (dt.get("isMine") is True):
                                pkg_info = dt.get("package") or {}
                                ret_uid = dt.get("uid") or q_clean
                                ret_user = dt.get("username") or q_clean
                                v2_tok, v2_url = api.extract_dns_v2_from_response(dt)
                                safe_suffix = (ret_uid[:8] if len(ret_uid) >= 8 else ret_user[:8]).upper()
                                ret_oid = f"CTV_{safe_suffix}"
                                results.append(self._upsert_ctv_lookup_order(
                                    ret_oid=ret_oid,
                                    product=dt.get("service") or svc,
                                    plan_name=pkg_info.get("name") or "VIP",
                                    ret_user=ret_user,
                                    ret_uid=ret_uid,
                                    created_at=dt.get("createdAt"),
                                    expires_at=dt.get("expiresAt"),
                                    avatar=dt.get("avatarUrl"),
                                    dns_v2_token=v2_tok,
                                    dns_v2_url=v2_url,
                                ))
                                break
                        except Exception:
                            pass

                # 4. Fallback sang hệ thống JayTeam nếu tài khoản đã kích hoạt bên đó
                if len(results) == 0:
                    try:
                        import jayteam_client as _jt
                        if _jt.is_configured():
                            jt_lk = _jt.public_lookup_customer(q_clean)
                            if jt_lk.get("ok") and jt_lk.get("found") and (jt_lk.get("download_url") or jt_lk.get("apk_download_url")):
                                jt_is_and = bool(jt_lk.get("is_android"))
                                jt_url = str((jt_lk.get("apk_download_url") or jt_lk.get("download_url")) if jt_is_and else (jt_lk.get("download_url") or jt_lk.get("apk_download_url"))).strip()
                                jt_u = str(jt_lk.get("username") or q_clean)
                                results.append({
                                    "order_id": f"JT_{jt_u[:8].upper()}",
                                    "memo": f"JT-{jt_u[:8].upper()}",
                                    "product": "jayteam_ext",
                                    "standalone_app": "",
                                    "standalone_app_name": "",
                                    "plan": jt_lk.get("package_code") or "VIP",
                                    "plan_label": jt_lk.get("package_name") or ("Locket Gold Android" if jt_is_and else "VIP Đa Ứng Dụng iOS"),
                                    "price": 0,
                                    "status": "done",
                                    "uid": jt_u,
                                    "display_name": jt_u,
                                    "avatar": "logo.png",
                                    "created_at": "",
                                    "expires_at": jt_lk.get("expires_at") or "",
                                    "dns_v2_token": "",
                                    "dns_v2_url": jt_url if not jt_is_and else None,
                                    "download_url": jt_url,
                                    "direct_safari_url": jt_url,
                                    "dns_link": jt_url,
                                    "apk_download_url": jt_lk.get("apk_download_url") or "",
                                    "is_jayteam_ext": True,
                                    "is_android": jt_is_and,
                                    "jayteam_platform": "android" if jt_is_and else "ios",
                                    "jayteam_apps": list(jt_lk.get("allowed_apps") or []),
                                    "studio_url": None,
                                    "contact_admin": False,
                                    "apps_addon_apps": [],
                                    "apps_addon_badges": [],
                                    "can_upgrade_apps": False,
                                    "upgrade_target": "",
                                })
                    except Exception:
                        pass

            results.sort(key=lambda x: x.get("created_at", ""), reverse=True)
            self._send_json(200, {"ok": True, "orders": results[:5]})
            return

        # API Tạo Mã QR Code động định dạng PNG từ link tải / dữ liệu bất kỳ
        if path == "/api/qr":
            raw_data = params.get("data", [""])[0].strip()
            if not raw_data:
                self._send_json(400, {"ok": False, "error": "Thiếu tham số data"})
                return
            if len(raw_data) > 1024:
                self._send_json(400, {"ok": False, "error": "Dữ liệu mã QR vượt quá 1024 ký tự"})
                return
            try:
                bio = utils.generate_qr_code(raw_data)
                qr_bytes = bio.getvalue()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(qr_bytes)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self._send_cors_headers()
                self.end_headers()
                self._write_body(qr_bytes)
            except Exception as e:
                self._send_json(500, {"ok": False, "error": f"Lỗi tạo mã QR: {e}"})
            return

        # Phục vụ Trang Quản Trị Web App (admin.html)
        if path in ("/admin", "/admin.html"):
            admin_path = os.path.join(os.path.dirname(__file__), "admin.html")
            if os.path.exists(admin_path):
                with open(admin_path, "r", encoding="utf-8") as f:
                    html_bytes = _protect_html_response(f.read())
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html_bytes)))
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
                self.send_header("Pragma", "no-cache")
                self.send_header("Expires", "0")
                self._send_cors_headers(frame_options="SAMEORIGIN")
                self.end_headers()
                self._write_body(html_bytes)
                return
            else:
                self._send_json(404, {"ok": False, "error": "admin.html not found"})
                return

        # Phục vụ Cổng CTV Cấp 2 nội bộ (/ctv2)
        if path in ("/ctv2", "/ctv2.html"):
            ctv2_path = os.path.join(os.path.dirname(__file__), "ctv2.html")
            if os.path.exists(ctv2_path):
                with open(ctv2_path, "r", encoding="utf-8") as f:
                    html_bytes = _protect_html_response(f.read())
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html_bytes)))
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
                self._send_cors_headers(frame_options="SAMEORIGIN")
                self.end_headers()
                self._write_body(html_bytes)
                return
            self._send_json(404, {"ok": False, "error": "ctv2.html not found"})
            return

        # Các API GET mới của Super Admin Control Center (RBAC)
        if path.startswith("/api/admin/") and admin_api.handle_admin_get(self, path, params):
            return

        # API Admin: Lấy thông tin đồng bộ API CTV & Gói cước
        if path in ("/api/admin/api_info", "/api/admin/uid/search"):
            def _normalize_uid_items(raw_items: list, live_resolve_limit: int = 12) -> list[dict]:
                out = []
                order_av_map = _build_order_avatar_map()
                live_left = max(0, int(live_resolve_limit or 0))
                for it in (raw_items or []):
                    if not isinstance(it, dict):
                        continue
                    itc = dict(it)
                    av_raw = str(itc.get("avatarUrl") or itc.get("avatar") or "").strip()
                    it_uid = str(itc.get("uidString") or itc.get("uid") or "").strip()
                    it_uname = str(itc.get("username") or "").strip()
                    it_svc = str(itc.get("service") or ("spotify" if str(itc.get("packageCode") or "").upper().startswith("SP") else "locket")).lower()
                    if _is_valid_customer_avatar(av_raw):
                        resolved_av = api._resolve_upstream_asset_url(av_raw)
                        av_proxied = _proxy_media_url(resolved_av) or resolved_av
                    else:
                        av_proxied, _ = _resolve_customer_avatar_url(
                            uid=it_uid,
                            username=it_uname,
                            service=it_svc,
                            order_avatar_map=order_av_map,
                            allow_live_resolve=False,
                        )
                        if not av_proxied and live_left > 0:
                            av_proxied, _ = _resolve_customer_avatar_url(
                                uid=it_uid,
                                username=it_uname,
                                service=it_svc,
                                allow_live_resolve=True,
                            )
                            live_left -= 1
                    itc["avatarUrl"] = av_proxied
                    v2_tok, v2_url = api.extract_dns_v2_from_response(itc)
                    if v2_tok and not itc.get("dnsV2Token"):
                        itc["dnsV2Token"] = v2_tok
                    if v2_url and not itc.get("dnsV2ProfileUrl"):
                        itc["dnsV2ProfileUrl"] = v2_url
                    elif not itc.get("dnsV2ProfileUrl"):
                        itc["dnsV2ProfileUrl"] = api.build_dns_v2_url(v2_tok, "")
                    out.append(itc)
                return out

            if path == "/api/admin/uid/search":
                if not self._require_permission("api_ops", params=params):
                    return
                q_val = params.get("q", [""])[0].strip()
                svc_val = params.get("service", ["locket"])[0].strip().lower()
                if svc_val not in ("locket", "spotify"):
                    svc_val = "locket"
                try:
                    items = _normalize_uid_items(api.search_uid_list(q_val, service=svc_val, page=1, page_size=50, force_refresh=True))
                    self._send_json(200, {"ok": True, "items": items, "total": len(items), "service": svc_val})
                except Exception as e_s:
                    self._send_json(400, {"ok": False, "error": str(e_s)})
                return

            if not self._require_permission("api_ops", params=params):
                return
            svc_filter = params.get("service", ["all"])[0].strip().lower()
            if svc_filter not in ("all", "spotify", "locket", "filter"):
                svc_filter = "all"
            try:
                acc = api.get_account_info().get("data", {})
            except Exception as e:
                acc = {"error": str(e), "balanceCoin": 0}

            try:
                pkgs = api.get_packages(svc_filter).get("data", [])
            except Exception as e:
                pkgs = []

            codes = list(db.get_codes().values())
            try:
                activated_uids = _normalize_uid_items(api.get_activated_uids())
            except Exception:
                activated_uids = []

            self._send_json(200, {
                "ok": True,
                "service": svc_filter,
                "account": acc,
                "packages": pkgs,
                "codes": codes,
                "activated_uids": activated_uids,
                "api_base_url": config.API_BASE_URL,
                "dns_combo_url": getattr(config, "DNS_COMBO_URL", ""),
            })
            return

        # API Admin: Tải file .mobileconfig V2 trực tiếp theo UID hoặc dnsV2Token (GET /api/profile/v2)
        if path == "/api/admin/uid/profile_v2":
            if not self._require_permission("api_ops", params=params):
                return
            uid_q = params.get("uid", [""])[0].strip()
            tok_q = params.get("token", [""])[0].strip()
            if not uid_q and not tok_q:
                self._send_json(400, {"ok": False, "error": "Thiếu uid hoặc token DNS V2"})
                return
            profile_bytes = api.download_profile_v2(uid=uid_q, token=tok_q)
            if profile_bytes:
                safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", uid_q or tok_q).strip("_") or "V2"
                self.send_response(200)
                self.send_header("Content-Type", "application/x-apple-aspen-config")
                self.send_header("Content-Disposition", f'attachment; filename="AloPremiumShop_{safe_name}.mobileconfig"')
                self.send_header("Content-Length", str(len(profile_bytes)))
                self.send_header("Cache-Control", "no-store")
                self._send_cors_headers(frame_options="SAMEORIGIN")
                self.end_headers()
                self.wfile.write(profile_bytes)
                return
            self._send_json(404, {"ok": False, "error": "Không tải được profile V2 từ máy chủ CTV"})
            return

        # API Admin: Xem trạng thái Bật/Tắt từng App của UID hoặc toàn CTV (GET /api/uid/apps?scope=all)
        if path == "/api/admin/uid/apps":
            if not self._require_permission("api_ops", params=params):
                return
            scope_q = (params.get("scope", [""])[0] or "").strip().lower()
            uid_q = (params.get("uidString", [""])[0] or params.get("uid", [""])[0]).strip()
            if uid_q == "---":
                uid_q = ""
            tok_q = params.get("token", [""])[0].strip()
            try:
                res = api.get_uid_apps(uid_string=uid_q, token=tok_q, scope=scope_q)
                self._send_json(200, {
                    "ok": True,
                    "scope": res.get("scope") or scope_q,
                    "uidString": res.get("uidString") or uid_q,
                    "apps": res.get("apps", []),
                    "data": res.get("raw", {}),
                })
            except Exception as e_app:
                sc = getattr(e_app, "status_code", None)
                self._send_json(sc if isinstance(sc, int) and 400 <= sc < 600 else 400, {"ok": False, "error": str(e_app)})
            return

        # API Admin: Lịch sử trừ / hoàn Coin trên Web Chính (locket.2707226.xyz)
        if path == "/api/admin/ctv/coin_history":
            if not self._require_permission("api_ops", params=params):
                return
            force_q = str(params.get("refresh", [""])[0] or "").strip().lower() in ("1", "true", "yes")
            try:
                limit_q = int(params.get("limit", ["500"])[0] or 500)
            except (TypeError, ValueError):
                limit_q = 500
            try:
                import order_service
                res = order_service.build_ctv_coin_history(force_refresh=force_q, limit=limit_q)
                self._send_json(200, res)
            except Exception as e_ch:
                self._send_json(500, {"ok": False, "error": str(e_ch)})
            return

        # API Admin: Đọc toàn bộ cấu hình từ API phụ Jayteam CTV (locket.jayteam.click)
        if path == "/api/admin/jayteam/overview":
            if not self._require_permission("api_ops", params=params):
                return
            import jayteam_client
            force_ref = str(params.get("refresh", [""])[0] or "").strip().lower() in ("1", "true", "yes")
            self._send_json(200, jayteam_client.get_full_overview(force_refresh=force_ref))
            return

        if path == "/api/admin/jayteam/lookup":
            if not self._require_permission("api_ops", params=params):
                return
            import jayteam_client
            uname = str(params.get("username", [""])[0] or "").strip()
            self._send_json(200, jayteam_client.lookup_customer(uname))
            return

        if path == "/api/jayteam/ext-quote":
            raw_apps = str(params.get("apps", [""])[0] or "").strip()
            dur = str(params.get("duration", ["180d"])[0] or "180d").strip()
            plat = str(params.get("platform", ["ios"])[0] or "ios").strip()
            uname = str(params.get("username", [""])[0] or "").strip().lstrip("@")
            jt_cfg = db.get_jayteam_ext_config(public_only=False)
            legacy_info = {"is_legacy": False, "source": "none"}
            if uname and jt_cfg.get("legacy_migration_enabled", True):
                legacy_info = db.check_legacy_2707226_active(uname)
            res_q = db.calc_jayteam_ext_price(
                raw_apps,
                dur,
                cfg=jt_cfg,
                platform=plat,
                legacy_active=bool(legacy_info.get("is_legacy")),
                legacy_plan_key=str(legacy_info.get("plan_key") or ""),
                ios_mode=str(params.get("ios_mode", ["4in1"])[0] or "4in1").strip(),
            )
            if isinstance(res_q, dict):
                res_q["legacy_info"] = legacy_info
            self._send_json(200 if res_q.get("ok") else 400, res_q)
            return

        if path == "/api/admin/jayteam/ext-config":
            if not self._require_permission("prices", params=params):
                return
            self._send_json(200, {"ok": True, "config": db.get_jayteam_ext_config(public_only=False)})
            return

        if path == "/api/admin/jayteam/users":
            if not self._require_permission("api_ops", params=params):
                return
            import jayteam_client
            q_s = str(params.get("search", [""])[0] or "").strip()
            pg = int(params.get("page", ["1"])[0] or 1)
            lim = int(params.get("limit", ["25"])[0] or 25)
            self._send_json(200, jayteam_client.list_ctv_users(search=q_s, page=pg, limit=lim))
            return

        if path == "/api/jayteam/public-lookup":
            import jayteam_client
            uname = str(params.get("username", [""])[0] or "").strip().lstrip("@")
            if len(uname) < 2:
                self._send_json(400, {"ok": False, "error": "Vui lòng nhập username hợp lệ (tối thiểu 2 ký tự)."})
                return
            res_p = jayteam_client.public_lookup_customer(uname)
            self._send_json(200 if res_p.get("ok") else 404, res_p)
            return

        if path == "/api/admin/jayteam/order-lookup":
            if not self._require_permission("api_ops", params=params):
                return
            import jayteam_client
            idem = str(params.get("idempotency_key", [""])[0] or "").strip()
            uname = str(params.get("username", [""])[0] or "").strip()
            self._send_json(200, jayteam_client.lookup_order(idempotency_key=idem, username=uname))
            return

        if path == "/api/admin/jayteam/user-status":
            if not self._require_permission("api_ops", params=params):
                return
            import jayteam_client
            uname = str(params.get("username", [""])[0] or "").strip()
            res_st = jayteam_client.get_user_status(uname)
            self._send_json(200 if res_st.get("ok") else 400, res_st)
            return

        if path == "/api/admin/jayteam/frames":
            if not self._require_permission("api_ops", params=params):
                return
            import jayteam_client
            res_fr = jayteam_client.list_ctv_frames()
            self._send_json(200 if res_fr.get("ok") else 400, res_fr)
            return

        if path == "/api/admin/ctv2/overview":
            if not self._require_permission("api_ops", params=params):
                return
            self._send_json(200, {"ok": True, **db.get_ctv2_overview()})
            return

        if path == "/api/admin/jayteam/quote":
            if not self._require_permission("api_ops", params=params):
                return
            import jayteam_client
            uname = str(params.get("username", [""])[0] or "").strip()
            pkg = str(params.get("package", ["30d"])[0] or "30d").strip()
            tier = str(params.get("service_tier", ["4in1"])[0] or "4in1").strip()
            plat = str(params.get("platform", ["ios"])[0] or "ios").strip()
            raw_apps = str(params.get("apps", [""])[0] or "").strip()
            allowed_apps = [x.strip().lower() for x in raw_apps.split(",") if x.strip()] if raw_apps else None
            merge = str(params.get("merge_apps", ["true"])[0] or "true").strip().lower() not in ("0", "false", "no")
            self._send_json(200, jayteam_client.get_activation_quote(
                username=uname, package=pkg, service_tier=tier, merge_apps=merge, platform=plat, allowed_apps=allowed_apps
            ))
            return

        # API Admin: Tổng quan Tính Năng CTV (Frames, Brand Captions, Filters LUT)
        if path == "/api/admin/ctv/overview":
            if not self._require_permission("api_ops", params=params):
                return
            frames_data = {}
            captions_data = {}
            filters_data = {}
            acc_data = {}
            errors = {}
            try:
                acc_data = api.get_account_info().get("data", {})
            except Exception as e_acc:
                errors["account"] = str(e_acc)
            try:
                frames_data = api.ctv_get_frames(force_refresh=True)
            except Exception as e_fr:
                errors["frames"] = str(e_fr)
            try:
                captions_data = api.ctv_get_captions()
            except Exception as e_cp:
                errors["captions"] = str(e_cp)
            try:
                filters_data = api.ctv_get_filters(force_refresh=True)
            except Exception as e_fl:
                errors["filters"] = str(e_fl)

            sample_luts_admin = []
            for it in (filters_data.get("sampleLuts", []) or []):
                if isinstance(it, dict):
                    itc = dict(it)
                    if itc.get("iconUrl"):
                        itc["iconUrl"] = _proxy_media_url(itc["iconUrl"])
                    if itc.get("icon"):
                        itc["icon"] = _proxy_media_url(itc["icon"])
                    sample_luts_admin.append(itc)

            custom_luts_admin = []
            for cf in (filters_data.get("customFilters", []) or []):
                if isinstance(cf, dict):
                    cfc = dict(cf)
                    if cfc.get("iconUrl"):
                        cfc["iconUrl"] = _proxy_media_url(cfc["iconUrl"])
                    if cfc.get("icon"):
                        cfc["icon"] = _proxy_media_url(cfc["icon"])
                    custom_luts_admin.append(cfc)

            self._send_json(200, {
                "ok": True,
                "account": acc_data,
                "balanceCoin": acc_data.get("balanceCoin"),
                "frames": frames_data.get("frames", []),
                "framesExpiresAt": frames_data.get("expiresAt"),
                "captions": captions_data.get("captions", []),
                "captionsMode": captions_data.get("mode", "brand"),
                "captionsExpiresAt": captions_data.get("expiresAt"),
                "sampleLuts": sample_luts_admin,
                "customFilters": custom_luts_admin,
                "filtersExpiresAt": filters_data.get("expiresAt"),
                "errors": errors,
            })
            return

        # API Admin: Tra cứu Caption CTV hoặc theo UID khách hàng
        if path == "/api/admin/ctv/captions":
            if not self._require_permission("api_ops", params=params):
                return
            uid_q = params.get("uid", [""])[0].strip()
            try:
                res = api.ctv_get_captions(uid=uid_q)
                self._send_json(200, res)
            except Exception as e_c:
                self._send_json(400, {"ok": False, "error": str(e_c)})
            return

        # API Admin: Tra cứu thư viện 446+ Apple SF Symbols (GET /api/v1/ctv/captions/symbols)
        if path == "/api/admin/ctv/symbols":
            if not self._require_permission("api_ops", params=params):
                return
            cat_q = params.get("category", ["all"])[0].strip()
            q_sym = params.get("q", [""])[0].strip()
            try:
                sym_data = api.ctv_get_symbols(category=cat_q, q=q_sym, force_refresh=False)
                if isinstance(sym_data, dict) and isinstance(sym_data.get("symbols"), list):
                    sym_copy = dict(sym_data)
                    masked_syms = []
                    for s in sym_data["symbols"]:
                        if isinstance(s, dict):
                            sc = dict(s)
                            if sc.get("previewUrl"):
                                sc["previewUrl"] = _proxy_media_url(sc["previewUrl"])
                            if sc.get("url"):
                                sc["url"] = _proxy_media_url(sc["url"])
                            masked_syms.append(sc)
                        else:
                            masked_syms.append(s)
                    sym_copy["symbols"] = masked_syms
                    sym_data = sym_copy
                self._send_json(200, sym_data)
            except Exception as e_sym:
                self._send_json(400, {"ok": False, "error": str(e_sym)})
            return

        # API Admin: Lấy trạng thái & báo cáo tính năng mới đồng bộ từ locket.2707226.xyz
        if path == "/api/admin/upstream_sync_status":
            if not self._require_permission("api_ops", params=params):
                return
            from order_service import get_last_upstream_sync_report
            rep = dict(get_last_upstream_sync_report())
            rep.pop("snapshot", None)
            rep.pop("approved_snapshot", None)
            self._send_json(200, rep)
            return

        # API Admin: Lấy danh sách đơn hàng (Hỗ trợ lọc đa điều kiện & phân trang)
        if path == "/api/admin/orders":
            if not self._require_permission("orders", params=params):
                return
            all_orders = list(db.get_orders().values())
            all_orders.sort(key=lambda x: x.get("created_at", ""), reverse=True)

            st_filter = str(params.get("status", ["all"])[0] or "all").strip().lower()
            prod_filter = str(params.get("product", ["all"])[0] or "all").strip().lower()
            q = str(params.get("q", [""])[0] or "").strip().lower()
            d_from = str(params.get("date_from", [""])[0] or "").strip()
            d_to = str(params.get("date_to", [""])[0] or "").strip()
            has_paging = any(k in params for k in ("page", "limit", "status", "product", "q", "date_from", "date_to"))

            filtered = []
            for o in all_orders:
                st = str(o.get("status") or "").lower()
                if st_filter == "pending" and st not in ("pending", "waiting_payment", "pending_approval", "paid_review"):
                    continue
                elif st_filter == "done" and st != "done":
                    continue
                elif st_filter == "rejected" and st not in ("cancelled", "rejected", "failed"):
                    continue
                elif st_filter not in ("all", "pending", "done", "rejected", "") and st != st_filter:
                    continue

                if prod_filter not in ("all", "") and str(o.get("product") or "").lower() != prod_filter:
                    continue

                created_day = str(o.get("created_at") or "")[:10]
                if d_from and created_day and created_day < d_from:
                    continue
                if d_to and created_day and created_day > d_to:
                    continue

                if q:
                    hay = " ".join([
                        str(o.get("order_id", "")),
                        str(o.get("username", "")),
                        str(o.get("display_name", "")),
                        str(o.get("uid", "")),
                        str(o.get("tx_id", "")),
                    ]).lower()
                    if q not in hay:
                        continue
                filtered.append(o)

            if not has_paging:
                self._send_json(200, {"ok": True, "orders": filtered[:50], "total": len(filtered)})
                return

            page = max(1, int(params.get("page", ["1"])[0] or 1))
            limit = max(1, min(200, int(params.get("limit", ["30"])[0] or 30)))
            start = (page - 1) * limit
            total = len(filtered)
            self._send_json(200, {
                "ok": True,
                "orders": filtered[start:start + limit],
                "total": total,
                "page": page,
                "limit": limit,
                "total_pages": max(1, (total + limit - 1) // limit),
            })
            return

        # API Admin: Lấy danh sách bảng giá & mã gói (kèm cấu hình Banner, Combo Addon & Ẩn/Hiện sản phẩm)
        if path == "/api/admin/prices":
            if not self._require_permission("prices", params=params):
                return
            sys_cfg = db.get_system_settings()
            self._send_json(200, {
                "ok": True,
                "products": db.get_all_admin_pricing(),
                "custom_prices": db.get_custom_prices(),
                "addon_combo_discount": db.get_addon_combo_config(),
                "all_in_one_catalog": config.build_all_in_one_public_catalog(_is_aio_component_enabled),
                "locket_pair_bundle_prices": db.get_locket_pair_bundle_config(),
                "disabled_products": sys_cfg.get("disabled_products", []),
                "banner": db.get_banner_config(),
                "free_enabled": db.is_free_tier_enabled(),
                "product_cards": db.get_product_cards_content(),
                "vip_info_packages": db.get_vip_info_packages_merged(),
            })
            return

        # API Admin: Lấy danh sách mã giảm giá
        if path == "/api/admin/codes":
            if not self._require_permission("codes", params=params):
                return
            codes = list(db.get_codes().values())
            self._send_json(200, {"ok": True, "codes": codes})
            return

        # API Admin: Thống kê doanh thu & tổng quan toàn diện
        if path == "/api/admin/stats":
            if not self._require_permission("analytics", params=params):
                return

            orders = list(db.get_orders().values())
            users = db.get_users()
            codes = list(db.get_codes().values())
            done_orders = [o for o in orders if o.get("status") == "done"]
            waiting_payment_orders = [o for o in orders if o.get("status") in db.UNPAID_ORDER_STATUSES]
            paid_review_orders = [o for o in orders if o.get("status") == "paid_review"]
            pending_orders = [o for o in orders if o.get("status") in (*db.UNPAID_ORDER_STATUSES, "paid_review")]
            failed_orders = [o for o in orders if o.get("status") == "failed"]
            rejected_orders = [o for o in orders if o.get("status") in ("cancelled", "rejected", "failed")]

            total_revenue = sum(o.get("price", 0) for o in done_orders)
            vn_tz = timezone(timedelta(hours=7))
            now = datetime.now(vn_tz)
            today_date = now.date()
            yesterday_date = today_date - timedelta(days=1)
            week_start_date = today_date - timedelta(days=today_date.weekday())
            month_start_date = today_date.replace(day=1)
            last_month_end_date = month_start_date - timedelta(days=1)
            last_month_start_date = last_month_end_date.replace(day=1)
            mtd_cutoff_day = min(today_date.day, last_month_end_date.day)
            last_month_mtd_end_date = last_month_start_date.replace(day=mtd_cutoff_day)

            def _ord_dt(o, prefer_done=True):
                raw_ts = (o.get("done_at") or o.get("created_at")) if prefer_done else (o.get("created_at") or o.get("done_at"))
                ms = _parse_order_ts_ms(raw_ts)
                if ms is not None:
                    return datetime.fromtimestamp(ms / 1000.0, tz=vn_tz)
                return None

            def _prod_bucket(prod: str) -> str:
                p = str(prod or "").lower()
                if p == "locket":
                    return "locket"
                if p == "spotify":
                    return "spotify"
                if p in ("combo", "locket_spotify"):
                    return "combo"
                if p == "locket_ai":
                    return "locket_ai"
                if p in ("filter_topup", "caption_pack", "studio_caption", "apps_upgrade"):
                    return "addons"
                return "other"

            today_orders = []
            yesterday_orders = []
            week_orders = []
            month_orders = []
            last_month_orders = []
            last_month_mtd_orders = []
            for o in done_orders:
                dt = _ord_dt(o, prefer_done=True)
                if not dt:
                    continue
                d = dt.date()
                if d == today_date:
                    today_orders.append(o)
                if d == yesterday_date:
                    yesterday_orders.append(o)
                if d >= week_start_date:
                    week_orders.append(o)
                if d >= month_start_date:
                    month_orders.append(o)
                elif last_month_start_date <= d <= last_month_end_date:
                    last_month_orders.append(o)
                    if d <= last_month_mtd_end_date:
                        last_month_mtd_orders.append(o)

            today_revenue = sum(o.get("price", 0) for o in today_orders)
            yesterday_revenue = sum(o.get("price", 0) for o in yesterday_orders)
            week_revenue = sum(o.get("price", 0) for o in week_orders)
            month_revenue = sum(o.get("price", 0) for o in month_orders)
            last_month_revenue = sum(o.get("price", 0) for o in last_month_orders)
            last_month_mtd_revenue = sum(o.get("price", 0) for o in last_month_mtd_orders)

            total_coin_spent = round(sum(float(o.get("ctv_cost_coin", 0) or 0) for o in done_orders), 2)
            month_coin_spent = round(sum(float(o.get("ctv_cost_coin", 0) or 0) for o in month_orders), 2)
            waiting_payment_amount = sum(o.get("price", 0) for o in waiting_payment_orders)

            # Biểu đồ 7 ngày gần nhất (từ hôm nay lùi 6 ngày)
            weekday_names = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"]
            day_buckets = {}
            day_keys = []
            for offset in range(6, -1, -1):
                d = today_date - timedelta(days=offset)
                ds = d.strftime("%Y-%m-%d")
                day_keys.append(ds)
                day_buckets[ds] = {
                    "date": ds,
                    "label": "Hôm nay" if offset == 0 else weekday_names[d.weekday()],
                    "short_date": d.strftime("%d/%m"),
                    "count": 0,
                    "revenue": 0,
                    "locket": 0,
                    "spotify": 0,
                    "combo": 0,
                    "locket_ai": 0,
                    "addons": 0,
                }

            for o in done_orders:
                dt = _ord_dt(o, prefer_done=True)
                if not dt:
                    continue
                ds = dt.strftime("%Y-%m-%d")
                if ds in day_buckets:
                    b = day_buckets[ds]
                    b["count"] += 1
                    b["revenue"] += int(o.get("price", 0) or 0)
                    pb = _prod_bucket(o.get("product"))
                    if pb in b:
                        b[pb] += 1

            last_7_days = [day_buckets[k] for k in day_keys]
            last_7_days_count = sum(d["count"] for d in last_7_days)
            last_7_days_revenue = sum(d["revenue"] for d in last_7_days)

            buying_user_ids = {o.get("user_id") for o in done_orders if o.get("user_id") is not None}
            codes_used_total = sum(int(c.get("used_count", 0) or 0) for c in codes)

            locket_done = [o for o in done_orders if o.get("product") == "locket"]
            spotify_done = [o for o in done_orders if o.get("product") == "spotify"]
            combo_done = [o for o in done_orders if o.get("product") in ("combo", "locket_spotify")]
            ai_done = [o for o in done_orders if o.get("product") == "locket_ai"]
            addon_done = [o for o in done_orders if o.get("product") in ("filter_topup", "caption_pack", "studio_caption", "apps_upgrade")]

            self._send_json(200, {
                "ok": True,
                "stats": {
                    "total_revenue": total_revenue,
                    "today_revenue": today_revenue,
                    "today_count": len(today_orders),
                    "yesterday_revenue": yesterday_revenue,
                    "yesterday_count": len(yesterday_orders),
                    "week_revenue": week_revenue,
                    "week_count": len(week_orders),
                    "month_revenue": month_revenue,
                    "month_count": len(month_orders),
                    "month_label": now.strftime("T%m/%Y"),
                    "last_month_revenue": last_month_revenue,
                    "last_month_count": len(last_month_orders),
                    "last_month_label": last_month_start_date.strftime("T%m/%Y"),
                    "last_month_mtd_revenue": last_month_mtd_revenue,
                    "last_month_mtd_count": len(last_month_mtd_orders),
                    "last_month_mtd_label": f"{last_month_start_date.strftime('%d/%m')}-{last_month_mtd_end_date.strftime('%d/%m')}",
                    "total_coin_spent": total_coin_spent,
                    "month_coin_spent": month_coin_spent,
                    "total_orders": len(orders),
                    "done_count": len(done_orders),
                    "pending_count": len(pending_orders),
                    "waiting_payment_count": len(waiting_payment_orders),
                    "waiting_payment_amount": waiting_payment_amount,
                    "paid_review_count": len(paid_review_orders),
                    "failed_count": len(failed_orders),
                    "need_action_count": len(paid_review_orders) + len(failed_orders),
                    "rejected_count": len(rejected_orders),
                    "total_users": len(users),
                    "buying_users_count": len(buying_user_ids),
                    "codes_count": len(codes),
                    "codes_used_total": codes_used_total,
                    "last_7_days": last_7_days,
                    "last_7_days_count": last_7_days_count,
                    "last_7_days_revenue": last_7_days_revenue,
                    "locket": {
                        "count": len(locket_done),
                        "revenue": sum(o.get("price", 0) for o in locket_done)
                    },
                    "spotify": {
                        "count": len(spotify_done),
                        "revenue": sum(o.get("price", 0) for o in spotify_done)
                    },
                    "combo": {
                        "count": len(combo_done),
                        "revenue": sum(o.get("price", 0) for o in combo_done)
                    },
                    "locket_ai": {
                        "count": len(ai_done),
                        "revenue": sum(o.get("price", 0) for o in ai_done)
                    },
                    "addons": {
                        "count": len(addon_done),
                        "revenue": sum(o.get("price", 0) for o in addon_done)
                    }
                }
            })
            return

        # API Admin: Danh sách khách hàng & chi tiêu (Hỗ trợ tìm kiếm & phân trang)
        if path == "/api/admin/users":
            if not self._require_permission("users", params=params):
                return

            raw_users = db.get_users()
            orders = list(db.get_orders().values())
            notes_map = db.get_all_user_notes()

            user_spending = {}
            user_orders_count = {}
            for o in orders:
                uid = o.get("user_id")
                try:
                    uid_int_chk = int(uid or 0)
                except (TypeError, ValueError):
                    uid_int_chk = 0
                if uid_int_chk > 0 and o.get("status") == "done":
                    user_orders_count[uid_int_chk] = user_orders_count.get(uid_int_chk, 0) + 1
                    user_spending[uid_int_chk] = user_spending.get(uid_int_chk, 0) + int(o.get("price", 0) or 0)

            q = str(params.get("q", [""])[0] or "").strip().lower()
            status_f = str(params.get("status", ["all"])[0] or "all").strip().lower()

            user_list = []
            for uid_str, u in raw_users.items():
                try:
                    uid_int = int(uid_str)
                except Exception:
                    uid_int = 0
                if uid_int <= 0:
                    continue
                banned, b_reason = db.is_banned(uid_str)
                if status_f == "banned" and not banned:
                    continue
                if status_f == "active" and banned:
                    continue
                note_rec = notes_map.get(str(uid_str), {})
                rec = {
                    "user_id": uid_str,
                    "username": u.get("username", "") or "Ẩn danh",
                    "first_name": u.get("first_name", "") or "",
                    "joined_at": u.get("joined_at", ""),
                    "orders_count": user_orders_count.get(uid_int, 0),
                    "total_spent": user_spending.get(uid_int, 0),
                    "is_banned": banned,
                    "ban_reason": b_reason,
                    "support_status": note_rec.get("support_status", "normal"),
                    "has_note": bool(note_rec.get("note")),
                }
                if q:
                    hay = f"{uid_str} {rec['username']} {rec['first_name']}".lower()
                    if q not in hay:
                        continue
                user_list.append(rec)

            user_list.sort(key=lambda x: x.get("total_spent", 0), reverse=True)
            total = len(user_list)
            has_paging = any(k in params for k in ("page", "limit", "q", "status"))
            if not has_paging:
                self._send_json(200, {"ok": True, "users": user_list[:100], "total": total})
                return
            page = max(1, int(params.get("page", ["1"])[0] or 1))
            limit = max(1, min(200, int(params.get("limit", ["30"])[0] or 30)))
            start = (page - 1) * limit
            self._send_json(200, {
                "ok": True,
                "users": user_list[start:start + limit],
                "total": total,
                "page": page,
                "limit": limit,
                "total_pages": max(1, (total + limit - 1) // limit),
            })
            return

        # API Admin: Thông tin cấu hình hệ thống (chỉ quyền system_settings / SUPER_ADMIN)
        if path == "/api/admin/system_info":
            if not self._require_permission("system_settings", params=params):
                return

            self._send_json(200, {
                "ok": True,
                "info": {
                    **_get_bank_public_info(),
                    "thueapibank_api_url": _get_safe_bank_gateway_label(),
                    "bot_username": "@AloPremiumShop_Bot",
                    "domain": getattr(config, "WEBSITE_URL", "https://alopremium.shop"),
                    "bank_api_connected": bool(getattr(config, "THUEAPIBANK_TOKEN", "")),
                    "api_base_url": getattr(config, "API_BASE_URL", "https://locket.2707226.xyz"),
                    "dns_combo_url": getattr(config, "DNS_COMBO_URL", "https://doh.2707226.xyz/alopremiumshop"),
                    "support_phone": getattr(config, "SUPPORT_PHONE", "0345222802"),
                    "support_telegram": getattr(config, "SUPPORT_TELEGRAM", "https://t.me/nguyennhuquynh28"),
                    "free_caption_quota": int(getattr(config, "FREE_CAPTION_QUOTA", 5) or 5),
                    "admin_count": len(getattr(config, "ADMIN_IDS", [])),
                    "users_count": len(db.get_users()),
                    "orders_count": len(db.get_orders()),
                    "free_enabled": db.is_free_tier_enabled(),
                    "server_status": "ONLINE 24/7"
                }
            })
            return

        # 7. Phục vụ Trang chủ Web App (index.html) & các đường dẫn Tab sạch (SPA routing)
        norm_page_path = (path.rstrip("/") or "/").lower()
        if norm_page_path in (
            "/",
            "/index.html",
            "/locketngon",
            "/locketngon.html",
            "/mua-goi",
            "/combo-vip",
            "/ext",
            "/tinh-nang",
            "/studio",
            "/tra-cuu",
            "/reset",
            "/cai-dat",
            "/nhom-zalo",
            "/goi-free",
            "/free",
        ):
            sys_cfg = db.get_system_settings()
            if not sys_cfg.get("website_enabled", True) or sys_cfg.get("maintenance_mode", False):
                maint_bytes = admin_api.render_maintenance_html(sys_cfg)
                self.send_response(503)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(maint_bytes)))
                self.send_header("Cache-Control", "no-store")
                self._send_cors_headers(frame_options="SAMEORIGIN")
                self.end_headers()
                self._write_body(maint_bytes)
                return
            index_path = os.path.join(os.path.dirname(__file__), "index.html")
            if os.path.exists(index_path):
                etag_idx, plain_idx, gz_idx = _get_cached_index_payload(index_path, sys_cfg)
                if self._matches_if_none_match(etag_idx):
                    self._send_not_modified(etag_idx, "public, max-age=0, must-revalidate", vary_encoding=True)
                    return
                is_gzip = ("gzip" in str(self.headers.get("Accept-Encoding") or "").lower()) and (gz_idx is not plain_idx)
                html_bytes = gz_idx if is_gzip else plain_idx
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html_bytes)))
                self.send_header("ETag", etag_idx)
                if is_gzip:
                    self.send_header("Content-Encoding", "gzip")
                    self.send_header("Vary", "Accept-Encoding")
                self.send_header("Cache-Control", "public, max-age=0, must-revalidate")
                self._send_cors_headers(frame_options="SAMEORIGIN")
                self.end_headers()
                self._write_body(html_bytes)
                return
            else:
                fallback_msg = b"AloPremium.shop Web Storefront is ready."
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(fallback_msg)))
                self.end_headers()
                self._write_body(fallback_msg)
                return

        # Mặc định 404
        self._send_json(404, {"ok": False, "error": "Endpoint not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        params = parse_qs(parsed.query)
        client_ip = self._get_client_ip()

        # Kiểm tra Rate Limit cho các API POST (tách riêng cho webhook Zalo, đăng nhập Admin và phiên Admin đã xác thực)
        if path == "/api/admin/login":
            allowed, reason = check_ip_rate_limit(f"admin_login:{client_ip}", max_requests=30, window_secs=60)
            if not allowed:
                self._send_json(429, {"ok": False, "error": reason})
                return
        elif path.startswith("/api/admin/") and self._has_valid_admin_session():
            allowed, reason = check_ip_rate_limit(f"admin_post:{client_ip}", max_requests=300, window_secs=60)
            if not allowed:
                self._send_json(429, {"ok": False, "error": reason})
                return
        elif path != "/api/zalo_webhook":
            try:
                rl_post = int(db.get_system_settings().get("rate_limit_post_per_min", 40) or 40)
            except Exception:
                rl_post = 40
            allowed, reason = check_ip_rate_limit(client_ip, max_requests=rl_post, window_secs=60)
            if not allowed:
                self._send_json(429, {"ok": False, "error": reason})
                return

        # Xử lý riêng Upload Multipart/JSON cho file 3D LUT (.cube) trước khi đọc body JSON
        ctype = self.headers.get("Content-Type", "")
        if path == "/api/admin/ctv/filters/upload" and "multipart/form-data" in ctype.lower():
            if not self._require_permission("api_ops", params=params, require_csrf=True):
                return
            try:
                fields, file_bytes, filename = self._read_multipart_form()
            except ValueError as e_mp:
                self._send_json(400, {"ok": False, "error": str(e_mp)})
                return
            if not file_bytes or not filename.lower().endswith(".cube"):
                self._send_json(400, {"ok": False, "error": "Vui lòng tải lên file 3D LUT định dạng .cube (tối đa 20MB)."})
                return
            lut_name = fields.get("name", "").strip()
            try:
                res = api.ctv_upload_filter(file_bytes=file_bytes, filename=filename, name=lut_name)
                self._audit_admin("ctv_upload_filter", "api_ops", filename, {"name": lut_name})
                self._send_json(200, res)
            except Exception as e_up:
                self._audit_admin("ctv_upload_filter", "api_ops", filename, {"error": str(e_up)}, result="error")
                self._send_json(400, {"ok": False, "error": str(e_up)})
            return

        body = self._read_json_body()

        # Webhook nhận tin nhắn từ Zalo Bot Platform (trả 200 ngay trong <2s, xử lý ở background)
        if path == "/api/zalo_webhook":
            import zalo_bot
            req_secret = str(self.headers.get("X-Bot-Api-Secret-Token", "") or "").strip()
            if not zalo_bot.verify_webhook_secret(req_secret):
                self._send_json(403, {"ok": False, "error": "Invalid Zalo Secret Token"})
                return
            threading.Thread(target=zalo_bot.handle_zalo_event, args=(body,), daemon=True).start()
            self._send_json(200, {"ok": True})
            return

        # API Admin: Đăng nhập đa tài khoản RBAC (Username+Password hoặc Super Admin PIN)
        if path == "/api/admin/login":
            allowed, reason = check_admin_pin_bruteforce(client_ip)
            if not allowed:
                self._send_json(429, {"ok": False, "error": reason})
                return
            uname = str(body.get("username", "")).strip()
            pwd = str(body.get("password", "")).strip()
            pin = str(body.get("pin", "")).strip()
            ok_auth, user_view, err_auth = adm_sec.authenticate_admin(
                username=uname, password=pwd, pin=pin, ip=client_ip
            )
            if not ok_auth or not user_view:
                record_admin_pin_result(client_ip, False)
                adm_sec.record_audit_log(
                    actor=uname or "pin_attempt", role="UNKNOWN", action="admin_login_failed",
                    module="auth", details={"reason": err_auth}, result="denied", ip=client_ip,
                )
                self._send_json(401, {"ok": False, "error": err_auth or "Thông tin đăng nhập không chính xác!"})
                return
            record_admin_pin_result(client_ip, True)
            clear_ip_rate_limit(client_ip)
            sess = adm_sec.issue_admin_session(user_view)
            adm_sec.record_audit_log(
                actor=user_view["username"], role=user_view["role"], action="admin_login",
                module="auth", details={"method": "password" if uname else "pin"}, result="ok", ip=client_ip,
            )
            self._send_json(200, {"ok": True, **sess})
            return

        # Các API POST mới của Super Admin Control Center (RBAC + CSRF)
        if path.startswith("/api/admin/") and admin_api.handle_admin_post(self, path, params, body):
            return

        # API Admin: Cập nhật thông báo ưu đãi (Banner Header Web)
        if path == "/api/admin/update_banner":
            if not self._require_permission("website", params=params, body=body, require_csrf=True):
                return
            tag = body.get("tag", "🔥 HOT ƯU ĐÃI")
            text = body.get("text", "")
            enabled = body.get("enabled", True)
            saved_banner = db.update_banner_config(tag, text, enabled)
            self._audit_admin("update_banner", "website", "banner", {"tag": tag, "enabled": enabled})
            self._send_json(200, {
                "ok": True,
                "message": "Đã cập nhật banner thông báo ưu đãi thành công!",
                "banner": saved_banner
            })
            return

        # API Admin: Bật / Tắt Gói Free 0đ (Đồng bộ Web & Bot Telegram)
        if path == "/api/admin/toggle_free":
            if not self._require_permission("website", params=params, body=body, require_csrf=True):
                return
            if "enabled" in body:
                new_state = bool(body.get("enabled"))
            else:
                new_state = not db.is_free_tier_enabled()
            saved = db.set_free_tier_enabled(new_state)
            self._audit_admin("toggle_free_tier", "website", "free_enabled", {"enabled": new_state})
            self._send_json(200, {
                "ok": True,
                "free_enabled": bool(saved.get("free_enabled", False)),
                "message": "Đã MỞ lại gói Locket Gold Free (0đ)!" if new_state else "Đã TẠM ĐÓNG gói Locket Gold Free (0đ)!",
            })
            return

        # API Admin: Cập nhật giá 1 gói cước (Đồng bộ Web & Bot)
        if path == "/api/admin/update_price":
            if not self._require_permission("prices", params=params, body=body, require_csrf=True):
                return
            product = str(body.get("product", "")).strip()
            plan = str(body.get("plan", "")).strip()
            price = body.get("price")
            if not product or not plan or price is None:
                self._send_json(400, {"ok": False, "error": "Thiếu product, plan hoặc price"})
                return
            try:
                price = int(price)
                if price < 0:
                    raise ValueError()
            except Exception:
                self._send_json(400, {"ok": False, "error": "Giá tiền không hợp lệ"})
                return

            ok = db.update_plan_price(product, plan, price)
            if not ok:
                self._send_json(400, {"ok": False, "error": "Gói cước không tồn tại"})
                return

            self._audit_admin("update_price", "prices", f"{product}:{plan}", {"price": price})
            self._send_json(200, {
                "ok": True,
                "message": f"Đã cập nhật giá gói thành công!",
                "products": db.get_all_admin_pricing()
            })
            return

        if path == "/api/admin/jayteam/ext-config":
            if not self._require_permission("prices", params=params, body=body, require_csrf=True):
                return
            saved = db.save_jayteam_ext_config(body.get("config") if isinstance(body.get("config"), dict) else body)
            self._audit_admin("save_jayteam_ext_config", "prices", "jayteam_ext", {"enabled": saved.get("enabled"), "auto_activate_enabled": saved.get("auto_activate_enabled")})
            self._send_json(200, {"ok": True, "message": "Đã lưu cấu hình giá Gói Mở Rộng (API v2.0 iOS & Android)!", "config": saved})
            return

        if path == "/api/admin/jayteam/transfer-id":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            import jayteam_client
            old_u = str(body.get("old_username") or "").strip()
            new_u = str(body.get("new_username") or "").strip()
            keep_st = bool(body.get("keep_studio", True))
            res_t = jayteam_client.transfer_customer_id(old_u, new_u, keep_studio=keep_st)
            if res_t.get("ok"):
                self._audit_admin("jayteam_transfer_id", "api_ops", old_u, {"new_username": new_u})
            self._send_json(200 if res_t.get("ok") else 400, res_t)
            return

        if path == "/api/admin/jayteam/user-toggle":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            import jayteam_client
            u = str(body.get("username") or "").strip()
            act = str(body.get("action") or "disable").strip()
            res_u = jayteam_client.toggle_user(u, act)
            if res_u.get("ok"):
                self._audit_admin("jayteam_user_toggle", "api_ops", u, {"action": act})
            self._send_json(200 if res_u.get("ok") else 400, res_u)
            return

        if path == "/api/admin/jayteam/user-delete":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            import jayteam_client
            u = str(body.get("username") or "").strip()
            res_d = jayteam_client.delete_user(u)
            if res_d.get("ok"):
                self._audit_admin("jayteam_user_delete", "api_ops", u, {})
            self._send_json(200 if res_d.get("ok") else 400, res_d)
            return

        if path == "/api/admin/jayteam/user-renew":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            import jayteam_client
            u = str(body.get("username") or "").strip()
            pkg = str(body.get("package") or "VIP_1MONTH").strip()
            days_val = body.get("days")
            res_r = jayteam_client.renew_customer(u, package=pkg, days=days_val)
            if res_r.get("ok"):
                self._audit_admin("jayteam_user_renew", "api_ops", u, {"package": pkg})
            self._send_json(200 if res_r.get("ok") else 400, res_r)
            return

        if path == "/api/admin/jayteam/user-apps":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            import jayteam_client
            u = str(body.get("username") or "").strip()
            pkg = str(body.get("package") or "VIP_1MONTH").strip()
            apps_in = body.get("allowed_apps") if isinstance(body.get("allowed_apps"), list) else []
            merge_flag = bool(body.get("merge_apps", True))
            res_a = jayteam_client.update_user_apps(u, apps_in, package=pkg, merge_apps=merge_flag)
            if res_a.get("ok"):
                self._audit_admin("jayteam_user_apps", "api_ops", u, {"allowed_apps": apps_in, "merge_apps": merge_flag})
            self._send_json(200 if res_a.get("ok") else 400, res_a)
            return

        if path == "/api/admin/ctv2/create":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            try:
                acc = db.create_ctv2_account(
                    name=body.get("name") or "",
                    login_code=body.get("login_code") or "",
                    initial_balance_vnd=int(body.get("balance_vnd") or 0),
                    initial_credits=int(body.get("credits") or 0),
                    note=body.get("note") or "",
                )
                self._audit_admin("ctv2_create", "api_ops", acc["id"], {"name": acc["name"]})
                self._send_json(200, {"ok": True, "account": acc})
            except Exception as e:
                self._send_json(400, {"ok": False, "error": str(e)})
            return

        if path == "/api/admin/ctv2/update":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            try:
                acc = db.update_ctv2_account(
                    ctv2_id=str(body.get("id") or ""),
                    amount_vnd_delta=int(body.get("amount_vnd_delta") or 0),
                    credits_delta=int(body.get("credits_delta") or 0),
                    active=body.get("active") if "active" in body else None,
                    name=body.get("name") if "name" in body else None,
                    note=body.get("note") if "note" in body else None,
                    new_login_code=body.get("new_login_code") if "new_login_code" in body else None,
                )
                if not acc:
                    self._send_json(404, {"ok": False, "error": "Không tìm thấy CTV Cấp 2."})
                    return
                self._audit_admin("ctv2_update", "api_ops", acc["id"], {"balance_vnd": acc.get("balance_vnd"), "active": acc.get("active")})
                self._send_json(200, {"ok": True, "account": acc})
            except Exception as e:
                self._send_json(400, {"ok": False, "error": str(e)})
            return

        if path == "/api/admin/ctv2/delete":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            cid = str(body.get("id") or "").strip().upper()
            if not db.delete_ctv2_account(cid):
                self._send_json(404, {"ok": False, "error": "Không tìm thấy CTV Cấp 2."})
                return
            self._audit_admin("ctv2_delete", "api_ops", cid, {})
            self._send_json(200, {"ok": True})
            return

        if path == "/api/admin/ctv2/coupon/save":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            try:
                cp = db.save_ctv2_coupon(body)
                self._audit_admin("ctv2_coupon_save", "api_ops", cp["code"], {"discount_type": cp["discount_type"], "discount_value": cp["discount_value"]})
                self._send_json(200, {"ok": True, "coupon": cp})
            except Exception as e:
                self._send_json(400, {"ok": False, "error": str(e)})
            return

        if path == "/api/admin/ctv2/coupon/toggle":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            cp = db.toggle_ctv2_coupon(str(body.get("code") or ""))
            if not cp:
                self._send_json(404, {"ok": False, "error": "Không tìm thấy mã CTV2."})
                return
            self._send_json(200, {"ok": True, "coupon": cp})
            return

        if path == "/api/admin/ctv2/coupon/delete":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            c_u = str(body.get("code") or "").strip().upper()
            if not db.delete_ctv2_coupon(c_u):
                self._send_json(404, {"ok": False, "error": "Không tìm thấy mã CTV2."})
                return
            self._send_json(200, {"ok": True})
            return

        if path == "/api/ctv2/login":
            login_res = db.verify_ctv2_login(str(body.get("login_code") or ""))
            if not login_res:
                self._send_json(401, {"ok": False, "error": "Mã đăng nhập CTV Cấp 2 không đúng."})
                return
            if login_res.get("blocked"):
                self._send_json(403, {"ok": False, "error": "Tài khoản CTV2 này đang tạm khóa. Liên hệ Admin."})
                return
            jt_cfg = db.get_jayteam_ext_config(public_only=True)
            self._send_json(200, {"ok": True, **login_res, "pricing": jt_cfg})
            return

        if path == "/api/ctv2/activate":
            login_code = str(body.get("login_code") or "").strip()
            login_res = db.verify_ctv2_login(login_code)
            if not login_res or login_res.get("blocked"):
                self._send_json(401, {"ok": False, "error": "Phiên CTV2 không hợp lệ hoặc đang bị khóa."})
                return
            acc = login_res["account"]
            import jayteam_client
            if not jayteam_client.is_configured():
                self._send_json(503, {"ok": False, "error": "Hệ thống API chưa sẵn sàng."})
                return
            uname = str(body.get("username") or "").strip().lstrip("@")
            dur = str(body.get("duration") or "30d").strip()
            plat = str(body.get("platform") or "ios").strip().lower()
            apps_in = body.get("apps") if isinstance(body.get("apps"), list) else []
            jt_cfg = db.get_jayteam_ext_config(public_only=False)
            quote = db.calc_jayteam_ext_price(apps_in, dur, cfg=jt_cfg, platform=plat, ios_mode=str(body.get("ios_mode") or "4in1"))
            if not quote.get("ok"):
                self._send_json(400, {"ok": False, "error": quote.get("error") or "Thông số gói không hợp lệ."})
                return
            orig_price = int(quote["price"])
            final_price = orig_price
            disc_amt = 0
            cp_code = str(body.get("coupon_code") or "").strip().upper()
            bonus_ai = 0
            if cp_code:
                chk_cp = db.check_ctv2_coupon(cp_code, acc["id"], orig_price)
                if not chk_cp.get("ok"):
                    self._send_json(400, {"ok": False, "error": chk_cp.get("error") or "Mã CTV2 không hợp lệ."})
                    return
                final_price = int(chk_cp["final_price"])
                disc_amt = int(chk_cp["discount_amount"])
                bonus_ai = int(chk_cp.get("bonus_ai_credits") or 0)
            if int(acc.get("balance_vnd") or 0) < final_price:
                self._send_json(402, {"ok": False, "error": f"Số dư ví ({int(acc.get('balance_vnd') or 0):,}đ) không đủ ({final_price:,}đ). Liên hệ Admin để nạp thêm!"})
                return
            act_res = jayteam_client.activate_customer(
                username=uname,
                apps=quote["apps"],
                package=quote["package_code"],
                platform=quote["platform"],
                allow_ai=bool(bonus_ai > 0 or jt_cfg.get("allow_ai_default", True)),
                idempotency_key=f"CTV2_{acc['id']}_{uname}_{int(time.time())}",
            )
            if not act_res.get("ok"):
                self._send_json(400, {"ok": False, "error": act_res.get("error") or "Kích hoạt API thất bại."})
                return
            rec_res = db.record_ctv2_order(
                ctv2_id=acc["id"],
                username=uname,
                package_code=quote["package_code"],
                platform=quote["platform"],
                allowed_apps=quote["apps"],
                orig_price=orig_price,
                final_price=final_price,
                discount_amount=disc_amt,
                coupon_code=cp_code if disc_amt > 0 or cp_code else "",
                dns_link=act_res.get("dns_link") or "",
                expires_at=act_res.get("expires_at") or "",
            )
            self._send_json(200, {
                "ok": True,
                "dns_link": act_res.get("dns_link") or "",
                "expires_at": act_res.get("expires_at") or "",
                "account": (rec_res or {}).get("account", acc),
                "order": (rec_res or {}).get("order"),
            })
            return

        # API Admin: Khu Vực Sale (giảm giá hàng loạt / khôi phục giá gốc / lưu batch giá + giá gạch ngang + ẩn/hiện)
        if path == "/api/admin/sale/apply":
            if not self._require_permission("prices", params=params, body=body, require_csrf=True):
                return
            action = str(body.get("action") or "").strip().lower()
            if action in ("bulk_discount", "restore_original"):
                groups = body.get("groups") if isinstance(body.get("groups"), list) else []
                try:
                    pct = int(body.get("percent") or 0)
                except (TypeError, ValueError):
                    pct = 0
                if action == "bulk_discount" and (pct < 1 or pct > 90):
                    self._send_json(400, {"ok": False, "error": "Phần trăm giảm giá phải từ 1% đến 90%."})
                    return
                res_s = db.apply_bulk_sale(percent=pct, groups=groups, restore=(action == "restore_original"))
                self._audit_admin("sale_" + action, "prices", "sale_hub", {"groups": groups, "percent": pct, **res_s})
                msg = (
                    f"Đã khôi phục giá gốc cho {res_s['updated_plans']} gói{' + JayTeam' if res_s['jayteam_updated'] else ''}!"
                    if action == "restore_original"
                    else f"Đã áp dụng Sale -{pct}% cho {res_s['updated_plans']} gói{' + JayTeam' if res_s['jayteam_updated'] else ''}!"
                )
                self._send_json(200, {
                    "ok": True,
                    "message": msg,
                    "result": res_s,
                    "products": db.get_all_admin_pricing(),
                    "jayteam_ext": db.get_jayteam_ext_config(public_only=False),
                })
                return
            if action == "save_batch":
                rows = body.get("rows") if isinstance(body.get("rows"), list) else []
                cnt = db.save_sale_batch_prices(rows)
                self._audit_admin("sale_save_batch", "prices", "sale_hub", {"count": cnt})
                self._send_json(200, {
                    "ok": True,
                    "count": cnt,
                    "message": f"Đã lưu giá & trạng thái Sale cho {cnt} gói!",
                    "products": db.get_all_admin_pricing(),
                })
                return
            self._send_json(400, {"ok": False, "error": "Hành động Sale không hợp lệ."})
            return

        # API Admin: Cập nhật toàn bộ bảng giá cùng lúc
        if path == "/api/admin/update_all_prices":
            if not self._require_permission("prices", params=params, body=body, require_csrf=True):
                return
            prices = body.get("prices")
            if not isinstance(prices, dict):
                self._send_json(400, {"ok": False, "error": "Dữ liệu prices không hợp lệ"})
                return

            db.update_all_prices(prices)
            pair_body = body.get("locket_pair_bundle_prices")
            if isinstance(pair_body, dict):
                db.save_locket_pair_bundle_config(
                    enabled=bool(pair_body.get("enabled", True)),
                    prices=pair_body.get("prices") if isinstance(pair_body.get("prices"), dict) else pair_body,
                )
            self._audit_admin("update_all_prices", "prices", "all_products", {"keys": list(prices.keys())})
            self._send_json(200, {
                "ok": True,
                "message": "Đã lưu toàn bộ bảng giá mới thành công!",
                "products": db.get_all_admin_pricing(),
                "locket_pair_bundle_prices": db.get_locket_pair_bundle_config(),
            })
            return

        # API Admin: Cập nhật đầy đủ cấu hình 1 gói cước (Giá bán, Giá gốc, Tên hiển thị, Tính năng mô tả, Ẩn/Hiện Web)
        if path == "/api/admin/update_plan_config":
            if not self._require_permission("prices", params=params, body=body, require_csrf=True):
                return
            product = str(body.get("product", "")).strip()
            plan = str(body.get("plan", "")).strip()
            if not product or not plan:
                self._send_json(400, {"ok": False, "error": "Thiếu product hoặc plan"})
                return
            try:
                price_v = int(body["price"]) if body.get("price") is not None else None
                orig_v = int(body["original_price"]) if body.get("original_price") is not None and str(body.get("original_price")).strip() != "" else None
                if price_v is not None and price_v < 0:
                    raise ValueError()
            except Exception:
                self._send_json(400, {"ok": False, "error": "Giá tiền không hợp lệ"})
                return
            label_v = str(body.get("label")).strip() if body.get("label") is not None else None
            badge_v = str(body.get("badge")).strip() if "badge" in body else None
            features_v = body.get("features") if isinstance(body.get("features"), list) else None
            enabled_v = bool(body["enabled"]) if "enabled" in body else None
            ok = db.update_plan_config(
                product, plan,
                price=price_v, original_price=orig_v,
                label=label_v, badge=badge_v, features=features_v, enabled=enabled_v,
            )
            if not ok:
                self._send_json(400, {"ok": False, "error": "Gói cước không tồn tại"})
                return
            self._audit_admin("update_plan_config", "prices", f"{product}:{plan}", {"price": price_v, "original_price": orig_v, "badge": badge_v, "enabled": enabled_v})
            self._send_json(200, {
                "ok": True,
                "message": "Đã cập nhật cấu hình gói cước thành công!",
                "products": db.get_all_admin_pricing(),
            })
            return

        # API Admin: Bật / Ẩn cả một nhóm dịch vụ (product) trên Website
        if path == "/api/admin/toggle_product_visibility":
            if not self._require_permission("prices", params=params, body=body, require_csrf=True):
                return
            product = str(body.get("product") or "").strip()
            if not product:
                self._send_json(400, {"ok": False, "error": "Thiếu mã dịch vụ product"})
                return
            enabled_v = bool(body.get("enabled", True))
            sys_cfg = db.get_system_settings()
            dis_prods = set(sys_cfg.get("disabled_products") or [])
            if enabled_v:
                dis_prods.discard(product)
            else:
                dis_prods.add(product)
            new_cfg = db.update_system_settings({"disabled_products": sorted(dis_prods)})
            self._audit_admin("toggle_product_visibility", "prices", product, {"enabled": enabled_v})
            self._send_json(200, {
                "ok": True,
                "disabled_products": new_cfg.get("disabled_products", []),
                "products": db.get_all_admin_pricing(),
                "message": f"Đã {'hiển thị' if enabled_v else 'ẩn'} nhóm dịch vụ {product}!",
            })
            return

        # API Admin: Tùy chỉnh nội dung hiển thị các thẻ gói trên website
        if path == "/api/admin/update_card_content":
            if not self._require_permission("prices", params=params, body=body, require_csrf=True):
                return
            card_group = str(body.get("card_group") or "").strip().lower()
            card_id = str(body.get("card_id") or "").strip().lower()
            reset_default = bool(body.get("reset_default"))
            payload = {
                k: body[k]
                for k in ("title", "name", "subtitle", "badge", "duration_note", "features")
                if k in body
            }
            if isinstance(payload.get("features"), str):
                payload["features"] = payload["features"].splitlines()
            if not db.save_card_content_override(card_group, card_id, payload, reset_default=reset_default):
                self._send_json(400, {"ok": False, "error": "Mã gói hoặc nhóm thẻ không hợp lệ"})
                return
            self._audit_admin(
                "update_card_content",
                "prices",
                f"{card_group}:{card_id}",
                {"reset_default": reset_default, "fields": sorted(payload.keys())},
            )
            self._send_json(200, {
                "ok": True,
                "message": "Đã khôi phục nội dung mặc định!" if reset_default else "Đã cập nhật nội dung gói thành công!",
                "product_cards": db.get_product_cards_content(),
                "vip_info_packages": db.get_vip_info_packages_merged(),
            })
            return

        # API Admin: Cấu hình ưu đãi Combo giảm giá khi khách chọn nhiều App đi kèm
        if path == "/api/admin/update_addon_combo":
            if not self._require_permission("prices", params=params, body=body, require_csrf=True):
                return
            combo_payload = {
                "enabled": bool(body.get("enabled", True)),
                "min_apps": body.get("min_apps", 2),
                "discount_percent": body.get("discount_percent", body.get("three_apps_percent", 12)),
            }
            if "two_apps_percent" in body:
                combo_payload["two_apps_percent"] = body.get("two_apps_percent")
            if "three_apps_percent" in body:
                combo_payload["three_apps_percent"] = body.get("three_apps_percent")
            if "hide_from_customer" in body:
                combo_payload["hide_from_customer"] = bool(body.get("hide_from_customer"))
            db.update_system_settings({"addon_combo_discount": combo_payload})
            saved_combo = db.get_addon_combo_config()
            self._audit_admin("update_addon_combo", "prices", "addon_combo_discount", saved_combo)
            self._send_json(200, {
                "ok": True,
                "addon_combo_discount": saved_combo,
                "message": "Đã lưu cấu hình ưu đãi gộp nhiều App!",
            })
            return

        # API Admin: Cấu hình Bảng Giá Ưu Đãi Cặp Locket + App (Meitu / Wink / YouTube cùng hạn)
        if path == "/api/admin/update_locket_pair_prices":
            if not self._require_permission("prices", params=params, body=body, require_csrf=True):
                return
            enabled_v = bool(body.get("enabled", True))
            raw_p = body.get("prices") if isinstance(body.get("prices"), dict) else body
            parsed_prices = {}
            for pk in ("6m", "1y", "ltm"):
                if pk in raw_p and raw_p[pk] is not None and str(raw_p[pk]).strip() != "":
                    try:
                        val_i = int(raw_p[pk])
                        if val_i < 0:
                            raise ValueError()
                        parsed_prices[pk] = val_i
                    except (ValueError, TypeError):
                        self._send_json(400, {"ok": False, "error": f"Giá gói {pk} không hợp lệ"})
                        return
            saved_pair = db.save_locket_pair_bundle_config(enabled_v, parsed_prices)
            self._audit_admin("update_locket_pair_prices", "prices", "locket_pair_bundle_prices", saved_pair)
            self._send_json(200, {
                "ok": True,
                "locket_pair_bundle_prices": saved_pair,
                "products": db.get_all_admin_pricing(),
                "message": "Đã lưu bảng giá ưu đãi mua kèm Locket + App cùng thời hạn!",
            })
            return

        # API Admin: Thêm mới / Sửa / Xóa App đi kèm động (ví dụ appId mới từ CTV V2)
        if path == "/api/admin/addon_catalog":
            if not self._require_permission("prices", params=params, body=body, require_csrf=True):
                return
            action = str(body.get("action") or "upsert").strip().lower()
            app_id = str(body.get("app_id") or body.get("appId") or body.get("id") or "").strip().lower()
            if action == "delete":
                ok_del, msg_del = db.delete_addon_app(app_id)
                if not ok_del:
                    self._send_json(400, {"ok": False, "error": msg_del})
                    return
                self._audit_admin("delete_addon_app", "prices", app_id, {})
                self._send_json(200, {
                    "ok": True,
                    "message": msg_del,
                    "products": db.get_all_admin_pricing(),
                })
                return
            label_a = str(body.get("label") or "").strip()
            short_a = str(body.get("short") or "").strip()
            icon_a = str(body.get("icon") or "📱").strip()
            price_a = body.get("price", 0)
            orig_a = body.get("original_price") if str(body.get("original_price") or "").strip() != "" else None
            ok_up, msg_up = db.upsert_addon_app(app_id, label_a, price_a, icon=icon_a, short=short_a, original_price=orig_a)
            if not ok_up:
                self._send_json(400, {"ok": False, "error": msg_up})
                return
            self._audit_admin("upsert_addon_app", "prices", app_id, {"label": label_a, "price": price_a})
            self._send_json(200, {
                "ok": True,
                "message": msg_up,
                "products": db.get_all_admin_pricing(),
            })
            return

        # API Admin: Khôi phục bảng giá về mặc định
        if path == "/api/admin/reset_prices":
            if not self._require_permission("prices", params=params, body=body, require_csrf=True):
                return
            db.reset_default_prices()
            saved_pair = db.save_locket_pair_bundle_config(True, getattr(config, "DEFAULT_LOCKET_PAIR_BUNDLE_PRICES", {"6m": 80000, "1y": 135000, "ltm": 340000}))
            self._audit_admin("reset_default_prices", "prices", "all_products")
            self._send_json(200, {
                "ok": True,
                "message": "Đã khôi phục bảng giá về mặc định thành công!",
                "products": db.get_all_admin_pricing(),
                "locket_pair_bundle_prices": saved_pair,
            })
            return

        # API Admin: Tạo mã giảm giá mới (Hỗ trợ 1 mã, nhiều mã, tự sinh Prefix & đầy đủ điều kiện nâng cao)
        if path == "/api/admin/add_code":
            if not self._require_permission("codes", params=params, body=body, require_csrf=True):
                return

            d_type = "fixed" if str(body.get("discount_type") or "pct").strip().lower() == "fixed" else "pct"
            raw_val = body.get("discount_value") if body.get("discount_value") is not None else body.get("discount_pct", 0)
            try:
                discount_value = int(raw_val)
                if d_type == "pct" and not (1 <= discount_value <= 90):
                    self._send_json(400, {"ok": False, "error": "Phần trăm giảm giá phải từ 1% đến 90%"})
                    return
                if d_type == "fixed" and not (1000 <= discount_value <= 10000000):
                    self._send_json(400, {"ok": False, "error": "Số tiền giảm phải từ 1.000đ đến 10.000.000đ"})
                    return
            except Exception:
                self._send_json(400, {"ok": False, "error": "Giá trị giảm không hợp lệ"})
                return

            max_uses = max(0, int(body.get("max_uses", 0) or 0))
            max_disc = max(0, int(body.get("max_discount_vnd", 0) or 0))
            min_order = max(0, int(body.get("min_order_vnd", 0) or 0))
            per_user = max(0, int(body.get("max_uses_per_user", 0) or 0))
            vis = "public" if str(body.get("visibility") or "hidden").lower() == "public" else "hidden"
            starts_at = str(body.get("starts_at") or "").strip()[:32]
            expires_at = str(body.get("expires_at") or "").strip()[:32]
            app_prods = body.get("applicable_products") if isinstance(body.get("applicable_products"), list) else []
            excl_prods = body.get("excluded_products") if isinstance(body.get("excluded_products"), list) else []

            raw_code = str(body.get("code", "")).strip().upper()
            auto_prefix = re.sub(r"[^A-Z0-9_-]", "", str(body.get("auto_prefix") or "").strip().upper())[:16]
            auto_count = max(1, min(30, int(body.get("auto_count", 1) or 1)))

            if raw_code:
                code_list = [c.strip().upper() for c in re.split(r"[,;\s\n\r]+", raw_code) if len(c.strip()) >= 2]
            elif auto_prefix:
                import random
                chars = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
                existing = db.get_codes()
                code_list = []
                for _ in range(auto_count * 4):
                    if len(code_list) >= auto_count:
                        break
                    cand = auto_prefix + "".join(random.choices(chars, k=5))
                    if cand not in existing and cand not in code_list:
                        code_list.append(cand)
            else:
                code_list = []

            if not code_list:
                self._send_json(400, {"ok": False, "error": "Vui lòng nhập mã giảm giá hợp lệ (tối thiểu 2 ký tự) hoặc Prefix tự sinh!"})
                return

            created_items = db.add_codes_batch(
                code_list,
                discount_value if d_type == "pct" else 0,
                max_uses,
                discount_type=d_type,
                discount_value=discount_value,
                max_discount_vnd=max_disc,
                min_order_vnd=min_order,
                max_uses_per_user=per_user,
                visibility=vis,
                starts_at=starts_at,
                expires_at=expires_at,
                applicable_products=app_prods,
                excluded_products=excl_prods,
            )
            self._audit_admin(
                "add_code", "codes",
                ",".join([it["code"] for it in created_items])[:120],
                {"count": len(created_items), "discount_type": d_type, "discount_value": discount_value, "max_uses": max_uses, "visibility": vis},
            )
            self._send_json(200, {
                "ok": True,
                "count": len(created_items),
                "codes": [it["code"] for it in created_items],
                "item": created_items[0] if created_items else None
            })
            return

        # API Admin: Cập nhật giới hạn số lần dùng của mã giảm giá
        if path == "/api/admin/update_code":
            if not self._require_permission("codes", params=params, body=body, require_csrf=True):
                return
            code = str(body.get("code", "")).strip().upper()
            if not code:
                self._send_json(400, {"ok": False, "error": "Thiếu mã giảm giá cần cập nhật"})
                return
            try:
                max_uses = int(body.get("max_uses", 0) if body.get("max_uses") not in ("", None) else 0)
                if "max_uses_per_user" in body:
                    per_user = int(body.get("max_uses_per_user", 0) if body.get("max_uses_per_user") not in ("", None) else 0)
                else:
                    per_user = None
            except (TypeError, ValueError):
                self._send_json(400, {"ok": False, "error": "Số lần dùng phải là số nguyên không âm"})
                return
            if max_uses < 0 or (per_user is not None and per_user < 0):
                self._send_json(400, {"ok": False, "error": "Số lần dùng phải >= 0 (0 = vô hạn)"})
                return
            reset_used = bool(body.get("reset_used", False))
            app_prods_upd = body.get("applicable_products") if isinstance(body.get("applicable_products"), list) else None
            excl_prods_upd = body.get("excluded_products") if isinstance(body.get("excluded_products"), list) else None
            d_type_upd = str(body["discount_type"]).strip().lower() if body.get("discount_type") in ("pct", "fixed") else None
            d_val_upd = None
            if body.get("discount_value") not in ("", None):
                try:
                    d_val_upd = int(body["discount_value"])
                except (TypeError, ValueError):
                    self._send_json(400, {"ok": False, "error": "Mức giảm giá không hợp lệ"})
                    return
                if d_val_upd < 1:
                    self._send_json(400, {"ok": False, "error": "Mức giảm giá phải >= 1"})
                    return
            max_disc_upd = None
            if "max_discount_vnd" in body and body.get("max_discount_vnd") not in ("", None):
                try:
                    max_disc_upd = max(0, int(body["max_discount_vnd"]))
                except (TypeError, ValueError):
                    pass
            min_ord_upd = None
            if "min_order_vnd" in body and body.get("min_order_vnd") not in ("", None):
                try:
                    min_ord_upd = max(0, int(body["min_order_vnd"]))
                except (TypeError, ValueError):
                    pass
            vis_upd = str(body["visibility"]).strip().lower() if body.get("visibility") in ("public", "hidden") else None
            starts_upd = str(body["starts_at"]).strip()[:32] if "starts_at" in body else None
            expires_upd = str(body["expires_at"]).strip()[:32] if "expires_at" in body else None
            updated = db.update_code_limits(
                code,
                max_uses=max_uses,
                max_uses_per_user=per_user,
                reset_used=reset_used,
                applicable_products=app_prods_upd,
                excluded_products=excl_prods_upd,
                discount_type=d_type_upd,
                discount_value=d_val_upd,
                max_discount_vnd=max_disc_upd,
                min_order_vnd=min_ord_upd,
                visibility=vis_upd,
                starts_at=starts_upd,
                expires_at=expires_upd,
            )
            if not updated:
                self._send_json(404, {"ok": False, "error": f"Không tìm thấy mã {code}"})
                return
            self._audit_admin(
                "update_code", "codes", code,
                {
                    "max_uses": updated.get("max_uses", 0),
                    "max_uses_per_user": updated.get("max_uses_per_user", 0),
                    "discount_type": updated.get("discount_type"),
                    "discount_value": updated.get("discount_value"),
                    "visibility": updated.get("visibility"),
                    "reset_used": reset_used,
                    "applicable_products": updated.get("applicable_products", []),
                    "excluded_products": updated.get("excluded_products", []),
                },
            )
            self._send_json(200, {"ok": True, "item": updated})
            return

        # API Admin: Xóa mã giảm giá
        if path == "/api/admin/del_code":
            if not self._require_permission("codes", params=params, body=body, require_csrf=True):
                return
            code = str(body.get("code", "")).strip().upper()
            success = db.del_code(code)
            if success:
                self._audit_admin("delete_code", "codes", code)
                self._send_json(200, {"ok": True})
            else:
                self._send_json(404, {"ok": False, "error": f"Không tìm thấy mã {code}"})
            return

        # API Admin: Tra cứu UID qua API CTV (gộp đủ thông tin gói + phiên IP Spotify)
        if path == "/api/admin/check_uid":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            identifier = str(body.get("identifier", "")).strip()
            service = str(body.get("service", "locket")).strip()
            try:
                if service == "spotify":
                    res_sp = api.spotify_check(identifier, force_refresh=True)
                    merged = dict(res_sp.get("data", {}) if isinstance(res_sp.get("data"), dict) else res_sp)
                    cleaned_sp = utils.extract_spotify_uid(identifier) or merged.get("uid") or identifier
                    try:
                        uid_res = api.check_uid_details(cleaned_sp, "spotify", force_refresh=True)
                        uid_dt = uid_res.get("data", {}) if isinstance(uid_res.get("data"), dict) else {}
                        if uid_dt.get("package") and not merged.get("package"):
                            merged["package"] = uid_dt["package"]
                        if uid_dt.get("isMine") is not None and merged.get("isMine") is None:
                            merged["isMine"] = uid_dt["isMine"]
                        if uid_dt.get("expiresAt") and not merged.get("expiresAt"):
                            merged["expiresAt"] = uid_dt["expiresAt"]
                        if uid_dt.get("status") and not merged.get("status"):
                            merged["status"] = uid_dt["status"]
                    except Exception:
                        pass
                    try:
                        v2_sp = api.lookup_dns_v2_for_customer(cleaned_sp, "spotify", force_refresh=True)
                        if v2_sp:
                            if v2_sp.get("dns_v2_token"):
                                merged["dnsV2Token"] = v2_sp["dns_v2_token"]
                            if v2_sp.get("dns_v2_profile_url"):
                                merged["dnsV2ProfileUrl"] = v2_sp["dns_v2_profile_url"]
                            if v2_sp.get("status") and not merged.get("status"):
                                merged["status"] = v2_sp["status"]
                    except Exception:
                        pass
                    if Path_u := str(merged.get("avatarUrl") or merged.get("avatar") or "").strip():
                        prox_sp, _ = _resolve_customer_avatar_url(
                            uid=str(merged.get("uid") or cleaned_sp),
                            username=str(merged.get("displayName") or merged.get("username") or cleaned_sp),
                            service="spotify",
                            existing_avatar=Path_u,
                            allow_live_resolve=False,
                        )
                        merged["avatarUrl"] = prox_sp
                    else:
                        prox_sp, _ = _resolve_customer_avatar_url(
                            uid=str(merged.get("uid") or cleaned_sp),
                            username=str(merged.get("displayName") or merged.get("username") or cleaned_sp),
                            service="spotify",
                            allow_live_resolve=False,
                        )
                        merged["avatarUrl"] = prox_sp
                    self._send_json(200, {"ok": True, "data": {"ok": True, "data": merged}})
                else:
                    clean_lk = utils.clean_input(identifier)
                    try:
                        res = api.check_uid_details(clean_lk, "locket", force_refresh=True)
                    except Exception:
                        res = api.locket_resolve(clean_lk, force_refresh=True)
                    data_lk = dict(res.get("data", {}) if isinstance(res.get("data"), dict) else res)
                    if not data_lk.get("avatarUrl") and not data_lk.get("avatar"):
                        try:
                            r_res = api.locket_resolve(clean_lk)
                            r_dt = r_res.get("data", {}) if isinstance(r_res.get("data"), dict) else {}
                            if r_dt.get("avatarUrl") or r_dt.get("avatar"):
                                data_lk["avatarUrl"] = r_dt.get("avatarUrl") or r_dt.get("avatar")
                            if r_dt.get("uid") and not data_lk.get("uid"):
                                data_lk["uid"] = r_dt["uid"]
                        except Exception:
                            pass
                    try:
                        v2_lk = api.lookup_dns_v2_for_customer(clean_lk, "locket", force_refresh=True)
                        if v2_lk:
                            if v2_lk.get("uid") and not data_lk.get("uid"):
                                data_lk["uid"] = v2_lk["uid"]
                            if v2_lk.get("dns_v2_token"):
                                data_lk["dnsV2Token"] = v2_lk["dns_v2_token"]
                            if v2_lk.get("dns_v2_profile_url"):
                                data_lk["dnsV2ProfileUrl"] = v2_lk["dns_v2_profile_url"]
                            if v2_lk.get("status") and not data_lk.get("status"):
                                data_lk["status"] = v2_lk["status"]
                    except Exception:
                        pass
                    lk_av_prox, _ = _resolve_customer_avatar_url(
                        uid=str(data_lk.get("uid") or ""),
                        username=str(data_lk.get("username") or clean_lk),
                        service="locket",
                        existing_avatar=str(data_lk.get("avatarUrl") or data_lk.get("avatar") or "").strip(),
                        allow_live_resolve=True,
                    )
                    data_lk["avatarUrl"] = lk_av_prox
                    self._send_json(200, {"ok": True, "data": {"ok": True, "data": data_lk}})
            except Exception as e:
                self._send_json(400, {"ok": False, "error": str(e)})
            return

        # API Admin: Giải phóng phiên IP Spotify trực tiếp từ trang Quản Trị
        if path == "/api/admin/reset_spotify":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            raw_sp = str(body.get("uid", "") or body.get("identifier", "")).strip()
            if not raw_sp:
                self._send_json(400, {"ok": False, "error": "Vui lòng nhập UID hoặc Link Spotify!"})
                return
            sp_uid = utils.extract_spotify_uid(raw_sp) or raw_sp
            try:
                res = api.spotify_reset(sp_uid)
                self._audit_admin("reset_spotify", "api_ops", sp_uid)
                self._send_json(200, {
                    "ok": True,
                    "uid": sp_uid,
                    "message": res.get("message") or f"Đã giải phóng phiên IP Spotify cho UID {sp_uid}!",
                })
            except Exception as e:
                self._send_json(400, {"ok": False, "error": str(e)})
            return

        # API Admin: Kích hoạt gói thủ công trực tiếp lên máy chủ API CTV
        if path == "/api/admin/manual_activate":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            username = str(body.get("username", "")).strip()
            spotify_username = str(body.get("spotify_username", "")).strip()
            package_code = str(body.get("package_code", "LKGVV")).strip()
            service = str(body.get("service", "locket")).strip().lower()
            note = str(body.get("note", "")).strip()
            if not username:
                self._send_json(400, {"ok": False, "error": "Vui lòng nhập Username hoặc UID!"})
                return
            try:
                if service in ("combo", "locket_spotify"):
                    combo_map = {
                        "COMBO6M": ("LKG6M", "SP6M"),
                        "COMBO1Y": ("LKG1Y", "SPOTIFY1Y"),
                        "COMBOVV": ("LKGVV", "SPVV"),
                    }
                    lk_pkg, sp_pkg = combo_map.get(package_code.upper(), ("LKG1Y", "SPOTIFY1Y"))
                    lk_target = utils.clean_input(username).lstrip("@")
                    sp_raw = spotify_username or username
                    sp_target = utils.extract_spotify_uid(sp_raw) or utils.clean_input(sp_raw)
                    res_lk = api.create_subscription(
                        uid=lk_target,
                        package_code=lk_pkg,
                        service="locket",
                        note=note or f"Admin manual combo Locket for {lk_target}"
                    )
                    res_sp = api.create_subscription(
                        uid=sp_target,
                        package_code=sp_pkg,
                        service="spotify",
                        note=note or f"Admin manual combo Spotify for {sp_target}"
                    )
                    lk_tok, lk_v2_url = api.extract_dns_v2_from_response(res_lk)
                    sp_tok, sp_v2_url = api.extract_dns_v2_from_response(res_sp)
                    v2_tok = lk_tok or sp_tok
                    v2_url = lk_v2_url or sp_v2_url
                    try:
                        import order_service
                        lk_u_obj = ((res_lk.get("data") or {}).get("uid") or {}) if isinstance(res_lk, dict) else {}
                        lk_uid_s = str(lk_u_obj.get("uidString") or lk_u_obj.get("uid") or "").strip()
                        if lk_uid_s or lk_tok:
                            desired_cb = {aid: (aid in ("locket", "spotify", "wink")) for aid in order_service._controllable_app_ids()}
                            order_service._enforce_uid_apps_blocking(lk_uid_s, desired_cb, {"locket", "spotify"}, v2_tok=lk_tok, settle_delay=0.6)
                    except Exception:
                        pass
                    _log_admin_activation_coin(res_lk, "locket", lk_pkg, lk_target, f"Admin kích hoạt thủ công Combo ({lk_pkg})")
                    _log_admin_activation_coin(res_sp, "spotify", sp_pkg, sp_target, f"Admin kích hoạt thủ công Combo ({sp_pkg})")
                    self._audit_admin(
                        "manual_activate", "api_ops",
                        f"{lk_target}|{sp_target}",
                        {"service": "combo", "packages": [lk_pkg, sp_pkg], "dns_v2_token": v2_tok},
                    )
                    self._send_json(200, {
                        "ok": True,
                        "data": {"locket": res_lk, "spotify": res_sp},
                        "dns_v2_token": v2_tok,
                        "dns_v2_profile_url": v2_url,
                        "message": f"Kích hoạt Combo ({lk_pkg} + {sp_pkg}) thành công cho Locket: {lk_target} & Spotify: {sp_target}!"
                    })
                else:
                    if service == "spotify":
                        clean_target = utils.extract_spotify_uid(username) or utils.clean_input(username)
                    else:
                        clean_target = utils.clean_input(username).lstrip("@")
                    res = api.create_subscription(
                        uid=clean_target,
                        package_code=package_code,
                        service=service,
                        note=note or f"Admin manual activation for {clean_target}"
                    )
                    v2_tok, v2_url = api.extract_dns_v2_from_response(res)
                    try:
                        import order_service
                        m_u_obj = ((res.get("data") or {}).get("uid") or {}) if isinstance(res, dict) else {}
                        m_uid_s = str(m_u_obj.get("uidString") or m_u_obj.get("uid") or "").strip()
                        if m_uid_s or v2_tok:
                            ent_m = {"spotify"} if service == "spotify" else {"locket"}
                            if "wink" in getattr(config, "APPS_ADDON_MAP", {}):
                                ent_m.add("wink")
                            desired_m = {aid: (aid in ent_m) for aid in order_service._controllable_app_ids()}
                            order_service._enforce_uid_apps_blocking(m_uid_s, desired_m, ent_m, v2_tok=v2_tok, settle_delay=0.6)
                    except Exception:
                        pass
                    _log_admin_activation_coin(res, service, package_code, clean_target, note or f"Admin kích hoạt thủ công {package_code}")
                    self._audit_admin(
                        "manual_activate", "api_ops", clean_target,
                        {"service": service, "package_code": package_code, "dns_v2_token": v2_tok},
                    )
                    self._send_json(200, {
                        "ok": True,
                        "data": res,
                        "dns_v2_token": v2_tok,
                        "dns_v2_profile_url": v2_url,
                        "message": f"Kích hoạt thành công {clean_target} lên gói {package_code} ({service}) trên máy chủ!"
                    })
            except Exception as e:
                self._audit_admin("manual_activate", "api_ops", username, {"error": str(e)}, result="error")
                self._send_json(400, {"ok": False, "error": str(e)})
            return

        # API Admin: Thao tác nhanh Slot Dùng Thử 3 Ngày (LKGT3D / SPT) hoặc gỡ khỏi danh sách cache local
        if path == "/api/admin/uid/action":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            act = str(body.get("action") or "").strip().lower()
            service = str(body.get("service") or "locket").strip().lower()
            target_raw = str(body.get("identifier") or body.get("uid") or body.get("uid_string") or body.get("username") or "").strip()
            if not target_raw:
                self._send_json(400, {"ok": False, "error": "Thiếu Username hoặc UID khách hàng"})
                return
            if act == "grant_trial_slot":
                if service not in ("locket", "spotify"):
                    self._send_json(400, {"ok": False, "error": "Chỉ hỗ trợ Locket hoặc Spotify cho Slot Dùng Thử 3 Ngày"})
                    return
                pkg_code = "LKGT3D" if service == "locket" else "SPT"
                try:
                    resolved = api.resolve_uid(target_raw, service, force_refresh=True)
                    dt = resolved.get("data", {}) if isinstance(resolved, dict) else {}
                    uid_final = str(dt.get("uid") or utils.clean_input(target_raw)).strip()
                    uname_final = str(dt.get("username") or "").strip().lstrip("@") or utils.clean_input(target_raw).lstrip("@")
                    res = api.create_subscription(uname_final, pkg_code, service, note="Admin Slot Trial", uid_string=uid_final)
                    v2_tok, v2_url = api.extract_dns_v2_from_response(res)
                    api.invalidate_uid_cache(uid_final, service)
                    try:
                        import order_service
                        ent_tr = {"spotify"} if service == "spotify" else {"locket"}
                        if "wink" in getattr(config, "APPS_ADDON_MAP", {}):
                            ent_tr.add("wink")
                        desired_tr = {aid: (aid in ent_tr) for aid in order_service._controllable_app_ids()}
                        order_service._enforce_uid_apps_blocking(uid_final, desired_tr, ent_tr, v2_tok=v2_tok, settle_delay=0.6)
                    except Exception:
                        pass
                    _log_admin_activation_coin(res, service, pkg_code, dt.get("username") or target_raw, f"Admin cấp Slot Dùng Thử 3 Ngày ({pkg_code})", source="manual_admin")
                    self._audit_admin("uid_grant_trial_slot", "api_ops", uid_final, {"service": service, "package": pkg_code, "dns_v2_token": v2_tok})
                    self._send_json(200, {
                        "ok": True,
                        "data": res,
                        "dns_v2_token": v2_tok,
                        "dns_v2_profile_url": v2_url,
                        "message": f"Đã cấp Slot {service.upper()} ({pkg_code}) cho {uid_final}!",
                    })
                except Exception as e_tr:
                    self._send_json(400, {"ok": False, "error": str(e_tr)})
                return
            if act == "reactivate":
                uid_str = str(body.get("uid_string") or body.get("uid") or target_raw).strip()
                try:
                    res = api.reactivate_uid(uid_str)
                    try:
                        import order_service
                        order_service.reconcile_single_uid_apps(uid_string=uid_str, username=target_raw)
                    except Exception:
                        pass
                    self._audit_admin("uid_reactivate", "api_ops", uid_str, {"service": service})
                    msg = (res.get("message") if isinstance(res, dict) else "") or f"Đã kích hoạt lại miễn phí UID {uid_str}!"
                    self._send_json(200, {"ok": True, "data": res, "message": msg})
                except Exception as e_ra:
                    self._send_json(400, {"ok": False, "error": str(e_ra)})
                return
            if act == "delete_remote":
                uid_str = str(body.get("uid_string") or "").strip()
                uname_arg = str(body.get("username") or ("" if uid_str else target_raw)).strip().lstrip("@")
                try:
                    res = api.delete_uid(uid_string=uid_str, username=uname_arg, service=service)
                    try:
                        del_data = res.get("data") if isinstance(res, dict) and isinstance(res.get("data"), dict) else (res if isinstance(res, dict) else {})
                        refunded_flag = bool((res.get("refunded") if isinstance(res, dict) else False) or del_data.get("refunded"))
                        raw_ref_coin = res.get("refundCoin") if isinstance(res, dict) and res.get("refundCoin") is not None else del_data.get("refundCoin")
                        ref_coin_num = float(raw_ref_coin or 0)
                        if ref_coin_num > 0:
                            db.record_coin_tx(
                                action="refund",
                                coin_delta=abs(ref_coin_num),
                                service=service,
                                package_code="REFUND",
                                package_name="Hoàn Coin xóa UID (<= 60 phút)",
                                uid=uid_str,
                                username=uname_arg,
                                source="admin_delete",
                                note=f"Xóa UID {uid_str or uname_arg} trên Web Chính — hoàn {ref_coin_num:g} Coin",
                                tx_id=f"refund:{int(time.time() * 1000)}:{service}:{uid_str or uname_arg}",
                            )
                    except Exception as e_ref:
                        logger.warning("record refund tx skipped: %s", e_ref)
                    clean_t = (uname_arg or uid_str).lower().lstrip("@")
                    removed = 0
                    with db._db_lock:
                        cur_orders = db.get_orders()
                        to_del = [
                            oid for oid, od in cur_orders.items()
                            if str(oid).startswith("CTV_") and (
                                clean_t in (
                                    str(od.get("uid") or "").lower().lstrip("@"),
                                    str(od.get("username") or "").lower().lstrip("@"),
                                )
                                or (uid_str and uid_str.lower() == str(od.get("uid") or "").lower())
                            )
                        ]
                        for oid in to_del:
                            cur_orders.pop(oid, None)
                            removed += 1
                        if removed:
                            db.save_orders(cur_orders)
                    self._audit_admin("uid_delete_remote", "api_ops", uid_str or uname_arg, {"service": service, "removed_local": removed})
                    msg = (res.get("message") if isinstance(res, dict) else "") or f"Đã xóa UID {uid_str or uname_arg} trên máy chủ CTV (hoàn 100% Coin nếu trong vòng 60 phút từ lúc tạo)!"
                    self._send_json(200, {"ok": True, "data": res, "removed_local": removed, "message": msg})
                except Exception as e_del:
                    self._send_json(400, {"ok": False, "error": str(e_del)})
                return
            if act == "remove_local":
                api.invalidate_uid_cache(target_raw, service)
                removed = 0
                clean_t = target_raw.lower().lstrip("@")
                with db._db_lock:
                    cur_orders = db.get_orders()
                    to_del = [
                        oid for oid, od in cur_orders.items()
                        if str(oid).startswith("CTV_") and clean_t in (
                            str(od.get("uid") or "").lower().lstrip("@"),
                            str(od.get("username") or "").lower().lstrip("@"),
                        )
                    ]
                    for oid in to_del:
                        cur_orders.pop(oid, None)
                        removed += 1
                    if removed:
                        db.save_orders(cur_orders)
                self._audit_admin("uid_remove_local", "api_ops", target_raw, {"service": service, "removed_local": removed})
                self._send_json(200, {
                    "ok": True,
                    "removed_local": removed,
                    "message": "Đã làm mới cache & xóa bản ghi đồng bộ nội bộ.",
                })
                return
            self._send_json(400, {"ok": False, "error": "Hành động không hợp lệ"})
            return

        # API Admin: Bật / Tắt từng App hoặc hàng loạt App cho UID hoặc toàn CTV (POST /api/uid/apps)
        if path == "/api/admin/uid/apps":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            scope_str = str(body.get("scope") or "").strip().lower()
            uid_str = str(body.get("uidString") or body.get("uid") or "").strip()
            if uid_str == "---":
                uid_str = ""
            tok_str = str(body.get("token") or "").strip()
            app_id = str(body.get("appId") or body.get("app_id") or "").strip()
            apps_map = body.get("apps") if isinstance(body.get("apps"), dict) else None
            raw_enabled = body.get("enabled") if "enabled" in body else None
            if raw_enabled is None:
                enabled_bool = None
            elif isinstance(raw_enabled, str):
                enabled_bool = raw_enabled.strip().lower() not in ("false", "0", "no", "off", "")
            else:
                enabled_bool = bool(raw_enabled)

            try:
                res = api.set_uid_apps(
                    uid_string=uid_str,
                    app_id=app_id,
                    enabled=enabled_bool,
                    apps=apps_map,
                    token=tok_str,
                    scope=scope_str,
                )
                target_audit = "scope=all" if (res.get("scope") == "all" or scope_str == "all") else (uid_str or tok_str)
                self._audit_admin(
                    "uid_toggle_apps",
                    "api_ops",
                    target_audit,
                    {"scope": scope_str, "appId": app_id, "enabled": enabled_bool, "apps": apps_map},
                )
                self._send_json(200, {
                    "ok": True,
                    "scope": res.get("scope") or scope_str,
                    "uidString": res.get("uidString") or uid_str,
                    "apps": res.get("apps", []),
                    "data": res.get("raw", {}),
                    "message": "Đã cập nhật App mặc định cho toàn bộ UID (scope=all)!" if (res.get("scope") == "all" or scope_str == "all") else "Đã cập nhật trạng thái App trên DNS V2!",
                })
            except Exception as e_app:
                self._audit_admin(
                    "uid_toggle_apps",
                    "api_ops",
                    "scope=all" if scope_str == "all" else (uid_str or tok_str),
                    {"scope": scope_str, "appId": app_id, "error": str(e_app)},
                    result="error",
                )
                sc = getattr(e_app, "status_code", None)
                self._send_json(sc if isinstance(sc, int) and 400 <= sc < 600 else 400, {"ok": False, "error": str(e_app)})
            return

        # API Admin: Rà soát & chuẩn hóa Bật/Tắt App hàng loạt dựa theo đơn Bot + Web + Web Chính
        if path == "/api/admin/reconcile_uid_apps":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            dry_run = bool(body.get("dry_run", False))
            active_only = bool(body.get("active_only", False))
            expired_only = bool(body.get("expired_only", False))
            try:
                max_items = int(body.get("max_items", 0) or 0)
            except (TypeError, ValueError):
                max_items = 0
            try:
                import order_service
                rep = order_service.reconcile_all_uid_apps(
                    apply_changes=not dry_run,
                    active_only=active_only,
                    max_items=max_items,
                    expired_only=expired_only,
                )
                self._audit_admin(
                    "reconcile_uid_apps",
                    "api_ops",
                    "all_uids",
                    {"dry_run": dry_run, "active_only": active_only, "expired_only": expired_only, "checked": rep.get("checked"), "fixed": rep.get("fixed"), "expired_turned_off": rep.get("expired_turned_off"), "failed": rep.get("failed")},
                )
                self._send_json(200, rep)
            except Exception as e_rec:
                self._send_json(500, {"ok": False, "error": str(e_rec)})
            return

        # API Admin: Duyệt đơn và kích hoạt tự động 1-chạm
        if path == "/api/admin/approve_order":
            if not self._require_permission("orders", params=params, body=body, require_csrf=True):
                return
            order_id = str(body.get("order_id", "")).strip()
            tx_id = str(body.get("tx_id", "")).strip()
            paid_amt = body.get("paid_amount")
            order = db.get_order(order_id)
            if not order:
                self._send_json(404, {"ok": False, "error": "Không tìm thấy đơn hàng trong hệ thống"})
                return
            if order.get("status") == "done":
                self._send_json(400, {"ok": False, "error": "Đơn hàng này đã được duyệt trước đó rồi"})
                return
            if tx_id:
                existing_tx = db.get_used_tx_ids().get(tx_id)
                if existing_tx and existing_tx.get("order_id") not in (None, "", order_id):
                    self._send_json(409, {"ok": False, "error": f"Giao dịch {tx_id} đã được gán cho đơn {existing_tx.get('order_id')}"})
                    return
                if not existing_tx:
                    db.mark_tx_used(tx_id, order_id)
                upd_kw = {"payment_tx_id": tx_id}
                try:
                    if paid_amt is not None and float(paid_amt) > 0:
                        upd_kw["paid_amount"] = float(paid_amt)
                except (TypeError, ValueError):
                    pass
                db.update_order(order_id, **upd_kw)

            from order_service import execute_order_activation
            memo_code = utils.format_bank_memo(order_id) or f"ORDER_{order_id}"
            try:
                if BOT_LOOP:
                    future = asyncio.run_coroutine_threadsafe(
                        execute_order_activation(BOT_INSTANCE, order_id),
                        BOT_LOOP
                    )
                    ok, msg = future.result(timeout=45)
                else:
                    ok, msg = asyncio.run(execute_order_activation(BOT_INSTANCE, order_id))

                final_od = db.get_order(order_id) or {}
                final_memo = utils.format_bank_memo(str(final_od.get("order_id") or order_id)) or memo_code
                self._audit_admin("approve_order", "orders", final_memo, {"ok": ok, "msg": msg}, result="ok" if ok else "error")
                if ok:
                    self._send_json(200, {"ok": True, "message": f"Đã duyệt và kích hoạt thành công đơn {final_memo}!"})
                else:
                    self._send_json(400, {"ok": False, "error": f"Lỗi kích hoạt API: {msg}"})
            except Exception as e:
                self._audit_admin("approve_order", "orders", memo_code, {"error": str(e)}, result="error")
                self._send_json(500, {"ok": False, "error": f"Lỗi xử lý duyệt đơn: {e}"})
            return

        # API Admin: Từ chối / Hủy đơn hàng
        if path == "/api/admin/reject_order":
            if not self._require_permission("orders", params=params, body=body, require_csrf=True):
                return
            raw_oid = str(body.get("order_id", "")).strip()
            order_id = raw_oid if db.get_order(raw_oid) else utils.extract_order_id(raw_oid)
            reason = str(body.get("reason", "Admin hủy đơn thủ công")).strip()
            force_reject = bool(body.get("force", False))
            order = db.get_order(order_id)
            if not order:
                self._send_json(404, {"ok": False, "error": "Không tìm thấy đơn hàng"})
                return

            cur_status = str(order.get("status") or "").strip().lower()
            allowed_statuses = db.UNPAID_ORDER_STATUSES
            is_force_paid_or_failed = cur_status in ("paid_review", "failed")
            if force_reject and is_force_paid_or_failed:
                allowed_statuses = (*db.UNPAID_ORDER_STATUSES, "paid_review", "failed")

            if not db.update_order(
                order_id, expected_statuses=allowed_statuses,
                status="rejected", rejected_reason=reason, rejected_at=datetime.now().isoformat(),
                admin_rejected=True,
                admin_force_rejected=bool(force_reject and is_force_paid_or_failed),
            ):
                if is_force_paid_or_failed and not force_reject:
                    self._send_json(409, {"ok": False, "error": "Đơn này đang ở trạng thái Đã nhận tiền / Lỗi kích hoạt. Vui lòng xác nhận hủy cưỡng bức từ giao diện Admin."})
                else:
                    self._send_json(409, {"ok": False, "error": "Đơn không còn chờ thanh toán hoặc duyệt. Hãy kiểm tra lại giao dịch trước khi xử lý."})
                return
            memo_code = utils.format_bank_memo(order_id) or f"ORDER_{order_id}"
            self._audit_admin("reject_order", "orders", memo_code, {"reason": reason})
            try:
                if BOT_INSTANCE and order.get("user_id"):
                    coro = BOT_INSTANCE.send_message(
                        chat_id=int(order["user_id"]),
                        text=f"🚫 Đơn hàng <code>{memo_code}</code> đã bị từ chối/hủy bởi Quản trị viên.\nLý do: <i>{reason}</i>\nNếu bạn đã chuyển khoản, vui lòng liên hệ CSKH để được hỗ trợ.",
                        parse_mode="HTML"
                    )
                    if BOT_LOOP:
                        asyncio.run_coroutine_threadsafe(coro, BOT_LOOP)
                    else:
                        asyncio.run(coro)
            except Exception:
                pass
            self._send_json(200, {"ok": True, "message": f"Đã từ chối đơn hàng {memo_code}!"})
            return

        # API Admin: Hủy đơn chờ quá hạn & xóa đơn nháp/rác chưa thanh toán
        if path == "/api/admin/cleanup_stale_orders":
            if not self._require_permission("orders", params=params, body=body, require_csrf=True):
                return
            from order_service import cleanup_stale_unpaid_orders
            try:
                max_h = float(body.get("max_age_hours") if body.get("max_age_hours") is not None else 0.0)
            except (TypeError, ValueError):
                max_h = 0.0
            rep = cleanup_stale_unpaid_orders(max_draft_age_hours=max_h)
            self._audit_admin("cleanup_stale_orders", "orders", f"cancelled={rep['cancelled_count']},deleted={rep['deleted_count']}", rep)
            self._send_json(200, {
                **rep,
                "message": f"Đã hủy {rep['cancelled_count']} đơn quá hạn & xóa {rep['deleted_count']} đơn nháp/rác!",
            })
            return

        # API Admin: Khóa / Mở khóa khách hàng
        if path == "/api/admin/toggle_ban":
            if not self._require_permission("users_ban", params=params, body=body, require_csrf=True):
                return
            user_id = str(body.get("user_id", "")).strip()
            should_ban = bool(body.get("ban", True))
            reason = str(body.get("reason", "Vi phạm quy định shop")).strip()
            if should_ban:
                db.ban_user(user_id, reason)
                self._audit_admin("ban_user", "users_ban", user_id, {"reason": reason})
                self._send_json(200, {"ok": True, "message": f"Đã khóa người dùng {user_id}"})
            else:
                db.unban_user(user_id)
                self._audit_admin("unban_user", "users_ban", user_id)
                self._send_json(200, {"ok": True, "message": f"Đã mở khóa người dùng {user_id}"})
            return

        # API Admin: Sửa Username / UID đơn hàng lỗi và (tuỳ chọn) Duyệt kích hoạt lại
        if path == "/api/admin/update_order_account":
            if not self._require_permission("orders", params=params, body=body, require_csrf=True):
                return
            raw_oid = str(body.get("order_id", "")).strip()
            order_id = raw_oid if db.get_order(raw_oid) else utils.extract_order_id(raw_oid)
            new_acc_raw = str(body.get("new_account") or body.get("username") or "").strip()
            sp_acc_raw = str(body.get("spotify_account") or "").strip()
            approve_now = bool(body.get("approve", True))
            order = db.get_order(order_id)
            if not order:
                self._send_json(404, {"ok": False, "error": "Không tìm thấy đơn hàng trong hệ thống"})
                return
            if order.get("status") == "done":
                self._send_json(400, {"ok": False, "error": "Đơn hàng này đã hoàn tất trước đó rồi"})
                return
            if not new_acc_raw:
                self._send_json(400, {"ok": False, "error": "Vui lòng nhập Username hoặc UID mới!"})
                return

            prod = str(order.get("product", "")).strip()
            if prod == "spotify":
                clean_acc = utils.extract_spotify_uid(new_acc_raw) or utils.clean_input(new_acc_raw)
            else:
                clean_acc = utils.clean_input(new_acc_raw).lstrip("@")
            if not clean_acc:
                self._send_json(400, {"ok": False, "error": "Username / UID mới không hợp lệ!"})
                return

            upd = {
                "uid": clean_acc,
                "identifier": clean_acc,
                "account_target": clean_acc,
                "display_name": clean_acc,
            }
            if prod in ("locket", "combo", "locket_spotify", "locket_ai", "filter_topup", "caption_pack", "studio_caption", "apps_upgrade"):
                upd["locket_username"] = clean_acc
            if prod in ("combo", "locket_spotify") and sp_acc_raw:
                clean_sp = utils.extract_spotify_uid(sp_acc_raw) or utils.clean_input(sp_acc_raw)
                upd["spotify_uid"] = clean_sp
                upd["spotify_target"] = clean_sp
                upd["spotify_username"] = clean_sp
            if approve_now and order.get("status") in ("failed", "rejected", "cancelled"):
                upd["status"] = "pending_approval"

            memo_code = utils.format_bank_memo(order_id) or f"ORDER_{order_id}"
            db.update_order(order_id, **upd)
            if not approve_now:
                self._audit_admin("update_order_account", "orders", memo_code, {"new_account": clean_acc, "approve": False})
                self._send_json(200, {"ok": True, "message": f"Đã cập nhật tài khoản đơn {memo_code} thành {clean_acc}!"})
                return

            from order_service import execute_order_activation
            try:
                if BOT_LOOP:
                    future = asyncio.run_coroutine_threadsafe(
                        execute_order_activation(BOT_INSTANCE, order_id),
                        BOT_LOOP
                    )
                    ok_act, msg_act = future.result(timeout=45)
                else:
                    ok_act, msg_act = asyncio.run(execute_order_activation(BOT_INSTANCE, order_id))

                self._audit_admin(
                    "update_order_account", "orders", memo_code,
                    {"new_account": clean_acc, "approve": True, "ok": ok_act, "msg": str(msg_act)[:120]},
                    result="ok" if ok_act else "error",
                )
                if ok_act:
                    self._send_json(200, {"ok": True, "message": f"Đã sửa thành [{clean_acc}] và kích hoạt thành công đơn {memo_code}!"})
                else:
                    self._send_json(400, {"ok": False, "error": f"Đã lưu [{clean_acc}] nhưng lỗi kích hoạt API: {msg_act}"})
            except Exception as e_act:
                self._audit_admin("update_order_account", "orders", memo_code, {"new_account": clean_acc, "error": str(e_act)}, result="error")
                self._send_json(500, {"ok": False, "error": f"Đã lưu [{clean_acc}], lỗi kích hoạt: {e_act}"})
            return

        # API Admin: Kiểm tra / Cấp thêm lượt Caption VIP cho tài khoản Locket
        if path == "/api/admin/grant_caption_quota":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            action = str(body.get("action") or "grant").strip().lower()
            ident = str(body.get("identifier") or body.get("username") or body.get("uid") or "").strip()
            if not ident:
                self._send_json(400, {"ok": False, "error": "Vui lòng nhập Username hoặc UID Locket!"})
                return

            clean_ident = utils.clean_input(ident).lstrip("@")
            resolved_uid = clean_ident
            resolved_uname = clean_ident
            is_vip = False
            try:
                is_vip, v_info = self._verify_customer_locket_vip(clean_ident)
                if "error" not in v_info:
                    resolved_uid = str(v_info.get("uid") or resolved_uid).strip()
                    resolved_uname = str(v_info.get("username") or resolved_uname).strip().lstrip("@")
            except Exception:
                pass

            if action == "check":
                q_raw = db.get_caption_quota_info(resolved_uid, resolved_uname)
                q_norm = {
                    "free": q_raw.get("free_quota", 5),
                    "extra": q_raw.get("extra_quota", 0),
                    "total": q_raw.get("total_quota", 5),
                    "granted_orders": q_raw.get("granted_orders", []),
                }
                self._send_json(200, {
                    "ok": True,
                    "uid": resolved_uid,
                    "username": resolved_uname,
                    "is_vip": is_vip,
                    "caption_quota": q_norm,
                })
                return

            try:
                extra_qty = int(body.get("extra_captions", 0))
                if not (1 <= extra_qty <= 1000):
                    raise ValueError()
            except Exception:
                self._send_json(400, {"ok": False, "error": "Số lượt cộng thêm phải từ 1 đến 1000!"})
                return

            q_raw = db.add_caption_quota(
                uid=resolved_uid,
                extra_captions=extra_qty,
                username=resolved_uname,
                order_id=f"WEB_ADMIN_{uuid.uuid4().hex[:8]}",
            )
            q_norm = {
                "free": q_raw.get("free_quota", 5),
                "extra": q_raw.get("extra_quota", 0),
                "total": q_raw.get("total_quota", 5),
                "granted_orders": q_raw.get("granted_orders", []),
            }
            self._audit_admin("grant_caption_quota", "api_ops", f"@{resolved_uname}", {"extra_qty": extra_qty})
            self._send_json(200, {
                "ok": True,
                "uid": resolved_uid,
                "username": resolved_uname,
                "is_vip": is_vip,
                "caption_quota": q_norm,
                "message": f"Đã cộng +{extra_qty} Caption VIP cho @{resolved_uname} (Tổng hạn mức: {q_norm['total']})!",
            })
            return

        # API Admin: Xóa toàn bộ bộ nhớ đệm API 30s & đồng bộ bảng giá
        if path == "/api/admin/clear_cache":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            res_c = api.clear_all_caches()
            try:
                db.apply_custom_prices()
            except Exception:
                pass
            self._audit_admin("clear_cache", "api_ops", "all_caches")
            self._send_json(200, {
                "ok": True,
                "cleared_lookups": res_c.get("cleared_lookups", 0),
                "message": f"Đã xóa cache API ({res_c.get('cleared_lookups', 0)} mục tra cứu) và làm mới bảng giá!",
            })
            return

        # API Admin: Kiểm tra kết nối ThueAPIBank TPBank Live API & VietQR
        if path == "/api/admin/test_bank":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            qr_url = utils.get_vietqr_url(10000, "TESTBANKOK")
            try:
                from order_service import probe_bank_api_live
                res_bank = probe_bank_api_live(limit=5, include_ip=True)
                if res_bank.get("ok"):
                    self._audit_admin(
                        "test_bank", "api_ops", "thueapibank_api",
                        {"tx_count": res_bank.get("tx_count", 0), "latency_ms": res_bank.get("latency_ms", 0)},
                        result="ok",
                    )
                    self._send_json(200, {
                        **res_bank,
                        "bank_ok": True,
                        "qr_url": qr_url,
                    })
                else:
                    self._audit_admin("test_bank", "api_ops", "thueapibank_api", {"error": res_bank.get("error", "")}, result="error")
                    self._send_json(200, {
                        **res_bank,
                        "bank_ok": False,
                        "qr_url": qr_url,
                    })
            except Exception as e_sp:
                self._audit_admin("test_bank", "api_ops", "thueapibank_api", {"error": str(e_sp)}, result="error")
                self._send_json(200, {
                    "ok": False,
                    "bank_ok": False,
                    "qr_url": qr_url,
                    "error": f"Lỗi kết nối ThueAPIBank API: {e_sp}",
                })
            return

        # API Admin: Gửi tin nhắn Telegram trực tiếp (1 user hoặc Broadcast toàn hệ thống)
        if path == "/api/admin/telegram_send":
            if not self._require_permission("bot_control", params=params, body=body, require_csrf=True):
                return
            self._audit_admin("telegram_send", "bot_control", str(body.get("mode", "single")), {"user_id": body.get("user_id")})
            if not BOT_INSTANCE:
                self._send_json(503, {"ok": False, "error": "Bot Telegram chưa chạy trong tiến trình hiện tại."})
                return
            mode = str(body.get("mode", "single")).strip().lower()
            message_txt = str(body.get("message", "")).strip()
            target_uid = str(body.get("user_id", "")).strip()
            if not message_txt:
                self._send_json(400, {"ok": False, "error": "Vui lòng nhập nội dung tin nhắn cần gửi!"})
                return

            async def _send_safe(uid_int: int, txt: str):
                try:
                    await BOT_INSTANCE.send_message(chat_id=uid_int, text=txt, parse_mode="HTML")
                except Exception:
                    await BOT_INSTANCE.send_message(chat_id=uid_int, text=txt)

            if mode == "single":
                if not target_uid:
                    self._send_json(400, {"ok": False, "error": "Thiếu Telegram User ID khách hàng!"})
                    return
                try:
                    uid_int = int(target_uid)
                    if BOT_LOOP:
                        fut = asyncio.run_coroutine_threadsafe(_send_safe(uid_int, message_txt), BOT_LOOP)
                        fut.result(timeout=12)
                    else:
                        asyncio.run(_send_safe(uid_int, message_txt))
                    self._send_json(200, {"ok": True, "message": f"Đã gửi tin nhắn Telegram tới User ID {uid_int}!"})
                except Exception as e_dm:
                    self._send_json(400, {"ok": False, "error": f"Gửi thất bại (khách có thể đã chặn bot): {e_dm}"})
                return

            if mode == "broadcast":
                user_ids = list(db.get_users().keys())
                total_u = len(user_ids)
                if total_u == 0:
                    self._send_json(400, {"ok": False, "error": "Chưa có người dùng Telegram nào để phát sóng."})
                    return

                async def _broadcast_bg():
                    sent_c = 0
                    fail_c = 0
                    for uid_s in user_ids:
                        try:
                            await _send_safe(int(uid_s), message_txt)
                            sent_c += 1
                            await asyncio.sleep(0.05)
                        except Exception:
                            fail_c += 1
                    for aid in getattr(config, "ADMIN_IDS", []):
                        try:
                            await BOT_INSTANCE.send_message(
                                chat_id=aid,
                                text=(
                                    f"📢 <b>KẾT QUẢ BROADCAST TỪ WEB ADMIN</b>\n"
                                    f"✅ Thành công: <b>{sent_c}/{total_u}</b>\n"
                                    f"❌ Thất bại/Chặn bot: <b>{fail_c}</b>"
                                ),
                                parse_mode="HTML",
                            )
                        except Exception:
                            pass

                if BOT_LOOP:
                    asyncio.run_coroutine_threadsafe(_broadcast_bg(), BOT_LOOP)
                else:
                    threading.Thread(target=lambda: asyncio.run(_broadcast_bg()), daemon=True).start()
                self._send_json(200, {
                    "ok": True,
                    "total_users": total_u,
                    "message": f"Đã bắt đầu phát sóng tin nhắn tới {total_u} người dùng trong nền (báo cáo kết quả sẽ gửi về Bot Admin)!",
                })
                return

            self._send_json(400, {"ok": False, "error": "Chế độ gửi không hợp lệ (chọn single hoặc broadcast)."})
            return

        # API Admin: Thêm / Cập nhật Khung Widget CTV lên locket.2707226.xyz
        if path == "/api/admin/ctv/frames":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            url_img = _resolve_frame_url(str(body.get("url") or body.get("image_url") or "").strip())
            name = str(body.get("name", "")).strip()
            frame_id = str(body.get("frame_id") or body.get("id") or "").strip()
            target_uid = str(body.get("targetUid", "ALL")).strip() or "ALL"
            target_uids = body.get("targetUids")
            active = bool(body.get("active", True))
            if not url_img or not url_img.startswith("http"):
                self._send_json(400, {"ok": False, "error": "Vui lòng nhập URL ảnh khung PNG hợp lệ (bắt đầu bằng https://)!"})
                return
            try:
                res = api.ctv_save_frame(
                    url_img=url_img,
                    name=name,
                    target_uid=target_uid,
                    target_uids=target_uids if isinstance(target_uids, list) else None,
                    active=active,
                    frame_id=frame_id,
                )
                self._audit_admin("ctv_save_frame", "api_ops", frame_id or name or url_img[:80], {"target_uid": target_uid, "active": active})
                self._send_json(200, res)
            except Exception as e_fr:
                self._audit_admin("ctv_save_frame", "api_ops", frame_id or name, {"error": str(e_fr)}, result="error")
                self._send_json(400, {"ok": False, "error": str(e_fr)})
            return

        # API Admin: Xóa Khung Widget CTV trên locket.2707226.xyz
        if path == "/api/admin/ctv/frames/delete":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            frame_id = str(body.get("frame_id") or body.get("id") or "").strip()
            if not frame_id:
                self._send_json(400, {"ok": False, "error": "Thiếu ID khung cần xóa!"})
                return
            try:
                res = api.ctv_delete_frame(frame_id)
                self._audit_admin("ctv_delete_frame", "api_ops", frame_id)
                self._send_json(200, res)
            except Exception as e_dfr:
                self._audit_admin("ctv_delete_frame", "api_ops", frame_id, {"error": str(e_dfr)}, result="error")
                self._send_json(400, {"ok": False, "error": str(e_dfr)})
            return

        # API Admin: Đồng bộ toàn diện & phát hiện tính năng/gói mới từ locket.2707226.xyz
        if path == "/api/admin/sync_all_upstream":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            from order_service import sync_all_upstream_features
            brand_cookie = str(body.get("cookie") or "").strip()
            include_orders = bool(body.get("include_orders", True))
            apply_changes = bool(body.get("apply_changes", False))
            notify_admin = bool(body.get("notify_admin", False))
            rep = dict(sync_all_upstream_features(
                force=True,
                brand_cookie=brand_cookie,
                include_orders=include_orders,
                apply_changes=apply_changes,
                notify_admin=notify_admin,
            ))
            rep.pop("snapshot", None)
            rep.pop("approved_snapshot", None)
            self._audit_admin("sync_all_upstream", "api_ops", "locket.2707226.xyz", {"apply_changes": apply_changes, "ok": rep.get("ok")})
            self._send_json(200, rep)
            return

        # API Admin: Xác nhận duyệt & áp dụng các cập nhật mới từ locket.2707226.xyz lên web
        if path == "/api/admin/approve_upstream_sync":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            from order_service import approve_and_apply_upstream_sync
            brand_cookie = str(body.get("cookie") or "").strip()
            rep = dict(approve_and_apply_upstream_sync(brand_cookie=brand_cookie))
            rep.pop("snapshot", None)
            rep.pop("approved_snapshot", None)
            self._audit_admin("approve_upstream_sync", "api_ops", "locket.2707226.xyz")
            self._send_json(200, rep)
            return

        # API Admin: Đánh dấu đã xem thông báo cái mới (không áp dụng tự động)
        if path == "/api/admin/dismiss_upstream_alert":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            from order_service import dismiss_upstream_alert
            rep = dict(dismiss_upstream_alert())
            rep.pop("snapshot", None)
            rep.pop("approved_snapshot", None)
            self._audit_admin("dismiss_upstream_alert", "api_ops", "locket.2707226.xyz")
            self._send_json(200, rep)
            return

        # API Admin: Nhập gói cước mới phát hiện từ locket.2707226.xyz vào bảng giá shop
        if path == "/api/admin/import_upstream_package":
            if not self._require_permission("prices", params=params, body=body, require_csrf=True):
                return
            from order_service import import_upstream_package
            try:
                code = str(body.get("code") or "").strip()
                price_vnd = int(body.get("price_vnd") or 0)
                target_prod = str(body.get("target_product") or "").strip()
                plan_key = str(body.get("plan_key") or "").strip()
                label = str(body.get("label") or "").strip()
                saved = import_upstream_package(
                    code=code,
                    price_vnd=price_vnd,
                    target_product=target_prod,
                    plan_key=plan_key,
                    label=label,
                )
                self._audit_admin("import_upstream_package", "prices", code, {"price_vnd": price_vnd, "target_product": target_prod})
                self._send_json(200, {
                    "ok": True,
                    "imported": saved,
                    "message": f"Đã nhập gói {saved.get('packageCode')} ({price_vnd:,}đ) vào cửa hàng!",
                })
            except Exception as e_imp:
                self._send_json(400, {"ok": False, "error": str(e_imp)})
            return

        # API Admin: Đồng bộ Kho Khung Mẫu Dùng Chung từ web chính (locket.2707226.xyz/api/ctv/brand/shared)
        if path == "/api/admin/ctv/sync_frame_library":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            action = str(body.get("action") or "sync").strip().lower()
            raw_json = body.get("raw_json")
            raw_frames = body.get("frames")
            cookie_val = str(body.get("cookie") or "").strip()

            source_payload = raw_frames if raw_frames is not None else raw_json
            if action != "clear" and not source_payload and cookie_val:
                try:
                    source_payload = api.ctv_get_shared_brand_frames(cookie=cookie_val)
                except Exception as e_ck:
                    self._send_json(400, {"ok": False, "error": f"Không thể tải từ /api/ctv/brand/shared: {e_ck}"})
                    return

            frames_path, backup_path = _get_frames_library_paths()
            try:
                from order_service import normalize_and_save_shared_frames
                normalized = normalize_and_save_shared_frames(
                    source_payload, action=action, frames_path=frames_path, backup_path=backup_path
                )
            except Exception as e_fr_save:
                self._send_json(400, {"ok": False, "error": str(e_fr_save)})
                return

            try:
                api.clear_all_caches()
            except Exception:
                pass

            msg_ok = (
                "Đã tắt kho mẫu tĩnh cũ — chỉ dùng khung Live từ API CTV!"
                if action == "clear"
                else f"Đã đồng bộ thành công {len(normalized)} khung mẫu từ web chính!"
            )
            self._audit_admin("sync_frame_library", "api_ops", action, {"count": len(normalized)})
            self._send_json(200, {
                "ok": True,
                "count": len(normalized),
                "frames": normalized,
                "message": msg_ok,
            })
            return

        # API Admin: Thêm / Cập nhật Brand Caption hoặc Caption khách hàng lên locket.2707226.xyz
        if path == "/api/admin/ctv/captions":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            text_val = str(body.get("text", "")).strip()
            if not text_val:
                self._send_json(400, {"ok": False, "error": "Vui lòng nhập nội dung Caption!"})
                return
            uid_val = str(body.get("uid", "")).strip()
            target_uid = str(body.get("targetUid", "")).strip()
            if not uid_val and not target_uid:
                target_uid = "ALL"
            try:
                res = api.ctv_save_caption(
                    text=text_val,
                    uid=uid_val,
                    icon=str(body.get("icon", "")).strip(),
                    icon_type=str(body.get("iconType", "")).strip(),
                    symbol_name=str(body.get("symbolName", "")).strip(),
                    colors=body.get("colors") if isinstance(body.get("colors"), list) else None,
                    target_uid=target_uid,
                    active=bool(body.get("active", True)),
                    caption_id=str(body.get("caption_id") or body.get("id") or "").strip(),
                    group_name=str(body.get("groupName") or "").strip(),
                )
                self._audit_admin("ctv_save_caption", "api_ops", text_val[:80], {"target_uid": target_uid or uid_val, "active": bool(body.get("active", True))})
                self._send_json(200, res)
            except Exception as e_cp:
                self._audit_admin("ctv_save_caption", "api_ops", text_val[:80], {"error": str(e_cp)}, result="error")
                self._send_json(400, {"ok": False, "error": str(e_cp)})
            return

        # API Admin: Xóa Caption CTV / Caption khách hàng trên locket.2707226.xyz
        if path == "/api/admin/ctv/captions/delete":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            caption_id = str(body.get("caption_id") or body.get("id") or "").strip()
            uid_val = str(body.get("uid") or "").strip()
            if not caption_id:
                self._send_json(400, {"ok": False, "error": "Thiếu ID Caption cần xóa!"})
                return
            try:
                res = api.ctv_delete_caption(caption_id, uid=uid_val)
                self._audit_admin("ctv_delete_caption", "api_ops", caption_id, {"uid": uid_val})
                self._send_json(200, res)
            except Exception as e_dcp:
                self._audit_admin("ctv_delete_caption", "api_ops", caption_id, {"error": str(e_dcp)}, result="error")
                self._send_json(400, {"ok": False, "error": str(e_dcp)})
            return

        # API Admin: Bật / Tắt Bộ Lọc Màu LUT trên locket.2707226.xyz
        if path == "/api/admin/ctv/filters/toggle":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            filter_id = str(body.get("filterId", "")).strip()
            enabled = bool(body.get("enabled", True))
            if not filter_id:
                self._send_json(400, {"ok": False, "error": "Thiếu filterId cần bật/tắt!"})
                return
            try:
                res = api.ctv_toggle_filter(filter_id=filter_id, enabled=enabled)
                self._audit_admin("ctv_toggle_filter", "api_ops", filter_id, {"enabled": enabled})
                self._send_json(200, res)
            except Exception as e_tg:
                self._audit_admin("ctv_toggle_filter", "api_ops", filter_id, {"error": str(e_tg)}, result="error")
                self._send_json(400, {"ok": False, "error": str(e_tg)})
            return

        # API Admin: Upload 3D LUT .cube dạng JSON Base64 (dự phòng khi không dùng multipart)
        if path == "/api/admin/ctv/filters/upload":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            filename = os.path.basename(str(body.get("filename", "")).strip() or "custom.cube")
            file_b64 = str(body.get("file_b64", "")).strip()
            lut_name = str(body.get("name", "")).strip()
            if not file_b64 or not filename.lower().endswith(".cube"):
                self._send_json(400, {"ok": False, "error": "Vui lòng gửi file .cube hợp lệ!"})
                return
            try:
                if "," in file_b64:
                    file_b64 = file_b64.split(",", 1)[1]
                file_bytes = base64.b64decode(file_b64)
                if len(file_bytes) > 20 * 1024 * 1024:
                    self._send_json(413, {"ok": False, "error": "Dung lượng file vượt quá 20MB!"})
                    return
                res = api.ctv_upload_filter(file_bytes=file_bytes, filename=filename, name=lut_name)
                self._audit_admin("ctv_upload_filter", "api_ops", filename, {"name": lut_name})
                self._send_json(200, res)
            except Exception as e_b64:
                self._audit_admin("ctv_upload_filter", "api_ops", filename, {"error": str(e_b64)}, result="error")
                self._send_json(400, {"ok": False, "error": str(e_b64)})
            return

        # API Admin: Tải & Thêm 3D LUT (.cube) từ Link bên ngoài (Drive, Dropbox, GitHub, Web)
        if path == "/api/admin/ctv/filters/upload_url":
            if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                return
            ext_url = str(body.get("url", "")).strip()
            lut_name = str(body.get("name", "")).strip()
            if not ext_url:
                self._send_json(400, {"ok": False, "error": "Vui lòng nhập link tải file .cube bên ngoài!"})
                return
            try:
                res = api.ctv_upload_filter_from_url(external_url=ext_url, name=lut_name)
                self._audit_admin("ctv_upload_filter_url", "api_ops", ext_url[:120], {"name": lut_name})
                self._send_json(200, res)
            except Exception as e_u:
                self._audit_admin("ctv_upload_filter_url", "api_ops", ext_url[:120], {"error": str(e_u)}, result="error")
                self._send_json(400, {"ok": False, "error": str(e_u)})
            return

        # API Upload ảnh khung PNG từ máy tính (Admin RBAC hoặc Khách VIP đã xác thực)
        if path == "/api/upload_frame_image":
            has_admin_auth = (self.headers.get("Authorization") or "").strip().lower().startswith("bearer ")
            ident = str(body.get("identifier", "")).strip()
            if has_admin_auth:
                if not self._require_permission("api_ops", params=params, body=body, require_csrf=True):
                    return
            else:
                if not ident:
                    self._send_json(401, {"ok": False, "error": "Vui lòng kết nối tài khoản Locket VIP trước khi tải khung ảnh lên!"})
                    return
                is_vip, info = self._verify_customer_locket_vip(ident)
                if not is_vip:
                    self._send_json(403, {"ok": False, "error": info.get("error") or "Tài khoản chưa kích hoạt Locket Gold VIP để tải khung lên máy chủ."})
                    return
                up_ok, up_reason = check_upload_rate_limit(client_ip)
                if not up_ok:
                    self._send_json(429, {"ok": False, "error": up_reason})
                    return

            img_b64 = str(body.get("image_b64", "")).strip()
            if not img_b64:
                self._send_json(400, {"ok": False, "error": "Thiếu dữ liệu ảnh khung!"})
                return
            try:
                if "," in img_b64:
                    img_b64 = img_b64.split(",", 1)[1]
                raw_img = base64.b64decode(img_b64)
                if len(raw_img) > 5 * 1024 * 1024:
                    self._send_json(413, {"ok": False, "error": "Ảnh khung tối đa 5MB!"})
                    return
                if raw_img.startswith(b"\x89PNG\r\n\x1a\n"):
                    ext = "png"
                elif raw_img[:4] == b"RIFF" and raw_img[8:12] == b"WEBP":
                    ext = "webp"
                else:
                    self._send_json(400, {"ok": False, "error": "Chỉ hỗ trợ ảnh khung PNG trong suốt hoặc WEBP!"})
                    return

                up_dir = os.path.join(os.path.dirname(__file__), "assets", "uploads", "frames")
                os.makedirs(up_dir, exist_ok=True)
                fname = f"frame_{uuid.uuid4().hex[:12]}.{ext}"
                fpath = os.path.join(up_dir, fname)
                with open(fpath, "wb") as f_out:
                    f_out.write(raw_img)

                base_web = getattr(config, "WEBSITE_URL", "https://alopremium.shop").rstrip("/")
                allowed_host = urlparse(base_web).netloc.lower()
                host_hdr = self.headers.get("Host", "").strip()
                if host_hdr and (host_hdr.lower() == allowed_host or host_hdr.lower().endswith(".onrender.com")):
                    public_url = f"https://{host_hdr}/assets/uploads/frames/{fname}"
                else:
                    public_url = f"{base_web}/assets/uploads/frames/{fname}"
                self._send_json(200, {"ok": True, "url": public_url, "local_path": f"/assets/uploads/frames/{fname}"})
            except Exception as e_img:
                self._send_json(400, {"ok": False, "error": f"Lỗi xử lý ảnh khung: {e_img}"})
            return

        # 1.1 API Khách hàng kết nối tài khoản Locket với mục Tính Năng VIP (Chỉ mở khi đã mua gói VIP)
        if path == "/api/features/connect_uid":
            sys_cfg = db.get_system_settings()
            if not sys_cfg.get("website_enabled", True) or sys_cfg.get("maintenance_mode", False):
                self._send_json(503, {"ok": False, "error": sys_cfg.get("maintenance_message") or "Hệ thống đang bảo trì!"})
                return
            if not sys_cfg.get("registration_enabled", True) or not db.is_feature_enabled("studio"):
                self._send_json(403, {"ok": False, "error": "Tính năng Locket Custom Studio hiện đang tạm khóa bởi Quản trị viên."})
                return
            raw_id = str(body.get("identifier", "") or body.get("username", "") or body.get("uid", "")).strip()
            if not raw_id:
                self._send_json(400, {"ok": False, "error": "Vui lòng nhập Username Locket của bạn!"})
                return

            is_vip, info = self._verify_customer_locket_vip(raw_id)
            if "error" in info:
                self._send_json(400, {"ok": False, "error": info["error"]})
                return
            if isinstance(info, dict) and info.get("avatar"):
                info["avatar"] = _proxy_media_url(info["avatar"])

            verified_uid = info["uid"]
            verified_uname = info["username"]
            free_q = int(getattr(config, "FREE_CAPTION_QUOTA", 5))

            if not is_vip:
                self._send_json(200, {
                    "ok": True,
                    "account": info,
                    "customer_captions": [],
                    "customer_frames": [],
                    "caption_quota": {
                        "free": free_q,
                        "extra": 0,
                        "total": free_q,
                        "used": 0,
                        "remaining": 0,
                    },
                })
                return

            # Lấy danh sách Caption cá nhân RIÊNG của chính khách hàng này từ https://locket.2707226.xyz
            customer_captions = []
            try:
                cap_res = api.ctv_get_captions(uid=verified_uid)
                if isinstance(cap_res, dict) and cap_res.get("ok"):
                    customer_captions = cap_res.get("captions", []) or []
            except Exception:
                try:
                    cap_res2 = api.ctv_get_captions(uid=verified_uname)
                    if isinstance(cap_res2, dict) and cap_res2.get("ok"):
                        customer_captions = cap_res2.get("captions", []) or []
                except Exception:
                    pass
            masked_captions = []
            for cp in customer_captions:
                if isinstance(cp, dict):
                    cpc = dict(cp)
                    if cpc.get("symbolPreviewUrl"):
                        cpc["symbolPreviewUrl"] = _proxy_media_url(cpc["symbolPreviewUrl"])
                    masked_captions.append(cpc)
                else:
                    masked_captions.append(cp)

            # Lấy danh sách Khung riêng của chính khách hàng từ CTV (ẩn tuyệt đối UID khách khác)
            def _extract_frame_targets(fr_obj):
                raw_t = str(fr_obj.get("targetUid") or "")
                return [x.strip() for x in raw_t.split(",") if x.strip()] + [
                    str(x).strip() for x in (fr_obj.get("targetUids") or []) if str(x).strip()
                ]

            def _is_user_exclusive_frame(fr_obj, v_uid, v_uname):
                t_list = _extract_frame_targets(fr_obj)
                if not t_list:
                    return False
                allowed_low = {s.lower().lstrip("@") for s in (v_uid, v_uname) if s}
                t_low = {x.lower().lstrip("@") for x in t_list}
                if "all" in t_low:
                    return False
                return bool(t_low) and t_low.issubset(allowed_low)

            customer_frames = []
            try:
                fr_res = api.ctv_get_frames(force_refresh=True)
                v_keys_low = {s.lower().lstrip("@") for s in (verified_uid, verified_uname) if s}
                raw_fr_list = fr_res.get("frames", []) or []
                for idx_fr, fr in enumerate(raw_fr_list):
                    if not isinstance(fr, dict) or not fr.get("active", True):
                        continue
                    t_list_low = {x.lower().lstrip("@") for x in _extract_frame_targets(fr)}
                    if t_list_low & v_keys_low:
                        masked_u = _proxy_media_url(fr.get("url"))
                        ts_sort = str(fr.get("updatedAt") or fr.get("createdAt") or f"{idx_fr:06d}")
                        customer_frames.append({
                            "id": fr.get("id"),
                            "name": fr.get("name") or "Khung Của Bạn",
                            "category": "Khung Cá Nhân Đã Nạp",
                            "group": "my_frames",
                            "image": masked_u,
                            "rawImage": masked_u,
                            "badge": "Đã Gán Tài Khoản",
                            "source": "customer_assigned",
                            "is_exclusive": _is_user_exclusive_frame(fr, verified_uid, verified_uname),
                            "_sort_key": ts_sort,
                        })
                customer_frames.sort(key=lambda x: x.get("_sort_key", ""), reverse=True)
                for cf in customer_frames:
                    cf.pop("_sort_key", None)
            except Exception:
                pass

            exclusive_frame_count = sum(1 for cf in customer_frames if cf.get("is_exclusive"))
            q_info = db.get_caption_quota_info(verified_uid, verified_uname)
            used_cap = len(masked_captions)
            total_cap = int(q_info.get("total_quota", free_q))

            self._send_json(200, {
                "ok": True,
                "account": info,
                "customer_captions": masked_captions,
                "customer_frames": customer_frames,
                "exclusive_frame_count": exclusive_frame_count,
                "duplicate_frames": exclusive_frame_count > 1,
                "frame_limit": 1,
                "caption_quota": {
                    "free": q_info.get("free_quota", free_q),
                    "extra": q_info.get("extra_quota", 0),
                    "total": total_cap,
                    "used": used_cap,
                    "remaining": max(0, total_cap - used_cap),
                },
            })
            return

        # 1.2 API Khách hàng VIP áp dụng Khung Widget (GIỚI HẠN NGHIÊM NGẶT 1 KHUNG / TÀI KHOẢN)
        if path == "/api/features/apply_frame":
            if not db.is_feature_enabled("studio") or db.get_system_settings().get("maintenance_mode", False):
                self._send_json(403, {"ok": False, "error": "Tính năng Locket Custom Studio hiện đang tạm khóa!"})
                return
            raw_id = str(body.get("identifier", "") or body.get("username", "") or body.get("uid", "")).strip()
            frame_url = _resolve_frame_url(str(body.get("url", "")).strip())
            frame_name = str(body.get("name", "")).strip() or "Khung Widget VIP"
            if not raw_id or not frame_url:
                self._send_json(400, {"ok": False, "error": "Thiếu Username Locket hoặc ảnh khung viền!"})
                return
            if not frame_url.startswith("https://"):
                self._send_json(400, {"ok": False, "error": "Ảnh khung viền không hợp lệ, vui lòng tải lại file ảnh PNG/WEBP!"})
                return

            is_vip, info = self._verify_customer_locket_vip(raw_id)
            if "error" in info:
                self._send_json(400, {"ok": False, "error": info["error"]})
                return
            if isinstance(info, dict) and info.get("avatar"):
                info["avatar"] = _proxy_media_url(info["avatar"])
            if not is_vip:
                self._send_json(403, {
                    "ok": False,
                    "error": f"Tài khoản @{info['username']} chưa kích hoạt Locket Gold VIP tại cửa hàng! Vui lòng mua gói (chỉ từ 5.000đ) để nạp khung trực tiếp lên máy chủ.",
                })
                return

            verified_uid = info["uid"]
            verified_uname = info["username"]
            try:
                # Thu thập khung cũ thuộc sở hữu riêng của tài khoản này để tự động thay thế (giới hạn 1 khung/người)
                old_personal_ids = []
                try:
                    cur_frames_res = api.ctv_get_frames(force_refresh=True)
                    allowed_low = {s.lower().lstrip("@") for s in (verified_uid, verified_uname) if s}
                    for fr in (cur_frames_res.get("frames", []) or []):
                        if not isinstance(fr, dict) or not fr.get("id"):
                            continue
                        raw_t = str(fr.get("targetUid") or "")
                        t_list = [x.strip() for x in raw_t.split(",") if x.strip()] + [
                            str(x).strip() for x in (fr.get("targetUids") or []) if str(x).strip()
                        ]
                        t_low = {x.lower().lstrip("@") for x in t_list}
                        if t_low and "all" not in t_low and t_low.issubset(allowed_low):
                            old_personal_ids.append(str(fr["id"]))
                except Exception:
                    old_personal_ids = []

                res = api.ctv_save_frame(
                    url_img=frame_url,
                    name=frame_name,
                    target_uid=verified_uid,
                    target_uids=[verified_uid],
                    active=True,
                )
                saved_frame = res.get("frame") if isinstance(res, dict) else None
                new_id = str(saved_frame.get("id") or "") if isinstance(saved_frame, dict) else ""

                replaced_count = 0
                for old_fid in old_personal_ids:
                    if new_id and old_fid == new_id:
                        continue
                    try:
                        api.ctv_delete_frame(old_fid)
                        replaced_count += 1
                    except Exception as e_del_old:
                        logger.warning(f"Cleanup old personal frame {old_fid} failed: {e_del_old}")

                if replaced_count > 0:
                    msg = f"Đã thay thế khung cũ và nạp '{frame_name}' cho @{info['username']} (giới hạn 1 khung/tài khoản)!"
                else:
                    msg = f"Đã nạp khung '{frame_name}' cho tài khoản @{info['username']} thành công!"
                self._send_json(200, {
                    "ok": True,
                    "message": msg,
                    "frame": saved_frame,
                    "replaced_count": replaced_count,
                    "frame_limit": 1,
                })
            except Exception as e_af:
                self._send_json(400, {"ok": False, "error": str(e_af)})
            return

        # 1.2b API Khách hàng VIP xóa khung cá nhân của chính mình trên locket.2707226.xyz
        if path == "/api/features/delete_frame":
            raw_id = str(body.get("identifier", "") or body.get("username", "") or body.get("uid", "")).strip()
            frame_id = str(body.get("frame_id") or body.get("id") or "").strip()
            if not raw_id or not frame_id:
                self._send_json(400, {"ok": False, "error": "Thiếu Username Locket hoặc ID khung cần xóa!"})
                return

            is_vip, info = self._verify_customer_locket_vip(raw_id)
            if "error" in info:
                self._send_json(400, {"ok": False, "error": info["error"]})
                return
            if not is_vip:
                self._send_json(403, {"ok": False, "error": f"Tài khoản @{info['username']} chưa kích hoạt Locket Gold VIP!"})
                return

            verified_uid = info["uid"]
            verified_uname = info["username"]
            try:
                cur_frames_res = api.ctv_get_frames(force_refresh=True)
                allowed_low = {s.lower().lstrip("@") for s in (verified_uid, verified_uname) if s}
                target_fr = None
                for fr in (cur_frames_res.get("frames", []) or []):
                    if isinstance(fr, dict) and str(fr.get("id") or "") == frame_id:
                        target_fr = fr
                        break
                if not target_fr:
                    self._send_json(404, {"ok": False, "error": "Không tìm thấy khung cần xóa trên hệ thống!"})
                    return

                raw_t = str(target_fr.get("targetUid") or "")
                t_list = [x.strip() for x in raw_t.split(",") if x.strip()] + [
                    str(x).strip() for x in (target_fr.get("targetUids") or []) if str(x).strip()
                ]
                t_low = {x.lower().lstrip("@") for x in t_list}
                if not t_low or "all" in t_low or not t_low.issubset(allowed_low):
                    self._send_json(403, {"ok": False, "error": "Bạn chỉ được xóa khung cá nhân thuộc tài khoản của chính mình!"})
                    return

                api.ctv_delete_frame(frame_id)
                self._send_json(200, {"ok": True, "message": "Đã xóa khung cá nhân khỏi tài khoản Locket!"})
            except Exception as e_df:
                self._send_json(400, {"ok": False, "error": str(e_df)})
            return

        # 1.2c API Dọn khung cá nhân bị trùng trên locket.2707226.xyz (giữ khung mới nhất hoặc khung chỉ định)
        if path == "/api/features/cleanup_frames":
            raw_id = str(body.get("identifier", "") or body.get("username", "") or body.get("uid", "")).strip()
            keep_id = str(body.get("keep_frame_id") or "").strip()
            if not raw_id:
                self._send_json(400, {"ok": False, "error": "Thiếu Username Locket!"})
                return

            is_vip, info = self._verify_customer_locket_vip(raw_id)
            if "error" in info:
                self._send_json(400, {"ok": False, "error": info["error"]})
                return
            if not is_vip:
                self._send_json(403, {"ok": False, "error": f"Tài khoản @{info['username']} chưa kích hoạt Locket Gold VIP!"})
                return

            verified_uid = info["uid"]
            verified_uname = info["username"]
            try:
                cur_frames_res = api.ctv_get_frames(force_refresh=True)
                allowed_low = {s.lower().lstrip("@") for s in (verified_uid, verified_uname) if s}
                own_frames = []
                for idx_fr, fr in enumerate(cur_frames_res.get("frames", []) or []):
                    if not isinstance(fr, dict) or not fr.get("id") or not fr.get("active", True):
                        continue
                    raw_t = str(fr.get("targetUid") or "")
                    t_list = [x.strip() for x in raw_t.split(",") if x.strip()] + [
                        str(x).strip() for x in (fr.get("targetUids") or []) if str(x).strip()
                    ]
                    t_low = {x.lower().lstrip("@") for x in t_list}
                    if t_low and "all" not in t_low and t_low.issubset(allowed_low):
                        ts_sort = str(fr.get("updatedAt") or fr.get("createdAt") or f"{idx_fr:06d}")
                        own_frames.append((ts_sort, fr))
                own_frames.sort(key=lambda item: item[0], reverse=True)
                if len(own_frames) <= 1:
                    self._send_json(200, {
                        "ok": True,
                        "deleted_count": 0,
                        "message": "Tài khoản chỉ đang có 1 khung chuẩn — không có khung dư cần dọn!",
                    })
                    return

                kept_fr = None
                if keep_id:
                    for _, fr in own_frames:
                        if str(fr.get("id") or "") == keep_id:
                            kept_fr = fr
                            break
                if kept_fr is None:
                    kept_fr = own_frames[0][1]
                kept_id_final = str(kept_fr.get("id") or "")

                deleted_cnt = 0
                for _, fr in own_frames:
                    fid = str(fr.get("id") or "")
                    if not fid or fid == kept_id_final:
                        continue
                    try:
                        api.ctv_delete_frame(fid)
                        deleted_cnt += 1
                    except Exception as e_cleanup:
                        logger.warning(f"Cleanup duplicate frame {fid} failed: {e_cleanup}")

                self._send_json(200, {
                    "ok": True,
                    "deleted_count": deleted_cnt,
                    "kept_frame": kept_fr,
                    "message": f"Đã giữ lại khung '{kept_fr.get('name') or 'mới nhất'}' và dọn sạch {deleted_cnt} khung cũ bị trùng!",
                })
            except Exception as e_cf:
                self._send_json(400, {"ok": False, "error": str(e_cf)})
            return

        # 1.3 API Khách hàng VIP lưu & gửi Caption SF Symbol lên tài khoản Locket của chính mình
        if path == "/api/features/save_caption":
            if not db.is_feature_enabled("studio") or db.get_system_settings().get("maintenance_mode", False):
                self._send_json(403, {"ok": False, "error": "Tính năng Locket Custom Studio hiện đang tạm khóa!"})
                return
            raw_id = str(body.get("identifier", "") or body.get("username", "") or body.get("uid", "")).strip()
            text_val = str(body.get("text", "")).strip()
            if not raw_id:
                self._send_json(400, {"ok": False, "error": "Vui lòng kết nối Username Locket trước khi lưu Caption!"})
                return
            if not text_val or len(text_val) > 100:
                self._send_json(400, {"ok": False, "error": "Nội dung Caption không được để trống và tối đa 100 ký tự!"})
                return

            is_vip, info = self._verify_customer_locket_vip(raw_id)
            if "error" in info:
                self._send_json(400, {"ok": False, "error": info["error"]})
                return
            if isinstance(info, dict) and info.get("avatar"):
                info["avatar"] = _proxy_media_url(info["avatar"])
            if not is_vip:
                self._send_json(403, {
                    "ok": False,
                    "error": f"Tài khoản @{info['username']} chưa kích hoạt Locket Gold VIP tại cửa hàng! Vui lòng nâng cấp gói (từ 5.000đ) để nạp Caption trực tiếp.",
                })
                return

            verified_uid = info["uid"]
            verified_uname = info["username"]
            icon_val = str(body.get("icon", "")).strip()
            icon_type = str(body.get("iconType", "symbol")).strip()
            symbol_name = str(body.get("symbolName", "") or icon_val).strip()
            colors = body.get("colors") if isinstance(body.get("colors"), list) else ["#FFB800", "#FF8008"]
            caption_id = str(body.get("caption_id") or body.get("id") or "").strip()
            group_name = str(body.get("groupName") or "").strip()

            try:
                caps_before = []
                try:
                    cb_res = api.ctv_get_captions(uid=verified_uid)
                    if isinstance(cb_res, dict) and cb_res.get("ok"):
                        caps_before = cb_res.get("captions", []) or []
                except Exception:
                    try:
                        cb_res2 = api.ctv_get_captions(uid=verified_uname)
                        if isinstance(cb_res2, dict) and cb_res2.get("ok"):
                            caps_before = cb_res2.get("captions", []) or []
                    except Exception:
                        caps_before = []

                q_info = db.get_caption_quota_info(verified_uid, verified_uname)
                total_cap = int(q_info.get("total_quota", 5))
                used_cap = len(caps_before)

                if caption_id:
                    if not any(str(c.get("id") or "") == caption_id for c in caps_before):
                        self._send_json(403, {"ok": False, "error": "Bạn chỉ được chỉnh sửa Caption thuộc tài khoản của chính mình!"})
                        return
                else:
                    if used_cap >= total_cap:
                        self._send_json(402, {
                            "ok": False,
                            "need_caption_topup": True,
                            "used_count": used_cap,
                            "total_quota": total_cap,
                            "error": f"Bạn đã dùng hết {used_cap}/{total_cap} Caption! Mua thêm gói +10 Caption (5.000đ) hoặc +30 Caption (10.000đ) để tạo thêm.",
                        })
                        return

                res = api.ctv_save_caption(
                    text=text_val,
                    uid=verified_uid,
                    icon=icon_val,
                    icon_type=icon_type,
                    symbol_name=symbol_name if icon_type == "symbol" else "",
                    colors=colors,
                    active=True,
                    caption_id=caption_id,
                    group_name=group_name,
                )
                caps_now = caps_before
                try:
                    c_res = api.ctv_get_captions(uid=verified_uid)
                    caps_now = c_res.get("captions", []) or []
                except Exception:
                    pass
                masked_caps_now = []
                for cp in caps_now:
                    if isinstance(cp, dict):
                        cpc = dict(cp)
                        if cpc.get("symbolPreviewUrl"):
                            cpc["symbolPreviewUrl"] = _proxy_media_url(cpc["symbolPreviewUrl"])
                        masked_caps_now.append(cpc)
                    else:
                        masked_caps_now.append(cp)
                used_after = len(masked_caps_now)
                self._send_json(200, {
                    "ok": True,
                    "message": res.get("message") or f"Đã nạp Caption riêng lên tài khoản @{verified_uname}!",
                    "caption": res.get("caption"),
                    "customer_captions": masked_caps_now,
                    "caption_quota": {
                        "free": q_info.get("free_quota", 5),
                        "extra": q_info.get("extra_quota", 0),
                        "total": total_cap,
                        "used": used_after,
                        "remaining": max(0, total_cap - used_after),
                    },
                })
            except Exception as e_sc:
                self._send_json(400, {"ok": False, "error": str(e_sc)})
            return

        # 1.3b API Khách hàng VIP xóa Caption cá nhân của chính mình trên locket.2707226.xyz
        if path == "/api/features/delete_caption":
            raw_id = str(body.get("identifier", "") or body.get("username", "") or body.get("uid", "")).strip()
            caption_id = str(body.get("caption_id") or body.get("id") or "").strip()
            if not raw_id or not caption_id:
                self._send_json(400, {"ok": False, "error": "Thiếu Username Locket hoặc ID Caption cần xóa!"})
                return

            is_vip, info = self._verify_customer_locket_vip(raw_id)
            if "error" in info:
                self._send_json(400, {"ok": False, "error": info["error"]})
                return
            if not is_vip:
                self._send_json(403, {"ok": False, "error": f"Tài khoản @{info['username']} chưa kích hoạt Locket Gold VIP!"})
                return

            verified_uid = info["uid"]
            verified_uname = info["username"]
            try:
                caps_before = []
                owner_uid = verified_uid
                try:
                    cb_res = api.ctv_get_captions(uid=verified_uid)
                    if isinstance(cb_res, dict) and cb_res.get("ok"):
                        caps_before = cb_res.get("captions", []) or []
                except Exception:
                    try:
                        cb_res2 = api.ctv_get_captions(uid=verified_uname)
                        if isinstance(cb_res2, dict) and cb_res2.get("ok"):
                            caps_before = cb_res2.get("captions", []) or []
                            owner_uid = verified_uname
                    except Exception:
                        caps_before = []

                if not any(str(c.get("id") or "") == caption_id for c in caps_before):
                    self._send_json(403, {"ok": False, "error": "Bạn chỉ được xóa Caption thuộc tài khoản của chính mình!"})
                    return

                api.ctv_delete_caption(caption_id, uid=owner_uid)
                caps_now = []
                try:
                    c_res = api.ctv_get_captions(uid=owner_uid)
                    caps_now = c_res.get("captions", []) or []
                except Exception:
                    caps_now = [c for c in caps_before if str(c.get("id") or "") != caption_id]

                masked_caps_now = []
                for cp in caps_now:
                    if isinstance(cp, dict):
                        cpc = dict(cp)
                        if cpc.get("symbolPreviewUrl"):
                            cpc["symbolPreviewUrl"] = _proxy_media_url(cpc["symbolPreviewUrl"])
                        masked_caps_now.append(cpc)
                    else:
                        masked_caps_now.append(cp)

                q_info = db.get_caption_quota_info(verified_uid, verified_uname)
                total_cap = int(q_info.get("total_quota", 5))
                used_after = len(masked_caps_now)
                self._send_json(200, {
                    "ok": True,
                    "message": "Đã xóa Caption khỏi tài khoản Locket!",
                    "customer_captions": masked_caps_now,
                    "caption_quota": {
                        "free": q_info.get("free_quota", 5),
                        "extra": q_info.get("extra_quota", 0),
                        "total": total_cap,
                        "used": used_after,
                        "remaining": max(0, total_cap - used_after),
                    },
                })
            except Exception as e_dc:
                self._send_json(400, {"ok": False, "error": str(e_dc)})
            return

        # 1. API Kiểm tra tài khoản Locket / Spotify trước khi mua (TÁCH BIỆT NGHIÊM NGẶT)
        if path == "/api/check_account":
            sys_cfg = db.get_system_settings()
            if not sys_cfg.get("website_enabled", True) or sys_cfg.get("maintenance_mode", False):
                self._send_json(503, {"ok": False, "error": sys_cfg.get("maintenance_message") or "Hệ thống đang bảo trì!"})
                return
            if not sys_cfg.get("login_enabled", True) or not db.is_feature_enabled("check_account"):
                self._send_json(403, {"ok": False, "error": "Chức năng kiểm tra/đăng nhập tài khoản đang tạm khóa bởi Quản trị viên."})
                return
            service = str(body.get("service", "locket") or "locket").strip().lower()
            raw_id = str(body.get("identifier", "")).strip()
            if not raw_id:
                self._send_json(400, {"ok": False, "error": "Vui lòng nhập thông tin tài khoản!"})
                return

            try:
                if service == "spotify":
                    if not re.search(r"spotify\.com/user/[a-zA-Z0-9._-]+", raw_id, re.I):
                        self._send_json(400, {
                            "ok": False,
                            "error": "Phần Spotify chỉ nhận Link Profile Spotify (VD: https://open.spotify.com/user/...). Không điền Username chữ thông thường!"
                        })
                        return

                    cleaned_sp = utils.extract_spotify_uid(raw_id)
                    res = api.spotify_check(raw_id)
                    sp = api.parse_spotify_check_data(res)
                    uid = sp["uid"] or cleaned_sp
                    display = sp["username"] or uid
                    avatar = sp["avatar_url"]
                    is_bound = sp["is_bound"]
                    active = sp["active"]
                    is_mine = sp["is_mine"]
                    expires_at = sp["expires_at"]
                    expires_label = _format_expiry_vn(expires_at)

                    if active and is_mine is False:
                        exp_note = f" (hạn tới {expires_label})" if expires_label else ""
                        self._send_json(409, {
                            "ok": False,
                            "conflict": True,
                            "error": f"⛔ Tài khoản Spotify này đang được kích hoạt bởi đại lý/CTV khác{exp_note}. Không thể kích hoạt đè lúc này để tránh lỗi giao dịch — vui lòng đợi hết hạn hoặc nhắn Admin!"
                        })
                        return

                    plan_label = "Đang VIP" if active else "Free"
                    conflict_msg, uid_info = _inspect_upstream_uid_status(uid or cleaned_sp, "spotify")
                    if conflict_msg:
                        self._send_json(409, {"ok": False, "conflict": True, "error": conflict_msg})
                        return
                    if uid_info.get("package_name"):
                        plan_label = uid_info["package_name"]
                    if not expires_at and uid_info.get("expires_at"):
                        expires_at = uid_info["expires_at"]
                        expires_label = _format_expiry_vn(expires_at)

                    bound_txt = (
                        f"Đã khóa IP ({sp['device_sig']})" if (is_bound and sp["device_sig"])
                        else ("Đã kết nối IP thiết bị" if is_bound else "Chưa khóa IP (Sẵn sàng)")
                    )
                    if active and expires_label:
                        bound_txt = f"{bound_txt} • Hạn: {expires_label}"

                    used_trial = bool(utils.has_used_test_trial("spotify", [uid, cleaned_sp, display, raw_id]))
                    self._send_json(200, {
                        "ok": True,
                        "service": "spotify",
                        "uid": uid,
                        "display_name": display,
                        "avatar": _proxy_media_url(avatar),
                        "plan": plan_label,
                        "active": active,
                        "is_mine": is_mine,
                        "expires_at": expires_at,
                        "expires_label": expires_label,
                        "is_bound": is_bound,
                        "device_sig": sp["device_sig"],
                        "used_test_trial": used_trial,
                        "status_text": bound_txt,
                    })
                    return

                else:
                    # Gói Locket Gold / Combo (Dòng 1) / VIP All-in-One: CHỈ NHẬN USERNAME LOCKET, CHẶN MỌI ĐƯỜNG LINK
                    if re.search(r"(https?://|/|spotify\.com|locket\.cam)", raw_id, re.I):
                        self._send_json(400, {
                            "ok": False,
                            "error": "Phần Locket chỉ cho phép điền Username Locket (VD: conlaigii), tuyệt đối không được dán đường link!"
                        })
                        return

                    cleaned = utils.clean_input(raw_id)
                    if not cleaned or len(cleaned) < 2 or " " in cleaned:
                        self._send_json(400, {
                            "ok": False,
                            "error": "Username Locket không hợp lệ! Vui lòng chỉ điền đúng tên người dùng Locket (không khoảng trắng, không dán link)."
                        })
                        return

                    res = api.locket_resolve(cleaned)
                    data = res.get("data") if isinstance(res.get("data"), dict) else res
                    if not isinstance(data, dict) or (not data.get("uid") and not data.get("id") and not data.get("username")):
                        self._send_json(400, {
                            "ok": False,
                            "error": f"Không tìm thấy tài khoản Locket '@{cleaned}'! Vui lòng kiểm tra lại đúng Username trên app Locket."
                        })
                        return

                    locket_username = data.get("username") or cleaned
                    uid = data.get("uid") or data.get("id") or locket_username
                    display = locket_username
                    avatar = data.get("avatar") or data.get("avatarUrl")
                    used_trial = bool(utils.has_used_test_trial("locket", [uid, locket_username, cleaned]))

                    plan_label = ""
                    status_text = "Sẵn sàng kích hoạt"
                    active = False
                    is_mine = None
                    expires_at = None
                    expires_label = ""

                    # Kiểm tra trạng thái & quyền sở hữu trên máy chủ CTV (không chặn gói VIP All-in-One dùng luồng riêng)
                    conflict_msg, uid_info = _inspect_upstream_uid_status(locket_username, "locket")
                    if conflict_msg and service != "locket_ai":
                        self._send_json(409, {"ok": False, "conflict": True, "error": conflict_msg})
                        return
                    if uid_info:
                        active = bool(uid_info.get("active"))
                        is_mine = uid_info.get("is_mine")
                        expires_at = uid_info.get("expires_at")
                        expires_label = _format_expiry_vn(expires_at)
                        if active:
                            plan_label = uid_info.get("package_name") or "Locket Gold VIP"
                            status_text = f"Đang VIP ({expires_label})" if expires_label else "Đang kích hoạt VIP"

                    self._send_json(200, {
                        "ok": True,
                        "service": "locket",
                        "uid": uid,
                        "display_name": display,
                        "avatar": _proxy_media_url(avatar),
                        "plan": plan_label,
                        "active": active,
                        "is_mine": is_mine,
                        "expires_at": expires_at,
                        "expires_label": expires_label,
                        "status_text": status_text,
                        "used_test_trial": used_trial,
                    })
                    return
            except Exception as e:
                logger.warning(f"Error checking account: {e}")
                status_err = getattr(e, "status_code", 400) or 400
                self._send_json(status_err if status_err in (400, 404, 409, 429) else 400, {"ok": False, "error": str(e)})
                return

        # 1.05 API Lấy số tiền lẻ định danh cho thanh toán Ví MoMo / ZaloPay (tự khớp 100% khi MoMo làm mất nội dung)
        if path == "/api/order/momo_amount":
            raw_oid = str(body.get("order_id") or "").strip()
            od = db.get_order(raw_oid) if raw_oid else None
            if not od:
                self._send_json(404, {"ok": False, "error": "Không tìm thấy đơn hàng"})
                return
            if od.get("status") not in (*db.UNPAID_ORDER_STATUSES, "cancelled"):
                self._send_json(409, {"ok": False, "error": "Đơn hàng này không còn ở trạng thái chờ thanh toán"})
                return
            actual_oid = str(od.get("order_id") or raw_oid)
            momo_amt = db.allocate_momo_exact_amount(actual_oid)
            if momo_amt <= 0:
                self._send_json(400, {"ok": False, "error": "Không cấp được số tiền định danh cho đơn 0đ"})
                return
            memo = utils.format_bank_memo(actual_oid)
            self._send_json(200, {
                "ok": True,
                "order_id": actual_oid,
                "listed_price": int(od.get("price") or 0),
                "momo_exact_amount": momo_amt,
                "discount_vnd": max(0, int(od.get("price") or 0) - momo_amt),
                "memo": memo,
                "qr_url": _get_masked_vietqr_url(amount=momo_amt, add_info=memo),
            })
            return

        # 1.1 API Kiểm tra mã giảm giá
        if path == "/api/check_coupon":
            if not db.is_feature_enabled("coupon"):
                self._send_json(403, {"ok": False, "error": "Tính năng áp dụng mã giảm giá hiện đang tạm khóa."})
                return
            code = str(body.get("code", "")).strip().upper()
            raw_prod_chk = str(body.get("product", "locket")).strip().lower()
            if raw_prod_chk == "all_in_one":
                body = {**body, "all_in_one": True}
                product = "locket"
            else:
                product = raw_prod_chk or "locket"
            plan = str(body.get("plan", "ltm"))
            user_key = str(body.get("identifier") or body.get("uid") or "").strip()

            pricing_res, pricing_err = _resolve_order_pricing_and_addons(body, product, plan)
            if not pricing_res:
                pv = config.PRODUCTS.get(product, {})
                plnv = pv.get("plans", {}).get(plan, {})
                chk_addons, addon_price, _ = _extract_addon_selection(body, product, plan=plan, package_code=str(plnv.get("packageCode") or ""))
                chk_standalone = str(body.get("standalone_app") or "").strip().lower()
                chk_is_aio = bool(body.get("all_in_one")) or (raw_prod_chk == "all_in_one")
                orig_price = plnv.get("price", 160000) + addon_price
            else:
                orig_price = pricing_res["orig_price"]
                chk_addons = list(pricing_res.get("extra_apps") or [])
                chk_standalone = str(pricing_res.get("standalone_app") or "").strip().lower()
                chk_is_aio = bool(pricing_res.get("is_all_in_one")) or bool(body.get("all_in_one")) or (raw_prod_chk == "all_in_one")

            chk = utils.check_and_apply_coupon(
                code,
                orig_price,
                product=product,
                user_key=user_key,
                addon_apps=chk_addons,
                standalone_app=chk_standalone,
                plan=plan,
                is_all_in_one=chk_is_aio,
            )
            if chk.get("ok"):
                self._send_json(200, {
                    "ok": True,
                    "code": chk["code"],
                    "description": chk.get("desc", ""),
                    "discount_amount": chk["discount_amount"],
                    "original_price": orig_price,
                    "final_price": chk["final_price"]
                })
            else:
                self._send_json(400, {
                    "ok": False,
                    "error": chk.get("error", f"Mã giảm giá '{code}' không tồn tại hoặc đã hết hạn.")
                })
            return

        # 2. API Tạo đơn hàng Web & Sinh VietQR
        if path == "/api/create_order":
            try:
                sys_cfg = db.get_system_settings()
                if not sys_cfg.get("website_enabled", True) or sys_cfg.get("maintenance_mode", False):
                    self._send_json(503, {"ok": False, "error": sys_cfg.get("maintenance_message") or "Hệ thống đang bảo trì!"})
                    return
                if not sys_cfg.get("payments_enabled", True):
                    self._send_json(403, {"ok": False, "error": "Cổng thanh toán & tạo đơn hàng đang tạm khóa bởi Quản trị viên."})
                    return

                product = body.get("product")
                plan = body.get("plan")
                if not db.is_product_enabled(product) or not db.is_plan_enabled(product, plan):
                    self._send_json(400, {"ok": False, "error": "Gói hoặc dịch vụ này hiện đang tạm ngưng phục vụ."})
                    return
                raw_ident = str(body.get("identifier", "")).strip()
                if product == "spotify":
                    identifier = utils.extract_spotify_uid(raw_ident) or raw_ident
                else:
                    identifier = utils.clean_input(raw_ident) or raw_ident
                display_name = str(body.get("display_name", "")).strip() or identifier
                if "spotify.com/user/" in display_name.lower() or "locket.cam/" in display_name.lower():
                    display_name = identifier
                raw_sp = str(body.get("spotify_uid", "")).strip()
                spotify_uid = utils.extract_spotify_uid(raw_sp) if raw_sp else (identifier if product == "spotify" else "")
                avatar = body.get("avatar", "")
                token = body.get("token", "")

                if not product or not plan or not identifier:
                    self._send_json(400, {"ok": False, "error": "Thiếu thông tin gói hoặc tài khoản khách"})
                    return

                if product == "locket_ai":
                    self._send_json(400, {"ok": False, "error": "Gói VIP ALL-IN-ONE hiện đang tạm đóng. Quý khách vui lòng chọn gói Locket Gold VIP hoặc Combo Duo VIP!"})
                    return

                if str(product or "").strip().lower() == "all_in_one":
                    body = {**body, "all_in_one": True}
                    product = "locket"

                pricing_res, pricing_err = _resolve_order_pricing_and_addons(body, product, plan)
                if not pricing_res:
                    self._send_json(400, {"ok": False, "error": pricing_err or "Gói cước không hợp lệ"})
                    return

                pv = pricing_res["pv"]
                plnv = pricing_res["plnv"]
                is_all_in_one = bool(pricing_res.get("is_all_in_one"))
                all_in_one_apps = list(pricing_res.get("all_in_one_apps") or [])
                standalone_app = pricing_res["standalone_app"]
                addon_bundle = pricing_res["addon_bundle"]
                addon_apps = pricing_res["all_apps"]
                addon_plans = pricing_res.get("addon_plans") or {}
                extra_apps = pricing_res["extra_apps"]
                apps_addon_price = pricing_res["apps_addon_price"]
                has_apps_addon = pricing_res["has_apps_addon"]
                orig_price = pricing_res["orig_price"]
                if orig_price <= 0:
                    self._send_json(400, {"ok": False, "error": "Gói cước này không hỗ trợ tạo đơn 0đ. Vui lòng chọn gói chính hoặc liên hệ Admin!"})
                    return
                price = orig_price
                product_display_name = pricing_res["product_display_name"]
                extra_apps_label = pricing_res["extra_apps_label"]

                locket_uid_param = str(body.get("locket_uid") or "").strip()
                if plan == "test" or str(plnv.get("packageCode") or "").upper() in ("LKGT3D", "SPT"):
                    trial_cands = [raw_ident, identifier, display_name, spotify_uid, locket_uid_param]
                    if product == "locket" and not locket_uid_param:
                        try:
                            r_lk = api.locket_resolve(identifier)
                            r_dt = r_lk.get("data") if isinstance(r_lk, dict) and isinstance(r_lk.get("data"), dict) else (r_lk if isinstance(r_lk, dict) else {})
                            resolved_uid = str(r_dt.get("uid") or r_dt.get("id") or "").strip()
                            resolved_uname = str(r_dt.get("username") or "").strip()
                            if resolved_uid:
                                locket_uid_param = resolved_uid
                                trial_cands.append(resolved_uid)
                            if resolved_uname:
                                trial_cands.append(resolved_uname)
                        except Exception:
                            pass
                    if utils.has_used_test_trial(product, trial_cands):
                        self._send_json(403, {
                            "ok": False,
                            "used_test_trial": True,
                            "error": "⛔ Mỗi tài khoản chỉ được dùng thử gói Test 3 Ngày tối đa 1 lần! Tài khoản này đã thử trước đó, vui lòng chọn gói 6 Tháng, 1 Năm hoặc Vĩnh Viễn để tiếp tục."
                        })
                        return

                # Chặn sớm lỗi HTTP 409 (UID đang thuộc về CTV khác còn hạn) trước khi tạo QR thanh toán
                if product in ("locket", "combo", "locket_spotify"):
                    lk_conflict, _ = _inspect_upstream_uid_status(identifier, "locket")
                    if lk_conflict:
                        self._send_json(409, {"ok": False, "conflict": True, "error": lk_conflict})
                        return
                if product == "spotify" or (product in ("combo", "locket_spotify") and spotify_uid):
                    sp_chk_target = spotify_uid or identifier
                    sp_conflict, _ = _inspect_upstream_uid_status(sp_chk_target, "spotify")
                    if sp_conflict:
                        self._send_json(409, {"ok": False, "conflict": True, "error": sp_conflict})
                        return

                # Gói VIP ALL-IN-ONE (locket_ai) mặc định đã bao gồm sẵn bản quyền Studio (trọn bộ)
                has_studio = True if product == "locket_ai" else bool(body.get("has_studio", False))

                # Tính toán mã giảm giá trước (tránh lỗi UnboundLocalError khi tái sử dụng đơn cũ)
                coupon = str(body.get("discount_code", "") or body.get("coupon", "")).strip().upper()
                discount_amount = 0
                applied_code = ""

                if coupon:
                    chk = utils.check_and_apply_coupon(
                        coupon,
                        orig_price,
                        product=product,
                        user_key=identifier,
                        addon_apps=extra_apps,
                        standalone_app=standalone_app,
                        plan=plan,
                        is_all_in_one=is_all_in_one,
                    )
                    if chk.get("ok"):
                        discount_amount = chk["discount_amount"]
                        price = chk["final_price"]
                        applied_code = chk["code"]

                # Chống Spam Đơn Hàng (Anti-Spam Order Creation)
                clean_ident = utils.clean_input(identifier).lower()
                existing_orders = db.get_orders()
                pending_same_order = None
                pending_count_user = 0

                from order_service import payment_deadline
                for od in existing_orders.values():
                    deadline = payment_deadline(od)
                    if (od.get("status") in ("waiting_payment", "pending")
                            and deadline is not None and time.time() < deadline):
                        od_ident = str(od.get("uid", "")).lower()
                        if od_ident == clean_ident or od_ident == identifier.lower():
                            pending_count_user += 1
                            od_addons = config.normalize_addon_apps(
                                od.get("apps_addon_apps"),
                                product=product,
                                legacy_has_addon=bool(od.get("has_apps_addon") and not od.get("apps_addon_apps")),
                            )
                            if (
                                od.get("product") == product and od.get("plan") == plan
                                and od.get("source") == "web"
                                and (od.get("spotify_uid") or "") == spotify_uid
                                and (od.get("discount_code") or "") == applied_code
                                and (od.get("standalone_app") or "") == standalone_app
                                and bool(od.get("is_all_in_one", False)) == is_all_in_one
                                and list(od.get("all_in_one_apps") or []) == all_in_one_apps
                                and bool(od.get("has_apps_addon", False)) == has_apps_addon
                                and od_addons == addon_apps
                                and (od.get("apps_addon_plans") or {}) == addon_plans
                            ):
                                pending_same_order = od

                # Nếu tài khoản này đã tạo từ 5 đơn trở lên mà chưa thanh toán đơn nào -> Chặn spam
                if pending_count_user >= 5 and not pending_same_order:
                    self._send_json(429, {
                        "ok": False,
                        "error": "Bạn đang có nhiều đơn hàng chưa thanh toán! Vui lòng hoàn tất chuyển khoản đơn hàng trước đó hoặc chờ 20 phút."
                    })
                    return

                if pending_same_order:
                    p_id = pending_same_order["order_id"]
                    p_price = pending_same_order["price"]
                    p_memo = utils.format_bank_memo(p_id)
                    qr_url = _get_masked_vietqr_url(amount=p_price, add_info=p_memo)
                    p_addons = config.normalize_addon_apps(
                        pending_same_order.get("apps_addon_apps"),
                        product=product,
                        legacy_has_addon=bool(pending_same_order.get("has_apps_addon") and not pending_same_order.get("apps_addon_apps")),
                    )
                    p_extra_apps = [] if standalone_app else p_addons
                    p_addon_plans = pending_same_order.get("apps_addon_plans") or {}
                    p_lbl_all = (
                        config.format_upgrade_addon_label(p_addons, p_addon_plans)
                        if p_addon_plans
                        else config.format_addon_apps_label(p_addons)
                    )
                    p_lbl_extra = (
                        config.format_upgrade_addon_label(p_extra_apps, p_addon_plans)
                        if p_addon_plans
                        else config.format_addon_apps_label(p_extra_apps)
                    )
                    self._send_json(200, {
                        "ok": True,
                        "order_id": p_id,
                        "memo": p_memo,
                        "price": p_price,
                        "qr_url": qr_url,
                        **_get_bank_public_info(),
                        "product": product,
                        "plan": plan,
                        "standalone_app": standalone_app,
                        "product_name": pending_same_order.get("standalone_app_name") or product_display_name,
                        "plan_label": plnv["label"],
                        "has_apps_addon": bool(pending_same_order.get("has_apps_addon", False) or p_addons),
                        "apps_addon_apps": p_addons,
                        "apps_addon_plans": p_addon_plans,
                        "apps_addon_extra_apps": p_extra_apps,
                        "apps_addon_label": p_lbl_all,
                        "apps_extra_label": p_lbl_extra,
                        "apps_addon_price": int(pending_same_order.get("apps_addon_price") or 0),
                        "addon_combo_discount": int(pending_same_order.get("addon_combo_discount") or 0),
                        "is_reused": True,
                        "expires_at_ms": int(payment_deadline(pending_same_order) * 1000)
                    })
                    return

                order_id = utils.gen_order_id()
                # Không trừ used_count lúc tạo đơn để tránh spam đốt hết mã giảm giá;
                # chỉ trừ trong order_service khi đơn thanh toán & kích hoạt thành công.

                # Lưu vào Database dùng chung với Bot Telegram
                extra_fields = {
                    "source": "web",
                    "avatar": avatar,
                    "token": token,
                    "account_target": identifier,  # Luôn lưu UID thực tế, không dùng display_name
                    "locket_uid": locket_uid_param,
                    "spotify_uid": spotify_uid,
                    "standalone_app": standalone_app,
                    "standalone_app_name": product_display_name if (standalone_app or is_all_in_one) else "",
                    "is_all_in_one": is_all_in_one,
                    "all_in_one_apps": all_in_one_apps,
                    "discount_code": applied_code,
                    "discount_amount": discount_amount,
                    "original_price": orig_price,
                    "has_studio": has_studio,
                    "has_apps_addon": has_apps_addon,
                    "apps_addon_price": apps_addon_price,
                    "addon_raw_price": int(addon_bundle["raw_price"]),
                    "addon_combo_discount": int(addon_bundle["discount_amount"]),
                    "apps_addon_apps": addon_apps,
                    "apps_addon_plans": addon_plans,
                    "apps_addon_label": extra_apps_label,
                    "apps_addon_extra_apps": extra_apps,
                }

                order = db.create_order(
                    order_id=order_id,
                    user_id=0,
                    username=f"web_{identifier[:15]}",
                    product=product,
                    plan=plan,
                    price=price,
                    uid=identifier,
                    display_name=display_name,
                    **extra_fields
                )

                # Sinh link VietQR chuẩn (ẩn domain qua proxy nội bộ; không gạch dưới tương thích mọi ngân hàng)
                order_memo = utils.format_bank_memo(order_id)
                qr_url = _get_masked_vietqr_url(amount=price, add_info=order_memo)

                # Gửi thông báo đến Admin qua Telegram Bot (siêu tốc <0.2s, đa kênh)
                dispatch_admin_order_alert(
                    order_id, pv, plnv, display_name, identifier, price, orig_price,
                    applied_code, discount_amount,
                    has_apps_addon=has_apps_addon,
                    addon_apps=addon_apps,
                    addon_price=apps_addon_price,
                    product_name_override=product_display_name,
                    standalone_app=standalone_app,
                )

                self._send_json(200, {
                    "ok": True,
                    "order_id": order_id,
                    "memo": order_memo,
                    "price": price,
                    "qr_url": qr_url,
                    **_get_bank_public_info(),
                    "product": product,
                    "plan": plan,
                    "standalone_app": standalone_app,
                    "product_name": product_display_name,
                    "plan_label": plnv["label"],
                    "has_apps_addon": has_apps_addon,
                    "apps_addon_apps": addon_apps,
                    "apps_addon_plans": addon_plans,
                    "apps_addon_extra_apps": extra_apps,
                    "apps_addon_label": (
                        config.format_upgrade_addon_label(addon_apps, addon_plans)
                        if addon_plans
                        else config.format_addon_apps_label(addon_apps)
                    ),
                    "apps_extra_label": extra_apps_label,
                    "apps_addon_price": apps_addon_price,
                    "addon_combo_discount": int(addon_bundle["discount_amount"]),
                    "expires_at_ms": int(payment_deadline(order) * 1000),
                })
                return
            except Exception as e_create:
                logger.error(f"Error in /api/create_order: {e_create}", exc_info=True)
                self._send_json(500, {"ok": False, "error": f"Lỗi tạo đơn hàng: {e_create}"})
                return

        # 2.4 API Kiểm tra tài khoản Locket để Mua Bổ Sung App Đi Kèm (lãi 100%, không tốn xu CTV)
        if path == "/api/addon_upgrade/check":
            try:
                db.apply_custom_prices()
            except Exception:
                pass
            if not db.is_feature_enabled("apps_upgrade"):
                self._send_json(403, {"ok": False, "error": "Tính năng Mua thêm App đi kèm hiện đang tạm đóng."})
                return
            raw_ident = str(body.get("identifier") or body.get("username") or body.get("uid") or "").strip()
            if not raw_ident:
                self._send_json(400, {"ok": False, "error": "Vui lòng nhập Username hoặc Link Locket của bạn!"})
                return
            is_vip, info = self._verify_customer_locket_vip(raw_ident)
            if "error" in info:
                self._send_json(400, {"ok": False, "error": info["error"]})
                return
            if not is_vip:
                self._send_json(403, {
                    "ok": False,
                    "error": f"Tài khoản @{info['username']} chưa kích hoạt gói Locket Gold VIP ở shop! Vui lòng mua gói Locket VIP trước khi thêm app đi kèm.",
                })
                return

            locket_username = str(info.get("username") or utils.clean_input(raw_ident) or raw_ident).lstrip("@")
            locket_uid = str(info.get("uid") or "").strip()
            pkg_up_name = str(info.get("package_name") or "").strip().upper()
            if (info.get("active_on_server") or info.get("has_shop_order")) and (pkg_up_name in ("LKGT3D", "TEST 3 NGÀY", "TEST") or "3 NGÀY" in pkg_up_name):
                self._send_json(403, {
                    "ok": False,
                    "error": "Gói Test 3 Ngày không áp dụng mua thêm app đi kèm. Vui lòng nâng cấp lên gói 6 Tháng, 1 Năm hoặc Vĩnh Viễn!",
                })
                return

            owned_apps: set[str] = set()
            if locket_uid or locket_username:
                try:
                    up_apps = api.get_uid_apps(uid_string=locket_uid, token="") if locket_uid else {}
                    for a_it in (up_apps.get("apps") or []):
                        if isinstance(a_it, dict) and a_it.get("enabled"):
                            aid_k = str(a_it.get("appId") or "").strip().lower()
                            if aid_k:
                                owned_apps.add(aid_k)
                except Exception:
                    pass
            try:
                from order_service import _customer_prior_app_privileges
                owned_apps.update(_customer_prior_app_privileges([locket_username, raw_ident], locket_uid))
            except Exception:
                pass

            apps_status = []
            for it in getattr(config, "APPS_ADDON_CATALOG", ()):
                aid = it["id"]
                if not db.is_upgrade_app_enabled(aid):
                    continue
                up_item = _build_upgrade_catalog_item(it)
                up_item["already_enabled"] = aid in owned_apps
                apps_status.append(up_item)

            self._send_json(200, {
                "ok": True,
                "uid": locket_uid,
                "username": locket_username,
                "avatar": _proxy_media_url(info.get("avatar")),
                "package_name": info.get("package_name") or "Locket Gold VIP",
                "expires_at": info.get("expires_at"),
                "apps_status": apps_status,
                "combo_discount": db.get_addon_combo_config(),
            })
            return

        # 2.5 API Tạo đơn Mua Bổ Sung App Đi Kèm cho khách ĐÃ mua Locket
        if path == "/api/addon_upgrade/create_order":
            try:
                sys_cfg = db.get_system_settings()
                if not sys_cfg.get("website_enabled", True) or sys_cfg.get("maintenance_mode", False) or not sys_cfg.get("payments_enabled", True):
                    self._send_json(503, {"ok": False, "error": "Thanh toán hoặc hệ thống đang tạm ngưng bảo trì."})
                    return
                try:
                    db.apply_custom_prices()
                except Exception:
                    pass
                if not db.is_feature_enabled("apps_upgrade"):
                    self._send_json(403, {"ok": False, "error": "Tính năng Mua thêm App đi kèm hiện đang tạm đóng."})
                    return

                raw_ident = str(body.get("identifier") or body.get("username") or "").strip()
                if not raw_ident:
                    self._send_json(400, {"ok": False, "error": "Thiếu tài khoản Locket cần nâng cấp!"})
                    return
                is_vip, info = self._verify_customer_locket_vip(raw_ident)
                if "error" in info:
                    self._send_json(400, {"ok": False, "error": info["error"]})
                    return
                if not is_vip:
                    self._send_json(403, {"ok": False, "error": f"Tài khoản @{info['username']} chưa kích hoạt Locket Gold VIP ở shop!"})
                    return

                locket_username = str(info.get("username") or utils.clean_input(raw_ident) or raw_ident).lstrip("@")
                locket_uid = str(info.get("uid") or "").strip()
                pkg_up_name = str(info.get("package_name") or "").strip().upper()
                if (info.get("active_on_server") or info.get("has_shop_order")) and (pkg_up_name in ("LKGT3D", "TEST 3 NGÀY", "TEST") or "3 NGÀY" in pkg_up_name):
                    self._send_json(403, {
                        "ok": False,
                        "error": "Gói Test 3 Ngày không áp dụng mua thêm app đi kèm. Vui lòng nâng cấp lên gói 6 Tháng, 1 Năm hoặc Vĩnh Viễn!",
                    })
                    return

                owned_apps: set[str] = set()
                if locket_uid:
                    try:
                        up_apps = api.get_uid_apps(uid_string=locket_uid)
                        for a_it in (up_apps.get("apps") or []):
                            if isinstance(a_it, dict) and a_it.get("enabled"):
                                owned_apps.add(str(a_it.get("appId") or "").strip().lower())
                    except Exception:
                        pass
                try:
                    from order_service import _customer_prior_app_privileges, _find_customer_prior_locket_dns, payment_deadline
                    owned_apps.update(_customer_prior_app_privileges([locket_username, raw_ident], locket_uid))
                    p_uid, p_tok, p_dns = _find_customer_prior_locket_dns([locket_username, raw_ident], locket_uid)
                    locket_uid = locket_uid or p_uid
                except Exception:
                    from order_service import payment_deadline
                    p_tok, p_dns = "", ""

                raw_addon_plans = body.get("addon_plans") if isinstance(body.get("addon_plans"), dict) else {}
                shared_plan = str(body.get("plan") or body.get("duration") or "6m").strip().lower() or "6m"
                req_apps, req_plans, _ = config.resolve_upgrade_addon_selection(
                    body.get("addon_apps"),
                    addon_plans=raw_addon_plans,
                    default_plan=shared_plan,
                )
                selected_apps = [
                    aid for aid in req_apps
                    if db.is_upgrade_app_enabled(aid) and aid not in owned_apps
                ]
                if not selected_apps:
                    self._send_json(400, {"ok": False, "error": "Vui lòng chọn ít nhất 1 App chưa kích hoạt để mua bổ sung!"})
                    return
                selected_plans: dict[str, str] = {}
                for aid in selected_apps:
                    app_tiers = {
                        pk: pl for pk, pl in config.get_upgrade_app_plans(aid).items()
                        if db.is_upgrade_app_plan_enabled(aid, pk)
                    }
                    if app_tiers:
                        pk_pick = req_plans.get(aid) or shared_plan
                        if pk_pick not in app_tiers:
                            pk_pick = "6m" if "6m" in app_tiers else next(iter(app_tiers))
                        selected_plans[aid] = pk_pick

                bundle = config.calc_addon_bundle_pricing(
                    selected_apps,
                    product="apps_upgrade",
                    addon_plans=selected_plans,
                    default_plan=shared_plan,
                    combo_cfg=db.get_addon_combo_config(),
                )
                selected_plans = dict(bundle.get("plans") or selected_plans)
                price = int(bundle["final_price"])
                orig_price = price
                if orig_price <= 0:
                    self._send_json(400, {"ok": False, "error": "Không hỗ trợ tạo đơn nâng cấp 0đ. App tặng kèm chỉ áp dụng khi mua cùng gói chính!"})
                    return

                coupon = str(body.get("discount_code", "") or body.get("coupon", "")).strip().upper()
                discount_amount = 0
                applied_code = ""
                if coupon:
                    chk = utils.check_and_apply_coupon(
                        coupon,
                        orig_price,
                        product="apps_upgrade",
                        user_key=locket_username,
                        addon_apps=selected_apps,
                        plan=shared_plan,
                    )
                    if chk.get("ok"):
                        discount_amount = int(chk["discount_amount"])
                        price = int(chk["final_price"])
                        applied_code = chk["code"]

                clean_ident = locket_username.lower()
                existing_orders = db.get_orders()
                pending_same_order = None
                pending_count_user = 0
                for od in existing_orders.values():
                    deadline = payment_deadline(od)
                    if od.get("status") in ("waiting_payment", "pending") and deadline is not None and time.time() < deadline:
                        od_ident = str(od.get("uid", "")).lower().lstrip("@")
                        od_target = str(od.get("account_target", "")).lower().lstrip("@")
                        if clean_ident in (od_ident, od_target):
                            pending_count_user += 1
                            if (
                                od.get("product") == "apps_upgrade"
                                and od.get("source") == "web"
                                and (od.get("apps_addon_apps") or []) == selected_apps
                                and (od.get("apps_addon_plans") or {}) == selected_plans
                                and (od.get("discount_code") or "") == applied_code
                            ):
                                pending_same_order = od

                if pending_count_user >= 5 and not pending_same_order:
                    self._send_json(429, {"ok": False, "error": "Bạn đang có nhiều đơn hàng chưa thanh toán! Vui lòng hoàn tất đơn trước hoặc chờ 20 phút."})
                    return

                plan_label_str = config.format_upgrade_addon_label(selected_apps, selected_plans) or config.format_addon_apps_label(selected_apps) or "App VIP"
                if pending_same_order:
                    p_id = pending_same_order["order_id"]
                    p_price = pending_same_order["price"]
                    p_memo = utils.format_bank_memo(p_id)
                    self._send_json(200, {
                        "ok": True,
                        "order_id": p_id,
                        "memo": p_memo,
                        "price": p_price,
                        "qr_url": _get_masked_vietqr_url(amount=p_price, add_info=p_memo),
                        **_get_bank_public_info(),
                        "product": "apps_upgrade",
                        "plan": "upgrade",
                        "product_name": "Nâng Cấp App Đi Kèm",
                        "plan_label": plan_label_str,
                        "display_name": locket_username,
                        "has_apps_addon": True,
                        "apps_addon_apps": selected_apps,
                        "apps_addon_plans": pending_same_order.get("apps_addon_plans") or selected_plans,
                        "apps_addon_label": plan_label_str,
                        "apps_addon_price": int(pending_same_order.get("apps_addon_price") or price),
                        "addon_combo_discount": int(pending_same_order.get("addon_combo_discount") or 0),
                        "is_reused": True,
                        "expires_at_ms": int(payment_deadline(pending_same_order) * 1000),
                    })
                    return

                up_order_id = utils.gen_order_id()
                extra_up = {
                    "source": "web",
                    "avatar": info.get("avatar") or "",
                    "account_target": locket_username,
                    "locket_uid": locket_uid,
                    "dns_v2_token": p_tok,
                    "dns_link": p_dns,
                    "plan_label": plan_label_str,
                    "discount_code": applied_code,
                    "discount_amount": discount_amount,
                    "original_price": orig_price,
                    "has_apps_addon": True,
                    "apps_addon_price": int(bundle["final_price"]),
                    "addon_raw_price": int(bundle["raw_price"]),
                    "addon_combo_discount": int(bundle["discount_amount"]),
                    "apps_addon_apps": selected_apps,
                    "apps_addon_plans": selected_plans,
                }
                order = db.create_order(
                    order_id=up_order_id,
                    user_id=0,
                    username=f"web_{locket_username[:15]}",
                    product="apps_upgrade",
                    plan="upgrade",
                    price=price,
                    uid=locket_username,
                    display_name=locket_username,
                    **extra_up,
                )
                dispatch_admin_order_alert(
                    up_order_id,
                    {"name": "Nâng Cấp App Đi Kèm", "service": "apps_upgrade"},
                    {"label": plan_label_str},
                    locket_username,
                    locket_username,
                    price,
                    orig_price,
                    applied_code,
                    discount_amount,
                    has_apps_addon=True,
                    addon_apps=selected_apps,
                    addon_price=int(bundle["final_price"]),
                )
                up_memo = utils.format_bank_memo(up_order_id)
                self._send_json(200, {
                    "ok": True,
                    "order_id": up_order_id,
                    "memo": up_memo,
                    "price": price,
                    "qr_url": _get_masked_vietqr_url(amount=price, add_info=up_memo),
                    **_get_bank_public_info(),
                    "product": "apps_upgrade",
                    "plan": "upgrade",
                    "product_name": "Nâng Cấp App Đi Kèm",
                    "plan_label": plan_label_str,
                    "display_name": locket_username,
                    "has_apps_addon": True,
                    "apps_addon_apps": selected_apps,
                    "apps_addon_plans": selected_plans,
                    "apps_addon_label": plan_label_str,
                    "apps_addon_price": int(bundle["final_price"]),
                    "addon_combo_discount": int(bundle["discount_amount"]),
                    "expires_at_ms": int(payment_deadline(order) * 1000),
                })
                return
            except Exception as e_up:
                logger.error(f"Error in /api/addon_upgrade/create_order: {e_up}", exc_info=True)
                self._send_json(500, {"ok": False, "error": f"Lỗi tạo đơn nâng cấp app: {e_up}"})
                return

        # 2.1 API Tạo đơn phụ nâng cấp Studio Chú Thích & Khung Viền (+10.000đ)
        if path == "/api/create_studio_order":
            sys_cfg = db.get_system_settings()
            if not sys_cfg.get("website_enabled", True) or sys_cfg.get("maintenance_mode", False) or not sys_cfg.get("payments_enabled", True):
                self._send_json(503, {"ok": False, "error": "Thanh toán hoặc hệ thống đang tạm ngưng bảo trì."})
                return
            parent_order_id = str(body.get("parent_order_id", "") or body.get("order_id", "")).strip()
            identifier = str(body.get("identifier", "") or body.get("username", "") or body.get("uid", "")).strip()
            display_name = str(body.get("display_name", "")).strip() or identifier
            p_ord = db.get_order(parent_order_id) if parent_order_id else None
            if not identifier and p_ord:
                identifier = p_ord.get("display_name") or p_ord.get("uid") or p_ord.get("username")
                display_name = identifier

            if not identifier:
                self._send_json(400, {"ok": False, "error": "Thiếu tài khoản Locket cần mở Studio"})
                return

            has_parent_done = bool(p_ord and p_ord.get("status") == "done")
            is_vip, info = self._verify_customer_locket_vip(identifier)
            if not is_vip and not has_parent_done:
                self._send_json(403, {"ok": False, "error": "Tài khoản chưa mua gói Locket Gold VIP hợp lệ tại shop!"})
                return

            from order_service import payment_deadline
            clean_ident = utils.clean_input(identifier).lower().lstrip("@")
            pending_count_user = 0
            for od in db.get_orders().values():
                deadline = payment_deadline(od)
                if od.get("status") in ("waiting_payment", "pending") and deadline is not None and time.time() < deadline:
                    if clean_ident in (str(od.get("uid", "")).lower().lstrip("@"), str(od.get("account_target", "")).lower().lstrip("@")):
                        pending_count_user += 1
            if pending_count_user >= 5:
                self._send_json(429, {"ok": False, "error": "Bạn đang có quá nhiều đơn chưa thanh toán. Vui lòng hoàn tất đơn cũ hoặc chờ 20 phút."})
                return

            sub_order_id = utils.gen_order_id()
            studio_price = getattr(config, "STUDIO_CAPTION_PRICE", 10000)

            order = db.create_order(
                order_id=sub_order_id,
                user_id=0,
                username=f"web_{clean_ident[:15]}",
                product="studio_caption",
                plan="extra",
                price=studio_price,
                uid=identifier,
                display_name=display_name,
                account_target=identifier,
                parent_order_id=parent_order_id,
                source="web",
                status="waiting_payment"
            )
            dispatch_admin_order_alert(
                sub_order_id,
                {"name": "Studio Chú Thích & Khung Viền"},
                {"label": "Gói Studio"},
                display_name,
                identifier,
                studio_price,
                studio_price,
            )

            sub_memo = utils.format_bank_memo(sub_order_id)
            qr_url = _get_masked_vietqr_url(amount=studio_price, add_info=sub_memo)
            self._send_json(200, {
                "ok": True,
                "order_id": sub_order_id,
                "memo": sub_memo,
                "price": studio_price,
                "qr_url": qr_url,
                **_get_bank_public_info(),
                "product": "studio_caption",
                "product_name": "Studio Chỉnh Chú Thích & Khung Viền",
                "plan_label": "Gói Studio",
                "expires_at_ms": int(payment_deadline(order) * 1000)
            })
            return

        # 2.2 API Tạo đơn Nạp Lượt Filter AI cho người dùng cuối (20: 7.000đ, 50: 17.000đ, 100: 33.000đ)
        if path == "/api/create_filter_order":
            sys_cfg = db.get_system_settings()
            if not sys_cfg.get("website_enabled", True) or sys_cfg.get("maintenance_mode", False) or not sys_cfg.get("payments_enabled", True):
                self._send_json(503, {"ok": False, "error": "Thanh toán hoặc hệ thống đang tạm ngưng bảo trì."})
                return
            try:
                db.apply_custom_prices()
            except Exception:
                pass
            pack = str(body.get("pack") or body.get("plan") or "").strip()
            raw_ident = str(body.get("identifier") or body.get("username") or body.get("uid") or "").strip()
            packs_map = getattr(config, "FILTER_TOPUP_PACKS", {})
            pack_cfg = packs_map.get(pack)
            if not pack_cfg:
                self._send_json(400, {"ok": False, "error": "Gói lượt Filter AI không hợp lệ (hỗ trợ 20, 50 hoặc 100 lượt)."})
                return
            if not raw_ident:
                self._send_json(400, {"ok": False, "error": "Vui lòng nhập Username Locket của bạn!"})
                return
            if re.search(r"(https?://|/|spotify\.com|locket\.cam)", raw_ident, re.I):
                self._send_json(400, {"ok": False, "error": "Chỉ điền Username Locket (ví dụ: AloPremiumShop), không dán đường link!"})
                return

            cleaned = utils.clean_input(raw_ident).lstrip("@")
            if not cleaned or len(cleaned) < 2 or " " in cleaned:
                self._send_json(400, {"ok": False, "error": "Username Locket không hợp lệ! Vui lòng kiểm tra lại."})
                return

            is_vip, info = self._verify_customer_locket_vip(cleaned)
            if "error" in info:
                self._send_json(400, {"ok": False, "error": info["error"]})
                return
            if not is_vip:
                self._send_json(403, {
                    "ok": False,
                    "error": f"Tài khoản @{info['username']} chưa mua gói VIP tại cửa hàng! Vui lòng mua gói Locket Gold VIP (từ 5.000đ) trước khi dùng Tính Năng VIP.",
                })
                return
            locket_username = str(info.get("username") or cleaned).lstrip("@")
            locket_uid = str(info.get("uid") or locket_username)
            avatar = info.get("avatar") or ""

            from order_service import payment_deadline
            clean_ident = locket_username.lower()
            existing_orders = db.get_orders()
            pending_same_order = None
            pending_count_user = 0
            for od in existing_orders.values():
                deadline = payment_deadline(od)
                if (od.get("status") in ("waiting_payment", "pending")
                        and deadline is not None and time.time() < deadline):
                    od_ident = str(od.get("uid", "")).lower().lstrip("@")
                    od_target = str(od.get("account_target", "")).lower().lstrip("@")
                    if clean_ident in (od_ident, od_target):
                        pending_count_user += 1
                        if od.get("product") == "filter_topup" and od.get("plan") == pack and od.get("source") == "web":
                            pending_same_order = od

            if pending_count_user >= 5 and not pending_same_order:
                self._send_json(429, {
                    "ok": False,
                    "error": "Bạn đang có nhiều đơn hàng chưa thanh toán! Vui lòng hoàn tất chuyển khoản đơn trước đó hoặc chờ 20 phút."
                })
                return

            price = int(pack_cfg["price"])
            if pending_same_order:
                p_id = pending_same_order["order_id"]
                p_price = pending_same_order["price"]
                p_memo = utils.format_bank_memo(p_id)
                qr_url = _get_masked_vietqr_url(amount=p_price, add_info=p_memo)
                self._send_json(200, {
                    "ok": True,
                    "order_id": p_id,
                    "memo": p_memo,
                    "price": p_price,
                    "qr_url": qr_url,
                    **_get_bank_public_info(),
                    "product": "filter_topup",
                    "plan": pack,
                    "product_name": "Nạp Lượt Filter AI",
                    "plan_label": pack_cfg["label"],
                    "display_name": locket_username,
                    "is_reused": True,
                    "expires_at_ms": int(payment_deadline(pending_same_order) * 1000)
                })
                return

            sub_order_id = utils.gen_order_id()
            order = db.create_order(
                order_id=sub_order_id,
                user_id=0,
                username=f"web_{locket_username[:15]}",
                product="filter_topup",
                plan=pack,
                plan_label=pack_cfg["label"],
                price=price,
                uid=locket_username,
                display_name=locket_username,
                account_target=locket_username,
                locket_uid=locket_uid,
                filter_turns=pack_cfg["turns"],
                avatar=avatar,
                source="web",
                status="waiting_payment"
            )
            dispatch_admin_order_alert(
                sub_order_id,
                {"name": "Nạp Lượt Filter AI"},
                {"label": pack_cfg["label"]},
                locket_username,
                locket_username,
                price,
                price
            )
            sub_memo = utils.format_bank_memo(sub_order_id)
            qr_url = _get_masked_vietqr_url(amount=price, add_info=sub_memo)
            self._send_json(200, {
                "ok": True,
                "order_id": sub_order_id,
                "memo": sub_memo,
                "price": price,
                "qr_url": qr_url,
                **_get_bank_public_info(),
                "product": "filter_topup",
                "plan": pack,
                "product_name": "Nạp Lượt Filter AI",
                "plan_label": pack_cfg["label"],
                "display_name": locket_username,
                "expires_at_ms": int(payment_deadline(order) * 1000)
            })
            return

        # 2.3 API Tạo đơn Mua Thêm Gói Caption VIP (+10 Caption: 5.000đ, +30 Caption: 10.000đ)
        if path == "/api/create_caption_order":
            sys_cfg = db.get_system_settings()
            if not sys_cfg.get("website_enabled", True) or sys_cfg.get("maintenance_mode", False) or not sys_cfg.get("payments_enabled", True):
                self._send_json(503, {"ok": False, "error": "Thanh toán hoặc hệ thống đang tạm ngưng bảo trì."})
                return
            try:
                db.apply_custom_prices()
            except Exception:
                pass
            pack = str(body.get("pack") or body.get("plan") or "").strip()
            raw_ident = str(body.get("identifier") or body.get("username") or body.get("uid") or "").strip()
            packs_map = getattr(config, "CAPTION_TOPUP_PACKS", {})
            pack_cfg = packs_map.get(pack)
            if not pack_cfg:
                self._send_json(400, {"ok": False, "error": "Gói mua thêm Caption không hợp lệ (chọn 10 hoặc 30 caption)."})
                return
            if not raw_ident:
                self._send_json(400, {"ok": False, "error": "Vui lòng nhập và kết nối Username Locket VIP trước!"})
                return
            if re.search(r"(https?://|/|spotify\.com|locket\.cam)", raw_ident, re.I):
                self._send_json(400, {"ok": False, "error": "Chỉ điền Username Locket, không dán đường link!"})
                return

            is_vip, info = self._verify_customer_locket_vip(raw_ident)
            if "error" in info:
                self._send_json(400, {"ok": False, "error": info["error"]})
                return
            if not is_vip:
                self._send_json(403, {
                    "ok": False,
                    "error": f"Tài khoản @{info['username']} chưa kích hoạt gói Locket Gold VIP tại cửa hàng! Vui lòng mua gói VIP trước.",
                })
                return

            locket_username = str(info.get("username") or raw_ident).lstrip("@")
            locket_uid = str(info.get("uid") or locket_username)
            avatar = info.get("avatar") or ""

            from order_service import payment_deadline
            clean_ident = locket_username.lower()
            existing_orders = db.get_orders()
            pending_same_order = None
            pending_count_user = 0
            for od in existing_orders.values():
                deadline = payment_deadline(od)
                if (od.get("status") in ("waiting_payment", "pending")
                        and deadline is not None and time.time() < deadline):
                    od_ident = str(od.get("uid", "")).lower().lstrip("@")
                    od_target = str(od.get("account_target", "")).lower().lstrip("@")
                    if clean_ident in (od_ident, od_target):
                        pending_count_user += 1
                        if od.get("product") == "caption_pack" and od.get("plan") == pack and od.get("source") == "web":
                            pending_same_order = od

            if pending_count_user >= 5 and not pending_same_order:
                self._send_json(429, {
                    "ok": False,
                    "error": "Bạn đang có nhiều đơn hàng chưa thanh toán! Vui lòng hoàn tất đơn trước hoặc chờ 20 phút."
                })
                return

            price = int(pack_cfg["price"])
            if pending_same_order:
                p_id = pending_same_order["order_id"]
                p_price = pending_same_order["price"]
                p_memo = utils.format_bank_memo(p_id)
                qr_url = _get_masked_vietqr_url(amount=p_price, add_info=p_memo)
                self._send_json(200, {
                    "ok": True,
                    "order_id": p_id,
                    "memo": p_memo,
                    "price": p_price,
                    "qr_url": qr_url,
                    **_get_bank_public_info(),
                    "product": "caption_pack",
                    "plan": pack,
                    "product_name": "Mua Thêm Caption VIP",
                    "plan_label": pack_cfg["label"],
                    "display_name": locket_username,
                    "is_reused": True,
                    "expires_at_ms": int(payment_deadline(pending_same_order) * 1000)
                })
                return

            cap_order_id = utils.gen_order_id()
            order = db.create_order(
                order_id=cap_order_id,
                user_id=0,
                username=f"web_{locket_username[:15]}",
                product="caption_pack",
                plan=pack,
                plan_label=pack_cfg["label"],
                price=price,
                uid=locket_username,
                display_name=locket_username,
                account_target=locket_username,
                locket_uid=locket_uid,
                caption_amount=pack_cfg["captions"],
                avatar=avatar,
                source="web",
                status="waiting_payment"
            )
            dispatch_admin_order_alert(
                cap_order_id,
                {"name": "Mua Thêm Caption VIP"},
                {"label": pack_cfg["label"]},
                locket_username,
                locket_username,
                price,
                price
            )
            cap_memo = utils.format_bank_memo(cap_order_id)
            qr_url = _get_masked_vietqr_url(amount=price, add_info=cap_memo)
            self._send_json(200, {
                "ok": True,
                "order_id": cap_order_id,
                "memo": cap_memo,
                "price": price,
                "qr_url": qr_url,
                **_get_bank_public_info(),
                "product": "caption_pack",
                "plan": pack,
                "product_name": "Mua Thêm Caption VIP",
                "plan_label": pack_cfg["label"],
                "display_name": locket_username,
                "expires_at_ms": int(payment_deadline(order) * 1000)
            })
            return

        # 2.4 API Tạo đơn Gói Mở Rộng JayTeam API v2.0 (iOS 4in1 + 5 App / Locket Android APK)
        if path == "/api/create_jayteam_order":
            sys_cfg = db.get_system_settings()
            if not sys_cfg.get("website_enabled", True) or sys_cfg.get("maintenance_mode", False) or not sys_cfg.get("payments_enabled", True):
                self._send_json(503, {"ok": False, "error": "Thanh toán hoặc hệ thống đang tạm ngưng bảo trì."})
                return
            jt_cfg = db.get_jayteam_ext_config(public_only=False)
            if not jt_cfg.get("enabled", True):
                self._send_json(403, {"ok": False, "error": "Gói Mở Rộng hiện đang tạm tắt bởi Quản trị viên."})
                return
            raw_apps = body.get("apps") or body.get("selected_apps") or []
            if isinstance(raw_apps, str):
                parsed_apps_in = [x.strip().lower() for x in raw_apps.split(",") if x.strip()]
            elif isinstance(raw_apps, (list, tuple, set)):
                parsed_apps_in = [str(x or "").strip().lower() for x in raw_apps if str(x or "").strip()]
            else:
                parsed_apps_in = []
            duration = str(body.get("duration") or body.get("plan") or body.get("package_code") or "180d").strip()
            platform = str(body.get("platform") or "ios").strip().lower()
            ios_mode = str(body.get("ios_mode") or "4in1").strip().lower()
            raw_ident = str(body.get("username") or body.get("identifier") or body.get("account_target") or "").strip().lstrip("@")
            requires_locket_user = (
                platform == "android"
                or duration.upper().startswith("ANDROID_")
                or ios_mode in ("4in1", "locket", "locket_only")
                or ("locket" in parsed_apps_in)
            )
            if requires_locket_user and (not raw_ident or len(raw_ident) < 2):
                self._send_json(400, {"ok": False, "error": "Vui lòng nhập Username Locket hợp lệ!"})
                return
            if raw_ident and re.search(r"(https?://|/|spotify\.com|locket\.cam|\s)", raw_ident, re.I):
                self._send_json(400, {"ok": False, "error": "Chỉ nhập Username viết liền, không dán link hoặc khoảng trắng!"})
                return
            legacy_info = {"is_legacy": False, "source": "none"}
            if raw_ident and requires_locket_user and jt_cfg.get("legacy_migration_enabled", True):
                legacy_info = db.check_legacy_2707226_active(raw_ident)
            quote = db.calc_jayteam_ext_price(
                parsed_apps_in,
                duration,
                cfg=jt_cfg,
                platform=platform,
                legacy_active=bool(legacy_info.get("is_legacy")),
                legacy_plan_key=str(legacy_info.get("plan_key") or ""),
                ios_mode=ios_mode,
            )
            if not quote.get("ok"):
                self._send_json(400, {"ok": False, "error": quote.get("error") or "Thông tin gói không hợp lệ."})
                return

            if not raw_ident:
                import uuid as _uuid_mod
                st_aid = str(quote.get("standalone_app") or (quote.get("apps") or ["app"])[0] or "app").lower()
                raw_ident = f"st_{st_aid}_{_uuid_mod.uuid4().hex[:6]}"
                is_auto_ident = True
            else:
                is_auto_ident = False

            from order_service import payment_deadline
            clean_ident = raw_ident.lower()
            existing_orders = db.get_orders()
            pending_same = None
            pending_count_user = 0
            apps_sorted = sorted(quote["apps"])
            if not is_auto_ident:
                for od in existing_orders.values():
                    deadline = payment_deadline(od)
                    if od.get("status") in ("waiting_payment", "pending") and deadline is not None and time.time() < deadline:
                        od_ident = str(od.get("uid", "")).lower().lstrip("@")
                        od_target = str(od.get("account_target", "")).lower().lstrip("@")
                        if clean_ident in (od_ident, od_target):
                            pending_count_user += 1
                            od_apps = sorted([str(x).lower() for x in (od.get("jayteam_apps") or [])])
                            if (
                                od.get("product") == "jayteam_ext"
                                and od.get("plan") == quote["duration"]
                                and str(od.get("jayteam_platform") or "ios").lower() == quote["platform"]
                                and od_apps == apps_sorted
                            ):
                                pending_same = od
                if pending_count_user >= 5 and not pending_same:
                    self._send_json(429, {"ok": False, "error": "Bạn đang có nhiều đơn hàng chưa thanh toán! Vui lòng hoàn tất đơn trước hoặc chờ 20 phút."})
                    return

            price = int(quote["price"])
            if quote["is_android"]:
                plan_label = quote["duration_label"]
            elif quote.get("ios_mode") == "locket":
                plan_label = f"{quote['duration_label']} · Locket Lẻ (iOS)"
            elif quote.get("ios_mode") == "standalone":
                st_lbl = (quote.get("app_labels") or quote.get("apps") or ["App Lẻ"])[0]
                plan_label = f"{quote['duration_label']} · {st_lbl} (Lẻ iOS)"
            else:
                plan_label = f"{quote['duration_label']} · {len(quote['apps'])} App iOS"
            if quote.get("is_legacy_customer"):
                if quote.get("legacy_mode") == "upgrade_plan" and int(quote.get("legacy_upgrade_fee") or 0) > 0:
                    plan_label += f" (Nâng từ gói cũ: {int(quote.get('legacy_total_fee') or 0):,}đ)".replace(",", ".")
                else:
                    plan_label += f" (Chuyển cũ 0đ + {int(quote.get('legacy_fee') or 0):,}đ)".replace(",", ".")
            prod_title = jt_cfg.get("title") or "VIP Đa Ứng Dụng iOS & Locket Android"
            if pending_same:
                p_id = pending_same["order_id"]
                p_price = int(pending_same.get("price") or price)
                p_memo = utils.format_bank_memo(p_id)
                qr_url = _get_masked_vietqr_url(amount=p_price, add_info=p_memo)
                self._send_json(200, {
                    "ok": True,
                    "order_id": p_id,
                    "memo": p_memo,
                    "price": p_price,
                    "qr_url": qr_url,
                    **_get_bank_public_info(),
                    "product": "jayteam_ext",
                    "platform": quote["platform"],
                    "is_android": quote["is_android"],
                    "package_code": quote["package_code"],
                    "plan": quote["duration"],
                    "product_name": prod_title,
                    "plan_label": plan_label,
                    "display_name": raw_ident,
                    "apps": quote["apps"],
                    "app_labels": quote["app_labels"],
                    "is_reused": True,
                    "expires_at_ms": int(payment_deadline(pending_same) * 1000),
                })
                return

            jt_order_id = utils.gen_order_id()
            order = db.create_order(
                order_id=jt_order_id,
                user_id=0,
                username=f"web_{raw_ident[:15]}",
                product="jayteam_ext",
                plan=quote["duration"],
                plan_label=plan_label,
                price=price,
                uid=raw_ident,
                display_name=raw_ident,
                account_target=raw_ident,
                locket_username=raw_ident,
                jayteam_platform=quote["platform"],
                jayteam_ios_mode=str(quote.get("ios_mode") or "4in1"),
                jayteam_service_tier=str(quote.get("service_tier") or ""),
                jayteam_package_code=quote["package_code"],
                jayteam_apps=quote["apps"],
                jayteam_addon_apps=quote["addon_apps"],
                jayteam_app_labels=quote["app_labels"],
                is_android=quote["is_android"],
                is_legacy_migration=bool(quote.get("is_legacy_customer")),
                legacy_mode=str(quote.get("legacy_mode") or "none"),
                legacy_plan_key=str(quote.get("legacy_plan_key") or ""),
                legacy_migration_fee=int(quote.get("legacy_fee") or 0),
                legacy_upgrade_fee=int(quote.get("legacy_upgrade_fee") or 0),
                legacy_source=str(legacy_info.get("source") or ""),
                source="web",
                status="waiting_payment",
            )
            dispatch_admin_order_alert(
                jt_order_id,
                {"name": prod_title},
                {"label": f"{plan_label} ({quote['package_code']})"},
                raw_ident,
                raw_ident,
                price,
                price,
            )
            jt_memo = utils.format_bank_memo(jt_order_id)
            qr_url = _get_masked_vietqr_url(amount=price, add_info=jt_memo)
            self._send_json(200, {
                "ok": True,
                "order_id": jt_order_id,
                "memo": jt_memo,
                "price": price,
                "qr_url": qr_url,
                **_get_bank_public_info(),
                "product": "jayteam_ext",
                "platform": quote["platform"],
                "is_android": quote["is_android"],
                "package_code": quote["package_code"],
                "plan": quote["duration"],
                "product_name": prod_title,
                "plan_label": plan_label,
                "display_name": raw_ident,
                "apps": quote["apps"],
                "app_labels": quote["app_labels"],
                "expires_at_ms": int(payment_deadline(order) * 1000),
            })
            return

        # 3. API Kiểm tra & Reset thiết bị Spotify (BẮT BUỘC ĐÃ TỪNG MUA GÓI HỢP LỆ)
        if path == "/api/reset_spotify":
            if not db.is_feature_enabled("reset_device") or db.get_system_settings().get("maintenance_mode", False):
                self._send_json(403, {"ok": False, "error": "Tính năng Reset thiết bị hiện đang tạm khóa bởi Quản trị viên."})
                return
            raw_sp = str(body.get("uid", "") or body.get("identifier", "")).strip()
            action = str(body.get("action") or "reset").strip().lower()
            force_reset = bool(body.get("force", False))
            if not raw_sp:
                self._send_json(400, {"ok": False, "error": "Vui lòng nhập UID hoặc Link Profile Spotify cần reset"})
                return
            sp_uid = utils.extract_spotify_uid(raw_sp) or raw_sp
            sp_clean = sp_uid.lower().strip().lstrip("@")
            raw_clean = raw_sp.lower().strip().lstrip("@")
            matched_sp_oid = None
            matched_sp_order = None
            all_orders_items = list(db.get_orders().items())
            for oid, od in reversed(all_orders_items):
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
                        oid.lower().strip(),
                        str(od.get("uid", "")).lower().strip().lstrip("@"),
                        str(od.get("spotify_uid", "")).lower().strip().lstrip("@"),
                        str(od.get("identifier", "")).lower().strip().lstrip("@"),
                        str(od.get("account_target", "")).lower().strip().lstrip("@"),
                        str(od.get("locket_username", "")).lower().strip().lstrip("@"),
                        str(od.get("display_name", "")).lower().strip().lstrip("@"),
                    }
                    cands.discard("")
                    if sp_clean in cands or raw_clean in cands:
                        matched_sp_oid = oid
                        matched_sp_order = od
                        if od.get("spotify_uid"):
                            sp_uid = str(od.get("spotify_uid")).strip()
                        break
            has_paid_sp = matched_sp_order is not None
            if not has_paid_sp:
                try:
                    sp_chk = api.check_uid_details(sp_uid, "spotify")
                    dt = sp_chk.get("data", {}) if isinstance(sp_chk, dict) else {}
                    if (dt.get("active") is True or dt.get("status") == "ACTIVE") and (dt.get("isMine") is True):
                        has_paid_sp = True
                except Exception:
                    pass
            if not has_paid_sp:
                self._send_json(403, {
                    "ok": False,
                    "error": "Tài khoản Spotify / Username Locket này chưa từng mua gói Spotify Premium tại cửa hàng hoặc chưa kích hoạt!"
                })
                return

            # Nếu đơn mua Spotify qua DNS UserLocket (không có spotify_uid riêng) -> trả hướng dẫn & link tải DNS Locket/UserLocket
            is_userlocket_sp = bool(
                matched_sp_order
                and not matched_sp_order.get("spotify_uid")
                and matched_sp_order.get("product") != "spotify"
            )
            if is_userlocket_sp:
                locket_target = str(
                    matched_sp_order.get("locket_username")
                    or matched_sp_order.get("account_target")
                    or matched_sp_order.get("display_name")
                    or raw_sp
                ).strip().lstrip("@")
                self._send_json(200, {
                    "ok": True,
                    "action": action,
                    "via_userlocket": True,
                    "already_free": True,
                    "download_url": f"/api/download_profile?order_id={matched_sp_oid}",
                    "locket_username": locket_target,
                    "session": {
                        "uid": locket_target,
                        "username": locket_target,
                        "active": True,
                        "is_bound": False,
                        "package_name": matched_sp_order.get("standalone_app_name") or "Spotify Premium (UserLocket DNS V2)",
                        "expires_at": matched_sp_order.get("expires_at"),
                        "expires_label": _format_expiry_vn(matched_sp_order.get("expires_at")),
                    },
                    "message": (
                        f"Gói Spotify của @{locket_target} đang chạy qua cấu hình DNS UserLocket "
                        "(không bị khóa IP Spotify riêng). Bấm Tải lại DNS bên dưới để cài sang iPhone mới!"
                    ),
                })
                return

            session_info = {
                "uid": sp_uid,
                "username": sp_uid,
                "active": None,
                "is_bound": None,
                "device_sig": "",
                "client_ip": "",
                "last_seen_at": None,
                "expires_at": None,
                "expires_label": "",
                "package_name": "",
            }
            try:
                sp_res = api.spotify_check(raw_sp if "spotify.com" in raw_sp.lower() else sp_uid, force_refresh=True)
                sp_parsed = api.parse_spotify_check_data(sp_res)
                if sp_parsed.get("uid"):
                    sp_uid = sp_parsed["uid"]
                session_info.update({
                    "uid": sp_uid,
                    "username": sp_parsed.get("username") or sp_uid,
                    "active": sp_parsed.get("active"),
                    "is_bound": sp_parsed.get("is_bound"),
                    "device_sig": sp_parsed.get("device_sig") or "",
                    "client_ip": _mask_client_ip(sp_parsed.get("client_ip") or ""),
                    "last_seen_at": sp_parsed.get("last_seen_at"),
                    "expires_at": sp_parsed.get("expires_at"),
                    "expires_label": _format_expiry_vn(sp_parsed.get("expires_at")),
                })
            except Exception:
                pass
            try:
                uid_info = api.parse_uid_check_data(api.check_uid_details(sp_uid, "spotify"))
                if uid_info.get("package_name"):
                    session_info["package_name"] = uid_info["package_name"]
                if not session_info["expires_at"] and uid_info.get("expires_at"):
                    session_info["expires_at"] = uid_info["expires_at"]
                    session_info["expires_label"] = _format_expiry_vn(uid_info["expires_at"])
            except Exception:
                pass

            if action == "check":
                self._send_json(200, {
                    "ok": True,
                    "action": "check",
                    "session": session_info,
                    "message": (
                        f"Đang kết nối thiết bị {session_info['device_sig'] or 'iOS'}."
                        if session_info.get("is_bound")
                        else "Chưa bị khóa IP thiết bị nào — sẵn sàng nghe nhạc trên máy mới."
                    ),
                })
                return

            if session_info.get("is_bound") is False and not force_reset:
                self._send_json(200, {
                    "ok": True,
                    "already_free": True,
                    "session": session_info,
                    "message": "Tài khoản hiện không bị khóa IP thiết bị nào! Bạn có thể mở Spotify nghe nhạc ngay trên máy mới (hệ thống cũng tự động chuyển IP sau 20–25 giây dừng phát ở máy cũ)."
                })
                return

            now_ts = time.time()
            with _spotify_reset_lock:
                last_ts = _spotify_reset_cooldowns.get(sp_clean, 0.0)
                wait_sec = int(20 - (now_ts - last_ts))
                if wait_sec > 0:
                    self._send_json(429, {
                        "ok": False,
                        "error": f"Bạn vừa reset tài khoản này! Vui lòng đợi {wait_sec} giây rồi thử lại (tránh vượt giới hạn API)."
                    })
                    return
                _spotify_reset_cooldowns[sp_clean] = now_ts

            try:
                res = api.spotify_reset(sp_uid)
                session_info["is_bound"] = False
                self._send_json(200, {
                    "ok": True,
                    "session": session_info,
                    "message": res.get("message") or "Reset phiên IP thiết bị Spotify thành công! Bạn có thể kết nối ngay trên thiết bị mới."
                })
            except Exception as e:
                with _spotify_reset_lock:
                    _spotify_reset_cooldowns.pop(sp_clean, None)
                self._send_json(400, {"ok": False, "error": str(e)})
            return

        # 3.1. API Reset / Đổi máy Locket Gold & Các App DNS (BẢO MẬT: BẮT BUỘC ĐÃ TỪNG MUA GÓI BẢN QUYỀN)
        if path == "/api/reset_locket":
            if not db.is_feature_enabled("reset_device") or db.get_system_settings().get("maintenance_mode", False):
                self._send_json(403, {"ok": False, "error": "Tính năng Đổi máy / Reset thiết bị hiện đang tạm khóa bởi Quản trị viên."})
                return
            raw_id = str(body.get("username", "") or body.get("identifier", "")).strip()
            if not raw_id:
                self._send_json(400, {"ok": False, "error": "Vui lòng nhập Username Locket hoặc Mã đơn cần chuyển máy"})
                return
            cleaned = utils.clean_input(raw_id)
            cleaned_l = cleaned.lower().lstrip("@")
            raw_l = raw_id.lower().strip().lstrip("@")
            extracted_oid = (utils.extract_order_id(raw_id) or "").lower().strip()
            try:
                resolved_uid_l = ""
                resolved_uname_l = ""
                try:
                    res_pre = api.locket_resolve(cleaned)
                    dt_pre = res_pre.get("data") if isinstance(res_pre, dict) and isinstance(res_pre.get("data"), dict) else (res_pre if isinstance(res_pre, dict) else {})
                    if isinstance(dt_pre, dict):
                        resolved_uid_l = str(dt_pre.get("uid") or dt_pre.get("id") or "").strip().lower()
                        resolved_uname_l = str(dt_pre.get("username") or "").strip().lower().lstrip("@")
                except Exception:
                    pass
                search_keys = {k for k in (cleaned_l, raw_l, extracted_oid, resolved_uid_l, resolved_uname_l) if k}

                # Hỗ trợ toàn bộ đơn đã kích hoạt: Locket, Combo, Locket+Spotify, ALL IN ONE, Standalone App (Meitu/YT/Spotify), Apps Upgrade, JayTeam Ext
                eligible_products = ("locket", "combo", "locket_spotify", "locket_ai", "all_in_one", "apps_upgrade", "jayteam_ext")
                matched_oid = None
                matched_order = None
                orders_list = list(db.get_orders().items())
                for oid, od in reversed(orders_list):
                    if od.get("status") != "done":
                        continue
                    pk = od.get("product") or ""
                    if pk not in eligible_products and not od.get("is_all_in_one") and not od.get("standalone_app"):
                        continue
                    oid_l = oid.lower().strip()
                    cands = {
                        oid_l,
                        str(od.get("identifier", "")).lower().strip().lstrip("@"),
                        str(od.get("uid", "")).lower().strip().lstrip("@"),
                        str(od.get("locket_uid", "")).lower().strip().lstrip("@"),
                        str(od.get("upstream_uid", "")).lower().strip().lstrip("@"),
                        str(od.get("display_name", "")).lower().strip().lstrip("@"),
                        str(od.get("account_target", "")).lower().strip().lstrip("@"),
                        str(od.get("locket_username", "")).lower().strip().lstrip("@"),
                        str(od.get("username", "")).lower().strip().lstrip("@"),
                    }
                    cands.discard("")
                    if (search_keys & cands) or (extracted_oid and oid_l == extracted_oid):
                        matched_oid = oid
                        matched_order = od
                        break

                has_paid_order = matched_order is not None

                if not has_paid_order:
                    is_vip, _ = self._verify_customer_locket_vip(cleaned)
                    has_paid_order = bool(is_vip)

                if not has_paid_order:
                    # Fallback trực tiếp từ /api/uid/list (kể cả khách cũ đã đổi username Locket hoặc chưa đồng bộ orders.json)
                    try:
                        looked_fb = api.lookup_dns_v2_for_customer(cleaned, "locket", force_refresh=True)
                        if not looked_fb and resolved_uid_l:
                            looked_fb = api.lookup_dns_v2_for_customer(resolved_uid_l, "locket", force_refresh=True)
                        if looked_fb and (looked_fb.get("uid") or looked_fb.get("dns_v2_token")):
                            has_paid_order = True
                    except Exception:
                        pass

                if not has_paid_order:
                    self._send_json(403, {
                        "ok": False,
                        "error": f"Tài khoản '{cleaned}' chưa từng mua gói Locket / App VIP tại cửa hàng hoặc chưa thanh toán! Vui lòng đặt mua gói trước khi đổi máy."
                    })
                    return

                # Nếu khớp đơn JayTeam (Android / Extension) -> trả trực tiếp link DNS / APK JayTeam
                if matched_order and matched_order.get("product") == "jayteam_ext":
                    jt_dns = str(matched_order.get("dns_link") or "").strip()
                    jt_apk = str(matched_order.get("apk_download_url") or "").strip()
                    jt_is_android = bool(matched_order.get("is_android") or matched_order.get("jayteam_platform") == "android")
                    dl_url = jt_apk if (jt_is_android and jt_apk) else (jt_dns or jt_apk or f"/api/download_profile?order_id={matched_oid}")
                    disp = str(matched_order.get("display_name") or matched_order.get("account_target") or cleaned).strip()
                    pkg_label = str(matched_order.get("plan_label") or "Gói Mở Rộng JayTeam").strip()
                    self._send_json(200, {
                        "ok": True,
                        "service": "jayteam_ext",
                        "order_id": matched_oid,
                        "uid": str(matched_order.get("uid") or disp),
                        "display_name": disp,
                        "package_name": pkg_label,
                        "is_jayteam_ext": True,
                        "is_android": jt_is_android,
                        "apk_download_url": jt_apk,
                        "dns_link": jt_dns,
                        "download_url": dl_url,
                        "message": f"Gói {pkg_label} cho {disp} đã sẵn sàng cài đặt sang máy mới!"
                    })
                    return

                target_user = cleaned
                if matched_order:
                    cand_target = str(
                        matched_order.get("locket_username")
                        or matched_order.get("account_target")
                        or matched_order.get("display_name")
                        or ""
                    ).strip().lstrip("@")
                    if cand_target and len(cand_target) >= 3 and " | " not in cand_target:
                        target_user = cand_target

                display_name = (matched_order or {}).get("display_name") or target_user
                uid = (matched_order or {}).get("uid") or target_user
                try:
                    res = api.locket_resolve(target_user)
                    data = res.get("data") if isinstance(res.get("data"), dict) else res
                    uid = data.get("uid") or data.get("id") or uid
                    display_name = data.get("displayName") or data.get("username") or display_name
                except Exception:
                    pass

                download_url = (
                    f"/api/download_profile?order_id={matched_oid}"
                    if matched_oid
                    else f"/api/download_profile?username={urllib.parse.quote(target_user)}"
                )
                pkg_label = ""
                if matched_order:
                    pkg_label = str(
                        matched_order.get("standalone_app_name")
                        or matched_order.get("plan_label")
                        or ("ALL IN ONE" if matched_order.get("is_all_in_one") else "")
                    ).strip()
                self._send_json(200, {
                    "ok": True,
                    "service": "locket",
                    "order_id": matched_oid,
                    "uid": uid,
                    "display_name": display_name,
                    "package_name": pkg_label,
                    "download_url": download_url,
                    "message": f"Tài khoản @{display_name}{' (' + pkg_label + ')' if pkg_label else ''} đã sẵn sàng cài đặt DNS sang iPhone mới!"
                })
            except Exception as e:
                self._send_json(400, {"ok": False, "error": str(e)})
            return

        self._send_json(404, {"ok": False, "error": "Endpoint not found"})

    def log_message(self, format, *args):
        # Giữ log sạch sẽ, che PIN/token khỏi URL query string nếu có
        msg = format % args
        if "GET /health" not in msg and "HEAD" not in msg and "GET /ping" not in msg:
            msg_safe = re.sub(r"([?&](?:pin|token|apikey|secret)=)[^&\s\"]+", r"\1***", msg, flags=re.I)
            logger.info(f"HTTP: {msg_safe}")


def start_web_server(bot=None, loop=None, port=None):
    set_bot_context(bot, loop)
    if port is None:
        port = int(os.environ.get("PORT", 8080))
    server = ThreadedHTTPServer(("0.0.0.0", port), WebAppHandler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    logger.info(f"🌐 Web App & API Server đã khởi động thành công trên cổng {port}!")
    # Tự động tắt 7N (7d), 1M (30d / ANDROID_1M), 3M (90d) trong cấu hình JayTeam đã lưu (chạy 1 lần)
    try:
        _jt_raw = dict(db.get_system_settings().get("jayteam_ext_package") or {})
        if not _jt_raw.get("_short_durs_off_20261227"):
            _jt_cur = db.get_jayteam_ext_config(public_only=False)
            _durs = {dk: dict(dv) for dk, dv in (_jt_cur.get("durations") or {}).items()}
            for _off_k in ("7d", "30d", "90d"):
                if _off_k in _durs:
                    _durs[_off_k]["enabled"] = False
            _and_pkgs = {pk: dict(pv) for pk, pv in (_jt_cur.get("android_packages") or {}).items()}
            if "ANDROID_1M" in _and_pkgs:
                _and_pkgs["ANDROID_1M"]["enabled"] = False
            db.save_jayteam_ext_config({"durations": _durs, "android_packages": _and_pkgs})
            _jt_after = dict(db.get_system_settings().get("jayteam_ext_package") or {})
            _jt_after["_short_durs_off_20261227"] = True
            db.update_system_settings({"jayteam_ext_package": _jt_after})
    except Exception as e_jt_mig:
        logger.warning(f"JayTeam short durations migration failed: {e_jt_mig}")

    try:
        from order_service import sync_all_upstream_features
        threading.Thread(
            target=lambda: sync_all_upstream_features(
                force=False,
                include_orders=True,
                apply_changes=False,
                notify_admin=False,
            ),
            daemon=True,
        ).start()
    except Exception as e_sync:
        logger.warning(f"Initial upstream sync failed: {e_sync}")

    # Tự động rà soát chuẩn hóa khi deploy (bật Wink + app đã mua cho Active & tắt toàn bộ app của UID Hết Hạn) + định kỳ 6h tắt app UID hết hạn
    def _startup_reconcile_uid_apps_once():
        marker_file = os.path.join(config.DATA_DIR, ".uid_apps_reconcile_v20261227_all_exp.json")
        time.sleep(12.0)
        if not os.path.exists(marker_file):
            try:
                import order_service
                rep = order_service.reconcile_all_uid_apps(apply_changes=True, active_only=False)
                logger.info(
                    "🛡 [RECONCILE UID APPS] checked=%s already_ok=%s fixed=%s exp_off=%s failed=%s",
                    rep.get("checked"), rep.get("already_ok"), rep.get("fixed"), rep.get("expired_turned_off"), rep.get("failed"),
                )
                if int(rep.get("checked", 0) or 0) > 0 and int(rep.get("failed", 0) or 0) == 0:
                    try:
                        with open(marker_file, "w", encoding="utf-8") as mf:
                            json.dump({"done_at": datetime.now().isoformat(), **{k: rep.get(k) for k in ("checked", "already_ok", "fixed", "expired_checked", "expired_turned_off", "failed")}}, mf, ensure_ascii=False)
                    except Exception:
                        pass
                if BOT_INSTANCE and (int(rep.get("fixed", 0) or 0) > 0 or int(rep.get("failed", 0) or 0) > 0):
                    sample_lines = []
                    for row in (rep.get("details") or [])[:12]:
                        u_disp = row.get("username") or row.get("uid", "")[:10]
                        off_lbl = ",".join(row.get("turned_off") or []) or "0"
                        if row.get("expired"):
                            sample_lines.append(f"• @{u_disp} [HẾT HẠN]: đã TẮT [{off_lbl}]")
                        else:
                            on_lbl = ",".join(row.get("desired_on") or []) or "0"
                            sample_lines.append(f"• @{u_disp}: giữ BẬT [{on_lbl}] · tắt [{off_lbl}]")
                    summary_msg = (
                        f"🛡 <b>ĐÃ TỰ ĐỘNG RÀ SOÁT &amp; CHUẨN HÓA APP DNS V2</b>\n"
                        f"• Tổng UID đã kiểm tra (Active + Hết hạn): <b>{rep.get('checked', 0)}</b>\n"
                        f"• Đã chuẩn sẵn: <b>{rep.get('already_ok', 0)}</b>\n"
                        f"• Vừa tự sửa: <b>{rep.get('fixed', 0)}</b> (trong đó Hết hạn vừa TẮT: <b>{rep.get('expired_turned_off', 0)}</b>)\n"
                        f"• Lỗi (nếu có): <b>{rep.get('failed', 0)}</b>\n"
                        + ("\n" + "\n".join(sample_lines) if sample_lines else "")
                    )
                    async def _notify_admins_reconcile():
                        for aid in getattr(config, "ADMIN_IDS", []):
                            try:
                                await BOT_INSTANCE.send_message(chat_id=aid, text=summary_msg, parse_mode="HTML")
                            except Exception:
                                pass
                    if MAIN_LOOP:
                        asyncio.run_coroutine_threadsafe(_notify_admins_reconcile(), MAIN_LOOP)
            except Exception as e_rec_boot:
                logger.warning("Startup uid_apps reconcile failed: %s", e_rec_boot)

        # Luồng nền định kỳ mỗi 6 giờ: kiểm tra các tài khoản mới hết hạn và tắt toàn bộ app
        while True:
            time.sleep(6 * 3600)
            try:
                import order_service
                rep_exp = order_service.reconcile_all_uid_apps(apply_changes=True, expired_only=True)
                if int(rep_exp.get("expired_turned_off", 0) or 0) > 0:
                    logger.info("🛡 [AUTO EXPIRED SWEEP] checked=%s turned_off=%s failed=%s", rep_exp.get("checked"), rep_exp.get("expired_turned_off"), rep_exp.get("failed"))
            except Exception as e_exp_loop:
                logger.warning("Periodic expired sweep failed: %s", e_exp_loop)

    threading.Thread(target=_startup_reconcile_uid_apps_once, daemon=True).start()
    # Nếu chạy web server độc lập không qua bot.py, tự khởi chạy luồng ThueAPIBank autobank dự phòng
    if bot is None and getattr(config, "THUEAPIBANK_TOKEN", ""):
        def _standalone_bank_worker():
            from order_service import check_bank_payments, cancel_expired_pending_orders
            cnt = 0
            while True:
                try:
                    asyncio.run(check_bank_payments(BOT_INSTANCE))
                    cnt += 1
                    if cnt >= 5:
                        cnt = 0
                        cancel_expired_pending_orders()
                except Exception as e_sp:
                    logger.warning(f"Standalone ThueAPIBank worker error: {e_sp}")
                time.sleep(2)
        threading.Thread(target=_standalone_bank_worker, daemon=True).start()
        logger.info("⚡ Đã khởi chạy ThueAPIBank autobank worker dự phòng trên Web Server.")
    return server


if __name__ == "__main__":
    import time
    port = int(os.environ.get("PORT", 8080))
    srv = start_web_server(port=port)
    print(f"\n=======================================================")
    print(f"🚀 Web Server đang chạy tại: http://localhost:{port}")
    print(f"Nhấn Ctrl + C để dừng server.")
    print(f"=======================================================\n")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nĐang tắt Web Server...")
        srv.shutdown()


