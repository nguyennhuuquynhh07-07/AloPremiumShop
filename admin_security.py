"""
admin_security.py – Hệ thống RBAC, Session Token, CSRF, Audit Logs & Monitoring
Cho phép Super Admin quản trị toàn quyền, phân quyền ADMIN/STAFF, che secret và ghi nhật ký bất biến.
"""

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import tempfile
import threading
import time
from collections import deque
from datetime import datetime

import config
import pg_sync

_SEC_LOCK = threading.RLock()

DATA_DIR = getattr(config, "DATA_DIR", os.path.join(os.path.dirname(__file__), "data"))
DB_ADMIN_ACCOUNTS = os.path.join(DATA_DIR, "admin_accounts.json")
DB_AUDIT_LOGS = os.path.join(DATA_DIR, "audit_logs.json")
DB_REVOKED_TOKENS = os.path.join(DATA_DIR, "revoked_tokens.json")


def security_lock() -> threading.RLock:
    return _SEC_LOCK


def sync_env_super_admin() -> dict:
    return get_admin_accounts_raw()

ROLE_SUPER_ADMIN = "SUPER_ADMIN"
ROLE_ADMIN = "ADMIN"
ROLE_STAFF = "STAFF"
VALID_ROLES = (ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_STAFF)

ALL_MODULES = (
    "analytics",        # Xem tổng quan, biểu đồ, trạng thái hệ thống
    "orders",           # Xem & duyệt/hủy/sửa UID đơn hàng
    "orders_refund",    # Đánh dấu hoàn tiền / đối soát TPBank
    "users",            # Xem CRM, lịch sử user, ghi chú CSKH
    "users_ban",        # Khóa / mở khóa tài khoản user
    "website",          # Banner, SEO, nội dung web, bật/tắt sản phẩm/gói/tính năng
    "prices",           # Chỉnh sửa bảng giá Web & Bot
    "codes",            # Tạo / xóa mã giảm giá
    "api_ops",          # Check UID, kích hoạt tay, reset Spotify, đồng bộ upstream
    "api_config",       # Cấu hình timeout, retry, rate limit, test kết nối API
    "bot_view",         # Xem trạng thái, log, thống kê bot Telegram
    "bot_control",      # Bật/tắt bot, chỉnh auto-reply, gửi broadcast Telegram
    "db_manage",        # Xem thống kê DB, tạo backup (Restore chỉ SUPER_ADMIN)
    "logs_view",        # Xem Audit Logs & System/Error Logs
    "system_settings",  # Công tắc vận hành hệ thống (Website, Bảo trì, Thanh toán...)
    "admin_manage",     # Quản lý tài khoản Admin & phân quyền (chỉ SUPER_ADMIN)
)

DEFAULT_ROLE_PERMISSIONS = {
    ROLE_SUPER_ADMIN: list(ALL_MODULES),
    ROLE_ADMIN: [
        "analytics",
        "orders",
        "orders_refund",
        "users",
        "users_ban",
        "website",
        "prices",
        "codes",
        "api_ops",
        "bot_view",
        "logs_view",
    ],
    ROLE_STAFF: [
        "analytics",
        "orders",
        "users",
    ],
}

_REVOKED_TOKENS: dict[str, float] = {}
_REVOKED_CACHE_KEY: tuple[str, float] | None = None
_SESSION_TTL_SECONDS = 8 * 3600

# Ring-buffer log hệ thống và API telemetry
_SYSTEM_LOGS: deque[dict] = deque(maxlen=400)
_API_LOGS: deque[dict] = deque(maxlen=250)
_BOT_RUNTIME: dict = {
    "started_at": None,
    "bot_username": "@AloPremiumShop_Bot",
    "polling_active": False,
    "last_bank_scan_at": None,
    "bank_scan_count": 0,
    "bank_last_error": "",
    "last_sync_at": None,
    "sync_error_count": 0,
    "messages_handled": 0,
    "commands_blocked_count": 0,
    "last_bot_error": "",
    "last_bot_error_at": None,
}


