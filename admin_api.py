"""
admin_api.py – Các API Backend cho Super Admin Control Center:
- Quản lý tài khoản Admin & RBAC (SUPER_ADMIN / ADMIN / STAFF)
- Overview Health & Realtime Monitoring (Web, DB, Bot, APIs, Errors)
- Website Management (SEO, Nội dung, Bảo trì, Sản phẩm/Tính năng ON-OFF)
- Bot Management (Trạng thái live Telegram, kiểm soát vận hành, Auto-reply, Logs)
- Users Detail & CSKH Notes
- Orders & TPBank (ThueAPIBank) Reconciliation + Refund Audit
- API Integrations Telemetry, Probe & Timeout/Retry Config
- Database Management (Stats, Backup .zip, Multi-step Verified Restore)
- System Settings & Activity/System Logs
"""

import html as html_lib
import json
import os
import time
import urllib.parse
from datetime import datetime

import httpx

import admin_security as adm_sec
import api_client as api
import config
import database as db
import order_service
import utils


def render_maintenance_html(settings: dict) -> bytes:
    """Trang HTML thông báo bảo trì hoặc tạm ngưng website cho khách hàng."""
    is_off = not settings.get("website_enabled", True)
    title = "Website Tạm Ngưng Hoạt Động" if is_off else "Hệ Thống Đang Bảo Trì"
    msg = html_lib.escape(
        str(settings.get("maintenance_message") or "Hệ thống đang bảo trì nâng cấp định kỳ. Vui lòng quay lại sau ít phút!")
    )
    support_tg = html_lib.escape(str(getattr(config, "SUPPORT_TELEGRAM", "") or "https://t.me/nguyennhuquynh28"))
    support_phone = html_lib.escape(str(getattr(config, "SUPPORT_PHONE", "") or "0345222802"))
    page = f"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>{title} | AloPremium.Shop</title>