# ── Tiện ích File JSON an toàn ────────────────────────────────────────────────

def _ensure_dir(path: str):
    os.makedirs(os.path.dirname(path), exist_ok=True)


def _load_json(path: str, default):
    with _SEC_LOCK:
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return default


def _save_json(path: str, data):
    _ensure_dir(path)
    with _SEC_LOCK:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=os.path.dirname(path), delete=False
        ) as f:
            tmp_path = f.name
            try:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.close()
                os.replace(tmp_path, path)
                pg_sync.enqueue_json_sync(path, data, data_dir=DATA_DIR)
            finally:
                if not f.closed:
                    f.close()
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)


# ── Che thông tin nhạy cảm (Secret Masking) ───────────────────────────────────

_SENSITIVE_KEY_TOKENS = (
    "token", "secret", "password", "pass", "pin", "apikey", "api_key",
    "authorization", "cookie", "session_token", "csrf", "private_key",
)


def mask_secret(val: str, visible_start: int = 4, visible_end: int = 4) -> str:
    s = str(val or "").strip()
    if not s:
        return ""
    if len(s) <= visible_start + visible_end + 2:
        return "*" * max(len(s), 4)
    return f"{s[:visible_start]}...{s[-visible_end:]}"


def sanitize_for_log(obj, depth: int = 0):
    if depth > 5:
        return "..."
    if isinstance(obj, dict):
        cleaned = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(tok in kl for tok in _SENSITIVE_KEY_TOKENS):
                cleaned[k] = "***" if v else ""
            else:
                cleaned[k] = sanitize_for_log(v, depth + 1)
        return cleaned
    if isinstance(obj, list):
        return [sanitize_for_log(i, depth + 1) for i in obj[:50]]
    if isinstance(obj, str):
        if len(obj) > 500:
            return obj[:500] + "..."
        return obj
    return obj


# ── Băm mật khẩu & Quản lý tài khoản Admin ────────────────────────────────────

def hash_password(password: str) -> str:
    pwd = str(password or "")
    salt = secrets.token_bytes(16)
    if hasattr(hashlib, "scrypt"):
        dk = hashlib.scrypt(pwd.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
        return "scrypt$" + base64.b64encode(salt).decode("ascii") + "$" + base64.b64encode(dk).decode("ascii")
    dk = hashlib.pbkdf2_hmac("sha256", pwd.encode("utf-8"), salt, 120000)
    return "pbkdf2$" + base64.b64encode(salt).decode("ascii") + "$" + base64.b64encode(dk).decode("ascii")


def verify_password(password: str, stored_hash: str) -> bool:
    if not password or not stored_hash or "$" not in stored_hash:
        return False
    try:
        scheme, salt_b64, dk_b64 = stored_hash.split("$", 2)
        salt = base64.b64decode(salt_b64.encode("ascii"))
        expected = base64.b64decode(dk_b64.encode("ascii"))
        if scheme == "scrypt" and hasattr(hashlib, "scrypt"):
            got = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=len(expected))
        elif scheme == "pbkdf2":
            got = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120000)
        else:
            return False
        return hmac.compare_digest(got, expected)
    except Exception:
        return False


def _default_super_admin_record() -> dict:
    return {
        "username": "superadmin",
        "display_name": "Super Admin Master",
        "role": ROLE_SUPER_ADMIN,
        "permissions": list(ALL_MODULES),
        "is_active": True,
        "password_hash": "",  # Hỗ trợ xác thực bằng ADMIN_PIN từ .env hoặc mật khẩu riêng
        "created_at": datetime.now().isoformat(),
        "updated_at": datetime.now().isoformat(),
        "last_login_at": None,
        "last_login_ip": None,
    }


def _env_super_admin_creds() -> tuple[str, str]:
    uname = str(getattr(config, "SUPER_ADMIN_USERNAME", "") or os.getenv("SUPER_ADMIN_USERNAME", "") or "").strip().lower()
    pwd = str(getattr(config, "SUPER_ADMIN_PASSWORD", "") or os.getenv("SUPER_ADMIN_PASSWORD", "") or "").strip()
    if uname and (len(uname) < 3 or len(uname) > 32 or not all(c.isalnum() or c in "._-" for c in uname)):
        uname = ""
    return uname, pwd


def _sync_env_super_admin_locked(data: dict) -> bool:
    """Đồng bộ tài khoản SUPER_ADMIN cấu hình qua biến môi trường (.env / Render) nếu có."""
    uname, pwd = _env_super_admin_creds()
    if not uname or not pwd:
        return False
    now_iso = datetime.now().isoformat()
    existing = data.get(uname)
    changed = False
    if not isinstance(existing, dict):
        data[uname] = {
            "username": uname,
            "display_name": "Super Admin Master",
            "role": ROLE_SUPER_ADMIN,
            "permissions": list(ALL_MODULES),
            "is_active": True,
            "password_hash": hash_password(pwd),
            "created_at": now_iso,
            "updated_at": now_iso,
            "last_login_at": None,
            "last_login_ip": None,
        }
        return True

    if existing.get("role") != ROLE_SUPER_ADMIN:
        existing["role"] = ROLE_SUPER_ADMIN
        changed = True
    if existing.get("permissions") != list(ALL_MODULES):
        existing["permissions"] = list(ALL_MODULES)
        changed = True
    if not existing.get("is_active", True):
        existing["is_active"] = True
        changed = True
    if not existing.get("password_hash") or not verify_password(pwd, existing["password_hash"]):
        existing["password_hash"] = hash_password(pwd)
        changed = True
    if changed:
        existing["updated_at"] = now_iso
        data[uname] = existing
    return changed


def get_admin_accounts_raw() -> dict:
    with _SEC_LOCK:
        dirty = False
        data = _load_json(DB_ADMIN_ACCOUNTS, None)
        if not isinstance(data, dict) or not data:
            data = {"superadmin": _default_super_admin_record()}
            dirty = True
        if "superadmin" not in data:
            has_super = any(
                isinstance(u, dict) and u.get("role") == ROLE_SUPER_ADMIN and u.get("is_active", True)
                for u in data.values()
            )
            if not has_super:
                data["superadmin"] = _default_super_admin_record()
                dirty = True
        if _sync_env_super_admin_locked(data):
            dirty = True
        if dirty:
            _save_json(DB_ADMIN_ACCOUNTS, data)
        return data


def _sanitize_account_view(acc: dict) -> dict:
    role = str(acc.get("role") or ROLE_STAFF).upper()
    perms = ALL_MODULES if role == ROLE_SUPER_ADMIN else [
        p for p in (acc.get("permissions") or []) if p in ALL_MODULES
    ]
    return {
        "username": acc.get("username", ""),
        "display_name": acc.get("display_name", acc.get("username", "")),
        "role": role,
        "permissions": list(perms),
        "is_active": bool(acc.get("is_active", True)),
        "has_password": bool(acc.get("password_hash")),
        "created_at": acc.get("created_at"),
        "updated_at": acc.get("updated_at"),
        "last_login_at": acc.get("last_login_at"),
        "last_login_ip": acc.get("last_login_ip"),
    }


def list_admin_accounts() -> list[dict]:
    accounts = get_admin_accounts_raw()
    res = [_sanitize_account_view(v) for v in accounts.values() if isinstance(v, dict)]
    role_order = {ROLE_SUPER_ADMIN: 0, ROLE_ADMIN: 1, ROLE_STAFF: 2}
    res.sort(key=lambda x: (role_order.get(x["role"], 9), x["username"]))
    return res


def get_admin_account(username: str) -> dict | None:
    uname = str(username or "").strip().lower()
    if not uname:
        return None
    return get_admin_accounts_raw().get(uname)