<style>
  body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;padding:24px;
       font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#F4F6FB;color:#0F172A;}}
  .card{{max-width:480px;width:100%;background:#fff;border:1px solid #E2E8F0;border-radius:24px;padding:32px;
        text-align:center;box-shadow:0 16px 40px rgba(15,23,42,.08);}}
  .ico{{width:64px;height:64px;border-radius:18px;background:#FEF3C7;color:#D97706;display:inline-flex;
       align-items:center;justify-content:center;font-size:30px;margin-bottom:16px;}}
  h1{{font-size:22px;margin:0 0 10px;font-weight:800;}}
  p{{font-size:14px;color:#475569;line-height:1.6;margin:0 0 20px;}}
  .btn{{display:inline-block;padding:10px 18px;border-radius:12px;background:#F59E0B;color:#111827;
       font-weight:800;font-size:13px;text-decoration:none;}}
  .meta{{margin-top:14px;font-size:12px;color:#64748B;}}
</style>
</head>
<body>
  <div class="card">
    <div class="ico">🛠️</div>
    <h1>{title}</h1>
    <p>{msg}</p>
    <a class="btn" href="{support_tg}" target="_blank" rel="noopener">💬 Liên hệ CSKH Telegram</a>
    <div class="meta">Hotline / Zalo hỗ trợ: {support_phone}</div>
  </div>
</body>
</html>"""
    return page.encode("utf-8")


def apply_website_seo_to_html(raw_html: str, settings: dict) -> str:
    """Cập nhật động SEO, OG Link Preview, Brand Logo, Custom CSS & Custom HTML an toàn."""
    import re
    seo_title = str(settings.get("seo_title") or "").strip()
    seo_desc = str(settings.get("seo_description") or "").strip()
    og_title = str(settings.get("og_title") or seo_title or "").strip()
    og_desc = str(settings.get("og_description") or seo_desc or "").strip()
    og_img = str(settings.get("og_image_url") or "").strip()
    logo_url = str(settings.get("brand_logo_url") or "").strip()

    if seo_title and "<title>" in raw_html:
        raw_html = re.sub(
            r"<title>.*?</title>",
            f"<title>{html_lib.escape(seo_title)}</title>",
            raw_html,
            count=1,
            flags=re.S | re.I,
        )
    if seo_desc and 'name="description"' in raw_html:
        raw_html = re.sub(
            r'<meta\s+name="description"\s+content="[^"]*"\s*/?>',
            f'<meta name="description" content="{html_lib.escape(seo_desc)}">',
            raw_html,
            count=1,
            flags=re.I,
        )
    if og_title:
        esc_og_t = html_lib.escape(og_title)
        raw_html = re.sub(r'<meta\s+property="og:title"\s+content="[^"]*"\s*/?>', f'<meta property="og:title" content="{esc_og_t}">', raw_html, count=1, flags=re.I)
        raw_html = re.sub(r'<meta\s+name="twitter:title"\s+content="[^"]*"\s*/?>', f'<meta name="twitter:title" content="{esc_og_t}">', raw_html, count=1, flags=re.I)
    if og_desc:
        esc_og_d = html_lib.escape(og_desc)
        raw_html = re.sub(r'<meta\s+property="og:description"\s+content="[^"]*"\s*/?>', f'<meta property="og:description" content="{esc_og_d}">', raw_html, count=1, flags=re.I)
        raw_html = re.sub(r'<meta\s+name="twitter:description"\s+content="[^"]*"\s*/?>', f'<meta name="twitter:description" content="{esc_og_d}">', raw_html, count=1, flags=re.I)
    if og_img and (og_img.startswith("/") or og_img.startswith("https://") or og_img.startswith("http://")):
        full_og = f"{str(getattr(config, 'WEBSITE_URL', 'https://alopremium.shop') or '').rstrip('/')}{og_img}" if og_img.startswith("/") else og_img
        esc_og_i = html_lib.escape(full_og)
        raw_html = re.sub(r'<meta\s+property="og:image"\s+content="[^"]*"\s*/?>', f'<meta property="og:image" content="{esc_og_i}">', raw_html, count=1, flags=re.I)
        raw_html = re.sub(r'<meta\s+property="og:image:secure_url"\s+content="[^"]*"\s*/?>', f'<meta property="og:image:secure_url" content="{esc_og_i}">', raw_html, count=1, flags=re.I)
        raw_html = re.sub(r'<meta\s+name="twitter:image"\s+content="[^"]*"\s*/?>', f'<meta name="twitter:image" content="{esc_og_i}">', raw_html, count=1, flags=re.I)
    if logo_url and (logo_url.startswith("/") or logo_url.startswith("https://") or logo_url.startswith("http://")):
        esc_logo = html_lib.escape(logo_url)
        raw_html = re.sub(r'<link\s+rel="icon"[^>]*href="[^"]*"[^>]*>', f'<link rel="icon" type="image/png" href="{esc_logo}">', raw_html, count=1, flags=re.I)
        raw_html = re.sub(r'<link\s+rel="shortcut icon"[^>]*href="[^"]*"[^>]*>', f'<link rel="shortcut icon" href="{esc_logo}">', raw_html, count=1, flags=re.I)
        raw_html = re.sub(r'<link\s+rel="apple-touch-icon"[^>]*href="[^"]*"[^>]*>', f'<link rel="apple-touch-icon" href="{esc_logo}">', raw_html, count=1, flags=re.I)

    custom_css = utils.sanitize_custom_css(settings.get("custom_css", ""))
    if custom_css and "</head>" in raw_html:
        raw_html = raw_html.replace("</head>", f'<style id="adminCustomCss">{custom_css}</style>\n</head>', 1)

    custom_html = utils.sanitize_custom_html(settings.get("custom_html", ""))
    if custom_html and "<footer" in raw_html:
        raw_html = raw_html.replace(
            "<footer",
            f'<div id="adminCustomHtmlSection" class="max-w-6xl w-full mx-auto px-4 sm:px-6 pb-4">{custom_html}</div>\n    <footer',
            1,
        )
    return raw_html


def _probe_external_api(service: str) -> dict:
    """Kiểm tra trực tiếp tình trạng và độ trễ của API tích hợp thật."""
    svc = str(service or "").strip().lower()
    t0 = time.perf_counter()
    if svc == "locket":
        try:
            acc = api.get_account_info(force_refresh=True)
            ms = round((time.perf_counter() - t0) * 1000.0, 1)
            data = acc.get("data", {}) if isinstance(acc, dict) else {}
            coin_amt = data.get("coinBalance") if data.get("coinBalance") is not None else data.get("balanceCoin", 0)
            return {
                "service": "locket_api",
                "name": "API CTV Locket / Spotify",
                "ok": True,
                "status_code": 200,
                "latency_ms": ms,
                "detail": f"CTV @{data.get('username', '---')} · Số dư {coin_amt} Coin",
            }
        except Exception as e:
            ms = round((time.perf_counter() - t0) * 1000.0, 1)
            return {
                "service": "locket_api",
                "name": "API CTV Locket / Spotify",
                "ok": False,
                "status_code": getattr(e, "status_code", None),
                "latency_ms": ms,
                "detail": str(e)[:200],
            }

    if svc == "bank":
        from order_service import probe_bank_api_live
        bank_lbl = str(getattr(config, "BANK_NAME", "") or getattr(config, "BANK_ID", "") or "ACB").strip()
        res = probe_bank_api_live(limit=1, include_ip=False)
        ok_probe = bool(res.get("ok"))
        return {
            "service": "thueapibank_api",
            "name": f"ThueAPIBank {bank_lbl} API",
            "ok": ok_probe,
            "status_code": res.get("http_status"),
            "latency_ms": float(res.get("latency_ms") or 0),
            "detail": str(res.get("message") if ok_probe else res.get("error") or f"Lỗi kết nối ThueAPIBank {bank_lbl} API")[:200],
        }

    if svc == "telegram":
        bot_token = str(getattr(config, "BOT_TOKEN", "") or "").strip()
        if not bot_token:
            return {"service": "telegram_api", "name": "Telegram Bot API", "ok": False, "status_code": None, "latency_ms": 0, "detail": "Chưa cấu hình TELEGRAM_BOT_TOKEN"}
        try:
            with httpx.Client(timeout=8.0) as client:
                r = client.get(f"https://api.telegram.org/bot{bot_token}/getMe")
            ms = round((time.perf_counter() - t0) * 1000.0, 1)
            ok = r.status_code == 200 and bool((r.json() or {}).get("ok"))
            adm_sec.record_api_call(service="telegram_api", method="GET", endpoint="/getMe", status_code=r.status_code, latency_ms=ms, ok=ok, error="" if ok else f"HTTP {r.status_code}")
            uname = ((r.json() or {}).get("result") or {}).get("username", "") if r.status_code == 200 else ""
            return {
                "service": "telegram_api",
                "name": "Telegram Bot API",
                "ok": ok,
                "status_code": r.status_code,
                "latency_ms": ms,
                "detail": f"Bot @{uname} đang hoạt động (getMe OK)" if ok else f"HTTP {r.status_code}",
            }
        except Exception as e:
            ms = round((time.perf_counter() - t0) * 1000.0, 1)
            adm_sec.record_api_call(service="telegram_api", method="GET", endpoint="/getMe", status_code=None, latency_ms=ms, ok=False, error=str(e))
            return {"service": "telegram_api", "name": "Telegram Bot API", "ok": False, "status_code": None, "latency_ms": ms, "detail": str(e)[:200]}

    return {"service": svc, "ok": False, "detail": "Unknown service"}


def handle_admin_get(handler, path: str, params: dict) -> bool:
    """Xử lý các GET routes mới của Super Admin Control Center. Trả True nếu đã xử lý."""
    import web_server

    if path == "/api/admin/me":
        actor = handler._authenticate_admin_request(params=params)
        if not actor:
            return True
        handler._send_json(200, {
            "ok": True,
            "user": {k: v for k, v in actor.items() if k not in ("csrf", "jti")},
            "all_modules": list(adm_sec.ALL_MODULES),
        })
        return True

    if path == "/api/admin/admins":
        actor = handler._require_permission("admin_manage", params=params)
        if not actor:
            return True
        handler._send_json(200, {
            "ok": True,
            "admins": adm_sec.list_admin_accounts(),
            "roles": list(adm_sec.VALID_ROLES),
            "all_modules": list(adm_sec.ALL_MODULES),
            "default_role_permissions": adm_sec.DEFAULT_ROLE_PERMISSIONS,
        })
        return True

    if path == "/api/admin/overview_health":
        actor = handler._require_permission("analytics", params=params)
        if not actor:
            return True
        settings = db.get_system_settings()
        db_info = db.get_db_overview()
        bot_rt = adm_sec.get_bot_runtime()
        orders = list(db.get_orders().values())
        users = db.get_users()
        now_ms = time.time() * 1000.0
        # Người dùng hoạt động trong 24h (đăng ký hoặc có đơn 24h qua)
        active_uids_24h = set()
        for o in orders:
            ms = web_server._parse_order_ts_ms(o.get("done_at") or o.get("created_at"))
            if ms and (now_ms - ms) <= 86400 * 1000:
                key = o.get("user_id") or o.get("uid") or o.get("order_id")
                active_uids_24h.add(str(key))
        for uid_s, u in users.items():
            ms = web_server._parse_order_ts_ms(u.get("last_seen") or u.get("joined_at"))
            if ms and (now_ms - ms) <= 86400 * 1000:
                active_uids_24h.add(str(uid_s))

        api_logs = adm_sec.get_api_logs(limit=30)
        recent_audit = adm_sec.get_audit_logs(page=1, limit=12).get("items", [])

        # Trạng thái API từ telemetry gần nhất
        def _svc_status(svc_name: str, default_ok: bool) -> dict:
            for item in api_logs:
                if item.get("service") == svc_name:
                    return {
                        "ok": bool(item.get("ok")),
                        "latency_ms": item.get("latency_ms", 0),
                        "last_checked": item.get("timestamp"),
                        "status_code": item.get("status_code"),
                    }
            return {"ok": default_ok, "latency_ms": None, "last_checked": None, "status_code": None}

        handler._send_json(200, {
            "ok": True,
            "health": {
                "website": {
                    "enabled": bool(settings.get("website_enabled", True)),
                    "maintenance_mode": bool(settings.get("maintenance_mode", False)),
                    "payments_enabled": bool(settings.get("payments_enabled", True)),
                    "auto_delivery_enabled": bool(settings.get("auto_delivery_enabled", True)),
                },
                "bot": {
                    "enabled": bool(settings.get("bot_enabled", True)),
                    "online": bool(web_server.BOT_INSTANCE is not None and bot_rt.get("polling_active")),
                    "username": bot_rt.get("bot_username", "@AloPremiumShop_Bot"),
                    "started_at": bot_rt.get("started_at"),
                    "last_bank_scan_at": bot_rt.get("last_bank_scan_at"),
                    "bank_scan_count": bot_rt.get("bank_scan_count", 0),
                    "messages_handled": bot_rt.get("messages_handled", 0),
                },
                "database": {
                    "connected": db_info.get("connected", False),
                    "engine": db_info.get("engine"),
                    "total_tables": db_info.get("total_tables", 0),
                    "total_kb": db_info.get("total_kb", 0),
                    "invalid_files": db_info.get("invalid_files", 0),
                    "is_persistent_mount": db_info.get("is_persistent_mount", False),
                    "on_render": db_info.get("on_render", False),
                    "storage_mode": db_info.get("storage_mode", "local_filesystem"),
                    "cloud_sync": db_info.get("cloud_sync", {}),
                },
                "apis": {
                    "locket": _svc_status("locket_api", bool(getattr(config, "SECRET_KEY", ""))),
                    "bank": _svc_status("thueapibank_api", bool(getattr(config, "THUEAPIBANK_TOKEN", ""))),
                    "telegram": _svc_status("telegram_api", bool(web_server.BOT_INSTANCE is not None)),
                },
                "active_users_24h": len(active_uids_24h),
                "system_errors_count": adm_sec.get_error_count_recent(),
                "latest_system_error": adm_sec.get_latest_error_summary(),
                "recent_activities": recent_audit,
            },
        })
        return True

    if path == "/api/admin/website_config":
        actor = handler._require_permission("website", params=params)
        if not actor:
            return True
        settings = db.get_system_settings()
        dis_feat = set(settings.get("disabled_features") or [])
        handler._send_json(200, {
            "ok": True,
            "website": {
                "banner": db.get_banner_config(),
                "free_enabled": db.is_free_tier_enabled(),
                "website_enabled": bool(settings.get("website_enabled", True)),
                "maintenance_mode": bool(settings.get("maintenance_mode", False)),
                "maintenance_message": settings.get("maintenance_message", ""),
                "seo_title": settings.get("seo_title", ""),
                "seo_description": settings.get("seo_description", ""),
                "seo_keywords": settings.get("seo_keywords", ""),
                "footer_text": settings.get("footer_text", ""),
                "hero_notice": settings.get("hero_notice", ""),
                "menu_links": settings.get("menu_links", []),
                "disabled_products": settings.get("disabled_products", []),
                "disabled_plans": settings.get("disabled_plans", []),
                "disabled_features": settings.get("disabled_features", []),
                "kb_locket": settings.get("kb_locket", {"label": "KB Locket", "url": "", "qr_url": ""}),
                "zalo_group_section": settings.get("zalo_group_section", {}),
                "default_zalo_group_url": getattr(config, "ZALO_GROUP_URL", ""),
                "custom_css": settings.get("custom_css", ""),
                "custom_html": settings.get("custom_html", ""),
                "brand_logo_url": settings.get("brand_logo_url", ""),
                "og_image_url": settings.get("og_image_url", ""),
                "og_title": settings.get("og_title", ""),
                "og_description": settings.get("og_description", ""),
                "welcome_popup": settings.get("welcome_popup", {"enabled": False, "title": "", "content": "", "start_at": "", "end_at": "", "buttons": []}),
                "customer_tab_frames_enabled": "customer_frames" not in dis_feat,
                "customer_tab_captions_enabled": "customer_captions" not in dis_feat,
                "products_catalog": db.get_all_admin_pricing(),
            },
        })
        return True

    if path == "/api/admin/gift_voucher_config":
        actor = handler._require_permission("codes", params=params)
        if not actor:
            return True
        settings = db.get_system_settings()
        dis_feat = set(settings.get("disabled_features") or [])
        handler._send_json(200, {
            "ok": True,
            "coupons_enabled": "coupon" not in dis_feat,
            "post_purchase_gift": settings.get("post_purchase_gift", {}),
        })
        return True

    if path == "/api/admin/bot/status":
        actor = handler._require_permission("bot_view", params=params)
        if not actor:
            return True
        settings = db.get_system_settings()
        rt = adm_sec.get_bot_runtime()
        orders = list(db.get_orders().values())
        users = db.get_users()
        bot_orders = [o for o in orders if str(o.get("source") or "").lower() not in ("web", "web_chu")]
        bot_done = [o for o in bot_orders if o.get("status") == "done"]
        bot_logs = [
            l for l in adm_sec.get_system_logs(limit=150)
            if any(k in (l.get("logger", "") + " " + l.get("message", "")).lower() for k in ("bot", "telegram", "thueapibank", "bank", "handler", "sync"))
        ][:40]

        commands_catalog = [
            {"cmd": "/start", "scope": "user", "desc": "Menu chính & Mua gói"},
            {"cmd": "/web", "scope": "user", "desc": "Mở Website AloPremium.Shop"},
            {"cmd": "/account", "scope": "user", "desc": "Tài khoản của tôi"},
            {"cmd": "/check", "scope": "user", "desc": "Kiểm tra gói VIP & IP Spotify"},
            {"cmd": "/myorders", "scope": "user", "desc": "Đơn hàng đã mua"},
            {"cmd": "/resetspotify", "scope": "user", "desc": "Reset thiết bị Spotify"},
            {"cmd": "/guide", "scope": "user", "desc": "Hướng dẫn cài đặt iOS"},
            {"cmd": "/fix", "scope": "user", "desc": "Xử lý sự cố DNS"},
            {"cmd": "/admin", "scope": "admin", "desc": "Bảng điều khiển Admin Telegram"},
            {"cmd": "/duyet", "scope": "admin", "desc": "Duyệt đơn thủ công"},
            {"cmd": "/sync", "scope": "admin", "desc": "Đồng bộ đơn hàng từ web chủ"},
            {"cmd": "/noti", "scope": "admin", "desc": "Gửi thông báo toàn hệ thống"},
        ]

        handler._send_json(200, {
            "ok": True,
            "bot": {
                "online": bool(web_server.BOT_INSTANCE is not None and rt.get("polling_active")),
                "bot_enabled": bool(settings.get("bot_enabled", True)),
                "maintenance_mode": bool(settings.get("maintenance_mode", False)),
                "notifications_enabled": bool(settings.get("system_notifications_enabled", True)),
                "username": rt.get("bot_username", "@AloPremiumShop_Bot"),
                "token_masked": adm_sec.mask_secret(getattr(config, "BOT_TOKEN", ""), 5, 4),
                "admin_ids_count": len(getattr(config, "ADMIN_IDS", [])),
                "started_at": rt.get("started_at"),
                "last_bank_scan_at": rt.get("last_bank_scan_at"),
                "bank_scan_count": rt.get("bank_scan_count", 0),
                "bank_last_error": rt.get("bank_last_error", ""),
                "last_sync_at": rt.get("last_sync_at"),
                "sync_error_count": rt.get("sync_error_count", 0),
                "messages_handled": rt.get("messages_handled", 0),
                "commands_blocked_count": rt.get("commands_blocked_count", 0),
                "last_bot_error": rt.get("last_bot_error", ""),
                "last_bot_error_at": rt.get("last_bot_error_at"),
                "bot_check_interval_sec": int(settings.get("bot_check_interval_sec", 2) or 2),
                "bot_auto_replies": settings.get("bot_auto_replies", {}),
                "users_count": len(users),
                "bot_orders_total": len(bot_orders),
                "bot_orders_done": len(bot_done),
                "bot_revenue": sum(int(o.get("price", 0) or 0) for o in bot_done),
                "commands": commands_catalog,
                "logs": bot_logs,
            },
        })
        return True

    if path == "/api/admin/users/detail":
        actor = handler._require_permission("users", params=params)
        if not actor:
            return True
        uid = str(params.get("user_id", [""])[0] or "").strip()
        if not uid:
            handler._send_json(400, {"ok": False, "error": "Thiếu user_id"})
            return True
        users = db.get_users()
        u = users.get(uid) or {}
        banned, b_reason = db.is_banned(uid)
        notes = db.get_all_user_notes().get(uid, {})
        all_orders = list(db.get_orders().values())
        user_orders = [
            o for o in all_orders
            if str(o.get("user_id", "")) == uid or str(o.get("uid", "")).lower() == uid.lower()
        ]
        user_orders.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
        total_spent = sum(int(o.get("price", 0) or 0) for o in user_orders if o.get("status") == "done")
        handler._send_json(200, {
            "ok": True,
            "user": {
                "user_id": uid,
                "username": u.get("username", "") or "Ẩn danh",
                "first_name": u.get("first_name", "") or "",
                "last_name": u.get("last_name", "") or "",
                "lang": u.get("lang", "vi"),
                "joined_at": u.get("joined_at", ""),
                "is_banned": banned,
                "ban_reason": b_reason,
                "total_spent": total_spent,
                "orders_count": len(user_orders),
                "note": notes.get("note", ""),
                "support_status": notes.get("support_status", "normal"),
                "note_updated_at": notes.get("updated_at", ""),
            },
            "orders": user_orders[:100],
        })
        return True

    if path == "/api/admin/bank/transactions":
        actor = handler._require_permission("orders_refund", params=params)
        if not actor:
            return True
        try:
            do_scan = str(params.get("scan", ["0"])[0] or "0").strip() == "1"
            if do_scan:
                import asyncio
                import sys
                ws_mod = sys.modules.get("web_server")
                bot_inst = getattr(ws_mod, "BOT_INSTANCE", None) if ws_mod else None
                bot_loop = getattr(ws_mod, "BOT_LOOP", None) if ws_mod else None
                if bot_loop and bot_loop.is_running():
                    asyncio.run_coroutine_threadsafe(
                        order_service.check_bank_payments(bot=bot_inst, force_refresh=True),
                        bot_loop,
                    ).result(timeout=35)
                else:
                    asyncio.run(order_service.check_bank_payments(bot=bot_inst, force_refresh=True))
            txs = order_service.get_bank_reconciliation_list()
            health = order_service.get_bank_health_status()
            unmatched = [t for t in txs if not t.get("reconciled") and float(t.get("amount_in") or 0) > 0]
            handler._send_json(200, {
                "ok": True,
                "scanned": do_scan,
                "bank_name": str(getattr(config, "BANK_NAME", "") or getattr(config, "BANK_ID", "") or "ACB").strip(),
                "live_ok": health.get("live_ok") is not False,
                "live_error": health.get("last_error", ""),
                "endpoint": health.get("endpoint", ""),
                "transactions": txs,
                "total": len(txs),
                "unmatched_count": len(unmatched),
            })
        except Exception as e:
            bank_lbl = str(getattr(config, "BANK_NAME", "") or getattr(config, "BANK_ID", "") or "ACB").strip()
            handler._send_json(500, {"ok": False, "error": f"Không thể tải giao dịch {bank_lbl}: {e}"})
        return True

    if path == "/api/admin/integrations":
        actor = handler._require_permission("api_ops", params=params)
        if not actor:
            return True
        settings = db.get_system_settings()
        svc_filter = str(params.get("service", [""])[0] or "").strip()
        logs = adm_sec.get_api_logs(service=svc_filter, limit=80)
        bank_lbl = str(getattr(config, "BANK_NAME", "") or getattr(config, "BANK_ID", "") or "ACB").strip()
        raw_bank_url = str(getattr(config, "THUEAPIBANK_API_URL", "https://thueapibank.vn/historyapiacb") or "https://thueapibank.vn/historyapiacb").strip().rstrip("/")
        raw_bank_tok = str(getattr(config, "THUEAPIBANK_TOKEN", "") or "").strip()
        if raw_bank_tok and raw_bank_url.endswith(f"/{raw_bank_tok}"):
            raw_bank_url = raw_bank_url[: -len(raw_bank_tok) - 1].rstrip("/")
        handler._send_json(200, {
            "ok": True,
            "integrations": [
                {
                    "id": "locket",
                    "name": "API CTV Locket & Spotify",
                    "base_url": getattr(config, "API_BASE_URL", "https://locket.2707226.xyz"),
                    "key_masked": adm_sec.mask_secret(getattr(config, "SECRET_KEY", ""), 4, 4),
                    "configured": bool(getattr(config, "SECRET_KEY", "")),
                },
                {
                    "id": "bank",
                    "name": f"ThueAPIBank.vn ({bank_lbl} AutoBank)",
                    "base_url": raw_bank_url,
                    "key_masked": adm_sec.mask_secret(raw_bank_tok, 4, 4),
                    "configured": bool(raw_bank_tok),
                    "webhook_path": f"Auto Polling {bank_lbl} · {raw_bank_url}",
                },
                {
                    "id": "telegram",
                    "name": "Telegram Bot API",
                    "base_url": "https://api.telegram.org",
                    "key_masked": adm_sec.mask_secret(getattr(config, "BOT_TOKEN", ""), 5, 4),
                    "configured": bool(getattr(config, "BOT_TOKEN", "")),
                },
            ],
            "config": {
                "api_timeout_seconds": int(settings.get("api_timeout_seconds", 12) or 12),
                "api_retry_count": int(settings.get("api_retry_count", 1) or 0),
                "rate_limit_get_per_min": int(settings.get("rate_limit_get_per_min", 60) or 60),
                "rate_limit_post_per_min": int(settings.get("rate_limit_post_per_min", 40) or 40),
            },
            "recent_calls": logs,
        })
        return True

    if path == "/api/admin/db/overview":
        actor = handler._require_permission("db_manage", params=params)
        if not actor:
            return True
        handler._send_json(200, {"ok": True, "db": db.get_db_overview()})
        return True

    if path == "/api/admin/db/backup_download":
        actor = handler._require_permission("admin_manage", params=params)
        if not actor:
            return True
        fn = str(params.get("filename", [""])[0] or "").strip()
        fpath = db.resolve_safe_backup_path(fn)
        if not fpath:
            handler._send_json(404, {"ok": False, "error": "Không tìm thấy file backup hợp lệ."})
            return True
        with open(fpath, "rb") as f:
            raw = f.read()
        adm_sec.record_audit_log(
            actor=actor["username"], role=actor["role"], action="db_backup_download",
            module="db_manage", target=os.path.basename(fpath), result="ok", ip=handler._get_client_ip(),
        )
        handler.send_response(200)
        handler.send_header("Content-Type", "application/zip")
        handler.send_header("Content-Disposition", f'attachment; filename="{os.path.basename(fpath)}"')
        handler.send_header("Content-Length", str(len(raw)))
        handler.send_header("Cache-Control", "no-store")
        handler._send_cors_headers()
        handler.end_headers()
        handler.wfile.write(raw)
        return True

    if path == "/api/admin/settings":
        actor = handler._require_permission("system_settings", params=params)
        if not actor:
            return True
        cfg = db.get_system_settings()
        handler._send_json(200, {"ok": True, "settings": cfg, "role": actor["role"]})
        return True

    if path == "/api/admin/showcase":
        actor = handler._require_permission("website", params=params)
        if not actor:
            return True
        handler._send_json(200, {
            "ok": True,
            "items": db.get_locket_showcase(include_inactive=True),
        })
        return True

    if path == "/api/admin/logs":
        actor = handler._require_permission("logs_view", params=params)
        if not actor:
            return True
        log_type = str(params.get("type", ["audit"])[0] or "audit").strip().lower()
        q = str(params.get("q", [""])[0] or "").strip()
        if log_type == "system":
            lvl = str(params.get("level", [""])[0] or "").strip()
            items = adm_sec.get_system_logs(level=lvl, q=q, limit=150)
            handler._send_json(200, {"ok": True, "type": "system", "items": items, "total": len(items)})
            return True
        if log_type == "api":
            svc = str(params.get("service", [""])[0] or "").strip()
            items = adm_sec.get_api_logs(service=svc, limit=120)
            if q:
                ql = q.lower()
                items = [i for i in items if ql in json.dumps(i, ensure_ascii=False).lower()]
            handler._send_json(200, {"ok": True, "type": "api", "items": items, "total": len(items)})
            return True
        page = int(params.get("page", ["1"])[0] or 1)
        limit = int(params.get("limit", ["40"])[0] or 40)
        act_filter = str(params.get("action", [""])[0] or "").strip()
        actor_filter = str(params.get("actor", [""])[0] or "").strip()
        res = adm_sec.get_audit_logs(page=page, limit=limit, q=q, actor=actor_filter, action=act_filter)
        handler._send_json(200, {"ok": True, "type": "audit", **res})
        return True

    return False


def handle_admin_post(handler, path: str, params: dict, body: dict) -> bool:
    """Xử lý các POST routes mới của Super Admin Control Center. Trả True nếu đã xử lý."""
    import web_server

    if path == "/api/admin/logout":
        actor = handler._require_permission("", params=params, body=body, require_csrf=True)
        if not actor:
            return True
        auth = handler.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            adm_sec.revoke_session_token(auth[7:].strip())
        adm_sec.record_audit_log(
            actor=actor["username"], role=actor["role"], action="admin_logout",
            module="auth", result="ok", ip=handler._get_client_ip(),
        )
        handler._send_json(200, {"ok": True})
        return True

    if path == "/api/admin/admins/save":
        actor = handler._require_permission("admin_manage", params=params, body=body, require_csrf=True)
        if not actor:
            return True
        ok, msg, saved = adm_sec.save_admin_account(
            actor=actor,
            username=body.get("username", ""),
            display_name=body.get("display_name", ""),
            role=body.get("role", adm_sec.ROLE_STAFF),
            permissions=body.get("permissions") if isinstance(body.get("permissions"), list) else None,
            password=body.get("password", ""),
            is_active=body.get("is_active", True),
        )
        adm_sec.record_audit_log(
            actor=actor["username"], role=actor["role"], action="admin_account_save",
            module="admin_manage", target=str(body.get("username", "")),
            details={"role": body.get("role"), "is_active": body.get("is_active"), "permissions": body.get("permissions")},
            result="ok" if ok else "error", ip=handler._get_client_ip(),
        )
        handler._send_json(200 if ok else 400, {"ok": ok, "message": msg, "error": "" if ok else msg, "account": saved})
        return True

    if path == "/api/admin/admins/delete":
        actor = handler._require_permission("admin_manage", params=params, body=body, require_csrf=True)
        if not actor:
            return True
        ok, msg = adm_sec.delete_admin_account(actor=actor, username=body.get("username", ""))
        adm_sec.record_audit_log(
            actor=actor["username"], role=actor["role"], action="admin_account_delete",
            module="admin_manage", target=str(body.get("username", "")),
            result="ok" if ok else "error", ip=handler._get_client_ip(),
        )
        handler._send_json(200 if ok else 400, {"ok": ok, "message": msg, "error": "" if ok else msg})
        return True

    if path == "/api/admin/website_config":
        actor = handler._require_permission("website", params=params, body=body, require_csrf=True)
        if not actor:
            return True
        allowed_keys = (
            "free_enabled", "website_enabled", "maintenance_mode", "maintenance_message",
            "seo_title", "seo_description", "seo_keywords", "footer_text",
            "hero_notice", "menu_links", "disabled_products", "disabled_plans", "disabled_features",
            "kb_locket", "zalo_group_section", "custom_css", "custom_html", "brand_logo_url",
            "og_image_url", "og_title", "og_description", "welcome_popup",
        )
        # Chỉ SUPER_ADMIN được thay đổi website_enabled hoặc maintenance_mode
        updates = {}
        for k in allowed_keys:
            if k in body:
                if k in ("website_enabled", "maintenance_mode") and actor["role"] != adm_sec.ROLE_SUPER_ADMIN:
                    handler._send_json(403, {"ok": False, "error": "Chỉ SUPER_ADMIN mới có quyền bật/tắt Website hoặc Bảo trì."})
                    return True
                updates[k] = body[k]
        cur_df = set(
            updates["disabled_features"]
            if ("disabled_features" in updates and isinstance(updates["disabled_features"], list))
            else (db.get_system_settings().get("disabled_features") or [])
        )
        if "disabled_features" in updates and isinstance(updates["disabled_features"], list) and "free_enabled" not in updates:
            updates["free_enabled"] = "free_tier" not in updates["disabled_features"]
        elif "free_enabled" in updates:
            if updates["free_enabled"]:
                cur_df.discard("free_tier")
            else:
                cur_df.add("free_tier")
        if "customer_tab_frames_enabled" in body:
            if bool(body["customer_tab_frames_enabled"]):
                cur_df.discard("customer_frames")
            else:
                cur_df.add("customer_frames")
        if "customer_tab_captions_enabled" in body:
            if bool(body["customer_tab_captions_enabled"]):
                cur_df.discard("customer_captions")
            else:
                cur_df.add("customer_captions")
        if any(k in body for k in ("disabled_features", "free_enabled", "customer_tab_frames_enabled", "customer_tab_captions_enabled")):
            updates["disabled_features"] = sorted(cur_df)

        saved_cfg = db.update_system_settings(updates)
        if isinstance(body.get("banner"), dict):
            b = body["banner"]
            db.update_banner_config(b.get("tag", "🔥 HOT ƯU ĐÃI"), b.get("text", ""), b.get("enabled", True))
        adm_sec.record_audit_log(
            actor=actor["username"], role=actor["role"], action="website_config_update",
            module="website", target="website_config", details={"keys": sorted(updates.keys())}, result="ok", ip=handler._get_client_ip(),
        )
        handler._send_json(200, {"ok": True, "message": "Đã lưu cấu hình Website!", "settings": saved_cfg})
        return True

    if path == "/api/admin/gift_voucher_config":
        actor = handler._require_permission("codes", params=params, body=body, require_csrf=True)
        if not actor:
            return True
        updates = {}
        if "post_purchase_gift" in body and isinstance(body["post_purchase_gift"], dict):
            updates["post_purchase_gift"] = body["post_purchase_gift"]
        if "coupons_enabled" in body:
            cur_df = set(db.get_system_settings().get("disabled_features") or [])
            if bool(body["coupons_enabled"]):
                cur_df.discard("coupon")
            else:
                cur_df.add("coupon")
            updates["disabled_features"] = sorted(cur_df)
        saved_cfg = db.update_system_settings(updates)
        adm_sec.record_audit_log(
            actor=actor["username"], role=actor["role"], action="gift_voucher_config_update",
            module="codes", target="post_purchase_gift", details={"enabled": (saved_cfg.get("post_purchase_gift") or {}).get("enabled")}, result="ok", ip=handler._get_client_ip(),
        )
        handler._send_json(200, {
            "ok": True,
            "message": "Đã lưu cấu hình Mã giảm giá & Quà sau mua!",
            "coupons_enabled": "coupon" not in (saved_cfg.get("disabled_features") or []),
            "post_purchase_gift": saved_cfg.get("post_purchase_gift", {}),
        })
        return True

    if path == "/api/admin/bot/control":
        actor = handler._require_permission("bot_control", params=params, body=body, require_csrf=True)
        if not actor:
            return True
        action = str(body.get("action") or "").strip().lower()
        res_msg = ""
        extra = {}
        if action in ("enable", "disable"):
            new_state = (action == "enable")
            db.update_system_settings({"bot_enabled": new_state})
            res_msg = "Đã BẬT Bot Telegram hoạt động bình thường!" if new_state else "Đã TẠM DỪNG xử lý người dùng trên Bot Telegram (an toàn)!"
        elif action == "set_config":
            upd = {}
            if "bot_enabled" in body:
                upd["bot_enabled"] = bool(body["bot_enabled"])
            if "system_notifications_enabled" in body:
                upd["system_notifications_enabled"] = bool(body["system_notifications_enabled"])
            if "bot_check_interval_sec" in body:
                upd["bot_check_interval_sec"] = body["bot_check_interval_sec"]
            if "bot_auto_replies" in body:
                upd["bot_auto_replies"] = body["bot_auto_replies"]
            db.update_system_settings(upd)
            res_msg = "Đã cập nhật cấu hình Bot & phản hồi tự động!"
        elif action == "ping_telegram":
            probe = _probe_external_api("telegram")
            extra["probe"] = probe
            res_msg = probe.get("detail") or "Đã kiểm tra kết nối Telegram"
        else:
            handler._send_json(400, {"ok": False, "error": "Hành động bot không hợp lệ."})
            return True

        adm_sec.record_audit_log(
            actor=actor["username"], role=actor["role"], action=f"bot_{action}",
            module="bot_control", target="telegram_bot", details=body, result="ok", ip=handler._get_client_ip(),
        )
        handler._send_json(200, {"ok": True, "message": res_msg, **extra})
        return True

    if path == "/api/admin/users/note":
        actor = handler._require_permission("users", params=params, body=body, require_csrf=True)
        if not actor:
            return True
        uid = str(body.get("user_id") or "").strip()
        if not uid:
            handler._send_json(400, {"ok": False, "error": "Thiếu user_id"})
            return True
        rec = db.set_user_note(uid, body.get("note", ""), body.get("support_status", "normal"))
        adm_sec.record_audit_log(
            actor=actor["username"], role=actor["role"], action="user_support_note",
            module="users", target=uid, details={"support_status": rec.get("support_status")},
            result="ok", ip=handler._get_client_ip(),
        )
        handler._send_json(200, {"ok": True, "message": "Đã lưu ghi chú hỗ trợ khách hàng!", "note": rec})
        return True

    if path == "/api/admin/orders/mark_refund":
        actor = handler._require_permission("orders_refund", params=params, body=body, require_csrf=True)
        if not actor:
            return True
        raw_oid = str(body.get("order_id") or "").strip()
        oid = raw_oid if db.get_order(raw_oid) else utils.extract_order_id(raw_oid)
        reason = str(body.get("reason") or "").strip()
        confirmed = bool(body.get("confirmed", False))
        if not oid or not reason or not confirmed:
            handler._send_json(400, {"ok": False, "error": "Cần nhập đủ mã đơn, lý do và tích xác nhận hoàn tiền."})
            return True
        order = db.get_order(oid)
        if not order:
            handler._send_json(404, {"ok": False, "error": "Không tìm thấy đơn hàng."})
            return True
        # Không chỉnh sửa price hay xóa lịch sử tài chính gốc; chỉ gắn trạng thái đối soát hoàn tiền
        db.update_order(
            oid,
            refund_status="refunded_noted",
            refund_reason=reason[:300],
            refund_by=actor["username"],
            refund_at=datetime.now().isoformat(),
        )
        memo_code = utils.format_bank_memo(oid) or f"ORDER{oid}"
        adm_sec.record_audit_log(
            actor=actor["username"], role=actor["role"], action="order_mark_refund",
            module="orders_refund", target=memo_code,
            details={"reason": reason, "original_price": order.get("price", 0), "original_status": order.get("status")},
            result="ok", ip=handler._get_client_ip(),
        )
        handler._send_json(200, {"ok": True, "message": f"Đã ghi nhận hoàn tiền & lưu audit log cho {memo_code} (giữ nguyên sổ gốc)."})
        return True

    if path == "/api/admin/integrations/test":
        actor = handler._require_permission("api_ops", params=params, body=body, require_csrf=True)
        if not actor:
            return True
        svc = str(body.get("service") or "locket").strip().lower()
        probe = _probe_external_api(svc)
        adm_sec.record_audit_log(
            actor=actor["username"], role=actor["role"], action="integration_probe",
            module="api_ops", target=svc, details=probe,
            result="ok" if probe.get("ok") else "error", ip=handler._get_client_ip(),
        )
        handler._send_json(200, {"ok": True, "probe": probe})
        return True

    if path == "/api/admin/integrations/config":
        actor = handler._require_permission("api_config", params=params, body=body, require_csrf=True)
        if not actor:
            return True
        updates = {}
        for k in ("api_timeout_seconds", "api_retry_count", "rate_limit_get_per_min", "rate_limit_post_per_min"):
            if k in body:
                updates[k] = body[k]
        cfg = db.update_system_settings(updates)
        adm_sec.record_audit_log(
            actor=actor["username"], role=actor["role"], action="integration_config_update",
            module="api_config", target="api_settings", details=updates, result="ok", ip=handler._get_client_ip(),
        )
        handler._send_json(200, {"ok": True, "message": "Đã cập nhật cấu hình Timeout / Retry / Rate Limit!", "settings": cfg})
        return True

    if path == "/api/admin/db/backup":
        actor = handler._require_permission("db_manage", params=params, body=body, require_csrf=True)
        if not actor:
            return True
        label = str(body.get("label") or "manual").strip()
        bk = db.create_db_backup(actor=actor["username"], label=label)
        adm_sec.record_audit_log(
            actor=actor["username"], role=actor["role"], action="db_backup_create",
            module="db_manage", target=bk.get("filename", ""), details=bk, result="ok", ip=handler._get_client_ip(),
        )
        handler._send_json(200, {"ok": True, "message": f"Đã tạo bản sao lưu {bk['filename']}!", "backup": bk})
        return True

    if path == "/api/admin/db/restore":
        # Thao tác nguy hiểm: Chỉ SUPER_ADMIN + xác nhận 2 bước (từ khóa RESTORE + xác thực lại mật khẩu/PIN)
        actor = handler._require_permission("admin_manage", params=params, body=body, require_csrf=True)
        if not actor:
            return True
        filename = str(body.get("filename") or "").strip()
        confirm_phrase = str(body.get("confirm_phrase") or "").strip().upper()
        reauth_secret = str(body.get("reauth_secret") or "").strip()
        if confirm_phrase != "RESTORE":
            handler._send_json(400, {"ok": False, "error": "Vui lòng nhập chính xác từ khóa xác nhận: RESTORE"})
            return True
        ok_auth, _, err_auth = adm_sec.authenticate_admin(
            username=actor["username"], password=reauth_secret, pin=reauth_secret, ip=handler._get_client_ip()
        )
        if not ok_auth:
            adm_sec.record_audit_log(
                actor=actor["username"], role=actor["role"], action="db_restore_denied",
                module="db_manage", target=filename, details={"reason": "reauth_failed"},
                result="denied", ip=handler._get_client_ip(),
            )
            handler._send_json(403, {"ok": False, "error": f"Xác thực lại mật khẩu/PIN Super Admin thất bại: {err_auth}"})
            return True

        ok_r, msg_r, meta_r = db.restore_db_backup(filename, actor=actor["username"])
        adm_sec.record_audit_log(
            actor=actor["username"], role=actor["role"], action="db_restore",
            module="db_manage", target=filename, details=meta_r,
            result="ok" if ok_r else "error", ip=handler._get_client_ip(),
        )
        handler._send_json(200 if ok_r else 400, {"ok": ok_r, "message": msg_r, "error": "" if ok_r else msg_r, "meta": meta_r})
        return True

    if path in ("/api/admin/showcase/upload_image", "/api/admin/website/upload_image"):
        actor = handler._require_permission("website", params=params, body=body, require_csrf=True)
        if not actor:
            return True
        img_b64 = str(body.get("image_b64") or "").strip()
        prefix = "webasset" if path.endswith("/website/upload_image") else "showcase"
        if not img_b64:
            handler._send_json(400, {"ok": False, "error": "Vui lòng chọn file ảnh hợp lệ!"})
            return True
        try:
            import base64
            import uuid
            if "," in img_b64:
                img_b64 = img_b64.split(",", 1)[1]
            raw_img = base64.b64decode(img_b64)
            if len(raw_img) > 6 * 1024 * 1024:
                handler._send_json(413, {"ok": False, "error": "Ảnh mẫu tối đa 6MB!"})
                return True
            if raw_img.startswith(b"\x89PNG\r\n\x1a\n"):
                ext = "png"
            elif raw_img.startswith(b"\xff\xd8\xff"):
                ext = "jpg"
            elif raw_img[:4] == b"RIFF" and raw_img[8:12] == b"WEBP":
                ext = "webp"
            elif raw_img[:6] in (b"GIF87a", b"GIF89a"):
                ext = "gif"
            else:
                handler._send_json(400, {"ok": False, "error": "Chỉ hỗ trợ ảnh định dạng PNG, JPG, WEBP hoặc GIF!"})
                return True

            fname = f"{prefix}_{uuid.uuid4().hex[:12]}.{ext}"
            db.save_showcase_media_bytes(fname, raw_img)

            public_rel = f"/api/showcase_media/{fname}"
            adm_sec.record_audit_log(
                actor=actor["username"], role=actor["role"], action=f"{prefix}_upload_image",
                module="website", target=fname, details={"bytes": len(raw_img)}, result="ok",
                ip=handler._get_client_ip(),
            )
            handler._send_json(200, {"ok": True, "url": public_rel, "filename": fname})
        except Exception as e_img:
            handler._send_json(400, {"ok": False, "error": f"Lỗi xử lý ảnh mẫu: {e_img}"})
        return True

    if path == "/api/admin/website/generate_qr":
        actor = handler._require_permission("website", params=params, body=body, require_csrf=True)
        if not actor:
            return True
        target_url = str(body.get("url") or "").strip()[:400]
        if not target_url or not (target_url.startswith("https://") or target_url.startswith("http://")):
            handler._send_json(400, {"ok": False, "error": "Vui lòng nhập Link http(s) hợp lệ để tạo mã QR!"})
            return True
        try:
            import uuid
            qr_buf = utils.generate_qr_code(target_url)
            fname = f"kbqr_{uuid.uuid4().hex[:10]}.png"
            db.save_showcase_media_bytes(fname, qr_buf.getvalue())
            public_rel = f"/api/showcase_media/{fname}"
            handler._send_json(200, {"ok": True, "url": public_rel, "filename": fname, "message": "Đã tạo mã QR từ Link thành công!"})
        except Exception as e_qr:
            handler._send_json(500, {"ok": False, "error": f"Không thể tạo ảnh QR: {e_qr}"})
        return True

    if path == "/api/admin/showcase/save":
        actor = handler._require_permission("website", params=params, body=body, require_csrf=True)
        if not actor:
            return True
        title = str(body.get("title") or "").strip()
        image_url = str(body.get("image_url") or "").strip()
        if not title:
            handler._send_json(400, {"ok": False, "error": "Vui lòng nhập tên tính năng!"})
            return True
        if not image_url or not (
            image_url.startswith("/api/showcase_media/")
            or image_url.startswith("https://")
            or image_url.startswith("http://")
        ):
            handler._send_json(400, {"ok": False, "error": "Vui lòng tải ảnh mẫu lên hoặc nhập link ảnh http(s) hợp lệ!"})
            return True
        saved = db.save_locket_showcase_item(body, actor=actor["username"])
        adm_sec.record_audit_log(
            actor=actor["username"], role=actor["role"], action="showcase_save",
            module="website", target=saved.get("id", ""), details={"title": title, "active": saved.get("active")},
            result="ok", ip=handler._get_client_ip(),
        )
        handler._send_json(200, {"ok": True, "message": f"Đã lưu mẫu tính năng [{title}]!", "item": saved})
        return True

    if path == "/api/admin/showcase/delete":
        actor = handler._require_permission("website", params=params, body=body, require_csrf=True)
        if not actor:
            return True
        item_id = str(body.get("id") or "").strip()
        ok_del, removed = db.delete_locket_showcase_item(item_id)
        if not ok_del:
            handler._send_json(404, {"ok": False, "error": "Không tìm thấy mẫu tính năng cần xóa."})
            return True
        adm_sec.record_audit_log(
            actor=actor["username"], role=actor["role"], action="showcase_delete",
            module="website", target=item_id, details={"title": (removed or {}).get("title", "")},
            result="ok", ip=handler._get_client_ip(),
        )
        handler._send_json(200, {"ok": True, "message": "Đã xóa mẫu tính năng khỏi kho!"})
        return True

    if path == "/api/admin/logs/clear_system_errors":
        actor = handler._require_permission("logs_view", params=params, body=body, require_csrf=True)
        if not actor:
            return True
        adm_sec.clear_system_errors()
        adm_sec.record_audit_log(
            actor=actor["username"], role=actor["role"], action="clear_system_errors",
            module="logs_view", target="system_errors", result="ok", ip=handler._get_client_ip(),
        )
        handler._send_json(200, {"ok": True, "message": "Đã đặt lại bộ đếm cảnh báo lỗi hệ thống."})
        return True

    if path == "/api/admin/settings":
        actor = handler._require_permission("system_settings", params=params, body=body, require_csrf=True)
        if not actor:
            return True
        saved = db.update_system_settings(body)
        # Áp dụng Debug logging ngay lập tức nếu được bật/tắt
        try:
            import logging
            logging.getLogger().setLevel(logging.DEBUG if saved.get("debug_mode") else logging.INFO)
        except Exception:
            pass
        adm_sec.record_audit_log(
            actor=actor["username"], role=actor["role"], action="system_settings_update",
            module="system_settings", target="settings.json", details=body, result="ok", ip=handler._get_client_ip(),
        )
        handler._send_json(200, {"ok": True, "message": "Đã lưu & áp dụng System Settings!", "settings": saved})
        return True

    return False