def save_admin_account(
    *,
    actor: dict,
    username: str,
    display_name: str = "",
    role: str = ROLE_STAFF,
    permissions: list[str] | None = None,
    password: str = "",
    is_active: bool = True,
) -> tuple[bool, str, dict | None]:
    if str(actor.get("role")) != ROLE_SUPER_ADMIN:
        return False, "Chỉ SUPER_ADMIN mới có quyền quản lý tài khoản quản trị.", None

    uname = str(username or "").strip().lower()
    if not uname or len(uname) < 3 or len(uname) > 32 or not all(c.isalnum() or c in "._-" for c in uname):
        return False, "Username chỉ chứa chữ, số, dấu chấm, gạch dưới/ngang (3-32 ký tự).", None

    role_u = str(role or ROLE_STAFF).strip().upper()
    if role_u not in VALID_ROLES:
        return False, "Vai trò không hợp lệ (chỉ chấp nhận SUPER_ADMIN, ADMIN, STAFF).", None

    with _SEC_LOCK:
        accounts = get_admin_accounts_raw()
        existing = accounts.get(uname)

        env_super, _ = _env_super_admin_creds()

        # Bảo vệ tài khoản superadmin gốc / SUPER_ADMIN cấu hình qua env không bị hạ quyền hoặc khóa
        if uname == "superadmin" or (env_super and uname == env_super):
            role_u = ROLE_SUPER_ADMIN
            is_active = True

        if not existing and not password and uname != "superadmin":
            return False, "Vui lòng nhập mật khẩu (tối thiểu 6 ký tự) khi tạo tài khoản mới.", None
        if password and len(password) < 6:
            return False, "Mật khẩu phải có ít nhất 6 ký tự.", None

        if role_u == ROLE_SUPER_ADMIN:
            clean_perms = list(ALL_MODULES)
        elif permissions is not None:
            clean_perms = [p for p in permissions if p in ALL_MODULES and p != "admin_manage"]
        elif existing:
            clean_perms = [p for p in (existing.get("permissions") or []) if p in ALL_MODULES and p != "admin_manage"]
        else:
            clean_perms = list(DEFAULT_ROLE_PERMISSIONS.get(role_u, []))

        now_iso = datetime.now().isoformat()
        rec = dict(existing) if existing else {
            "username": uname,
            "created_at": now_iso,
            "last_login_at": None,
            "last_login_ip": None,
            "password_hash": "",
        }
        rec["display_name"] = str(display_name or rec.get("display_name") or uname).strip()[:60]
        rec["role"] = role_u
        rec["permissions"] = clean_perms
        rec["is_active"] = bool(is_active)
        rec["updated_at"] = now_iso
        if password:
            rec["password_hash"] = hash_password(password)
            rec["tokens_valid_after"] = time.time()
        if existing and existing.get("is_active", True) and not rec["is_active"]:
            rec["tokens_valid_after"] = time.time()
        if existing and existing.get("role") != role_u:
            rec["tokens_valid_after"] = time.time()

        accounts[uname] = rec
        _save_json(DB_ADMIN_ACCOUNTS, accounts)
        return True, "Đã lưu thông tin tài khoản quản trị.", _sanitize_account_view(rec)


def delete_admin_account(*, actor: dict, username: str) -> tuple[bool, str]:
    if str(actor.get("role")) != ROLE_SUPER_ADMIN:
        return False, "Chỉ SUPER_ADMIN mới có quyền xóa tài khoản quản trị."
    uname = str(username or "").strip().lower()
    env_super, _ = _env_super_admin_creds()
    if uname == "superadmin" or (env_super and uname == env_super) or uname == str(actor.get("username", "")).lower():
        return False, "Không thể xóa tài khoản SUPER_ADMIN gốc hoặc tài khoản đang đăng nhập."
    with _SEC_LOCK:
        accounts = get_admin_accounts_raw()
        target = accounts.get(uname)
        if not target:
            return False, "Không tìm thấy tài khoản quản trị."
        if target.get("role") == ROLE_SUPER_ADMIN:
            return False, "Không được phép xóa tài khoản SUPER_ADMIN."
        del accounts[uname]
        _save_json(DB_ADMIN_ACCOUNTS, accounts)
        return True, f"Đã xóa tài khoản {uname}."


def authenticate_admin(*, username: str = "", password: str = "", pin: str = "", ip: str = "") -> tuple[bool, dict | None, str]:
    env_pin = str(getattr(config, "ADMIN_PIN", "") or "").strip()
    uname = str(username or "").strip().lower()
    pwd = str(password or "").strip()
    pin_val = str(pin or "").strip()

    accounts = get_admin_accounts_raw()

    # Trường hợp 1: Đăng nhập bằng PIN (tương thích ngược cho Super Admin)
    if pin_val and not uname:
        if env_pin and hmac.compare_digest(pin_val.encode("utf-8"), env_pin.encode("utf-8")):
            with _SEC_LOCK:
                accounts = get_admin_accounts_raw()
                sa = accounts.get("superadmin") or _default_super_admin_record()
                sa["last_login_at"] = datetime.now().isoformat()
                sa["last_login_ip"] = ip
                accounts["superadmin"] = sa
                _save_json(DB_ADMIN_ACCOUNTS, accounts)
                return True, _sanitize_account_view(sa), ""
        return False, None, "Mã PIN không chính xác."

    # Trường hợp 2: Đăng nhập bằng Username + Password (hoặc PIN nếu là superadmin chưa đặt pwd)
    acc = accounts.get(uname)
    if not acc:
        return False, None, "Tên đăng nhập hoặc mật khẩu không đúng."
    if not acc.get("is_active", True):
        return False, None, "Tài khoản này đã bị vô hiệu hóa bởi Super Admin."

    ok = False
    if acc.get("password_hash") and pwd:
        ok = verify_password(pwd, acc["password_hash"])
    if not ok and uname == "superadmin" and env_pin:
        secret_check = pwd or pin_val
        if secret_check and hmac.compare_digest(secret_check.encode("utf-8"), env_pin.encode("utf-8")):
            ok = True

    if not ok:
        return False, None, "Tên đăng nhập hoặc mật khẩu không đúng."

    with _SEC_LOCK:
        accounts = get_admin_accounts_raw()
        acc = accounts.get(uname, acc)
        acc["last_login_at"] = datetime.now().isoformat()
        acc["last_login_ip"] = ip
        accounts[uname] = acc
        _save_json(DB_ADMIN_ACCOUNTS, accounts)
        return True, _sanitize_account_view(acc), ""


# ── Session Token (HMAC-SHA256) & Kiểm tra RBAC ───────────────────────────────

def _signing_key() -> bytes:
    seed = (
        str(getattr(config, "ADMIN_PIN", "") or "")
        + "|"
        + str(getattr(config, "SECRET_KEY", "") or "")
        + "|AloPremiumSuperAdminSessionV1"
    )
    return hashlib.sha256(seed.encode("utf-8")).digest()


def _sync_revoked_tokens_locked() -> dict[str, float]:
    global _REVOKED_CACHE_KEY
    try:
        mtime = os.path.getmtime(DB_REVOKED_TOKENS) if os.path.exists(DB_REVOKED_TOKENS) else -1.0
    except OSError:
        mtime = -1.0
    key = (DB_REVOKED_TOKENS, mtime)
    if _REVOKED_CACHE_KEY != key:
        disk_data = _load_json(DB_REVOKED_TOKENS, {})
        now = time.time()
        cleaned: dict[str, float] = {}
        if isinstance(disk_data, dict):
            for k, v in disk_data.items():
                try:
                    fv = float(v)
                    if fv >= now:
                        cleaned[str(k)] = fv
                except Exception:
                    pass
        for k, v in list(_REVOKED_TOKENS.items()):
            try:
                if float(v) >= now:
                    cleaned[str(k)] = max(cleaned.get(str(k), 0.0), float(v))
            except Exception:
                pass
        _REVOKED_TOKENS.clear()
        _REVOKED_TOKENS.update(cleaned)
        _REVOKED_CACHE_KEY = key
    return _REVOKED_TOKENS


def issue_admin_session(user_view: dict) -> dict:
    now_f = time.time()
    now = int(now_f)
    csrf_tok = secrets.token_urlsafe(24)
    jti = secrets.token_hex(12)
    payload = {
        "sub": user_view["username"],
        "role": user_view["role"],
        "iat": now,
        "iat_ts": now_f,
        "exp": now + _SESSION_TTL_SECONDS,
        "jti": jti,
        "csrf": csrf_tok,
    }
    raw = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii").rstrip("=")
    sig = hmac.new(_signing_key(), raw.encode("ascii"), hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
    return {
        "session_token": f"{raw}.{sig_b64}",
        "csrf_token": csrf_tok,
        "expires_at": now + _SESSION_TTL_SECONDS,
        "user": user_view,
    }


def revoke_session_token(token: str) -> None:
    global _REVOKED_CACHE_KEY
    if not token or "." not in token:
        return
    try:
        raw = token.split(".", 1)[0]
        pad = "=" * ((4 - len(raw) % 4) % 4)
        payload = json.loads(base64.urlsafe_b64decode(raw + pad).decode("utf-8"))
        jti = payload.get("jti")
        exp = float(payload.get("exp") or time.time() + 3600)
        if jti:
            with _SEC_LOCK:
                _sync_revoked_tokens_locked()
                _REVOKED_TOKENS[jti] = exp
                now = time.time()
                for k in [kk for kk, v in _REVOKED_TOKENS.items() if float(v) < now]:
                    del _REVOKED_TOKENS[k]
                _save_json(DB_REVOKED_TOKENS, _REVOKED_TOKENS)
                try:
                    _REVOKED_CACHE_KEY = (DB_REVOKED_TOKENS, os.path.getmtime(DB_REVOKED_TOKENS))
                except OSError:
                    _REVOKED_CACHE_KEY = None
    except Exception:
        pass


def verify_session_token(token: str) -> tuple[bool, dict | None, str]:
    tok = str(token or "").strip()
    if not tok or "." not in tok:
        return False, None, "Phiên đăng nhập không hợp lệ."
    try:
        raw, sig_b64 = tok.split(".", 1)
        expected_sig = hmac.new(_signing_key(), raw.encode("ascii"), hashlib.sha256).digest()
        pad_s = "=" * ((4 - len(sig_b64) % 4) % 4)
        got_sig = base64.urlsafe_b64decode(sig_b64 + pad_s)
        if not hmac.compare_digest(expected_sig, got_sig):
            return False, None, "Chữ ký phiên đăng nhập không hợp lệ."
        pad_p = "=" * ((4 - len(raw) % 4) % 4)
        payload = json.loads(base64.urlsafe_b64decode(raw + pad_p).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return False, None, "Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại."
        jti = payload.get("jti")
        with _SEC_LOCK:
            revoked = _sync_revoked_tokens_locked()
            if jti and jti in revoked:
                return False, None, "Phiên đăng nhập đã bị thu hồi."

        acc = get_admin_account(payload.get("sub", ""))
        if not acc or not acc.get("is_active", True):
            return False, None, "Tài khoản quản trị đã bị khóa hoặc không tồn tại."

        tva = float(acc.get("tokens_valid_after") or 0)
        tok_ts = float(payload.get("iat_ts") or payload.get("iat") or 0)
        if tva > 0 and tok_ts < tva:
            return False, None, "Phiên đăng nhập đã bị thu hồi do thay đổi bảo mật tài khoản."

        view = _sanitize_account_view(acc)
        view["csrf"] = payload.get("csrf", "")
        view["jti"] = jti
        return True, view, ""
    except Exception:
        return False, None, "Phiên đăng nhập bị hỏng hoặc hết hạn."


def has_permission(actor: dict | None, module: str) -> bool:
    if not actor:
        return False
    role = str(actor.get("role") or "").upper()
    if role == ROLE_SUPER_ADMIN:
        return True
    if not module:
        return True
    if module in ("admin_manage", "system_settings"):
        return False
    perms = actor.get("permissions") or []
    return module in perms


# ── Audit Logging bất biến (append-only) ──────────────────────────────────────

def record_audit_log(
    *,
    actor: str,
    role: str,
    action: str,
    module: str = "",
    target: str = "",
    details=None,
    result: str = "ok",
    ip: str = "",
) -> dict:
    entry = {
        "id": secrets.token_hex(6),
        "timestamp": datetime.now().isoformat(),
        "actor": str(actor or "unknown"),
        "role": str(role or "UNKNOWN"),
        "action": str(action or ""),
        "module": str(module or ""),
        "target": str(target or ""),
        "details": sanitize_for_log(details) if details is not None else {},
        "result": str(result or "ok"),
        "ip": str(ip or ""),
    }
    with _SEC_LOCK:
        logs = _load_json(DB_AUDIT_LOGS, [])
        if not isinstance(logs, list):
            logs = []
        logs.insert(0, entry)
        if len(logs) > 2000:
            logs = logs[:2000]
        _save_json(DB_AUDIT_LOGS, logs)
    return entry


def get_audit_logs(
    *,
    page: int = 1,
    limit: int = 50,
    q: str = "",
    actor: str = "",
    action: str = "",
    result: str = "",
) -> dict:
    logs = _load_json(DB_AUDIT_LOGS, [])
    if not isinstance(logs, list):
        logs = []

    ql = str(q or "").strip().lower()
    al = str(actor or "").strip().lower()
    actl = str(action or "").strip().lower()
    resl = str(result or "").strip().lower()

    filtered = []
    for item in logs:
        if al and al != str(item.get("actor", "")).lower():
            continue
        if actl and actl not in str(item.get("action", "")).lower():
            continue
        if resl and resl != str(item.get("result", "")).lower():
            continue
        if ql:
            hay = " ".join([
                str(item.get("actor", "")),
                str(item.get("action", "")),
                str(item.get("module", "")),
                str(item.get("target", "")),
                json.dumps(item.get("details", {}), ensure_ascii=False),
            ]).lower()
            if ql not in hay:
                continue
        filtered.append(item)

    total = len(filtered)
    page = max(1, int(page or 1))
    limit = max(1, min(200, int(limit or 50)))
    start = (page - 1) * limit
    return {
        "items": filtered[start:start + limit],
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": max(1, (total + limit - 1) // limit),
    }


# ── System Log Capture & API Telemetry ────────────────────────────────────────

class AdminLogHandler(logging.Handler):
    """Thu nhận log WARNING/ERROR/INFO (đã che secret) để hiển thị trong System Monitoring."""

    def emit(self, record: logging.LogRecord):
        try:
            msg = self.format(record) if self.formatter else record.getMessage()
            if record.exc_info and record.exc_info[1] is not None:
                exc_type = record.exc_info[0].__name__ if record.exc_info[0] else type(record.exc_info[1]).__name__
                exc_msg = str(record.exc_info[1]).strip()
                exc_summary = f"{exc_type}: {exc_msg}" if exc_msg else exc_type
                if exc_summary and exc_summary not in msg:
                    msg = f"{msg.rstrip()} {exc_summary}".strip()
            msg = _mask_inline_secrets(str(msg))
            _SYSTEM_LOGS.appendleft({
                "timestamp": datetime.fromtimestamp(record.created).isoformat(),
                "ts": float(record.created),
                "level": record.levelname,
                "logger": record.name,
                "message": msg[:800],
            })
        except Exception:
            pass


def _mask_inline_secrets(text: str) -> str:
    import re
    s = re.sub(r"(Bearer\s+|Apikey\s+|sk_|pk_)[A-Za-z0-9._-]{6,}", r"\1***", text, flags=re.I)
    s = re.sub(r"([?&](?:pin|token|apikey|secret)=)[^&\s\"]+", r"\1***", s, flags=re.I)
    s = re.sub(r"\b\d{8,12}:[A-Za-z0-9_-]{20,}\b", "***BOT_TOKEN***", s)
    s = re.sub(r"(postgres(?:ql)?://[^:\s]+:)[^@\s]+(@)", r"\1***\2", s, flags=re.I)
    return s


_LOG_HANDLER_INSTALLED = False
_SYSTEM_ERRORS_CLEARED_AT = 0.0


def install_system_log_handler():
    global _LOG_HANDLER_INSTALLED
    if _LOG_HANDLER_INSTALLED:
        return
    handler = AdminLogHandler()
    handler.setLevel(logging.INFO)
    logging.getLogger().addHandler(handler)
    _LOG_HANDLER_INSTALLED = True


def get_system_logs(*, level: str = "", q: str = "", limit: int = 120) -> list[dict]:
    items = list(_SYSTEM_LOGS)
    lvl = str(level or "").strip().upper()
    ql = str(q or "").strip().lower()
    if lvl:
        items = [x for x in items if x.get("level") == lvl]
    if ql:
        items = [
            x for x in items
            if ql in (x.get("message", "") + " " + x.get("logger", "")).lower()
        ]
    return items[:max(1, min(300, int(limit or 120)))]


def clear_system_errors() -> None:
    global _SYSTEM_ERRORS_CLEARED_AT
    _SYSTEM_ERRORS_CLEARED_AT = time.time()


def get_error_count_recent() -> int:
    cutoff = max(_SYSTEM_ERRORS_CLEARED_AT, time.time() - 86400.0)
    return sum(
        1 for x in _SYSTEM_LOGS
        if x.get("level") in ("ERROR", "CRITICAL") and float(x.get("ts") or time.time()) > cutoff
    )


def get_latest_error_summary() -> str:
    cutoff = max(_SYSTEM_ERRORS_CLEARED_AT, time.time() - 86400.0)
    for x in _SYSTEM_LOGS:
        if x.get("level") in ("ERROR", "CRITICAL") and float(x.get("ts") or time.time()) > cutoff:
            return str(x.get("message") or "")[:160]
    return ""


def record_api_call(
    *,
    service: str,
    method: str,
    endpoint: str,
    status_code: int | None,
    latency_ms: float,
    ok: bool,
    error: str = "",
):
    _API_LOGS.appendleft({
        "timestamp": datetime.now().isoformat(),
        "service": str(service),
        "method": str(method).upper(),
        "endpoint": _mask_inline_secrets(str(endpoint)),
        "status_code": status_code,
        "latency_ms": round(float(latency_ms or 0), 1),
        "ok": bool(ok),
        "error": _mask_inline_secrets(str(error or ""))[:300],
    })


def get_api_logs(service: str = "", limit: int = 80) -> list[dict]:
    items = list(_API_LOGS)
    svc = str(service or "").strip().lower()
    if svc:
        items = [x for x in items if x.get("service", "").lower() == svc]
    return items[:max(1, min(200, int(limit or 80)))]


def update_bot_runtime(**kwargs):
    with _SEC_LOCK:
        for k, v in kwargs.items():
            if k == "_inc_bank_scan":
                _BOT_RUNTIME["bank_scan_count"] = int(_BOT_RUNTIME.get("bank_scan_count", 0)) + 1
            elif k == "_inc_messages":
                _BOT_RUNTIME["messages_handled"] = int(_BOT_RUNTIME.get("messages_handled", 0)) + 1
            elif k == "_inc_blocked":
                _BOT_RUNTIME["commands_blocked_count"] = int(_BOT_RUNTIME.get("commands_blocked_count", 0)) + 1
            elif k == "_inc_sync_error":
                _BOT_RUNTIME["sync_error_count"] = int(_BOT_RUNTIME.get("sync_error_count", 0)) + 1
            else:
                _BOT_RUNTIME[k] = v


def get_bot_runtime() -> dict:
    with _SEC_LOCK:
        return dict(_BOT_RUNTIME)
