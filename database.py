"""
database.py – Quản lý dữ liệu JSON (đơn hàng, thống kê, người dùng, mã giảm giá)
"""

import json
import os
import re
import tempfile
import threading
from datetime import datetime, timezone

import pg_sync

_db_lock = threading.RLock()
UNPAID_ORDER_STATUSES = ("pending", "waiting_payment", "pending_approval")

from config import DATA_DIR, DB_ORDERS, DB_STATS

DB_USERS = os.path.join(DATA_DIR, "users.json")
DB_CODES = os.path.join(DATA_DIR, "codes.json")
DB_PRICES = os.path.join(DATA_DIR, "prices.json")
DB_BANNER = os.path.join(DATA_DIR, "banner.json")
DB_SETTINGS = os.path.join(DATA_DIR, "settings.json")
DB_UPSTREAM_SYNC = os.path.join(DATA_DIR, "upstream_sync.json")
DB_IMPORTED_PACKAGES = os.path.join(DATA_DIR, "imported_packages.json")
DB_COIN_HISTORY = os.path.join(DATA_DIR, "coin_history.json")


# ── helpers ──────────────────────────────────────────────────────────────────

def _ensure(path: str):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)


def _load(path: str, default):
    with _db_lock:
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return default


def _save(path: str, data):
    _ensure(path)
    with _db_lock:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=os.path.dirname(path), delete=False
        ) as f:
            temp_path = f.name
            try:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.close()
                os.replace(temp_path, path)
                pg_sync.enqueue_json_sync(path, data, data_dir=DATA_DIR)
            finally:
                f.close()
                if os.path.exists(temp_path):
                    os.unlink(temp_path)


# ── ORDERS ────────────────────────────────────────────────────────────────────

def get_orders() -> dict:
    return _load(DB_ORDERS, {})


def save_orders(orders: dict):
    _save(DB_ORDERS, orders)


def save_synced_orders(changes: dict) -> None:
    if not changes:
        return
    with _db_lock:
        orders = get_orders()
        for order_id, order in changes.items():
            if order_id not in orders or orders[order_id].get("status") == "done":
                orders[order_id] = order
        save_orders(orders)


def create_order(order_id: str, user_id: int, username: str,
                 product: str, plan: str, price: int,
                 uid: str = "", display_name: str = "", **kwargs) -> dict:
    order = {
        "order_id":    order_id,
        "user_id":     user_id,
        "username":    username,
        "product":     product,
        "plan":        plan,
        "price":       price,
        "uid":         uid,           # UID / link tài khoản khách
        "display_name": display_name, # Tên hiển thị (lấy từ API check)
        "status":      "pending",     # pending | done | failed | rejected | cancelled
        "created_at":  datetime.now().isoformat(),
        "done_at":     None,
    }
    order.update(kwargs)
    with _db_lock:
        orders = get_orders()
        orders[order_id] = order
        save_orders(orders)
    return order


def _resolve_order_key(orders: dict, order_id: str) -> str | None:
    """Tìm khóa thực tế trong orders.json (hỗ trợ cả mã tạm draft_order_id TMP... sau khi đã lên số ALO...)."""
    if not isinstance(orders, dict) or not order_id:
        return None
    if order_id in orders:
        return order_id
    oid_u = str(order_id or "").strip().upper()
    if not oid_u:
        return None
    for k, v in orders.items():
        if str(k or "").strip().upper() == oid_u:
            return k
        if isinstance(v, dict):
            if str(v.get("draft_order_id") or "").strip().upper() == oid_u:
                return k
            if str(v.get("bank_memo") or "").strip().upper() == oid_u:
                return k
    return None


def update_order(order_id: str, *, expected_statuses=None, **kwargs) -> bool:
    with _db_lock:
        orders = get_orders()
        real_key = _resolve_order_key(orders, order_id)
        order = orders.get(real_key) if real_key else None
        if not order or (
            expected_statuses is not None and order.get("status") not in expected_statuses
        ):
            return False
        order.update(kwargs)
        save_orders(orders)
        return True


def get_order(order_id: str) -> dict | None:
    orders = get_orders()
    real_key = _resolve_order_key(orders, order_id)
    return orders.get(real_key) if real_key else None


def get_user_orders(user_id: int) -> list:
    return [o for o in get_orders().values() if o.get("user_id") == user_id]


def delete_orders_by_ids(order_ids) -> int:
    """Xóa an toàn các đơn nháp/rác chưa thanh toán khỏi DB (không bao giờ xóa đơn done hoặc đã gắn payment_tx_id)."""
    targets = {str(oid or "").strip() for oid in (order_ids or []) if str(oid or "").strip()}
    if not targets:
        return 0
    with _db_lock:
        orders = get_orders()
        removed = 0
        for tid in list(targets):
            od = orders.get(tid)
            if not isinstance(od, dict):
                continue
            if od.get("status") == "done" or od.get("payment_tx_id") or od.get("tx_id"):
                continue
            orders.pop(tid, None)
            removed += 1
        if removed > 0:
            save_orders(orders)
        return removed


# ── STATS ─────────────────────────────────────────────────────────────────────

def get_stats() -> dict:
    return _load(DB_STATS, {"total_orders": 0, "total_revenue": 0, "products": {}})


def record_sale(product: str, plan: str, price: int):
    with _db_lock:
        stats = get_stats()
        stats["total_orders"]  += 1
        stats["total_revenue"] += price
        prod = stats["products"].setdefault(product, {})
        entry = prod.setdefault(plan, {"orders": 0, "revenue": 0})
        entry["orders"]  += 1
        entry["revenue"] += price
        _save(DB_STATS, stats)


# ── USERS ─────────────────────────────────────────────────────────────────────

def get_users() -> dict:
    with _db_lock:
        users = _load(DB_USERS, None)
        if users is None:
            users = {}
            # Tự động đồng bộ các user Telegram thật đã từng đặt đơn hàng từ trước (bỏ qua user_id=0 từ đơn Web)
            orders = get_orders()
            for o in orders.values():
                try:
                    raw_uid = int(o.get("user_id") or 0)
                except (TypeError, ValueError):
                    raw_uid = 0
                if raw_uid <= 0:
                    continue
                uid = str(raw_uid)
                if uid not in users:
                    users[uid] = {
                        "user_id": o.get("user_id"),
                        "username": o.get("username", ""),
                        "first_name": o.get("username", "Người dùng"),
                        "last_name": "",
                        "lang": "vi",
                        "joined_at": o.get("created_at", datetime.now().isoformat()),
                        "is_banned": False,
                        "ban_reason": "",
                    }
            _save(DB_USERS, users)
        return users


def save_users(users: dict):
    _save(DB_USERS, users)


def get_user(user_id: int | str) -> dict | None:
    users = get_users()
    return users.get(str(user_id))


def upsert_user(user_id: int | str, username: str = "", first_name: str = "", last_name: str = "") -> dict:
    with _db_lock:
        users = get_users()
        key = str(user_id)
        if key not in users:
            users[key] = {
                "user_id": int(user_id),
                "username": username or "",
                "first_name": first_name or "",
                "last_name": last_name or "",
                "lang": "vi",
                "joined_at": datetime.now().isoformat(),
                "is_banned": False,
                "ban_reason": "",
            }
        else:
            if username:
                users[key]["username"] = username
            if first_name:
                users[key]["first_name"] = first_name
            if last_name:
                users[key]["last_name"] = last_name
        save_users(users)
        return users[key]


def ban_user(user_id: int | str, reason: str = "Vi phạm chính sách bot") -> bool:
    with _db_lock:
        users = get_users()
        key = str(user_id)
        if key not in users:
            users[key] = {
                "user_id": int(user_id),
                "username": "",
                "first_name": f"User {user_id}",
                "last_name": "",
                "lang": "vi",
                "joined_at": datetime.now().isoformat(),
                "is_banned": True,
                "ban_reason": reason,
            }
        else:
            users[key]["is_banned"] = True
            users[key]["ban_reason"] = reason
        save_users(users)
        return True


def unban_user(user_id: int | str) -> bool:
    with _db_lock:
        users = get_users()
        key = str(user_id)
        if key in users:
            users[key]["is_banned"] = False
            users[key]["ban_reason"] = ""
            save_users(users)
            return True
        return False


def is_banned(user_id: int | str) -> tuple[bool, str]:
    user = get_user(user_id)
    if user and user.get("is_banned", False):
        return True, user.get("ban_reason", "Vi phạm điều khoản dịch vụ")
    return False, ""


def set_user_lang(user_id: int | str, lang: str):
    with _db_lock:
        users = get_users()
        key = str(user_id)
        if key in users:
            users[key]["lang"] = lang
            save_users(users)


def get_user_lang(user_id: int | str) -> str:
    user = get_user(user_id)
    if user:
        return user.get("lang", "vi")
    return "vi"


# ── DISCOUNT CODES ────────────────────────────────────────────────────────────

def _is_coupon_expired(item: dict | None, now_dt=None) -> bool:
    """Kiểm tra mã giảm giá đã quá hạn theo giờ Việt Nam (UTC+7) hay chưa."""
    if not isinstance(item, dict):
        return False
    exp_raw = str(item.get("expires_at") or "").strip()
    if not exp_raw:
        return False
    import utils
    ex_dt = utils._parse_dt_bound(exp_raw, end_of_day=True)
    if ex_dt is None:
        return False
    cur_dt = now_dt if now_dt is not None else utils._now_vn_naive()
    return cur_dt > ex_dt


def _purge_expired_code_map(code_map: dict, now_dt=None) -> int:
    """Xóa tại chỗ các mã đã hết hạn trong dict; trả về số mã đã xóa."""
    if not isinstance(code_map, dict) or not code_map:
        return 0
    import utils
    cur_dt = now_dt if now_dt is not None else utils._now_vn_naive()
    expired_keys = [k for k, v in code_map.items() if _is_coupon_expired(v, cur_dt)]
    for k in expired_keys:
        code_map.pop(k, None)
    return len(expired_keys)


def get_codes(auto_purge: bool = True) -> dict:
    with _db_lock:
        codes = _load(DB_CODES, {})
        if not isinstance(codes, dict):
            return {}
        if auto_purge and codes and _purge_expired_code_map(codes) > 0:
            save_codes(codes)
        return codes


def purge_expired_codes() -> int:
    """Dọn sạch toàn bộ mã giảm giá & mã CTV2 đã hết hạn khỏi lưu trữ."""
    import utils
    now_dt = utils._now_vn_naive()
    removed = 0
    with _db_lock:
        codes = _load(DB_CODES, {})
        if isinstance(codes, dict) and codes:
            n = _purge_expired_code_map(codes, now_dt)
            if n > 0:
                save_codes(codes)
                removed += n
        st = _load_ctv2()
        ctv_coupons = st.get("coupons") if isinstance(st, dict) else None
        if isinstance(ctv_coupons, dict) and ctv_coupons:
            n_ctv = _purge_expired_code_map(ctv_coupons, now_dt)
            if n_ctv > 0:
                _save_ctv2(st)
                removed += n_ctv
    return removed


def save_codes(codes: dict):
    _save(DB_CODES, codes)


def add_codes_batch(
    code_list: list,
    discount_pct: int,
    max_uses: int = 0,
    discount_type: str = "pct",
    discount_value: int | None = None,
    max_discount_vnd: int = 0,
    min_order_vnd: int = 0,
    max_uses_per_user: int = 0,
    visibility: str = "hidden",
    starts_at: str = "",
    expires_at: str = "",
    applicable_products: list | None = None,
    excluded_products: list | None = None,
    is_gift: bool = False,
    gift_for_order: str = "",
) -> list:
    d_type = "fixed" if str(discount_type or "").lower() == "fixed" else "pct"
    d_val = int(discount_value if discount_value is not None else discount_pct)
    vis = "public" if str(visibility or "").lower() == "public" else "hidden"
    app_prods = _norm_coupon_scope(applicable_products)
    excl_prods = _norm_coupon_scope(excluded_products)
    with _db_lock:
        codes = get_codes()
        created = []
        now_iso = datetime.now().isoformat()
        for code in code_list:
            code_clean = (code or "").strip().upper()
            if len(code_clean) >= 2:
                data = {
                    "code": code_clean,
                    "discount_type": d_type,
                    "discount_value": d_val,
                    "discount_pct": d_val if d_type == "pct" else 0,
                    "max_discount_vnd": max(0, int(max_discount_vnd or 0)),
                    "min_order_vnd": max(0, int(min_order_vnd or 0)),
                    "max_uses": max(0, int(max_uses or 0)),
                    "max_uses_per_user": max(0, int(max_uses_per_user or 0)),
                    "used_count": 0,
                    "used_by": {},
                    "visibility": vis,
                    "starts_at": str(starts_at or "").strip()[:32],
                    "expires_at": str(expires_at or "").strip()[:32],
                    "applicable_products": app_prods,
                    "excluded_products": excl_prods,
                    "is_gift": bool(is_gift),
                    "gift_for_order": str(gift_for_order or "").strip(),
                    "created_at": now_iso,
                    "active": True,
                }
                codes[code_clean] = data
                created.append(data)
        save_codes(codes)
        return created


def add_code(code: str, discount_pct: int, max_uses: int = 0, **kwargs) -> dict:
    items = add_codes_batch([code], discount_pct, max_uses, **kwargs)
    return items[0] if items else {}


def del_code(code: str) -> bool:
    with _db_lock:
        codes = get_codes()
        code_clean = code.strip().upper()
        if code_clean in codes:
            del codes[code_clean]
            save_codes(codes)
            return True
        return False


def _norm_coupon_scope(val) -> list[str]:
    """Chuẩn hóa danh sách phạm vi gói áp dụng / không áp dụng cho mã giảm giá."""
    return sorted({str(x).strip().lower() for x in (val or []) if str(x).strip()})[:30]


def update_code_limits(
    code: str,
    max_uses: int | None = None,
    max_uses_per_user: int | None = None,
    reset_used: bool = False,
    applicable_products: list | None = None,
    excluded_products: list | None = None,
    discount_type: str | None = None,
    discount_value: int | None = None,
    max_discount_vnd: int | None = None,
    min_order_vnd: int | None = None,
    visibility: str | None = None,
    starts_at: str | None = None,
    expires_at: str | None = None,
) -> dict | None:
    """Cập nhật toàn bộ thông số mã giảm giá (lượt dùng, mức giảm, điều kiện, gói áp dụng, hạn dùng, hiển thị)."""
    code_clean = str(code or "").strip().upper()
    if not code_clean:
        return None
    with _db_lock:
        codes = get_codes()
        item = codes.get(code_clean)
        if not isinstance(item, dict):
            return None
        if max_uses is not None:
            item["max_uses"] = max(0, int(max_uses))
        if max_uses_per_user is not None:
            item["max_uses_per_user"] = max(0, int(max_uses_per_user))
        if discount_type is not None:
            d_t = "fixed" if str(discount_type).strip().lower() == "fixed" else "pct"
            item["discount_type"] = d_t
        if discount_value is not None:
            d_t_eff = str(item.get("discount_type") or "pct").strip().lower()
            d_v = max(1, int(discount_value))
            if d_t_eff == "pct":
                d_v = min(100, d_v)
                item["discount_pct"] = d_v
            else:
                item["discount_pct"] = 0
            item["discount_value"] = d_v
        if max_discount_vnd is not None:
            item["max_discount_vnd"] = max(0, int(max_discount_vnd))
        if min_order_vnd is not None:
            item["min_order_vnd"] = max(0, int(min_order_vnd))
        if visibility is not None:
            item["visibility"] = "public" if str(visibility).strip().lower() == "public" else "hidden"
        if starts_at is not None:
            item["starts_at"] = str(starts_at).strip()[:32]
        if expires_at is not None:
            item["expires_at"] = str(expires_at).strip()[:32]
        if applicable_products is not None:
            item["applicable_products"] = _norm_coupon_scope(applicable_products)
        if excluded_products is not None:
            item["excluded_products"] = _norm_coupon_scope(excluded_products)
        if reset_used:
            item["used_count"] = 0
            item["used_by"] = {}
        item["updated_at"] = datetime.now().isoformat()
        codes[code_clean] = item
        save_codes(codes)
        return dict(item)


def get_code(code: str) -> dict | None:
    codes = get_codes()
    return codes.get(code.strip().upper())


def use_code(code: str, user_key: str = "") -> bool:
    with _db_lock:
        codes = get_codes()
        code_clean = code.strip().upper()
        if code_clean in codes:
            item = codes[code_clean]
            if item.get("max_uses", 0) > 0 and item.get("used_count", 0) >= item["max_uses"]:
                return False
            item["used_count"] = item.get("used_count", 0) + 1
            ukey = str(user_key or "").strip().lower().lstrip("@")
            if ukey:
                used_by = item.get("used_by") if isinstance(item.get("used_by"), dict) else {}
                used_by[ukey] = int(used_by.get(ukey, 0) or 0) + 1
                item["used_by"] = used_by
            save_codes(codes)
            return True
        return False


def get_public_coupons(product: str = "") -> list[dict]:
    """Trả về các mã giảm giá công khai (visibility == 'public') còn hạn và còn lượt để hiện trên Web."""
    import utils
    now_dt = utils._now_vn_naive()
    prod_norm = str(product or "").strip().lower()
    out = []
    for item in get_codes().values():
        if not isinstance(item, dict) or not item.get("active", True):
            continue
        if str(item.get("visibility") or "hidden").lower() != "public":
            continue
        max_u = int(item.get("max_uses", 0) or 0)
        if max_u > 0 and int(item.get("used_count", 0) or 0) >= max_u:
            continue
        st = utils._parse_dt_bound(item.get("starts_at", ""), end_of_day=False)
        if st and now_dt < st:
            continue
        ex = utils._parse_dt_bound(item.get("expires_at", ""), end_of_day=True)
        if ex and now_dt > ex:
            continue
        app_p = _norm_coupon_scope(item.get("applicable_products"))
        excl_p = _norm_coupon_scope(item.get("excluded_products"))
        if prod_norm and prod_norm in excl_p:
            continue
        if prod_norm in ("combo", "locket_spotify") and any(x in excl_p for x in ("combo", "locket_spotify")):
            continue
        if app_p and prod_norm and prod_norm not in app_p:
            if not (prod_norm in ("combo", "locket_spotify") and any(x in app_p for x in ("combo", "locket_spotify"))):
                continue
        d_type = str(item.get("discount_type") or "pct").lower()
        d_val = int(item.get("discount_value") if item.get("discount_value") is not None else (item.get("discount_pct") or 0))
        max_d = int(item.get("max_discount_vnd", 0) or 0)
        desc = f"Giảm {utils.fmt_price(d_val)}" if d_type == "fixed" else (f"Giảm {d_val}%" + (f" (tối đa {utils.fmt_price(max_d)})" if max_d > 0 else ""))
        out.append({
            "code": item.get("code", ""),
            "discount_type": d_type,
            "discount_value": d_val,
            "max_discount_vnd": max_d,
            "min_order_vnd": int(item.get("min_order_vnd", 0) or 0),
            "desc": desc,
            "applicable_products": app_p,
            "excluded_products": excl_p,
            "expires_at": item.get("expires_at", ""),
        })
    return out


def issue_post_purchase_gift_coupon(order_id: str) -> dict | None:
    """Tự động sinh mã quà tặng sau khi khách thanh toán thành công (theo cấu hình post_purchase_gift)."""
    import random
    import utils
    from datetime import timedelta
    with _db_lock:
        order = get_order(order_id)
        if not order or order.get("status") != "done" or int(order.get("price") or 0) <= 0:
            return None
        if isinstance(order.get("gift_coupon"), dict) and order["gift_coupon"].get("code"):
            return order["gift_coupon"]
        cfg = get_system_settings()
        if not is_feature_enabled("coupon"):
            return None
        gift_cfg = cfg.get("post_purchase_gift") if isinstance(cfg.get("post_purchase_gift"), dict) else {}
        if not gift_cfg.get("enabled", False):
            return None

        prod_key = str(order.get("product") or "").strip().lower()
        app_prods = _norm_coupon_scope(gift_cfg.get("applicable_products"))
        excl_prods_gift = _norm_coupon_scope(gift_cfg.get("excluded_products"))
        if prod_key and prod_key in excl_prods_gift:
            return None
        if prod_key in ("combo", "locket_spotify") and any(x in excl_prods_gift for x in ("combo", "locket_spotify")):
            return None
        if app_prods and prod_key:
            matched_prod = prod_key in app_prods or (
                prod_key in ("combo", "locket_spotify") and any(x in app_prods for x in ("combo", "locket_spotify"))
            )
            if not matched_prod:
                return None

        buyer_keys = set()
        if int(order.get("user_id") or 0) > 0:
            buyer_keys.add(f"tg:{order['user_id']}")
        for f in ("uid", "account_target", "display_name", "username"):
            v = str(order.get(f) or "").strip().lower().lstrip("@")
            if v:
                buyer_keys.add(v)

        max_gifts = int(gift_cfg.get("max_gifts_per_user", 1) or 0)
        if max_gifts > 0 and buyer_keys:
            gift_cnt = 0
            for od in get_orders().values():
                if not isinstance(od, dict) or not od.get("gift_coupon"):
                    continue
                od_keys = set()
                if int(od.get("user_id") or 0) > 0:
                    od_keys.add(f"tg:{od['user_id']}")
                for f in ("uid", "account_target", "display_name", "username"):
                    ov = str(od.get(f) or "").strip().lower().lstrip("@")
                    if ov:
                        od_keys.add(ov)
                if buyer_keys & od_keys:
                    gift_cnt += 1
            if gift_cnt >= max_gifts:
                return None

        prefix = re.sub(r"[^A-Za-z0-9_-]", "", str(gift_cfg.get("prefix") or "GIFT-").strip().upper())[:16] or "GIFT-"
        chars = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
        existing_codes = get_codes()
        code_gen = ""
        for _ in range(10):
            cand = prefix + "".join(random.choices(chars, k=6))
            if cand not in existing_codes:
                code_gen = cand
                break
        if not code_gen:
            code_gen = f"{prefix}{order_id[:6]}"

        d_type = "fixed" if str(gift_cfg.get("discount_type") or "pct").lower() == "fixed" else "pct"
        d_val = max(1, int(gift_cfg.get("discount_value", 20) or 20))
        max_disc = max(0, int(gift_cfg.get("max_discount_vnd", 0) or 0))
        uses_per_code = max(1, int(gift_cfg.get("uses_per_code", 1) or 1))
        exp_days = max(0, int(gift_cfg.get("expiry_days", 0) or 0))
        expires_at = (utils._now_vn_naive() + timedelta(days=exp_days)).strftime("%Y-%m-%d") if exp_days > 0 else ""

        add_code(
            code_gen,
            discount_pct=d_val if d_type == "pct" else 0,
            max_uses=uses_per_code,
            discount_type=d_type,
            discount_value=d_val,
            max_discount_vnd=max_disc,
            visibility="hidden",
            expires_at=expires_at,
            applicable_products=app_prods,
            excluded_products=excl_prods_gift,
            is_gift=True,
            gift_for_order=order_id,
        )
        desc = f"Giảm {utils.fmt_price(d_val)}" if d_type == "fixed" else (f"Giảm {d_val}%" + (f" (tối đa {utils.fmt_price(max_disc)})" if max_disc > 0 else ""))
        gift_obj = {
            "code": code_gen,
            "gift_title": str(gift_cfg.get("gift_title") or "Một món quà dành cho bạn ♡").strip(),
            "discount_desc": desc,
            "expires_at": expires_at,
        }
        update_order(order_id, gift_coupon=gift_obj)
        return gift_obj


DB_ORDER_SEQ = os.path.join(DATA_DIR, "order_seq.json")
_DEFAULT_DB_ORDER_SEQ = DB_ORDER_SEQ


def _order_seq_path() -> str:
    """Bám theo thư mục DB_ORDERS nếu test chỉ patch DB_ORDERS mà không patch DB_ORDER_SEQ."""
    if DB_ORDER_SEQ != _DEFAULT_DB_ORDER_SEQ:
        return DB_ORDER_SEQ
    orders_dir = os.path.dirname(DB_ORDERS) or DATA_DIR
    return os.path.join(orders_dir, "order_seq.json")


def _allocate_next_order_id_unlocked(orders: dict, prefix: str = "ALO") -> str:
    """Cấp phát mã đơn tuần tự (ALO1, ALO2...) từ bảng orders hiện tại (gọi bên trong _db_lock)."""
    norm_prefix = re.sub(r"[^A-Z]", "", str(prefix or "ALO").upper()) or "ALO"
    seq_re = re.compile(rf"^{re.escape(norm_prefix)}(\d+)$", re.IGNORECASE)
    seq_file = _order_seq_path()
    seq_state = _load(seq_file, {})
    if not isinstance(seq_state, dict):
        seq_state = {}

    max_existing = 0
    existing_upper: set[str] = set()
    for k, v in (orders or {}).items():
        ks = str(k or "").strip().upper()
        if ks:
            existing_upper.add(ks)
        vs = str((v or {}).get("order_id") or "").strip().upper() if isinstance(v, dict) else ""
        if vs:
            existing_upper.add(vs)
        for cand in (ks, vs):
            m = seq_re.fullmatch(cand)
            if m:
                try:
                    max_existing = max(max_existing, int(m.group(1)))
                except (TypeError, ValueError):
                    pass

    try:
        stored_last = int(seq_state.get("last_seq") or 0)
    except (TypeError, ValueError):
        stored_last = 0

    next_num = max(max_existing, stored_last) + 1
    while f"{norm_prefix}{next_num}" in existing_upper:
        next_num += 1
    new_oid = f"{norm_prefix}{next_num}"

    _save(seq_file, {
        "prefix": norm_prefix,
        "last_seq": next_num,
        "last_order_id": new_oid,
        "updated_at": datetime.now().isoformat(),
    })
    return new_oid


def allocate_next_order_id(prefix: str = "ALO") -> str:
    """Cấp phát mã đơn tuần tự (ALO1, ALO2, ALO3...) an toàn thread và lưu bền vững qua restarts/Postgres."""
    with _db_lock:
        orders = _load(DB_ORDERS, {})
        if not isinstance(orders, dict):
            orders = {}
        return _allocate_next_order_id_unlocked(orders, prefix=prefix)


def promote_order_to_official_id(order_id: str) -> str:
    """Chuyển đơn từ mã tạm (TMPxxxxxx) sang mã chính thức đánh số tuần tự (ALO1, ALO2...) khi khách đã chuyển khoản/duyệt."""
    with _db_lock:
        orders = get_orders()
        real_key = _resolve_order_key(orders, order_id)
        if not real_key or real_key not in orders:
            return order_id
        order = orders[real_key]
        cur_oid = str(order.get("order_id") or real_key).strip()
        if re.fullmatch(r"ALO\d+", cur_oid, re.IGNORECASE):
            return cur_oid

        new_oid = _allocate_next_order_id_unlocked(orders, prefix="ALO")
        updated = dict(order)
        updated["order_id"] = new_oid
        updated["draft_order_id"] = cur_oid
        if not updated.get("bank_memo"):
            updated["bank_memo"] = cur_oid if re.fullmatch(r"TMP[A-Z0-9]+", cur_oid, re.IGNORECASE) else f"ORDER{cur_oid}"
        updated["promoted_at"] = datetime.now().isoformat()

        del orders[real_key]
        orders[new_oid] = updated
        save_orders(orders)

        # Đồng bộ lại khóa order_id trong lịch sử giao dịch ngân hàng nếu đã ghi
        txs = get_used_tx_ids()
        tx_changed = False
        for tx_rec in txs.values():
            if isinstance(tx_rec, dict) and str(tx_rec.get("order_id") or "").strip().upper() == cur_oid.upper():
                tx_rec["order_id"] = new_oid
                tx_changed = True
        if tx_changed:
            _save(DB_TX, txs)
        return new_oid


# ── SEARCH / FIND ─────────────────────────────────────────────────────────────

def find_all(query: str) -> dict:
    """
    Tìm kiếm theo: telegram id, username, order_id, uid locket/spotify
    """
    q = query.strip().lower()
    q_oid = re.sub(r"^order[:._\-\s]*", "", q).strip()
    m_alo_q = re.fullmatch(r"alo[:._\-\s]*(\d+)", q_oid)
    q_alo = f"alo{m_alo_q.group(1)}" if m_alo_q else ""
    matched_users = []
    matched_orders = []

    # Tìm trong Users
    for u in get_users().values():
        if (q in str(u.get("user_id", "")).lower() or
            q in str(u.get("username", "")).lower() or
            q in str(u.get("first_name", "")).lower()):
            matched_users.append(u)

    # Tìm trong Orders
    for o in get_orders().values():
        oid_low = str(o.get("order_id", "")).lower()
        if q_alo:
            oid_matched = (oid_low == q_alo)
        else:
            oid_matched = (q in oid_low) or bool(q_oid and q_oid in oid_low)
        if (oid_matched or
            q in str(o.get("uid", "")).lower() or
            q in str(o.get("username", "")).lower() or
            q in str(o.get("display_name", "")).lower() or
            q in str(o.get("user_id", "")).lower()):
            matched_orders.append(o)

    return {
        "users": matched_users,
        "orders": matched_orders,
    }


# ── TRANSACTIONS (CHỐNG REPLAY ATTACK & GIAN LẬN THANH TOÁN) ──────────────────

DB_TX = os.path.join(DATA_DIR, "used_transactions.json")

def get_used_tx_ids() -> dict:
    return _load(DB_TX, {})

def is_tx_used(tx_id: str) -> bool:
    if not tx_id:
        return False
    return str(tx_id) in get_used_tx_ids()

def mark_tx_used(tx_id: str, order_id: str):
    if not tx_id:
        return
    with _db_lock:
        txs = get_used_tx_ids()
        txs[str(tx_id)] = {
            "order_id": order_id,
            "used_at": datetime.now().isoformat()
        }
        _save(DB_TX, txs)


def allocate_momo_exact_amount(order_id: str) -> int:
    """Cấp số tiền lẻ định danh duy nhất cho đơn khi khách chọn thanh toán MoMo/ZaloPay (không cần giữ mã nội dung)."""
    import random
    with _db_lock:
        orders = get_orders()
        real_key = _resolve_order_key(orders, order_id)
        if not real_key or real_key not in orders:
            return 0
        order = orders[real_key]
        existing = int(order.get("momo_exact_amount") or 0)
        if existing > 0:
            return existing
        base_price = int(order.get("price") or 0)
        if base_price <= 0:
            return 0

        busy_amounts = set()
        for k, od in orders.items():
            if not isinstance(od, dict) or k == real_key:
                continue
            if od.get("status") in (*UNPAID_ORDER_STATUSES, "paid_review"):
                me = int(od.get("momo_exact_amount") or 0)
                if me > 0:
                    busy_amounts.add(me)
                pr = int(od.get("price") or 0)
                if pr > 0:
                    busy_amounts.add(pr)

        offsets = [x for x in range(101, 900) if x % 100 != 0]
        random.shuffle(offsets)
        chosen = 0
        for off in offsets:
            cand = (base_price - off) if base_price >= 2000 else (base_price + off)
            if cand >= 1000 and cand not in busy_amounts:
                chosen = cand
                break
        if not chosen:
            chosen = max(1000, base_price - 113 if base_price >= 2000 else base_price + 113)

        order["momo_exact_amount"] = chosen
        order["momo_offset_vnd"] = max(0, base_price - chosen) if base_price >= 2000 else 0
        save_orders(orders)
        return chosen


def register_order_payment(order_id: str, tx_id: str, amount: float, *, on_time: bool) -> str | None:
    """Persist verified payment before handing a new, on-time or grace-period order off for processing."""
    if not tx_id:
        return None
    with _db_lock:
        order = get_order(order_id)
        if not order:
            return None
        od_price = int(order.get("price", 0) or 0)
        momo_exact = int(order.get("momo_exact_amount") or 0)
        amt_int = int(round(float(amount or 0)))
        valid_amt = (0 < od_price <= amount) or (momo_exact > 0 and amt_int == momo_exact and abs(float(amount) - amt_int) < 1e-4)
        if not valid_amt:
            return None
        actual_oid = str(order.get("order_id") or order_id)
        status = order.get("status")
        if status not in (*UNPAID_ORDER_STATUSES, "cancelled", "rejected"):
            return None
        existing = get_used_tx_ids().get(tx_id)
        if existing and existing.get("order_id") not in (actual_oid, order_id, order.get("draft_order_id")):
            return None
        if order.get("admin_force_rejected") or (existing and order.get("admin_rejected")):
            return None
        official_oid = promote_order_to_official_id(actual_oid)
        if not existing:
            mark_tx_used(tx_id, official_oid)
        update_order(official_oid, status="paid_review", payment_tx_id=str(tx_id), paid_amount=amount)
        # Đơn quá hạn 5 phút nhưng chưa bị Admin từ chối (tự hủy timeout) vẫn cho phép autobank kích hoạt tự động trong cửa sổ ân hạn
        eligible_statuses = (*UNPAID_ORDER_STATUSES, "cancelled")
        return "process" if not existing and on_time and status in eligible_statuses else "review"


def recover_order_payments() -> None:
    """Restore paid status from the existing ledger after an interrupted write or older failure."""
    with _db_lock:
        orders = get_orders()
        changed = False
        for payment in get_used_tx_ids().values():
            order = orders.get(payment.get("order_id"))
            if (
                order
                and not order.get("admin_rejected")
                and not order.get("admin_force_rejected")
                and not order.get("rejected_reason")
                and order.get("status") in (*UNPAID_ORDER_STATUSES, "cancelled", "rejected")
            ):
                order["status"] = "paid_review"
                changed = True
        if changed:
            save_orders(orders)



# ── CAPTION QUOTA MANAGEMENT (5 MIỄN PHÍ + MUA THÊM 10/30 CAPTION) ──────────

DB_CAPTION_QUOTAS = os.path.join(DATA_DIR, "caption_quotas.json")


def _normalize_caption_quota_keys(uid: str = "", username: str = "") -> tuple[str, str]:
    uid_clean = str(uid or "").strip()
    uname_clean = str(username or "").strip().lower().lstrip("@")
    return uid_clean, uname_clean


def get_caption_quota_info(uid: str, username: str = "") -> dict:
    import config
    free_quota = int(getattr(config, "FREE_CAPTION_QUOTA", 5))
    uid_k, uname_k = _normalize_caption_quota_keys(uid, username)
    with _db_lock:
        quotas = _load(DB_CAPTION_QUOTAS, {})
        extra_total = 0
        granted_orders = []
        seen_orders = set()
        for k in dict.fromkeys([x for x in (uid_k, uname_k) if x]):
            entry = quotas.get(k)
            if not isinstance(entry, dict):
                continue
            entry_orders = entry.get("granted_orders") or []
            if entry_orders:
                for oid in entry_orders:
                    if oid not in seen_orders:
                        seen_orders.add(oid)
                        granted_orders.append(oid)
                extra_total += int(entry.get("extra_quota", 0))
            else:
                extra_total = max(extra_total, int(entry.get("extra_quota", 0)))
        return {
            "free_quota": free_quota,
            "extra_quota": extra_total,
            "total_quota": free_quota + extra_total,
            "granted_orders": granted_orders,
        }


def add_caption_quota(uid: str, extra_captions: int, username: str = "", order_id: str = "") -> dict:
    import config
    free_quota = int(getattr(config, "FREE_CAPTION_QUOTA", 5))
    uid_k, uname_k = _normalize_caption_quota_keys(uid, username)
    primary_key = uid_k or uname_k
    if not primary_key or int(extra_captions) <= 0:
        return get_caption_quota_info(uid, username)

    with _db_lock:
        quotas = _load(DB_CAPTION_QUOTAS, {})
        # Chống cộng trùng theo order_id trên cả key uid và username
        if order_id:
            for k in (uid_k, uname_k):
                if k and isinstance(quotas.get(k), dict) and order_id in (quotas[k].get("granted_orders") or []):
                    return get_caption_quota_info(uid, username)

        entry = quotas.get(primary_key)
        if not isinstance(entry, dict):
            entry = {"uid": uid_k, "username": uname_k, "extra_quota": 0, "granted_orders": []}

        # Gộp record cũ lưu theo username nếu lần này đã có Firebase UID chuẩn
        if uid_k and uname_k and uid_k != uname_k and isinstance(quotas.get(uname_k), dict):
            old_e = quotas.pop(uname_k)
            entry["extra_quota"] = int(entry.get("extra_quota", 0)) + int(old_e.get("extra_quota", 0))
            for old_oid in (old_e.get("granted_orders") or []):
                if old_oid not in entry.setdefault("granted_orders", []):
                    entry["granted_orders"].append(old_oid)

        entry["uid"] = uid_k or entry.get("uid", "")
        entry["username"] = uname_k or entry.get("username", "")
        entry["extra_quota"] = int(entry.get("extra_quota", 0)) + int(extra_captions)
        if order_id:
            entry.setdefault("granted_orders", []).append(order_id)
        entry["updated_at"] = datetime.now().isoformat()

        quotas[primary_key] = entry
        _save(DB_CAPTION_QUOTAS, quotas)
        return {
            "free_quota": free_quota,
            "extra_quota": entry["extra_quota"],
            "total_quota": free_quota + entry["extra_quota"],
            "granted_orders": list(entry.get("granted_orders") or []),
        }


# ── PRICING MANAGEMENT (ĐỒNG BỘ WEB & TELEGRAM BOT) ───────────────────────────

DEFAULT_PRICES = {
    "locket": {"test": 5000, "6m": 40000, "1y": 60000, "ltm": 160000},
    "spotify": {"test": 5000, "6m": 40000, "1y": 60000, "ltm": 180000},
    "combo": {"6m": 65000, "1y": 99000, "ltm": 259000},
    "locket_spotify": {"6m": 65000, "1y": 99000, "ltm": 259000},
    "locket_ai": {"ltm": 250000},
    "filter_topup": {"20": 7000, "50": 17000, "100": 33000},
    "caption_pack": {"10": 5000, "30": 10000},
    "apps_addon": {"youtube": 30000, "wink": 0, "meitu": 50000, "spotify": 10000, "duolingo": 10000},
    "locket_bundle_meitu": {"6m": 49000, "1y": 90000, "ltm": 199000},
    "locket_bundle_wink": {"6m": 49000, "1y": 90000, "ltm": 189000},
    "locket_bundle_youtube": {"6m": 49000, "1y": 90000, "ltm": 189000},
    "locket_bundle_spotify": {"6m": 40000, "1y": 60000, "ltm": 180000},
    "locket_bundle_duolingo": {"6m": 25000, "1y": 45000, "ltm": 90000},
}


def _parse_locket_bundle_key(prod_key: str) -> str:
    """Trích xuất bundleId ('meitu'/'wink'/'youtube') từ mã nhóm giá 'locket_bundle_<id>'."""
    pk = str(prod_key or "").strip().lower()
    if pk.startswith("locket_bundle_"):
        return pk[len("locket_bundle_"):]
    return ""


def _is_valid_pricing_target(prod_key: str, plan_key: str | None = None) -> bool:
    """Kiểm tra product/plan hợp lệ trong bảng giá (gói chính, locket_bundle_*, filter_topup, caption_pack, apps_addon)."""
    import config
    from config import PRODUCTS
    if prod_key in PRODUCTS:
        return plan_key is None or plan_key in PRODUCTS[prod_key].get("plans", {})
    bundle_id = _parse_locket_bundle_key(prod_key)
    if bundle_id:
        bundles = getattr(config, "LOCKET_BUNDLE_PLANS", {})
        if bundle_id in bundles:
            return plan_key is None or plan_key in (bundles[bundle_id].get("plans") or {})
    if prod_key == "filter_topup":
        packs = getattr(config, "FILTER_TOPUP_PACKS", {})
        return plan_key is None or plan_key in packs
    if prod_key == "caption_pack":
        packs = getattr(config, "CAPTION_TOPUP_PACKS", {})
        return plan_key is None or plan_key in packs
    if prod_key == "apps_addon":
        amap = getattr(config, "APPS_ADDON_MAP", {})
        return plan_key is None or plan_key in amap
    return False


def get_custom_prices() -> dict:
    return _load(DB_PRICES, {})


def save_custom_prices(prices: dict):
    _save(DB_PRICES, prices)


def _apply_addon_pack_price(packs_map: dict, plan_key: str, val: int) -> None:
    if isinstance(packs_map, dict) and plan_key in packs_map and isinstance(packs_map[plan_key], dict):
        packs_map[plan_key]["price"] = val


def apply_imported_packages():
    items = get_imported_packages()
    if not isinstance(items, dict) or not items:
        return
    import config
    from config import PRODUCTS
    filter_packs = getattr(config, "FILTER_TOPUP_PACKS", {})
    for pkg_code, entry in items.items():
        if not isinstance(entry, dict):
            continue
        target_prod = str(entry.get("target_product") or "").strip()
        plan_key = str(entry.get("plan_key") or "").strip()
        try:
            price_vnd = int(entry.get("price", 0))
        except (ValueError, TypeError):
            continue
        if not target_prod or not plan_key or price_vnd < 0:
            continue
        if target_prod == "filter_topup" and isinstance(filter_packs, dict):
            filter_packs[plan_key] = {
                "label": entry.get("label") or f"Gói {plan_key} Lượt Filter AI",
                "turns": int(entry.get("turns") or (plan_key if plan_key.isdigit() else 0) or 20),
                "price": price_vnd,
                "packageCode": pkg_code,
            }
        elif target_prod in PRODUCTS and isinstance(PRODUCTS[target_prod].get("plans"), dict):
            plan_obj = {
                "label": entry.get("label") or pkg_code,
                "packageCode": pkg_code,
                "price": price_vnd,
            }
            if entry.get("durationDays"):
                plan_obj["durationDays"] = int(entry["durationDays"])
            if entry.get("priceCoin") is not None:
                plan_obj["priceCoin"] = entry["priceCoin"]
            PRODUCTS[target_prod]["plans"][plan_key] = plan_obj


def _capture_base_product_defaults() -> dict:
    import copy
    import config
    snap = {"products": copy.deepcopy(config.PRODUCTS)}
    snap["filter_topup"] = copy.deepcopy(getattr(config, "FILTER_TOPUP_PACKS", {}))
    snap["caption_pack"] = copy.deepcopy(getattr(config, "CAPTION_TOPUP_PACKS", {}))
    snap["apps_addon"] = copy.deepcopy(list(getattr(config, "_DEFAULT_APPS_ADDON_CATALOG", getattr(config, "APPS_ADDON_CATALOG", ()))))
    snap["locket_bundles"] = copy.deepcopy(getattr(config, "_DEFAULT_LOCKET_BUNDLE_PLANS", getattr(config, "LOCKET_BUNDLE_PLANS", {})))
    return snap


_BASE_PRODUCT_SNAPSHOT = _capture_base_product_defaults()


def _rebuild_addon_catalog_from_custom(prices: dict):
    """Tái tạo danh mục APPS_ADDON_CATALOG từ danh sách mặc định kết hợp tùy chỉnh & app mới của Admin."""
    import copy
    import config
    base_list = copy.deepcopy(list(_BASE_PRODUCT_SNAPSHOT.get("apps_addon") or getattr(config, "_DEFAULT_APPS_ADDON_CATALOG", ())))
    custom_addons = prices.get("apps_addon") if isinstance(prices.get("apps_addon"), dict) else {}
    rebuilt: list[dict] = []
    seen_ids: set[str] = set()
    for base_it in base_list:
        aid = str(base_it.get("id") or "").strip().lower()
        if not aid:
            continue
        seen_ids.add(aid)
        entry = custom_addons.get(aid)
        meta = entry if isinstance(entry, dict) else ({"price": entry} if entry is not None else {})
        if meta.get("deleted"):
            continue
        it = dict(base_it)
        if meta.get("price") is not None:
            try:
                p_int = int(meta["price"])
                if p_int >= 0:
                    it["price"] = p_int
            except (ValueError, TypeError):
                pass
        if meta.get("original_price") is not None:
            try:
                op = int(meta["original_price"])
                if op > 0:
                    it["original_price"] = op
                else:
                    it.pop("original_price", None)
            except (ValueError, TypeError):
                pass
        if str(meta.get("label") or "").strip():
            lbl_c = str(meta["label"]).strip()[:80]
            it["label"] = lbl_c
            it["short"] = str(meta.get("short") or (lbl_c.split(" ")[0] if len(lbl_c) > 16 else lbl_c)).strip()[:32]
        if str(meta.get("icon") or "").strip():
            it["icon"] = str(meta["icon"]).strip()[:8]
        rebuilt.append(it)

    for aid_raw, entry in custom_addons.items():
        aid = str(aid_raw or "").strip().lower()
        if not aid or aid in seen_ids or not isinstance(entry, dict):
            continue
        if entry.get("deleted"):
            continue
        try:
            p_int = max(0, int(entry.get("price") or 0))
        except (ValueError, TypeError):
            p_int = 0
        lbl_c = str(entry.get("label") or aid).strip()[:80]
        new_it = {
            "id": aid,
            "label": lbl_c,
            "short": str(entry.get("short") or (lbl_c.split(" ")[0] if len(lbl_c) > 16 else lbl_c)).strip()[:32],
            "icon": str(entry.get("icon") or "📱").strip()[:8] or "📱",
            "price": p_int,
            "is_custom": True,
        }
        if entry.get("original_price"):
            try:
                op = int(entry["original_price"])
                if op > 0:
                    new_it["original_price"] = op
            except (ValueError, TypeError):
                pass
        rebuilt.append(new_it)
        seen_ids.add(aid)

    if hasattr(config, "sync_addon_catalog"):
        config.sync_addon_catalog(rebuilt)


def apply_custom_prices():
    apply_imported_packages()
    prices = get_custom_prices()
    import config
    from config import PRODUCTS
    filter_packs = getattr(config, "FILTER_TOPUP_PACKS", {})
    caption_packs = getattr(config, "CAPTION_TOPUP_PACKS", {})
    locket_bundles = getattr(config, "LOCKET_BUNDLE_PLANS", {})
    _rebuild_addon_catalog_from_custom(prices)

    def _apply_plan_meta_to_dict(plan_obj: dict, meta: dict, p_int: int | None):
        if p_int is not None and p_int >= 0:
            plan_obj["price"] = p_int
        if meta.get("original_price") is not None:
            try:
                op = int(meta["original_price"])
                if op > 0:
                    plan_obj["original_price"] = op
                elif "original_price" in plan_obj:
                    plan_obj.pop("original_price", None)
            except (ValueError, TypeError):
                pass
        if str(meta.get("label") or "").strip():
            plan_obj["label"] = str(meta["label"]).strip()[:80]
        if "badge" in meta:
            b_val = str(meta.get("badge") or "").strip()[:36]
            if b_val:
                plan_obj["badge"] = b_val
            else:
                plan_obj.pop("badge", None)
        if isinstance(meta.get("features"), list):
            plan_obj["features"] = [str(f).strip()[:160] for f in meta["features"] if str(f).strip()][:20]

    for prod_key, plans in prices.items():
        if not isinstance(plans, dict) or prod_key == "apps_addon":
            continue
        bundle_id = _parse_locket_bundle_key(prod_key)
        for plan_key, price_val in plans.items():
            meta = price_val if isinstance(price_val, dict) else {"price": price_val}
            try:
                p_int = int(meta.get("price")) if meta.get("price") is not None else None
            except (ValueError, TypeError):
                p_int = None
            if prod_key in PRODUCTS and plan_key in PRODUCTS[prod_key].get("plans", {}):
                _apply_plan_meta_to_dict(PRODUCTS[prod_key]["plans"][plan_key], meta, p_int)
            elif bundle_id and bundle_id in locket_bundles and plan_key in (locket_bundles[bundle_id].get("plans") or {}):
                _apply_plan_meta_to_dict(locket_bundles[bundle_id]["plans"][plan_key], meta, p_int)
            elif prod_key == "filter_topup":
                if p_int is not None and p_int >= 0:
                    _apply_addon_pack_price(filter_packs, plan_key, p_int)
                if plan_key in filter_packs and str(meta.get("label") or "").strip():
                    filter_packs[plan_key]["label"] = str(meta["label"]).strip()[:80]
            elif prod_key == "caption_pack":
                if p_int is not None and p_int >= 0:
                    _apply_addon_pack_price(caption_packs, plan_key, p_int)
                if plan_key in caption_packs and str(meta.get("label") or "").strip():
                    caption_packs[plan_key]["label"] = str(meta["label"]).strip()[:80]


def get_prices() -> dict:
    """Đồng bộ giá tùy chỉnh và trả về toàn bộ cấu trúc PRODUCTS."""
    apply_custom_prices()
    from config import PRODUCTS
    return PRODUCTS


def get_all_admin_pricing() -> dict:
    """Trả về toàn bộ PRODUCTS + gói Add-ons (Filter AI, Caption VIP) + trạng thái ẩn/hiện phục vụ Admin."""
    apply_custom_prices()
    import config
    disabled_plans = set(get_system_settings().get("disabled_plans") or [])
    disabled_prods = set(get_system_settings().get("disabled_products") or [])
    combined = {}
    for pk, pv in config.PRODUCTS.items():
        p_copy = dict(pv)
        p_copy["product_enabled"] = pk not in disabled_prods
        plans_copy = {}
        for plk, plv in (pv.get("plans") or {}).items():
            pl_c = dict(plv)
            pl_c["enabled"] = (pk not in disabled_prods) and (f"{pk}:{plk}" not in disabled_plans)
            plans_copy[plk] = pl_c
        p_copy["plans"] = plans_copy
        combined[pk] = p_copy
    locket_bundles = getattr(config, "LOCKET_BUNDLE_PLANS", {})
    for bid, bdata in locket_bundles.items():
        b_prod_key = f"locket_bundle_{bid}"
        is_b_on = b_prod_key not in disabled_prods
        b_plans_copy = {}
        for plk, plv in (bdata.get("plans") or {}).items():
            pl_c = dict(plv)
            pl_c["enabled"] = is_b_on and (f"{b_prod_key}:{plk}" not in disabled_plans)
            b_plans_copy[plk] = pl_c
        combined[b_prod_key] = {
            "name": bdata.get("full_name") or f"{bdata.get('name', bid)} (Mua riêng)",
            "emoji": bdata.get("emoji", "✨"),
            "service": b_prod_key,
            "product_enabled": is_b_on,
            "description": f"Giá mua lẻ {bdata.get('name', bid)} (mục 3 Ngày & Mua thêm app sau). Khi mua KÈM Locket cùng hạn áp dụng mục 'Giá Ưu Đãi Mua Kèm Locket' ở trên.",
            "plans": b_plans_copy,
        }
    filter_packs = getattr(config, "FILTER_TOPUP_PACKS", {})
    if filter_packs:
        combined["filter_topup"] = {
            "name": "Nạp Lượt Filter AI (Studio)",
            "emoji": "🎭",
            "service": "filter_topup",
            "product_enabled": "filter_topup" not in disabled_prods,
            "description": "Các gói nạp thêm lượt chụp Filter AI trong Locket Custom Studio.",
            "plans": {
                k: {
                    "label": v.get("label", f"{k} Lượt"),
                    "packageCode": f"FILTER_{k}",
                    "price": v.get("price", 0),
                    "enabled": ("filter_topup" not in disabled_prods) and (f"filter_topup:{k}" not in disabled_plans),
                }
                for k, v in filter_packs.items()
            },
        }
    caption_packs = getattr(config, "CAPTION_TOPUP_PACKS", {})
    if caption_packs:
        combined["caption_pack"] = {
            "name": "Mua Thêm Caption VIP (Studio)",
            "emoji": "💬",
            "service": "caption_pack",
            "product_enabled": "caption_pack" not in disabled_prods,
            "description": "Gói cộng thêm slot lưu Caption cá nhân (ngoài 5 Caption miễn phí).",
            "plans": {
                k: {
                    "label": v.get("label", f"+{k} Caption"),
                    "packageCode": f"CAPTION_{k}",
                    "price": v.get("price", 0),
                    "enabled": ("caption_pack" not in disabled_prods) and (f"caption_pack:{k}" not in disabled_plans),
                }
                for k, v in caption_packs.items()
            },
        }
    addon_catalog = getattr(config, "APPS_ADDON_CATALOG", ())
    if addon_catalog or True:
        combined["apps_addon"] = {
            "name": "App Đi Kèm DNS (YouTube, Wink, Meitu...)",
            "emoji": "📱",
            "service": "apps_addon",
            "product_enabled": "apps_addon" not in disabled_prods,
            "description": "Chỉnh giá, thêm/xoá appId mới & ẩn/hiện từng App đi kèm trên Web & Bot.",
            "plans": {
                item["id"]: {
                    "label": item.get("label", item["id"]),
                    "short": item.get("short", item.get("label", item["id"])),
                    "icon": item.get("icon", "📱"),
                    "packageCode": f"APP_{item['id'].upper()}",
                    "price": int(item.get("price", 0)),
                    **({"original_price": int(item["original_price"])} if item.get("original_price") else {}),
                    **({"is_custom": True} if item.get("is_custom") else {}),
                    "enabled": ("apps_addon" not in disabled_prods) and (f"apps_addon:{item['id']}" not in disabled_plans),
                }
                for item in addon_catalog
            },
        }
    return combined


def upsert_addon_app(
    app_id: str,
    label: str,
    price: int,
    icon: str = "📱",
    short: str = "",
    original_price: int | None = None,
) -> tuple[bool, str]:
    """Thêm app đi kèm mới hoặc cập nhật thông tin một app đi kèm trong Admin."""
    import config
    aid = re.sub(r"[^a-z0-9_-]", "", str(app_id or "").strip().lower())[:32]
    if not aid or aid in ("locket", "all", "__all__"):
        return False, "appId không hợp lệ (chỉ gồm chữ thường, số, dấu '-' hoặc '_')."
    lbl_clean = str(label or "").strip()[:80]
    if not lbl_clean:
        return False, "Vui lòng nhập tên hiển thị của App."
    try:
        p_int = int(price)
        if p_int < 0:
            raise ValueError()
    except (ValueError, TypeError):
        return False, "Giá bán không hợp lệ."

    with _db_lock:
        prices = get_custom_prices()
        if "apps_addon" not in prices or not isinstance(prices["apps_addon"], dict):
            prices["apps_addon"] = {}
        cur = prices["apps_addon"].get(aid)
        entry = dict(cur) if isinstance(cur, dict) else {}
        entry.pop("deleted", None)
        entry["price"] = p_int
        entry["label"] = lbl_c = lbl_clean
        entry["short"] = str(short or (lbl_c.split(" ")[0] if len(lbl_c) > 16 else lbl_c)).strip()[:32]
        entry["icon"] = str(icon or entry.get("icon") or "📱").strip()[:8] or "📱"
        if aid not in {x.get("id") for x in getattr(config, "_DEFAULT_APPS_ADDON_CATALOG", ())}:
            entry["is_custom"] = True
        if original_price is not None:
            try:
                op = int(original_price)
                if op > 0:
                    entry["original_price"] = op
                else:
                    entry.pop("original_price", None)
            except (ValueError, TypeError):
                pass
        prices["apps_addon"][aid] = entry
        save_custom_prices(prices)
        apply_custom_prices()
        return True, f"Đã lưu app {lbl_c} ({aid})!"


def delete_addon_app(app_id: str) -> tuple[bool, str]:
    """Xóa app đi kèm (xóa hẳn nếu là app tự thêm, hoặc đánh dấu ẩn/xóa nếu là app mặc định)."""
    import config
    aid = str(app_id or "").strip().lower()
    if not aid:
        return False, "Thiếu appId cần xóa."
    default_ids = {x.get("id") for x in getattr(config, "_DEFAULT_APPS_ADDON_CATALOG", ())}
    with _db_lock:
        prices = get_custom_prices()
        addons_dict = prices.get("apps_addon") if isinstance(prices.get("apps_addon"), dict) else {}
        if aid not in default_ids and aid not in addons_dict:
            return False, "Không tìm thấy app này trong danh mục."
        if aid in default_ids:
            entry = dict(addons_dict.get(aid)) if isinstance(addons_dict.get(aid), dict) else {}
            entry["deleted"] = True
            addons_dict[aid] = entry
        else:
            addons_dict.pop(aid, None)
        prices["apps_addon"] = addons_dict
        save_custom_prices(prices)
        apply_custom_prices()
        return True, f"Đã xóa app {aid} khỏi danh mục."


def update_plan_config(
    prod_key: str,
    plan_key: str,
    price: int | None = None,
    original_price: int | None = None,
    label: str | None = None,
    badge: str | None = None,
    features: list | None = None,
    enabled: bool | None = None,
) -> bool:
    """Cập nhật đầy đủ thông tin một gói cước (giá bán, giá gốc gạch ngang, nhãn badge, tên hiển thị, tính năng mô tả, bật/tắt Web)."""
    if not _is_valid_pricing_target(prod_key, plan_key):
        return False

    with _db_lock:
        prices = get_custom_prices()
        if prod_key not in prices or not isinstance(prices[prod_key], dict):
            prices[prod_key] = {}
        cur = prices[prod_key].get(plan_key)
        entry = dict(cur) if isinstance(cur, dict) else ({"price": cur} if isinstance(cur, (int, float)) else {})

        if price is not None:
            p_int = int(price)
            if p_int < 0:
                return False
            entry["price"] = p_int
        if original_price is not None:
            entry["original_price"] = max(0, int(original_price))
        if label is not None and str(label).strip():
            entry["label"] = str(label).strip()[:80]
        if badge is not None:
            entry["badge"] = str(badge or "").strip()[:36]
        if features is not None and isinstance(features, list):
            entry["features"] = [str(f).strip()[:160] for f in features if str(f).strip()][:20]

        prices[prod_key][plan_key] = entry
        save_custom_prices(prices)
        apply_custom_prices()

        if enabled is not None:
            cfg = get_system_settings()
            dis_plans = set(cfg.get("disabled_plans") or [])
            plan_slug = f"{prod_key}:{plan_key}"
            if enabled:
                dis_plans.discard(plan_slug)
            else:
                dis_plans.add(plan_slug)
            update_system_settings({"disabled_plans": sorted(dis_plans)})
        return True


def update_plan_price(prod_key: str, plan_key: str, new_price: int) -> bool:
    if not _is_valid_pricing_target(prod_key, plan_key):
        return False
    try:
        new_price = int(new_price)
        if new_price < 0:
            return False
    except (ValueError, TypeError):
        return False

    with _db_lock:
        prices = get_custom_prices()
        if prod_key not in prices or not isinstance(prices[prod_key], dict):
            prices[prod_key] = {}
        prices[prod_key][plan_key] = new_price
        save_custom_prices(prices)
        apply_custom_prices()
        return True


def update_all_prices(price_map: dict) -> bool:
    with _db_lock:
        prices = get_custom_prices()
        for prod_key, plans in price_map.items():
            if not isinstance(plans, dict) or not _is_valid_pricing_target(prod_key):
                continue
            if prod_key not in prices or not isinstance(prices[prod_key], dict):
                prices[prod_key] = {}
            for plan_key, price_val in plans.items():
                if not _is_valid_pricing_target(prod_key, plan_key):
                    continue
                try:
                    p_int = int(price_val.get("price") if isinstance(price_val, dict) else price_val)
                    if p_int >= 0:
                        cur_entry = prices[prod_key].get(plan_key)
                        if isinstance(cur_entry, dict):
                            cur_entry["price"] = p_int
                            prices[prod_key][plan_key] = cur_entry
                        else:
                            prices[prod_key][plan_key] = p_int
                except (ValueError, TypeError):
                    pass
        save_custom_prices(prices)
        apply_custom_prices()
        return True


def apply_bulk_sale(percent: int = 0, groups: list | None = None, restore: bool = False) -> dict:
    """Áp dụng giảm giá % hàng loạt (tự lưu original_price gạch ngang) hoặc khôi phục giá gốc theo nhóm gói."""
    sel_groups = {str(g or "").strip().lower() for g in (groups or []) if str(g or "").strip()}
    if not sel_groups:
        sel_groups = {"locket", "spotify", "locket_spotify", "bundles", "topups", "jayteam"}
    pct = max(0, min(90, int(percent or 0)))
    target_prods: set[str] = set()
    if "locket" in sel_groups:
        target_prods.add("locket")
    if "spotify" in sel_groups:
        target_prods.add("spotify")
    if "locket_spotify" in sel_groups or "combo" in sel_groups:
        target_prods.add("locket_spotify")
    if "bundles" in sel_groups:
        target_prods.update(("locket_bundle_meitu", "locket_bundle_wink", "locket_bundle_youtube", "locket_bundle_spotify", "locket_bundle_duolingo"))
    if "topups" in sel_groups:
        target_prods.update(("filter_topup", "caption_pack"))

    updated_count = 0
    all_admin = get_all_admin_pricing() or {}
    with _db_lock:
        prices = get_custom_prices()
        for pk in sorted(target_prods):
            p_meta = all_admin.get(pk)
            if not isinstance(p_meta, dict):
                continue
            plans_meta = p_meta.get("plans") or {}
            if not isinstance(prices.get(pk), dict):
                prices[pk] = {}
            for plk, pl_info in plans_meta.items():
                if not isinstance(pl_info, dict):
                    continue
                cur_entry = prices[pk].get(plk)
                entry = dict(cur_entry) if isinstance(cur_entry, dict) else {"price": int(pl_info.get("price") or 0)}
                cur_p = max(0, int(entry.get("price", pl_info.get("price") or 0)))
                orig_p = max(0, int(entry.get("original_price", pl_info.get("original_price") or 0)))
                if restore:
                    if orig_p > 0:
                        entry["price"] = orig_p
                        entry["original_price"] = 0
                        prices[pk][plk] = entry
                        updated_count += 1
                else:
                    if pct <= 0:
                        continue
                    base_p = orig_p if orig_p > cur_p else cur_p
                    if base_p <= 0:
                        continue
                    new_p = int(round((base_p * (100 - pct) / 100.0) / 1000.0) * 1000)
                    new_p = max(1000, new_p)
                    entry["original_price"] = base_p
                    entry["price"] = new_p
                    prices[pk][plk] = entry
                    updated_count += 1
        save_custom_prices(prices)
        apply_custom_prices()

    jayteam_updated = False
    if "jayteam" in sel_groups:
        jt_cur = get_jayteam_ext_config(public_only=False)
        raw_settings = get_system_settings().get("jayteam_ext_package")
        raw_jt = dict(raw_settings) if isinstance(raw_settings, dict) else {}
        snap = raw_jt.get("sale_original_snapshot") if isinstance(raw_jt.get("sale_original_snapshot"), dict) else None
        if restore:
            if snap:
                jt_upd = {
                    "ios_base_4in1_price_30d": snap.get("ios_base_4in1_price_30d", jt_cur["ios_base_4in1_price_30d"]),
                    "ios_locket_only_price_30d": snap.get("ios_locket_only_price_30d", jt_cur["ios_locket_only_price_30d"]),
                    "ios_addon_price": snap.get("ios_addon_price", jt_cur["ios_addon_price"]),
                    "app_prices": dict(snap.get("app_prices") or jt_cur["app_prices"]),
                    "standalone_apps": dict(snap.get("standalone_apps") or jt_cur.get("standalone_apps") or {}),
                    "android_packages": {
                        pid: {**jt_cur["android_packages"][pid], "price": int((snap.get("android_prices") or {}).get(pid, jt_cur["android_packages"][pid]["price"]))}
                        for pid in jt_cur["android_packages"]
                    },
                }
                saved_jt = save_jayteam_ext_config(jt_upd)
                raw_after = dict(get_system_settings().get("jayteam_ext_package") or saved_jt)
                raw_after.pop("sale_original_snapshot", None)
                update_system_settings({"jayteam_ext_package": raw_after})
                jayteam_updated = True
        elif pct > 0:
            if not snap:
                snap = {
                    "ios_base_4in1_price_30d": jt_cur["ios_base_4in1_price_30d"],
                    "ios_locket_only_price_30d": jt_cur["ios_locket_only_price_30d"],
                    "ios_addon_price": jt_cur["ios_addon_price"],
                    "app_prices": dict(jt_cur["app_prices"]),
                    "standalone_apps": {
                        aid: {"enabled": bool(av.get("enabled", True)), "prices": dict(av.get("prices") or {})}
                        for aid, av in (jt_cur.get("standalone_apps") or {}).items()
                    },
                    "android_prices": {pid: int(pv["price"]) for pid, pv in jt_cur["android_packages"].items()},
                }
            def _disc(v: int) -> int:
                iv = max(0, int(v or 0))
                if iv <= 0:
                    return 0
                return max(1000, int(round((iv * (100 - pct) / 100.0) / 1000.0) * 1000))
            jt_upd = {
                "ios_base_4in1_price_30d": _disc(snap["ios_base_4in1_price_30d"]),
                "ios_locket_only_price_30d": _disc(snap["ios_locket_only_price_30d"]),
                "ios_addon_price": _disc(snap["ios_addon_price"]),
                "app_prices": {
                    aid: (_disc(v) if int(v or 0) > 0 else 0)
                    for aid, v in (snap.get("app_prices") or {}).items()
                },
                "standalone_apps": {
                    aid: {
                        "enabled": bool(sv.get("enabled", True)),
                        "prices": {dk: _disc(pv) for dk, pv in (sv.get("prices") or {}).items()},
                    }
                    for aid, sv in (snap.get("standalone_apps") or {}).items()
                },
                "android_packages": {
                    pid: {**jt_cur["android_packages"][pid], "price": _disc((snap.get("android_prices") or {}).get(pid, pv["price"]))}
                    for pid, pv in jt_cur["android_packages"].items()
                },
            }
            save_jayteam_ext_config(jt_upd)
            raw_after = dict(get_system_settings().get("jayteam_ext_package") or {})
            raw_after["sale_original_snapshot"] = snap
            update_system_settings({"jayteam_ext_package": raw_after})
            jayteam_updated = True

    return {"updated_plans": updated_count, "jayteam_updated": jayteam_updated, "restore": restore, "percent": pct}


def save_sale_batch_prices(rows: list[dict]) -> int:
    """Lưu hàng loạt (price, original_price, enabled) cho nhiều gói cước trong Khu Vực Sale."""
    saved = 0
    for row in (rows or []):
        if not isinstance(row, dict):
            continue
        pk = str(row.get("product") or "").strip()
        plk = str(row.get("plan") or "").strip()
        if not pk or not plk or not _is_valid_pricing_target(pk, plk):
            continue
        try:
            p_val = int(row["price"]) if row.get("price") not in ("", None) else None
        except (TypeError, ValueError):
            p_val = None
        orig_raw = row.get("original_price")
        try:
            orig_val = int(orig_raw) if orig_raw not in ("", None) else 0
        except (TypeError, ValueError):
            orig_val = 0
        en_val = bool(row["enabled"]) if "enabled" in row else None
        ok = update_plan_config(
            pk,
            plk,
            price=p_val,
            original_price=orig_val,
            enabled=en_val,
        )
        if ok:
            saved += 1
    return saved


def reset_default_prices() -> bool:
    import copy
    with _db_lock:
        save_custom_prices({})
        import config
        from config import PRODUCTS
        base_prods = _BASE_PRODUCT_SNAPSHOT.get("products", {})
        for pk, pv in base_prods.items():
            if pk in PRODUCTS:
                PRODUCTS[pk]["plans"] = copy.deepcopy(pv.get("plans", {}))
        filter_packs = getattr(config, "FILTER_TOPUP_PACKS", {})
        for pl, val in (_BASE_PRODUCT_SNAPSHOT.get("filter_topup", {}) or {}).items():
            if pl in filter_packs:
                filter_packs[pl] = copy.deepcopy(val)
        caption_packs = getattr(config, "CAPTION_TOPUP_PACKS", {})
        for pl, val in (_BASE_PRODUCT_SNAPSHOT.get("caption_pack", {}) or {}).items():
            if pl in caption_packs:
                caption_packs[pl] = copy.deepcopy(val)
        if hasattr(config, "sync_addon_catalog"):
            config.sync_addon_catalog(copy.deepcopy(list(_BASE_PRODUCT_SNAPSHOT.get("apps_addon") or [])))
        locket_bundles = getattr(config, "LOCKET_BUNDLE_PLANS", {})
        base_bundles = _BASE_PRODUCT_SNAPSHOT.get("locket_bundles", {}) or {}
        for bid, bdata in base_bundles.items():
            if bid in locket_bundles:
                locket_bundles[bid]["plans"] = copy.deepcopy(bdata.get("plans", {}))
        addon_map = getattr(config, "APPS_ADDON_MAP", {})
        for pk, plans in DEFAULT_PRICES.items():
            b_id = _parse_locket_bundle_key(pk)
            for pl, val in plans.items():
                if pk in PRODUCTS and pl in PRODUCTS[pk]["plans"]:
                    PRODUCTS[pk]["plans"][pl]["price"] = val
                elif b_id and b_id in locket_bundles and pl in (locket_bundles[b_id].get("plans") or {}):
                    locket_bundles[b_id]["plans"][pl]["price"] = val
                elif pk == "filter_topup":
                    _apply_addon_pack_price(filter_packs, pl, val)
                elif pk == "caption_pack":
                    _apply_addon_pack_price(caption_packs, pl, val)
                elif pk == "apps_addon" and pl in addon_map:
                    addon_map[pl]["price"] = val
        return True

# ── BANNER / THÔNG BÁO ƯU ĐÃI WEB ───────────────────────────────────────────
DEFAULT_BANNER = {
    "enabled": True,
    "tag": "✨ UY TÍN",
    "text": "Một Chữ Tín - Vạn Niềm Tin"
}

def get_banner_config() -> dict:
    cfg = _load(DB_BANNER, None)
    if not isinstance(cfg, dict):
        return DEFAULT_BANNER.copy()
    return cfg

def update_banner_config(tag: str, text: str, enabled: bool = True) -> dict:
    data = {
        "enabled": bool(enabled),
        "tag": str(tag).strip() or "🔥 HOT ƯU ĐÃI",
        "text": str(text).strip()
    }
    _save(DB_BANNER, data)
    return data


# ── CẤU HÌNH HỆ THỐNG & WEBSITE (SETTINGS) ────────────────────────────────────
DEFAULT_SETTINGS = {
    "free_enabled": True,
    "website_enabled": True,
    "maintenance_mode": False,
    "maintenance_message": "Hệ thống đang bảo trì nâng cấp định kỳ. Vui lòng quay lại sau ít phút!",
    "registration_enabled": True,
    "login_enabled": True,
    "payments_enabled": True,
    "auto_delivery_enabled": True,
    "bot_enabled": True,
    "system_notifications_enabled": True,
    "debug_mode": False,
    "error_alerts_enabled": True,
    "rate_limit_get_per_min": 60,
    "rate_limit_post_per_min": 40,
    "api_timeout_seconds": 12,
    "api_retry_count": 1,
    "bot_check_interval_sec": 2,
    "disabled_products": [],
    "disabled_plans": [],
    "disabled_features": [],
    "seo_title": "AloPremium.Shop | Nâng Cấp Locket Gold & Spotify Premium Tự Động 24/7",
    "seo_description": "Dịch vụ nâng cấp Locket Gold VIP, AI Filters, Studio & Spotify Premium tự động 24/7.",
    "seo_keywords": "locket gold, spotify premium, alopremium, locket custom studio",
    "footer_text": "AloPremium.Shop • Hệ Thống Nâng Cấp VIP Tự Động 24/7",
    "hero_notice": "",
    "menu_links": [
        {"label": "Bảng giá VIP", "href": "#pricing"},
        {"label": "Hướng dẫn iOS", "href": "/huong-dan"},
        {"label": "Tra cứu đơn", "href": "#lookup"},
    ],
    "kb_locket": {
        "label": "KB Locket",
        "url": "",
        "qr_url": "",
    },
    "zalo_group_section": {
        "badge": "CỘNG ĐỒNG CHÍNH THỨC",
        "title": "Nhóm Hỗ Trợ & Giao Lưu Zalo",
        "subtitle": "Tham gia cộng đồng Zalo chính thức của AloPremium.Shop để nhận hỗ trợ kỹ thuật 24/7, cập nhật chứng chỉ DNS iOS mới nhất và nhận quà tặng voucher độc quyền!",
        "group_url": "",
        "qr_url": "",
        "qr_title": "Zalo • Quét mã để vào nhóm",
        "qr_note": "Dùng camera iPhone hoặc quét mã trong Zalo",
        "join_btn_text": "Tham Gia Nhóm Zalo",
        "cskh_text": "Chat CSKH: 0345.222.802",
        "cskh_url": "https://zalo.me/0345222802",
        "benefits": [
            {
                "icon": "⚡",
                "title": "Hỗ Trợ Kỹ Thuật Siêu Tốc 24/7",
                "desc": "Admin & kỹ thuật viên túc trực giải đáp, hướng dẫn kích hoạt Locket Gold & Spotify từng bước.",
            },
            {
                "icon": "🔔",
                "title": "Cập Nhật Chứng Chỉ & DNS Miễn Phí",
                "desc": "Thông báo tức thời khi có bản nâng cấp cấu hình mới, đảm bảo dịch vụ thông suốt không gián đoạn.",
            },
            {
                "icon": "🎁",
                "title": "Voucher Ưu Đãi & GiveAway Định Kỳ",
                "desc": "Thành viên trong nhóm được nhận mã giảm giá lên đến 50% và tham gia tặng gói VIP miễn phí.",
            },
        ],
    },
    "custom_css": "",
    "custom_html": "",
    "brand_logo_url": "",
    "og_image_url": "",
    "og_title": "",
    "og_description": "",
    "welcome_popup": {
        "enabled": False,
        "title": "",
        "content": "",
        "start_at": "",
        "end_at": "",
        "buttons": [],
    },
    "post_purchase_gift": {
        "enabled": False,
        "prefix": "GIFT-",
        "discount_type": "pct",
        "discount_value": 20,
        "max_discount_vnd": 0,
        "uses_per_code": 1,
        "max_gifts_per_user": 1,
        "expiry_days": 7,
        "gift_title": "Một món quà dành cho bạn ♡",
        "applicable_products": [],
        "excluded_products": [],
    },
    "addon_combo_discount": {
        "enabled": True,
        "min_apps": 2,
        "discount_percent": 12,
        "two_apps_percent": 8,
        "three_apps_percent": 12,
        "hide_from_customer": True,
    },
    "bot_auto_replies": {
        "maintenance": "🔧 Bot đang tạm bảo trì để nâng cấp. Vui lòng quay lại sau ít phút hoặc liên hệ Admin!",
        "support_footer": "Hotline / Zalo CSKH: 0345.222.802 (@nguyennhuquynh28)",
    },
    "product_cards_content": {},
    "vip_info_cards_content": {},
}

DEFAULT_PRODUCT_CARDS_CONTENT = {
    "locket": {
        "id": "locket",
        "title": "Locket Gold VIP",
        "subtitle": "Mở khóa full tính năng VIP",
        "badge": "🌟 Bán chạy nhất",
        "duration_note": "Kích hoạt tự động 24/7",
        "features": [
            "Bộ Lọc DazzCam",
            "Quay có âm thanh",
            "Chụp với Idol và Cosplay",
            "Bói toán Bài Tarot",
            "Mini Game Hôm nay ăn gì",
            "Giải bài tập",
            "Meme Chụp 2 chiều",
            "Kho Filter & Khung Photobooth",
            "Tùy chỉnh Khung Widget & Caption",
        ],
    },
    "spotify": {
        "id": "spotify",
        "title": "Spotify Premium",
        "subtitle": "Nâng qua UserLocket",
        "badge": "",
        "duration_note": "Mua Spotify bên gói Locket 3day",
        "features": [
            "Mua Spotify bên gói Locket 3day",
            "Nâng qua UserLocket",
            "Chặn 100% quảng cáo âm thanh & banner",
            "Chuyển bài vô hạn, phát nhạc nền",
        ],
    },
    "locket_spotify": {
        "id": "locket_spotify",
        "title": "Combo Duo VIP",
        "subtitle": "Locket Gold + Spotify Premium",
        "badge": "🔥 Tiết Kiệm Đến 81K",
        "duration_note": "Tiết kiệm tới 81.000đ",
        "features": [
            "Full tính năng Locket Gold VIP (4K, 60s)",
            "Full Spotify Premium Lossless 0 quảng cáo",
            "Kho Khung Widget, Filter & Caption VIP",
            "Cài 1 cấu hình dùng chung cả 2 app",
        ],
    },
}


def get_system_settings() -> dict:
    cfg = _load(DB_SETTINGS, None)
    merged = {}
    for k, v in DEFAULT_SETTINGS.items():
        merged[k] = list(v) if isinstance(v, list) else (dict(v) if isinstance(v, dict) else v)
    if isinstance(cfg, dict):
        for k, v in cfg.items():
            if k in ("bot_auto_replies", "kb_locket", "zalo_group_section", "welcome_popup", "post_purchase_gift", "addon_combo_discount", "product_cards_content", "vip_info_cards_content") and isinstance(v, dict):
                merged[k].update(v)
            else:
                merged[k] = v
    return merged


def _sanitize_card_override_dict(raw: dict, default_item: dict, *, include_duration_note: bool) -> dict:
    out: dict = {}
    if "title" in raw or "name" in raw:
        val = str(raw.get("title") if "title" in raw else raw.get("name") or "").strip()[:80]
        if val:
            out["title"] = val
    if "subtitle" in raw:
        out["subtitle"] = str(raw.get("subtitle") or "").strip()[:140]
    if "badge" in raw:
        out["badge"] = str(raw.get("badge") or "").strip()[:60]
    if include_duration_note and "duration_note" in raw:
        out["duration_note"] = str(raw.get("duration_note") or "").strip()[:140]
    if isinstance(raw.get("features"), list):
        out["features"] = [str(x).strip()[:200] for x in raw["features"] if str(x or "").strip()][:20]
    return out


def get_product_cards_content() -> dict[str, dict]:
    """Lấy nội dung hiển thị 3 thẻ gói chính (Locket, Spotify, Combo Duo) đã hợp nhất cấu hình Admin."""
    cfg_map = get_system_settings().get("product_cards_content")
    if not isinstance(cfg_map, dict):
        cfg_map = {}
    out: dict[str, dict] = {}
    for cid, dft in DEFAULT_PRODUCT_CARDS_CONTENT.items():
        ov = cfg_map.get(cid) if isinstance(cfg_map.get(cid), dict) else {}
        out[cid] = {
            "id": cid,
            "title": str(ov.get("title") or dft["title"]).strip()[:80] or dft["title"],
            "subtitle": str(ov["subtitle"]).strip()[:140] if "subtitle" in ov else dft["subtitle"],
            "badge": str(ov["badge"]).strip()[:60] if "badge" in ov else dft["badge"],
            "duration_note": str(ov["duration_note"]).strip()[:140] if "duration_note" in ov else dft["duration_note"],
            "features": list(ov["features"]) if isinstance(ov.get("features"), list) else list(dft["features"]),
        }
    return out


def get_vip_info_packages_merged() -> list[dict]:
    """Lấy danh sách 4 thẻ gói VIP bổ sung (Meitu, Wink, CapCut, YouTube) đã hợp nhất cấu hình Admin."""
    import config
    cfg_map = get_system_settings().get("vip_info_cards_content")
    if not isinstance(cfg_map, dict):
        cfg_map = {}
    out: list[dict] = []
    for base in getattr(config, "VIP_INFO_PACKAGES", ()):
        cid = str(base.get("id") or "")
        ov = cfg_map.get(cid) if isinstance(cfg_map.get(cid), dict) else {}
        out.append({
            "id": cid,
            "name": str(ov.get("title") or base.get("name") or cid).strip()[:80] or base.get("name"),
            "subtitle": str(ov["subtitle"]).strip()[:140] if "subtitle" in ov else str(base.get("subtitle") or ""),
            "emoji": base.get("emoji", "✨"),
            "badge": str(ov["badge"]).strip()[:60] if "badge" in ov else str(base.get("badge") or ""),
            "accent": base.get("accent", "amber"),
            "addon_id": base.get("addon_id", cid),
            "features": list(ov["features"]) if isinstance(ov.get("features"), list) else list(base.get("features") or ()),
        })
    return out


def save_card_content_override(card_group: str, card_id: str, payload: dict | None = None, *, reset_default: bool = False) -> bool:
    """Lưu hoặc khôi phục nội dung hiển thị cho thẻ gói chính hoặc thẻ gói VIP bổ sung."""
    import config
    grp = str(card_group or "").strip().lower()
    cid = str(card_id or "").strip().lower()
    if grp == "main":
        if cid not in DEFAULT_PRODUCT_CARDS_CONTENT:
            return False
        setting_key = "product_cards_content"
        base_item = DEFAULT_PRODUCT_CARDS_CONTENT[cid]
        include_dur = True
    elif grp == "vip_info":
        vip_map = getattr(config, "VIP_INFO_PACKAGES_MAP", {})
        if cid not in vip_map:
            return False
        setting_key = "vip_info_cards_content"
        base_item = vip_map[cid]
        include_dur = False
    else:
        return False

    with _db_lock:
        cfg = get_system_settings()
        cur_map = dict(cfg.get(setting_key) or {})
        if reset_default:
            cur_map.pop(cid, None)
        else:
            clean = _sanitize_card_override_dict(payload or {}, base_item, include_duration_note=include_dur)
            cur_map[cid] = clean
        cfg[setting_key] = cur_map
        cfg["updated_at"] = datetime.now().isoformat()
        _save(DB_SETTINGS, cfg)
        return True


def get_addon_combo_config() -> dict:
    """Lấy cấu hình giảm giá combo nhiều app đi kèm (2 app = 8%, 3+ app = 12%, mặc định ẩn với khách)."""
    cfg = get_system_settings().get("addon_combo_discount")
    if isinstance(cfg, dict):
        is_legacy_default = (
            "two_apps_percent" not in cfg
            and "three_apps_percent" not in cfg
            and int(cfg.get("min_apps", 3) or 3) == 3
            and int(cfg.get("discount_percent", 15) or 0) == 15
        )
        if is_legacy_default:
            return {
                "enabled": bool(cfg.get("enabled", True)),
                "min_apps": 2,
                "discount_percent": 12,
                "two_apps_percent": 8,
                "three_apps_percent": 12,
                "hide_from_customer": bool(cfg.get("hide_from_customer", True)),
            }
        pct3 = max(0, min(80, int(cfg.get("three_apps_percent", cfg.get("discount_percent", 12)) or 0)))
        pct2 = max(0, min(80, int(cfg.get("two_apps_percent", cfg.get("discount_percent", 8)) or 0)))
        return {
            "enabled": bool(cfg.get("enabled", True)),
            "min_apps": max(2, min(10, int(cfg.get("min_apps", 2) or 2))),
            "discount_percent": pct3,
            "two_apps_percent": pct2,
            "three_apps_percent": pct3,
            "hide_from_customer": bool(cfg.get("hide_from_customer", True)),
        }
    return {
        "enabled": True,
        "min_apps": 2,
        "discount_percent": 12,
        "two_apps_percent": 8,
        "three_apps_percent": 12,
        "hide_from_customer": True,
    }


def get_locket_pair_bundle_config() -> dict:
    """Lấy bảng tổng giá ưu đãi 1 cặp Locket + 1 App cùng thời hạn (Meitu / Wink / YouTube): 6m/1y/ltm."""
    import config
    defaults = dict(getattr(config, "DEFAULT_LOCKET_PAIR_BUNDLE_PRICES", {"6m": 80000, "1y": 135000, "ltm": 340000}))
    cfg = get_system_settings().get("locket_pair_bundle_prices")
    if isinstance(cfg, dict):
        enabled = bool(cfg.get("enabled", True))
        raw_prices = cfg.get("prices") if isinstance(cfg.get("prices"), dict) else {}
    else:
        enabled = True
        raw_prices = {}
    prices_out: dict[str, int] = {}
    for pk in ("6m", "1y", "ltm"):
        raw_val = raw_prices.get(pk, defaults.get(pk, 0))
        try:
            prices_out[pk] = max(0, int(raw_val))
        except (ValueError, TypeError):
            prices_out[pk] = max(0, int(defaults.get(pk, 0)))
    return {
        "enabled": enabled,
        "prices": prices_out,
    }


def save_locket_pair_bundle_config(enabled: bool, prices: dict | None = None) -> dict:
    """Lưu cấu hình giá ưu đãi mua kèm Locket + App cùng thời hạn vào settings.json."""
    cur = get_locket_pair_bundle_config()
    merged = dict(cur["prices"])
    if isinstance(prices, dict):
        for pk in ("6m", "1y", "ltm"):
            if pk in prices and prices[pk] is not None and str(prices[pk]).strip() != "":
                try:
                    merged[pk] = max(0, int(prices[pk]))
                except (ValueError, TypeError):
                    pass
    payload = {
        "enabled": bool(enabled),
        "prices": merged,
    }
    update_system_settings({"locket_pair_bundle_prices": payload})
    return get_locket_pair_bundle_config()


def get_jayteam_ext_config(public_only: bool = False) -> dict:
    """Lấy cấu hình gói Mở Rộng JayTeam API v2.0 (iOS 4in1 + 5 App cộng thêm & Locket Android APK)."""
    import config
    dft = getattr(config, "JAYTEAM_EXT_DEFAULT_CONFIG", {}) or {}
    apps_meta = getattr(config, "JAYTEAM_EXT_APPS", ()) or ()
    and_meta = getattr(config, "JAYTEAM_ANDROID_PACKAGES", ()) or ()
    ios_pkg_map = getattr(config, "JAYTEAM_IOS_PACKAGE_MAP", {}) or {}
    raw = get_system_settings().get("jayteam_ext_package")
    ov = raw if isinstance(raw, dict) else {}

    def _safe_int(val, fallback: int, lo: int = 0) -> int:
        try:
            return max(lo, int(round(float(val))))
        except (ValueError, TypeError):
            return max(lo, int(fallback))

    ios_base_30d = _safe_int(ov.get("ios_base_4in1_price_30d", dft.get("ios_base_4in1_price_30d", 29000)), 29000, 0)
    ios_locket_only_30d = _safe_int(ov.get("ios_locket_only_price_30d", dft.get("ios_locket_only_price_30d", 19000)), 19000, 0)
    ios_addon_price = _safe_int(ov.get("ios_addon_price", dft.get("ios_addon_price", 5000)), 5000, 0)

    dft_app_prices = dict(dft.get("app_prices") or {})
    ov_app_prices = ov.get("app_prices") if isinstance(ov.get("app_prices"), dict) else {}
    app_prices: dict[str, int] = {}
    for item in apps_meta:
        aid = item["id"]
        fallback = 0 if item.get("group") == "base" else ios_addon_price
        app_prices[aid] = _safe_int(ov_app_prices.get(aid, dft_app_prices.get(aid, fallback)), fallback, 0)

    dft_durs = dft.get("durations") or {}
    ov_durs = ov.get("durations") if isinstance(ov.get("durations"), dict) else {}
    durations: dict[str, dict] = {}
    for dk in ("7d", "30d", "90d", "180d", "365d", "lifetime"):
        base_d = dft_durs.get(dk) or {"label": dk, "days": 30, "enabled": True, "multiplier": 1.0, "package_code": ios_pkg_map.get(dk, dk)}
        od = ov_durs.get(dk) if isinstance(ov_durs.get(dk), dict) else {}
        try:
            mult = max(0.05, float(od.get("multiplier", base_d.get("multiplier", 1.0))))
        except (ValueError, TypeError):
            mult = float(base_d.get("multiplier", 1.0))
        durations[dk] = {
            "id": dk,
            "package_code": str(base_d.get("package_code") or ios_pkg_map.get(dk) or dk),
            "label": str(od.get("label") or base_d.get("label") or dk).strip()[:40],
            "days": int(base_d.get("days", 30)),
            "enabled": bool(od.get("enabled", base_d.get("enabled", True))),
            "multiplier": round(mult, 2),
        }

    ov_and = ov.get("android_packages") if isinstance(ov.get("android_packages"), dict) else {}
    android_packages: dict[str, dict] = {}
    for item in and_meta:
        pid = item["id"]
        oa = ov_and.get(pid) if isinstance(ov_and.get(pid), dict) else {}
        android_packages[pid] = {
            "id": pid,
            "label": str(oa.get("label") or item["label"]).strip()[:60],
            "days": int(item["days"]),
            "enabled": bool(oa.get("enabled", item.get("default_enabled", True))),
            "price": _safe_int(oa.get("price", item["default_price"]), item["default_price"], 1000),
        }

    dft_st_prices = dict(getattr(config, "JAYTEAM_STANDALONE_DEFAULT_PRICES", {}) or {"7d": 15000, "30d": 29000, "90d": 49000, "180d": 59000, "365d": 79000, "lifetime": 119000})
    ov_standalone = ov.get("standalone_apps") if isinstance(ov.get("standalone_apps"), dict) else {}
    standalone_apps: dict[str, dict] = {}
    for item in apps_meta:
        aid = item["id"]
        os_a = ov_standalone.get(aid) if isinstance(ov_standalone.get(aid), dict) else {}
        os_prices = os_a.get("prices") if isinstance(os_a.get("prices"), dict) else {}
        prices_out = {}
        for dk in ("7d", "30d", "90d", "180d", "365d", "lifetime"):
            def_p = int(dft_st_prices.get(dk, 29000))
            if aid == "locket" and dk == "30d" and "standalone_apps" not in ov and "ios_locket_only_price_30d" in ov:
                def_p = ios_locket_only_30d
            prices_out[dk] = _safe_int(os_prices.get(dk, def_p), def_p, 1000)
        standalone_apps[aid] = {
            "id": aid,
            "label": item["label"],
            "short": item.get("short") or item["label"],
            "emoji": item["emoji"],
            "desc": item.get("desc") or "",
            "group": item.get("group", "addon"),
            "enabled": bool(os_a.get("enabled", True)),
            "prices": prices_out,
        }

    min_price = _safe_int(ov.get("min_order_price", dft.get("min_order_price", 10000)), 10000, 1000)
    combo_cap = _safe_int(ov.get("combo_cap_30d", dft.get("combo_cap_30d", 0)), 0, 0)
    legacy_enabled = bool(ov.get("legacy_migration_enabled", dft.get("legacy_migration_enabled", True)))
    legacy_fee = _safe_int(ov.get("legacy_migration_fee", dft.get("legacy_migration_fee", 10000)), 10000, 0)
    dft_up_fees = dict(dft.get("legacy_upgrade_fees") or {"7d": 0, "30d": 10000, "90d": 15000, "180d": 20000, "365d": 30000, "lifetime": 50000})
    ov_up_fees = ov.get("legacy_upgrade_fees") if isinstance(ov.get("legacy_upgrade_fees"), dict) else {}
    legacy_upgrade_fees = {
        dk: _safe_int(ov_up_fees.get(dk, dft_up_fees.get(dk, 0)), dft_up_fees.get(dk, 0), 0)
        for dk in ("7d", "30d", "90d", "180d", "365d", "lifetime")
    }

    out = {
        "api_version": "2.0",
        "enabled": bool(ov.get("enabled", dft.get("enabled", True))),
        "android_enabled": bool(ov.get("android_enabled", dft.get("android_enabled", True))),
        "legacy_migration_enabled": legacy_enabled,
        "legacy_migration_fee": legacy_fee,
        "legacy_upgrade_fees": legacy_upgrade_fees,
        "tab_label": str(ov.get("tab_label") or dft.get("tab_label") or "Gói Mở Rộng").strip()[:40],
        "title": str(ov.get("title") or dft.get("title") or "VIP Đa Ứng Dụng iOS & Locket Android").strip()[:80],
        "subtitle": str(ov.get("subtitle") or dft.get("subtitle") or "").strip()[:180],
        "badge": str(ov.get("badge") or dft.get("badge") or "API v2.0 · iOS & Android").strip()[:40],
        "min_order_price": min_price,
        "combo_cap_30d": combo_cap,
        "ios_base_4in1_price_30d": ios_base_30d,
        "ios_locket_only_price_30d": ios_locket_only_30d,
        "ios_addon_price": ios_addon_price,
        "base_apps": list(getattr(config, "JAYTEAM_BASE_4_APPS", ("locket", "youtube", "spotify", "soundcloud"))),
        "addon_apps": list(getattr(config, "JAYTEAM_ADDON_5_APPS", ("duolingo", "wink", "camscanner", "elsa", "alightmotion"))),
        "app_prices": app_prices,
        "standalone_apps": standalone_apps,
        "durations": durations,
        "android_packages": android_packages,
        "apps": [
            {
                "id": it["id"],
                "label": it["label"],
                "short": it.get("short") or it["label"],
                "emoji": it["emoji"],
                "desc": it.get("desc") or "",
                "group": it.get("group", "addon"),
                "addon_price": 0 if it.get("group") == "base" else app_prices[it["id"]],
                "price_30d": 0 if it.get("group") == "base" else app_prices[it["id"]],
            }
            for it in apps_meta
        ],
    }
    if not public_only:
        out["auto_activate_enabled"] = bool(ov.get("auto_activate_enabled", dft.get("auto_activate_enabled", True)))
        out["allow_ai_default"] = bool(ov.get("allow_ai_default", dft.get("allow_ai_default", True)))
        out["merge_apps_default"] = bool(ov.get("merge_apps_default", dft.get("merge_apps_default", True)))
    return out


def save_jayteam_ext_config(payload: dict) -> dict:
    """Lưu cấu hình gói Mở Rộng JayTeam API v2.0 vào settings.json."""
    cur = get_jayteam_ext_config(public_only=False)
    raw = payload if isinstance(payload, dict) else {}

    def _upd_int(val, fallback: int, lo: int = 0) -> int:
        if val is None or str(val).strip() == "":
            return fallback
        try:
            return max(lo, int(round(float(val))))
        except (ValueError, TypeError):
            return fallback

    merged = {
        "enabled": bool(raw.get("enabled", cur["enabled"])),
        "android_enabled": bool(raw.get("android_enabled", cur.get("android_enabled", True))),
        "auto_activate_enabled": bool(raw.get("auto_activate_enabled", cur.get("auto_activate_enabled", True))),
        "allow_ai_default": bool(raw.get("allow_ai_default", cur.get("allow_ai_default", True))),
        "merge_apps_default": bool(raw.get("merge_apps_default", cur.get("merge_apps_default", True))),
        "tab_label": str(raw.get("tab_label", cur["tab_label"]) or cur["tab_label"]).strip()[:40],
        "title": str(raw.get("title", cur["title"]) or cur["title"]).strip()[:80],
        "subtitle": str(raw.get("subtitle", cur["subtitle"]) or "").strip()[:180],
        "badge": str(raw.get("badge", cur["badge"]) or "").strip()[:40],
        "min_order_price": _upd_int(raw.get("min_order_price"), cur["min_order_price"], 1000),
        "combo_cap_30d": _upd_int(raw.get("combo_cap_30d"), cur["combo_cap_30d"], 0),
        "legacy_migration_enabled": bool(raw.get("legacy_migration_enabled", cur.get("legacy_migration_enabled", True))),
        "legacy_migration_fee": _upd_int(raw.get("legacy_migration_fee"), cur.get("legacy_migration_fee", 10000), 0),
        "legacy_upgrade_fees": dict(cur.get("legacy_upgrade_fees") or {"7d": 0, "30d": 10000, "90d": 15000, "180d": 20000, "365d": 30000, "lifetime": 50000}),
        "ios_base_4in1_price_30d": _upd_int(raw.get("ios_base_4in1_price_30d"), cur["ios_base_4in1_price_30d"], 0),
        "ios_locket_only_price_30d": _upd_int(raw.get("ios_locket_only_price_30d"), cur.get("ios_locket_only_price_30d", 19000), 0),
        "ios_addon_price": _upd_int(raw.get("ios_addon_price"), cur["ios_addon_price"], 0),
        "app_prices": dict(cur["app_prices"]),
        "standalone_apps": {
            aid: {"enabled": bool(sv.get("enabled", True)), "prices": dict(sv.get("prices") or {})}
            for aid, sv in (cur.get("standalone_apps") or {}).items()
        },
        "durations": {dk: dict(dv) for dk, dv in cur["durations"].items()},
        "android_packages": {pk: dict(pv) for pk, pv in cur["android_packages"].items()},
    }
    if isinstance(raw.get("legacy_upgrade_fees"), dict):
        for dk in list(merged["legacy_upgrade_fees"].keys()):
            if dk in raw["legacy_upgrade_fees"]:
                merged["legacy_upgrade_fees"][dk] = _upd_int(raw["legacy_upgrade_fees"][dk], merged["legacy_upgrade_fees"][dk], 0)
    if isinstance(raw.get("app_prices"), dict):
        for aid in list(merged["app_prices"].keys()):
            if aid in raw["app_prices"]:
                merged["app_prices"][aid] = _upd_int(raw["app_prices"][aid], merged["app_prices"][aid], 0)
    if isinstance(raw.get("standalone_apps"), dict):
        for aid in list(merged["standalone_apps"].keys()):
            os_in = raw["standalone_apps"].get(aid)
            if isinstance(os_in, dict):
                if "enabled" in os_in:
                    merged["standalone_apps"][aid]["enabled"] = bool(os_in["enabled"])
                pr_in = os_in.get("prices")
                if isinstance(pr_in, dict):
                    for dk in list(merged["standalone_apps"][aid]["prices"].keys()):
                        if dk in pr_in:
                            merged["standalone_apps"][aid]["prices"][dk] = _upd_int(
                                pr_in[dk], merged["standalone_apps"][aid]["prices"][dk], 1000
                            )
    if isinstance(raw.get("durations"), dict):
        for dk in list(merged["durations"].keys()):
            od = raw["durations"].get(dk)
            if isinstance(od, dict):
                if "enabled" in od:
                    merged["durations"][dk]["enabled"] = bool(od["enabled"])
                if "label" in od and str(od["label"]).strip():
                    merged["durations"][dk]["label"] = str(od["label"]).strip()[:40]
                if "multiplier" in od and str(od["multiplier"]).strip() != "":
                    try:
                        merged["durations"][dk]["multiplier"] = round(max(0.05, float(od["multiplier"])), 2)
                    except (ValueError, TypeError):
                        pass
    if isinstance(raw.get("android_packages"), dict):
        for pid in list(merged["android_packages"].keys()):
            oa = raw["android_packages"].get(pid)
            if isinstance(oa, dict):
                if "enabled" in oa:
                    merged["android_packages"][pid]["enabled"] = bool(oa["enabled"])
                if "label" in oa and str(oa["label"]).strip():
                    merged["android_packages"][pid]["label"] = str(oa["label"]).strip()[:60]
                if "price" in oa:
                    merged["android_packages"][pid]["price"] = _upd_int(oa["price"], merged["android_packages"][pid]["price"], 1000)

    update_system_settings({"jayteam_ext_package": merged})
    return get_jayteam_ext_config(public_only=False)


_LEGACY_PLAN_RANKS = {
    "7d": 1,
    "30d": 2,
    "90d": 3,
    "180d": 4,
    "365d": 5,
    "lifetime": 6,
}


def _normalize_legacy_plan_key(plan_raw: str = "", package_code: str = "", duration_days=None, package_name: str = "") -> str:
    """Chuẩn hóa mã gói cũ về 1 trong 6 bậc: 7d, 30d, 90d, 180d, 365d, lifetime (hoặc '' nếu không xác định)."""
    combined = f"{plan_raw} {package_code} {package_name}".strip().lower()
    if any(t in combined for t in ("ltm", "lifetime", "vĩnh viễn", "vinh vien", "tron doi", "trọn đời", "vv")):
        return "lifetime"
    if any(t in combined for t in ("365", "1y", "1năm", "1 năm", "1year", "1 year", "nam")):
        return "365d"
    if any(t in combined for t in ("180", "6m", "6tháng", "6 tháng", "6month")):
        return "180d"
    if any(t in combined for t in ("90", "3m", "3tháng", "3 tháng", "3month")):
        return "90d"
    if any(t in combined for t in ("30", "1m", "1tháng", "1 tháng", "1month")):
        return "30d"
    if any(t in combined for t in ("test", "t3d", "3 ngày", "3ngay", "7d", "7 ngày", "7ngay")):
        return "7d"
    try:
        d = int(duration_days) if duration_days is not None else -1
    except (ValueError, TypeError):
        d = -1
    if d == 0:
        return "lifetime"
    if d >= 300:
        return "365d"
    if d >= 150:
        return "180d"
    if d >= 60:
        return "90d"
    if d >= 20:
        return "30d"
    if d > 0:
        return "7d"
    return ""


def check_legacy_2707226_active(username: str) -> dict:
    """Kiểm tra khách cũ bên hệ thống cũ locket.2707226.xyz còn hạn và trả kèm bậc gói hiện tại."""
    from datetime import timedelta, timezone
    clean = str(username or "").strip().lower().lstrip("@")
    if not clean or len(clean) < 2:
        return {"is_legacy": False, "source": "none", "plan_key": "", "plan_rank": 0}

    now_dt = datetime.now(timezone.utc)
    legacy_products = {"locket", "spotify", "combo", "locket_spotify", "locket_ai"}
    plan_days_map = {"test": 3, "7d": 7, "30d": 30, "1m": 30, "3m": 90, "6m": 180, "1y": 365, "ltm": 0, "lifetime": 0}

    # 1. Kiểm tra trong DB đơn hàng hoàn tất của shop trước (ưu tiên gói có bậc cao nhất còn hạn)
    best_db = None
    try:
        orders = get_orders() or {}
        for od in orders.values():
            if not isinstance(od, dict) or od.get("status") != "done":
                continue
            prod = str(od.get("product") or "").strip().lower()
            if prod not in legacy_products:
                continue
            keys = {
                str(od.get(k) or "").strip().lower().lstrip("@")
                for k in ("locket_username", "account_target", "display_name", "uid", "username")
                if od.get(k)
            }
            if clean not in keys:
                continue
            pl = str(od.get("plan") or "").strip().lower()
            pl_lbl = str(od.get("plan_label") or pl or "").strip()
            p_key = _normalize_legacy_plan_key(pl, "", plan_days_map.get(pl, None), pl_lbl)
            if prod == "locket_ai" or pl in ("ltm", "lifetime"):
                p_key = "lifetime"
                cand = {
                    "is_legacy": True,
                    "source": "orders_db",
                    "package": pl_lbl or "Vĩnh Viễn",
                    "plan_key": "lifetime",
                    "plan_rank": _LEGACY_PLAN_RANKS["lifetime"],
                    "expires_at": "Vĩnh viễn",
                }
                if not best_db or cand["plan_rank"] > best_db["plan_rank"]:
                    best_db = cand
                continue
            ts_str = str(od.get("done_at") or od.get("created_at") or "").strip()
            days = plan_days_map.get(pl, 0)
            if ts_str and days > 0:
                try:
                    dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    exp_dt = dt + timedelta(days=days)
                    if exp_dt > now_dt:
                        rk = _LEGACY_PLAN_RANKS.get(p_key, 0)
                        cand = {
                            "is_legacy": True,
                            "source": "orders_db",
                            "package": pl_lbl or pl,
                            "plan_key": p_key,
                            "plan_rank": rk,
                            "expires_at": exp_dt.strftime("%Y-%m-%d %H:%M"),
                        }
                        if not best_db or cand["plan_rank"] > best_db["plan_rank"]:
                            best_db = cand
                except Exception:
                    pass
    except Exception:
        pass
    if best_db:
        return best_db

    # 2. Kiểm tra trực tiếp trên hệ thống cũ locket.2707226.xyz (GET /api/uid/check)
    try:
        import api_client as _api
        raw = _api.check_uid_details(clean, service="locket")
        parsed = _api.parse_uid_check_data(raw)
        if parsed.get("found") and parsed.get("active") and parsed.get("is_mine") is not False:
            exp_raw = str(parsed.get("expires_at") or "").strip()
            still_valid = True
            if exp_raw:
                try:
                    exp_dt = datetime.fromisoformat(exp_raw.replace("Z", "+00:00"))
                    if exp_dt.tzinfo is None:
                        exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                    still_valid = exp_dt > now_dt
                except Exception:
                    still_valid = True
            if still_valid:
                p_name = str(parsed.get("package_name") or parsed.get("package_code") or "VIP cũ")
                p_key = _normalize_legacy_plan_key(
                    "",
                    str(parsed.get("package_code") or ""),
                    parsed.get("duration_days"),
                    p_name,
                )
                return {
                    "is_legacy": True,
                    "source": "locket_2707226",
                    "package": p_name,
                    "plan_key": p_key,
                    "plan_rank": _LEGACY_PLAN_RANKS.get(p_key, 0),
                    "expires_at": exp_raw or "Vĩnh viễn",
                }
    except Exception:
        pass

    return {"is_legacy": False, "source": "none", "plan_key": "", "plan_rank": 0}


def calc_jayteam_ext_price(
    selected_apps,
    duration: str,
    cfg: dict | None = None,
    platform: str = "ios",
    legacy_active: bool = False,
    legacy_plan_key: str = "",
    ios_mode: str = "4in1",
) -> dict:
    """Tính giá bán lẻ chuẩn phía server cho JayTeam API v2.0 (hỗ trợ so sánh bậc gói khách cũ)."""
    import config
    c = cfg if isinstance(cfg, dict) else get_jayteam_ext_config(public_only=False)
    plat = str(platform or "ios").strip().lower()
    dur_raw = str(duration or "180d").strip()
    apply_legacy = bool(legacy_active and c.get("legacy_migration_enabled", True))
    base_legacy_fee = max(0, int(c.get("legacy_migration_fee", 10000))) if apply_legacy else 0
    up_fees_map = c.get("legacy_upgrade_fees") if isinstance(c.get("legacy_upgrade_fees"), dict) else {}

    def _compute_legacy_fees(target_tier_key: str) -> tuple[int, int, str]:
        if not apply_legacy:
            return 0, 0, "none"
        old_key = _normalize_legacy_plan_key(legacy_plan_key)
        old_rank = _LEGACY_PLAN_RANKS.get(old_key, 0)
        new_rank = _LEGACY_PLAN_RANKS.get(target_tier_key, 0)
        # Cùng gói hoặc chọn gói bậc <= gói đang dùng: chỉ cộng phí chuyển 10k
        if old_rank > 0 and new_rank > 0 and new_rank <= old_rank:
            return base_legacy_fee, 0, "same_plan"
        # Khác gói / nâng lên gói cao hơn (hoặc chưa rõ bậc gói cũ): 10k + phụ phí nâng gói
        extra = max(0, int(up_fees_map.get(target_tier_key, 0)))
        return base_legacy_fee, extra, "upgrade_plan"

    if plat == "android" or dur_raw.upper().startswith("ANDROID_"):
        if not c.get("android_enabled", True):
            return {"ok": False, "error": "Gói Locket Android hiện đang tạm tắt."}
        pkg_id = dur_raw.upper()
        alias_map = {
            "ANDROID": "ANDROID_180D",
            "ANDROID_1M": "ANDROID_1M",
            "ANDROID_30D": "ANDROID_1M",
            "30D": "ANDROID_1M",
            "1MONTH": "ANDROID_1M",
            "ANDROID_6M": "ANDROID_180D",
            "ANDROID_180D": "ANDROID_180D",
            "180D": "ANDROID_180D",
            "6MONTHS": "ANDROID_180D",
            "ANDROID_1Y": "ANDROID_365D",
            "ANDROID_1YEAR": "ANDROID_365D",
            "ANDROID_365D": "ANDROID_365D",
            "365D": "ANDROID_365D",
            "1YEAR": "ANDROID_365D",
            "ANDROID_VV": "ANDROID_LIFETIME",
            "ANDROID_LIFETIME": "ANDROID_LIFETIME",
            "LIFETIME": "ANDROID_LIFETIME",
        }
        pkg_id = alias_map.get(pkg_id, pkg_id)
        and_obj = (c.get("android_packages") or {}).get(pkg_id)
        if not isinstance(and_obj, dict) or not and_obj.get("enabled", True):
            return {"ok": False, "error": "Gói Locket Android đã chọn không khả dụng."}
        orig_price = max(1000, int(and_obj.get("price") or 0))
        and_tier_key = {
            "ANDROID_1M": "30d",
            "ANDROID_180D": "180d",
            "ANDROID_365D": "365d",
            "ANDROID_1YEAR": "365d",
            "ANDROID_LIFETIME": "lifetime",
        }.get(pkg_id, "lifetime")
        leg_fee, leg_up_fee, leg_mode = _compute_legacy_fees(and_tier_key)
        final_price = (leg_fee + leg_up_fee) if apply_legacy else orig_price
        return {
            "ok": True,
            "platform": "android",
            "is_android": True,
            "package_code": pkg_id,
            "service_tier": "locket",
            "apps": ["locket"],
            "addon_apps": [],
            "app_labels": ["Locket Gold VIP (Android APK)"],
            "duration": pkg_id,
            "duration_label": and_obj.get("label") or pkg_id,
            "duration_days": int(and_obj.get("days", 30)),
            "multiplier": 1.0,
            "base_price": 0 if apply_legacy else orig_price,
            "original_price": orig_price,
            "is_legacy_customer": apply_legacy,
            "legacy_plan_key": _normalize_legacy_plan_key(legacy_plan_key),
            "legacy_mode": leg_mode,
            "legacy_fee": leg_fee,
            "legacy_upgrade_fee": leg_up_fee,
            "legacy_total_fee": leg_fee + leg_up_fee,
            "addon_total": 0,
            "addon_unit_price": 0,
            "combo_cap_applied": False,
            "min_order_price": int(c.get("min_order_price") or 10000),
            "price": final_price,
        }

    raw_mode = str(ios_mode or "4in1").strip().lower()
    mode_clean = "locket" if raw_mode in ("locket", "locket_only") else ("standalone" if raw_mode in ("standalone", "single") else "4in1")
    base_4 = list(getattr(config, "JAYTEAM_BASE_4_APPS", ("locket", "youtube", "spotify", "soundcloud")))
    addon_5 = list(getattr(config, "JAYTEAM_ADDON_5_APPS", ("duolingo", "wink", "camscanner", "elsa", "alightmotion", "meitu")))
    valid_map = getattr(config, "JAYTEAM_EXT_APP_MAP", {}) or {}
    if isinstance(selected_apps, str):
        raw_list = [x.strip().lower() for x in selected_apps.split(",") if x.strip()]
    elif isinstance(selected_apps, (list, tuple, set)):
        raw_list = [str(x or "").strip().lower() for x in selected_apps if str(x or "").strip()]
    else:
        raw_list = []

    dk = dur_raw.lower()
    dur_obj = (c.get("durations") or {}).get(dk)
    if not isinstance(dur_obj, dict) or not dur_obj.get("enabled", True):
        return {"ok": False, "error": "Thời hạn đã chọn không khả dụng."}

    mult = float(dur_obj.get("multiplier", 1.0) or 1.0)
    min_price = max(1000, int(c.get("min_order_price") or 10000))
    pkg_code = str(dur_obj.get("package_code") or getattr(config, "JAYTEAM_IOS_PACKAGE_MAP", {}).get(dk) or "VIP_1MONTH")

    if mode_clean == "standalone":
        st_map = c.get("standalone_apps") if isinstance(c.get("standalone_apps"), dict) else {}
        picked_aid = next((a for a in raw_list if a in valid_map), "")
        if not picked_aid:
            return {"ok": False, "error": "Vui lòng chọn ứng dụng muốn mua lẻ."}
        st_entry = st_map.get(picked_aid)
        if not isinstance(st_entry, dict) or not st_entry.get("enabled", True):
            return {"ok": False, "error": f"Gói lẻ {picked_aid} hiện đang tạm tắt."}
        allowed_apps = [picked_aid]
        unit_p = int((st_entry.get("prices") or {}).get(dk) or c.get("ios_locket_only_price_30d", 29000))
        normal_final = max(min_price, unit_p)
        # Chỉ áp dụng ưu đãi chuyển khách cũ 2707226 khi mua gói có Locket
        allow_legacy_st = apply_legacy and (picked_aid == "locket")
        leg_fee, leg_up_fee, leg_mode = _compute_legacy_fees(dk) if allow_legacy_st else (0, 0, "none")
        final_price = (leg_fee + leg_up_fee) if allow_legacy_st else normal_final
        labels = [valid_map[picked_aid]["label"]]
        service_tier = "locket" if picked_aid == "locket" else "custom"
        return {
            "ok": True,
            "platform": "ios",
            "is_android": False,
            "ios_mode": "standalone",
            "standalone_app": picked_aid,
            "package_code": pkg_code,
            "service_tier": service_tier,
            "apps": allowed_apps,
            "addon_apps": [],
            "app_labels": labels,
            "duration": dk,
            "duration_label": dur_obj.get("label") or dk,
            "duration_days": int(dur_obj.get("days", 30)),
            "multiplier": mult,
            "base_price": 0 if allow_legacy_st else normal_final,
            "original_price": normal_final,
            "is_legacy_customer": allow_legacy_st,
            "legacy_plan_key": _normalize_legacy_plan_key(legacy_plan_key) if allow_legacy_st else "",
            "legacy_mode": leg_mode,
            "legacy_fee": leg_fee,
            "legacy_upgrade_fee": leg_up_fee,
            "legacy_total_fee": leg_fee + leg_up_fee,
            "addon_unit_price": 0,
            "addon_total": 0,
            "combo_cap_applied": False,
            "min_order_price": min_price,
            "price": final_price,
        }

    if mode_clean == "locket":
        selected_addons = []
        allowed_apps = ["locket"]
    else:
        selected_addons = [aid for aid in addon_5 if aid in raw_list]
        allowed_apps = list(base_4) + selected_addons

    base_30d = max(
        0,
        int(c.get("ios_locket_only_price_30d", 19000) if mode_clean == "locket" else c.get("ios_base_4in1_price_30d", 29000)),
    )
    addon_unit = max(0, int(c.get("ios_addon_price", 5000)))
    app_prices_map = c.get("app_prices") if isinstance(c.get("app_prices"), dict) else {}
    base_scaled = int(round((base_30d * mult) / 1000.0) * 1000)
    addon_total = sum(
        max(0, int(app_prices_map.get(aid, addon_unit)))
        for aid in selected_addons
    )
    raw_total = base_scaled + addon_total
    combo_cap = max(0, int(c.get("combo_cap_30d") or 0))
    cap_applied = False
    if combo_cap > 0 and mode_clean != "locket":
        cap_scaled = int(round((combo_cap * mult) / 1000.0) * 1000)
        if raw_total > cap_scaled:
            raw_total = cap_scaled
            cap_applied = True
    normal_final = max(min_price, raw_total)
    leg_fee, leg_up_fee, leg_mode = _compute_legacy_fees(dk)
    final_price = (leg_fee + leg_up_fee + addon_total) if apply_legacy else normal_final
    labels = [valid_map[aid]["label"] for aid in allowed_apps if aid in valid_map]
    service_tier = "locket" if mode_clean == "locket" else ("4in1" if len(selected_addons) in (0, len(addon_5)) else "custom")

    return {
        "ok": True,
        "platform": "ios",
        "is_android": False,
        "ios_mode": mode_clean,
        "package_code": pkg_code,
        "service_tier": service_tier,
        "apps": allowed_apps,
        "addon_apps": selected_addons,
        "app_labels": labels,
        "duration": dk,
        "duration_label": dur_obj.get("label") or dk,
        "duration_days": int(dur_obj.get("days", 30)),
        "multiplier": mult,
        "base_price": 0 if apply_legacy else base_scaled,
        "original_price": normal_final,
        "is_legacy_customer": apply_legacy,
        "legacy_plan_key": _normalize_legacy_plan_key(legacy_plan_key),
        "legacy_mode": leg_mode,
        "legacy_fee": leg_fee,
        "legacy_upgrade_fee": leg_up_fee,
        "legacy_total_fee": leg_fee + leg_up_fee,
        "addon_unit_price": addon_unit,
        "addon_total": addon_total,
        "combo_cap_applied": (False if apply_legacy else cap_applied),
        "min_order_price": min_price,
        "price": final_price,
    }


def update_system_settings(updates: dict) -> dict:
    if not isinstance(updates, dict):
        return get_system_settings()
    bool_keys = (
        "free_enabled", "website_enabled", "maintenance_mode",
        "registration_enabled", "login_enabled", "payments_enabled",
        "auto_delivery_enabled", "bot_enabled", "system_notifications_enabled",
        "debug_mode", "error_alerts_enabled",
    )
    with _db_lock:
        cfg = get_system_settings()
        for k in bool_keys:
            if k in updates:
                cfg[k] = bool(updates[k])

        if "maintenance_message" in updates:
            cfg["maintenance_message"] = str(updates["maintenance_message"] or "").strip()[:500] or DEFAULT_SETTINGS["maintenance_message"]
        if "seo_title" in updates:
            cfg["seo_title"] = str(updates["seo_title"] or "").strip()[:160] or DEFAULT_SETTINGS["seo_title"]
        if "seo_description" in updates:
            cfg["seo_description"] = str(updates["seo_description"] or "").strip()[:320]
        if "seo_keywords" in updates:
            cfg["seo_keywords"] = str(updates["seo_keywords"] or "").strip()[:300]
        if "footer_text" in updates:
            cfg["footer_text"] = str(updates["footer_text"] or "").strip()[:240]
        if "hero_notice" in updates:
            cfg["hero_notice"] = str(updates["hero_notice"] or "").strip()[:400]

        if "menu_links" in updates and isinstance(updates["menu_links"], list):
            clean_links = []
            for item in updates["menu_links"][:10]:
                if isinstance(item, dict) and str(item.get("label", "")).strip():
                    clean_links.append({
                        "label": str(item.get("label", "")).strip()[:40],
                        "href": str(item.get("href", "#")).strip()[:200],
                    })
            cfg["menu_links"] = clean_links

        for list_key in ("disabled_products", "disabled_plans", "disabled_features"):
            if list_key in updates and isinstance(updates[list_key], list):
                cfg[list_key] = sorted({str(x).strip() for x in updates[list_key] if str(x).strip()})[:100]

        if "brand_logo_url" in updates:
            cfg["brand_logo_url"] = str(updates["brand_logo_url"] or "").strip()[:500]
        if "og_image_url" in updates:
            cfg["og_image_url"] = str(updates["og_image_url"] or "").strip()[:500]
        if "og_title" in updates:
            cfg["og_title"] = str(updates["og_title"] or "").strip()[:160]
        if "og_description" in updates:
            cfg["og_description"] = str(updates["og_description"] or "").strip()[:320]

        if "custom_css" in updates:
            import utils
            cfg["custom_css"] = utils.sanitize_custom_css(updates["custom_css"])
        if "custom_html" in updates:
            import utils
            cfg["custom_html"] = utils.sanitize_custom_html(updates["custom_html"])

        if "kb_locket" in updates and isinstance(updates["kb_locket"], dict):
            kb = updates["kb_locket"]
            cur_kb = dict(cfg.get("kb_locket") or {})
            if "label" in kb:
                cur_kb["label"] = str(kb["label"] or "KB Locket").strip()[:40] or "KB Locket"
            if "url" in kb:
                cur_kb["url"] = str(kb["url"] or "").strip()[:300]
            if "qr_url" in kb:
                cur_kb["qr_url"] = str(kb["qr_url"] or "").strip()[:500]
            cfg["kb_locket"] = cur_kb

        if "zalo_group_section" in updates and isinstance(updates["zalo_group_section"], dict):
            zg = updates["zalo_group_section"]
            cur_zg = dict(cfg.get("zalo_group_section") or {})
            text_limits = (
                ("badge", 60), ("title", 120), ("subtitle", 400),
                ("group_url", 400), ("qr_url", 500),
                ("qr_title", 100), ("qr_note", 140),
                ("join_btn_text", 60), ("cskh_text", 80), ("cskh_url", 300),
            )
            for fk, max_len in text_limits:
                if fk in zg:
                    cur_zg[fk] = str(zg.get(fk) or "").strip()[:max_len]
            if isinstance(zg.get("benefits"), list):
                clean_ben = []
                for b_item in zg["benefits"][:5]:
                    if not isinstance(b_item, dict):
                        continue
                    b_title = str(b_item.get("title") or "").strip()[:100]
                    b_desc = str(b_item.get("desc") or "").strip()[:260]
                    b_icon = str(b_item.get("icon") or "✨").strip()[:12] or "✨"
                    if b_title or b_desc:
                        clean_ben.append({"icon": b_icon, "title": b_title, "desc": b_desc})
                if clean_ben:
                    cur_zg["benefits"] = clean_ben
            cfg["zalo_group_section"] = cur_zg

        if "welcome_popup" in updates and isinstance(updates["welcome_popup"], dict):
            wp = updates["welcome_popup"]
            cur_wp = dict(cfg.get("welcome_popup") or {})
            if "enabled" in wp:
                cur_wp["enabled"] = bool(wp["enabled"])
            if "title" in wp:
                cur_wp["title"] = str(wp["title"] or "").strip()[:140]
            if "content" in wp:
                cur_wp["content"] = str(wp["content"] or "").strip()[:2000]
            if "start_at" in wp:
                cur_wp["start_at"] = str(wp["start_at"] or "").strip()[:40]
            if "end_at" in wp:
                cur_wp["end_at"] = str(wp["end_at"] or "").strip()[:40]
            if isinstance(wp.get("buttons"), list):
                clean_btns = []
                for b_it in wp["buttons"][:6]:
                    if isinstance(b_it, dict) and str(b_it.get("label") or "").strip():
                        b_url = str(b_it.get("url") or "#").strip()[:300]
                        if not re.match(r"^(https?://|/|#)", b_url, re.I):
                            b_url = "#"
                        clean_btns.append({"label": str(b_it["label"]).strip()[:40], "url": b_url})
                cur_wp["buttons"] = clean_btns
            cfg["welcome_popup"] = cur_wp

        if "post_purchase_gift" in updates and isinstance(updates["post_purchase_gift"], dict):
            gp = updates["post_purchase_gift"]
            cur_gp = dict(cfg.get("post_purchase_gift") or {})
            if "enabled" in gp:
                cur_gp["enabled"] = bool(gp["enabled"])
            if "prefix" in gp:
                cur_gp["prefix"] = re.sub(r"[^A-Za-z0-9_-]", "", str(gp["prefix"] or "GIFT-").strip().upper())[:16] or "GIFT-"
            if "discount_type" in gp:
                cur_gp["discount_type"] = "fixed" if str(gp["discount_type"]).lower() == "fixed" else "pct"
            for int_k, lo, hi in (
                ("discount_value", 1, 10000000),
                ("max_discount_vnd", 0, 10000000),
                ("uses_per_code", 1, 1000),
                ("max_gifts_per_user", 0, 100),
                ("expiry_days", 0, 3650),
            ):
                if int_k in gp:
                    try:
                        cur_gp[int_k] = max(lo, min(hi, int(gp[int_k] or 0)))
                    except (ValueError, TypeError):
                        pass
            if cur_gp.get("discount_type") == "pct":
                cur_gp["discount_value"] = max(1, min(90, int(cur_gp.get("discount_value") or 20)))
            if "gift_title" in gp:
                cur_gp["gift_title"] = str(gp["gift_title"] or "").strip()[:140] or "Một món quà dành cho bạn ♡"
            if isinstance(gp.get("applicable_products"), list):
                cur_gp["applicable_products"] = _norm_coupon_scope(gp["applicable_products"])
            if isinstance(gp.get("excluded_products"), list):
                cur_gp["excluded_products"] = _norm_coupon_scope(gp["excluded_products"])
            cfg["post_purchase_gift"] = cur_gp

        if "addon_combo_discount" in updates and isinstance(updates["addon_combo_discount"], dict):
            ac = updates["addon_combo_discount"]
            cur_ac = dict(cfg.get("addon_combo_discount") or {})
            if "enabled" in ac:
                cur_ac["enabled"] = bool(ac["enabled"])
            if "hide_from_customer" in ac:
                cur_ac["hide_from_customer"] = bool(ac["hide_from_customer"])
            if "min_apps" in ac:
                try:
                    cur_ac["min_apps"] = max(2, min(10, int(ac["min_apps"] or 2)))
                except (ValueError, TypeError):
                    pass
            has_split_pct = ("two_apps_percent" in ac) or ("three_apps_percent" in ac)
            if "discount_percent" in ac:
                try:
                    d_pct = max(0, min(80, int(ac["discount_percent"] or 0)))
                    cur_ac["discount_percent"] = d_pct
                    if not has_split_pct:
                        cur_ac["two_apps_percent"] = d_pct
                        cur_ac["three_apps_percent"] = d_pct
                except (ValueError, TypeError):
                    pass
            if "two_apps_percent" in ac:
                try:
                    cur_ac["two_apps_percent"] = max(0, min(80, int(ac["two_apps_percent"] or 0)))
                except (ValueError, TypeError):
                    pass
            if "three_apps_percent" in ac:
                try:
                    p3 = max(0, min(80, int(ac["three_apps_percent"] or 0)))
                    cur_ac["three_apps_percent"] = p3
                    if "discount_percent" not in ac:
                        cur_ac["discount_percent"] = p3
                except (ValueError, TypeError):
                    pass
            cfg["addon_combo_discount"] = cur_ac

        if "locket_pair_bundle_prices" in updates and isinstance(updates["locket_pair_bundle_prices"], dict):
            lp = updates["locket_pair_bundle_prices"]
            cur_lp = get_locket_pair_bundle_config()
            if "enabled" in lp:
                cur_lp["enabled"] = bool(lp["enabled"])
            raw_lp_prices = lp.get("prices") if isinstance(lp.get("prices"), dict) else {}
            for pk in ("6m", "1y", "ltm"):
                if pk in raw_lp_prices and raw_lp_prices[pk] is not None and str(raw_lp_prices[pk]).strip() != "":
                    try:
                        cur_lp["prices"][pk] = max(0, min(50_000_000, int(raw_lp_prices[pk])))
                    except (ValueError, TypeError):
                        pass
            cfg["locket_pair_bundle_prices"] = cur_lp

        if "jayteam_ext_package" in updates and isinstance(updates["jayteam_ext_package"], dict):
            cfg["jayteam_ext_package"] = dict(updates["jayteam_ext_package"])

        if "bot_auto_replies" in updates and isinstance(updates["bot_auto_replies"], dict):
            ar = dict(cfg.get("bot_auto_replies") or {})
            for ak in ("maintenance", "support_footer"):
                if ak in updates["bot_auto_replies"]:
                    ar[ak] = str(updates["bot_auto_replies"][ak] or "").strip()[:600]
            cfg["bot_auto_replies"] = ar

        int_bounds = {
            "rate_limit_get_per_min": (10, 600),
            "rate_limit_post_per_min": (5, 300),
            "api_timeout_seconds": (3, 60),
            "api_retry_count": (0, 3),
            "bot_check_interval_sec": (2, 120),
        }
        for ik, (lo, hi) in int_bounds.items():
            if ik in updates:
                try:
                    val = int(updates[ik])
                    cfg[ik] = max(lo, min(hi, val))
                except (ValueError, TypeError):
                    pass

        cfg["updated_at"] = datetime.now().isoformat()
        _save(DB_SETTINGS, cfg)
        return cfg


def is_product_enabled(product: str) -> bool:
    cfg = get_system_settings()
    disabled = set(cfg.get("disabled_products") or [])
    return str(product or "") not in disabled


def is_plan_enabled(product: str, plan: str) -> bool:
    if not is_product_enabled(product):
        return False
    cfg = get_system_settings()
    disabled = set(cfg.get("disabled_plans") or [])
    return f"{product}:{plan}" not in disabled


def is_upgrade_app_enabled(app_id: str) -> bool:
    """Kiểm tra app đi kèm có được bật để mua bổ sung cho khách đã mua Locket (tách riêng khỏi cờ ẩn upsell lúc mua mới)."""
    if not is_feature_enabled("apps_upgrade"):
        return False
    cfg = get_system_settings()
    disabled = set(cfg.get("disabled_plans") or [])
    return f"apps_addon:{str(app_id or '').strip().lower()}" not in disabled


def is_upgrade_app_plan_enabled(app_id: str, plan_key: str) -> bool:
    """Kiểm tra từng mức thời hạn (6m/1y/ltm) của app nâng cấp có đang bật hay không."""
    aid = str(app_id or "").strip().lower()
    if not is_upgrade_app_enabled(aid):
        return False
    pk = str(plan_key or "").strip().lower()
    if not pk:
        return True
    cfg = get_system_settings()
    disabled = set(cfg.get("disabled_plans") or [])
    return f"locket_bundle_{aid}:{pk}" not in disabled


def is_feature_enabled(feature: str) -> bool:
    cfg = get_system_settings()
    disabled = set(cfg.get("disabled_features") or [])
    return str(feature or "") not in disabled


def is_free_tier_enabled() -> bool:
    cfg = get_system_settings()
    if "free_tier" in set(cfg.get("disabled_features") or []):
        return False
    return bool(cfg.get("free_enabled", False))


def set_free_tier_enabled(enabled: bool) -> dict:
    with _db_lock:
        cfg = get_system_settings()
        df = set(cfg.get("disabled_features") or [])
        if enabled:
            df.discard("free_tier")
        else:
            df.add("free_tier")
        return update_system_settings({
            "free_enabled": bool(enabled),
            "disabled_features": sorted(df),
        })


# ── GHI CHÚ HỖ TRỢ USER (CRM NOTES) ───────────────────────────────────────────

DB_USER_NOTES = os.path.join(DATA_DIR, "user_notes.json")


def get_all_user_notes() -> dict:
    res = _load(DB_USER_NOTES, {})
    return res if isinstance(res, dict) else {}


def set_user_note(user_id: int | str, note: str, support_status: str = "normal") -> dict:
    uid = str(user_id or "").strip()
    if not uid:
        return {}
    with _db_lock:
        notes = get_all_user_notes()
        rec = {
            "user_id": uid,
            "note": str(note or "").strip()[:1000],
            "support_status": str(support_status or "normal").strip()[:30],
            "updated_at": datetime.now().isoformat(),
        }
        notes[uid] = rec
        _save(DB_USER_NOTES, notes)
        return rec


# ── QUẢN LÝ DATABASE, BACKUP & RESTORE AN TOÀN ────────────────────────────────

DATA_DIR_PATH = DATA_DIR
BACKUPS_DIR = os.path.join(DATA_DIR_PATH, "backups")


def get_db_overview() -> dict:
    data_dir = DATA_DIR_PATH
    tables = []
    total_bytes = 0
    invalid_count = 0
    if os.path.isdir(data_dir):
        for fname in sorted(os.listdir(data_dir)):
            if not fname.endswith(".json"):
                continue
            fpath = os.path.join(data_dir, fname)
            if not os.path.isfile(fpath):
                continue
            sz = os.path.getsize(fpath)
            total_bytes += sz
            mtime = datetime.fromtimestamp(os.path.getmtime(fpath)).isoformat()
            rec_count = 0
            valid = True
            err_msg = ""
            try:
                with open(fpath, "r", encoding="utf-8") as f:
                    obj = json.load(f)
                if isinstance(obj, (dict, list)):
                    rec_count = len(obj)
                else:
                    rec_count = 1
            except Exception as e:
                valid = False
                invalid_count += 1
                err_msg = str(e)
            tables.append({
                "name": fname,
                "size_bytes": sz,
                "size_kb": round(sz / 1024.0, 2),
                "records": rec_count,
                "valid_json": valid,
                "error": err_msg,
                "updated_at": mtime,
            })
    is_persistent_mount = False
    try:
        is_persistent_mount = bool(os.name != "nt" and os.path.ismount(data_dir))
    except Exception:
        is_persistent_mount = False
    pg_info = pg_sync.get_status()
    pg_active = bool(pg_info.get("enabled") and pg_info.get("connected"))
    on_render = bool(os.getenv("RENDER") or os.getenv("RENDER_SERVICE_ID"))
    storage_mode = (
        "cloud_postgres" if pg_active
        else (
            "persistent_disk" if is_persistent_mount
            else ("render_ephemeral_warning" if on_render else "local_filesystem")
        )
    )
    engine_label = (
        f"JSON + {pg_info.get('provider') or 'PostgreSQL'} Cloud Sync"
        if pg_active
        else "JSON File Store (Thread-Safe RLock + Atomic Replace)"
    )
    return {
        "engine": engine_label,
        "data_dir": data_dir,
        "is_persistent_mount": is_persistent_mount,
        "on_render": on_render,
        "storage_mode": storage_mode,
        "cloud_sync": pg_info,
        "connected": os.path.isdir(data_dir) and invalid_count == 0,
        "invalid_files": invalid_count,
        "total_tables": len(tables),
        "total_bytes": total_bytes,
        "total_kb": round(total_bytes / 1024.0, 2),
        "tables": tables,
        "backups": list_db_backups(),
    }


def list_db_backups() -> list[dict]:
    if not os.path.isdir(BACKUPS_DIR):
        return []
    items = []
    for fname in sorted(os.listdir(BACKUPS_DIR), reverse=True):
        if not fname.endswith(".zip"):
            continue
        fpath = os.path.join(BACKUPS_DIR, fname)
        if not os.path.isfile(fpath):
            continue
        items.append({
            "filename": fname,
            "size_bytes": os.path.getsize(fpath),
            "size_kb": round(os.path.getsize(fpath) / 1024.0, 2),
            "created_at": datetime.fromtimestamp(os.path.getmtime(fpath)).isoformat(),
        })
    return items[:50]


def create_db_backup(actor: str = "system", label: str = "manual") -> dict:
    import zipfile
    import re as _re
    os.makedirs(BACKUPS_DIR, exist_ok=True)
    safe_label = _re.sub(r"[^a-zA-Z0-9_-]", "", str(label or "manual"))[:24] or "manual"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    fname = f"backup_{stamp}_{safe_label}.zip"
    zpath = os.path.join(BACKUPS_DIR, fname)

    file_count = 0
    with _db_lock:
        with zipfile.ZipFile(zpath, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            if os.path.isdir(DATA_DIR_PATH):
                for jf in sorted(os.listdir(DATA_DIR_PATH)):
                    if jf.endswith(".json"):
                        full = os.path.join(DATA_DIR_PATH, jf)
                        if os.path.isfile(full):
                            zf.write(full, arcname=jf)
                            file_count += 1
            meta = {
                "created_at": datetime.now().isoformat(),
                "actor": str(actor or "system"),
                "label": safe_label,
                "file_count": file_count,
            }
            zf.writestr("_backup_meta.json", json.dumps(meta, ensure_ascii=False, indent=2))

    return {
        "filename": fname,
        "size_bytes": os.path.getsize(zpath),
        "size_kb": round(os.path.getsize(zpath) / 1024.0, 2),
        "file_count": file_count,
        "created_at": datetime.now().isoformat(),
    }


def resolve_safe_backup_path(filename: str) -> str | None:
    fn = os.path.basename(str(filename or "").strip())
    if not fn or not fn.endswith(".zip") or ".." in fn or "/" in fn or "\\" in fn:
        return None
    base = os.path.abspath(BACKUPS_DIR)
    full = os.path.abspath(os.path.join(base, fn))
    try:
        if os.path.commonpath([base, full]) != base:
            return None
    except Exception:
        return None
    return full if os.path.isfile(full) else None


def restore_db_backup(
    filename: str,
    actor: str = "superadmin",
    restore_admin_accounts: bool = False,
) -> tuple[bool, str, dict]:
    import zipfile
    import admin_security

    zpath = resolve_safe_backup_path(filename)
    if not zpath:
        return False, "File sao lưu không tồn tại hoặc tên file không hợp lệ.", {}

    protected_files = {
        "audit_logs.json",
        "revoked_tokens.json",
        "auth_bruteforce.json",
    }
    if not restore_admin_accounts:
        protected_files.add("admin_accounts.json")

    parsed_files: dict[str, bytes] = {}
    skipped_files: list[str] = []
    try:
        with zipfile.ZipFile(zpath, "r") as zf:
            for member in zf.namelist():
                base_name = os.path.basename(member)
                if not base_name or base_name == "_backup_meta.json" or member.endswith("/"):
                    continue
                if "/" in member or "\\" in member or not base_name.endswith(".json"):
                    continue
                if base_name in protected_files:
                    skipped_files.append(base_name)
                    continue
                raw = zf.read(member)
                json.loads(raw.decode("utf-8"))  # Kiểm tra JSON hợp lệ trước khi đụng dữ liệu thật
                parsed_files[base_name] = raw
    except Exception as e:
        return False, f"File sao lưu bị lỗi hoặc không hợp lệ: {e}", {}

    if not parsed_files and not skipped_files:
        return False, "File sao lưu không chứa bảng dữ liệu JSON nào.", {}

    # Bắt buộc sao lưu trạng thái hiện tại trước khi khôi phục
    pre_backup = create_db_backup(actor=actor, label="pre_restore")

    sec_lock = admin_security.security_lock()
    with sec_lock:
        with _db_lock:
            for fname, raw_bytes in parsed_files.items():
                if fname in protected_files:
                    continue
                target = os.path.join(DATA_DIR_PATH, fname)
                with tempfile.NamedTemporaryFile(
                    mode="wb", dir=DATA_DIR_PATH, delete=False
                ) as tf:
                    tmp = tf.name
                    try:
                        tf.write(raw_bytes)
                        tf.close()
                        os.replace(tmp, target)
                        try:
                            pg_sync.enqueue_json_sync(
                                target,
                                json.loads(raw_bytes.decode("utf-8")),
                                data_dir=DATA_DIR_PATH,
                            )
                        except Exception:
                            pass
                    finally:
                        if not tf.closed:
                            tf.close()
                        if os.path.exists(tmp):
                            os.unlink(tmp)
            try:
                apply_custom_prices()
            except Exception:
                pass
            try:
                admin_security.sync_env_super_admin()
            except Exception:
                pass
    pg_sync.flush(timeout=5.0)

    return True, f"Đã khôi phục {len(parsed_files)} bảng dữ liệu (đã bảo vệ {len(skipped_files)} file bảo mật, tự sao lưu trước đó vào {pre_backup['filename']}).", {
        "restored_files": sorted(parsed_files.keys()),
        "skipped_protected_files": sorted(skipped_files),
        "pre_restore_backup": pre_backup["filename"],
    }


# ── ĐỒNG BỘ TÍNH NĂNG & GÓI CƯỚC TỪ WEB CHỦ (locket.2707226.xyz) ─────────────

def get_upstream_sync_state() -> dict:
    cfg = _load(DB_UPSTREAM_SYNC, None)
    return cfg if isinstance(cfg, dict) else {}


def save_upstream_sync_state(state: dict) -> dict:
    with _db_lock:
        data = dict(state or {})
        _save(DB_UPSTREAM_SYNC, data)
        return data


def get_imported_packages() -> dict:
    cfg = _load(DB_IMPORTED_PACKAGES, None)
    return cfg if isinstance(cfg, dict) else {}


def upsert_imported_package(pkg_code: str, entry: dict) -> dict:
    code_clean = str(pkg_code or "").strip().upper()
    if not code_clean:
        return {}
    with _db_lock:
        items = get_imported_packages()
        rec = dict(entry or {})
        rec["packageCode"] = code_clean
        rec["updated_at"] = datetime.now().isoformat()
        items[code_clean] = rec
        _save(DB_IMPORTED_PACKAGES, items)
        apply_custom_prices()
        return rec


# ── KHO ẢNH MẪU & MIÊU TẢ TÍNH NĂNG LOCKET GOLD (CHỈ ADMIN QUẢN LÝ) ──────────

DB_LOCKET_SHOWCASE = os.path.join(DATA_DIR, "locket_showcase.json")


def get_showcase_upload_dir() -> str:
    base_dir = DATA_DIR_PATH or DATA_DIR
    up_dir = os.path.join(base_dir, "uploads", "showcase")
    os.makedirs(up_dir, exist_ok=True)
    return up_dir


def save_showcase_media_bytes(filename: str, raw_bytes: bytes) -> str:
    """Lưu file ảnh showcase xuống DATA_DIR và đồng bộ lên Postgres Cloud (nếu bật)."""
    up_dir = get_showcase_upload_dir()
    safe_name = os.path.basename(str(filename or "").strip())
    fpath = os.path.join(up_dir, safe_name)
    with open(fpath, "wb") as f_out:
        f_out.write(raw_bytes)
    pg_sync.enqueue_media_upsert(safe_name, raw_bytes)
    return fpath


def resolve_safe_showcase_media_path(filename: str) -> str | None:
    fn = os.path.basename(str(filename or "").strip())
    if not fn or ".." in fn or "/" in fn or "\\" in fn:
        return None
    ext = os.path.splitext(fn)[1].lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        return None
    base = os.path.abspath(get_showcase_upload_dir())
    full = os.path.abspath(os.path.join(base, fn))
    try:
        if os.path.commonpath([base, full]) != base:
            return None
    except Exception:
        return None
    return full if os.path.isfile(full) else None


def get_locket_showcase(include_inactive: bool = False) -> list[dict]:
    items = _load(DB_LOCKET_SHOWCASE, [])
    if not isinstance(items, list):
        return []
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        if not include_inactive and not it.get("active", True):
            continue
        out.append(dict(it))
    out.sort(key=lambda x: (int(x.get("order", 999) or 999), str(x.get("created_at") or "")))
    return out


def save_locket_showcase_item(payload: dict, actor: str = "admin") -> dict:
    import uuid
    with _db_lock:
        items = _load(DB_LOCKET_SHOWCASE, [])
        if not isinstance(items, list):
            items = []

        item_id = str(payload.get("id") or "").strip()
        title = str(payload.get("title") or "").strip()[:120]
        category = str(payload.get("category") or "Tính năng nổi bật").strip()[:60]
        description = str(payload.get("description") or "").strip()[:1200]
        image_url = str(payload.get("image_url") or "").strip()[:500]
        active = bool(payload.get("active", True))
        try:
            order_val = max(1, min(9999, int(payload.get("order") or (len(items) + 1))))
        except (TypeError, ValueError):
            order_val = len(items) + 1

        now_iso = datetime.now().isoformat()
        existing_idx = next((i for i, x in enumerate(items) if isinstance(x, dict) and x.get("id") == item_id), None)
        if existing_idx is not None:
            rec = dict(items[existing_idx])
            rec.update({
                "title": title,
                "category": category,
                "description": description,
                "image_url": image_url,
                "order": order_val,
                "active": active,
                "updated_at": now_iso,
                "updated_by": str(actor or "admin"),
            })
            items[existing_idx] = rec
        else:
            rec = {
                "id": f"sc_{uuid.uuid4().hex[:10]}",
                "title": title,
                "category": category,
                "description": description,
                "image_url": image_url,
                "order": order_val,
                "active": active,
                "created_at": now_iso,
                "updated_at": now_iso,
                "created_by": str(actor or "admin"),
            }
            items.append(rec)

        _save(DB_LOCKET_SHOWCASE, items)
        return rec


def delete_locket_showcase_item(item_id: str) -> tuple[bool, dict | None]:
    target_id = str(item_id or "").strip()
    if not target_id:
        return False, None
    with _db_lock:
        items = _load(DB_LOCKET_SHOWCASE, [])
        if not isinstance(items, list):
            return False, None
        removed = None
        kept = []
        for it in items:
            if isinstance(it, dict) and it.get("id") == target_id and removed is None:
                removed = dict(it)
            else:
                kept.append(it)
        if removed is None:
            return False, None
        _save(DB_LOCKET_SHOWCASE, kept)

        # Dọn file ảnh local trong showcase nếu không còn mục nào dùng lại ảnh này
        img_u = str(removed.get("image_url") or "").strip()
        if img_u.startswith("/api/showcase_media/"):
            fname = os.path.basename(img_u)
            still_used = any(
                isinstance(x, dict) and str(x.get("image_url") or "").strip() == img_u
                for x in kept
            )
            if not still_used:
                fpath = resolve_safe_showcase_media_path(fname)
                if fpath and os.path.isfile(fpath):
                    try:
                        os.unlink(fpath)
                        pg_sync.enqueue_media_delete(fname)
                    except OSError:
                        pass
        return True, removed


# ── LỊCH SỬ TRỪ / HOÀN COIN CTV (WEB CHÍNH) ──────────────────────────────────

def _clean_coin_number(val) -> float | int:
    try:
        num = round(float(val or 0), 2)
    except (TypeError, ValueError):
        return 0
    return int(num) if num == int(num) else num


def get_coin_history() -> dict:
    raw = _load(DB_COIN_HISTORY, {})
    if not isinstance(raw, dict):
        raw = {}
    events = raw.get("events")
    if not isinstance(events, list):
        events = []
    reconciled_sigs = raw.get("reconciled_uid_sigs")
    if not isinstance(reconciled_sigs, list):
        reconciled_sigs = []
    return {
        "events": events,
        "last_balance": raw.get("last_balance"),
        "last_deposited_vnd": raw.get("last_deposited_vnd"),
        "last_snapshot_at": raw.get("last_snapshot_at"),
        "reconciled_uid_sigs": reconciled_sigs,
    }


def _save_coin_history(state: dict) -> None:
    _save(DB_COIN_HISTORY, state)


def record_coin_tx(
    action: str,
    coin_delta: float,
    service: str = "locket",
    package_code: str = "",
    package_name: str = "",
    uid: str = "",
    username: str = "",
    order_id: str = "",
    source: str = "system",
    note: str = "",
    tx_id: str = "",
    created_at: str = "",
    extra_apps: list = None,
) -> dict:
    """Ghi nhận một biến động Coin (trừ, hoàn, tặng 0đ, nạp) vào coin_history.json."""
    act = str(action or "deduct").strip().lower()
    delta = _clean_coin_number(coin_delta)
    if act in ("deduct", "activate", "renew", "upgrade", "web_direct_deduct") and delta > 0:
        delta = _clean_coin_number(-delta)
    elif act in ("refund", "topup", "deposit", "web_direct_credit") and delta < 0:
        delta = _clean_coin_number(abs(delta))
    elif delta == 0 and act in ("deduct", "activate", "renew"):
        act = "free"

    now_iso = str(created_at or "").strip() or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    clean_uid = str(uid or "").strip()
    clean_svc = str(service or "locket").strip().lower()
    clean_pkg = str(package_code or "").strip().upper()
    clean_oid = str(order_id or "").strip()
    clean_tid = str(tx_id or "").strip()
    if not clean_tid:
        if clean_oid:
            clean_tid = f"{act}:{clean_oid}:{clean_svc}:{clean_pkg}"
        else:
            clean_tid = f"{act}:{now_iso}:{clean_svc}:{clean_uid or username}"

    entry = {
        "id": clean_tid,
        "action": act,
        "coin_delta": delta,
        "coin_amount": _clean_coin_number(abs(delta)),
        "service": clean_svc,
        "package_code": clean_pkg,
        "package_name": str(package_name or "").strip(),
        "uid": clean_uid,
        "username": str(username or "").strip(),
        "order_id": clean_oid,
        "source": str(source or "system").strip(),
        "note": str(note or "").strip(),
        "created_at": now_iso,
        "extra_apps": list(extra_apps) if isinstance(extra_apps, list) else [],
    }

    with _db_lock:
        state = get_coin_history()
        events = state["events"]
        for existing in events:
            if not isinstance(existing, dict):
                continue
            if existing.get("id") == clean_tid:
                return existing
        events.insert(0, entry)
        events.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
        if len(events) > 2000:
            events = events[:2000]
        state["events"] = events
        _save_coin_history(state)
    return entry


def reconcile_coin_balance_snapshot(
    current_balance,
    total_deposited_vnd=None,
    unlogged_upstream_coin: float = 0,
    seen_uid_sigs: list = None,
) -> dict:
    """Đối soát số dư Coin hiện tại trên web chính với các biến động đã ghi nhận."""
    if current_balance is None:
        return get_coin_history()
    cur_bal = _clean_coin_number(current_balance)
    cur_dep = None
    if total_deposited_vnd is not None:
        try:
            cur_dep = int(round(float(total_deposited_vnd)))
        except (TypeError, ValueError):
            cur_dep = None

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    with _db_lock:
        state = get_coin_history()
        prev_bal = state.get("last_balance")
        prev_at = str(state.get("last_snapshot_at") or "").strip()
        prev_dep = state.get("last_deposited_vnd")

        merged_sigs = list(dict.fromkeys([str(s) for s in (state.get("reconciled_uid_sigs") or []) if s]))
        if isinstance(seen_uid_sigs, list):
            for sig in seen_uid_sigs:
                s_val = str(sig or "").strip()
                if s_val and s_val not in merged_sigs:
                    merged_sigs.append(s_val)
        if len(merged_sigs) > 3000:
            merged_sigs = merged_sigs[-3000:]

        if prev_bal is not None and prev_at:
            ledger_delta = 0.0
            for ev in state["events"]:
                if not isinstance(ev, dict):
                    continue
                if ev.get("source") == "snapshot_reconcile":
                    continue
                if str(ev.get("created_at") or "") > prev_at:
                    ledger_delta += float(ev.get("coin_delta") or 0)

            expected = _clean_coin_number(float(prev_bal) + ledger_delta - float(unlogged_upstream_coin or 0))
            residual = _clean_coin_number(cur_bal - expected)
            if abs(residual) >= 0.01:
                if residual < 0:
                    act = "web_direct_deduct"
                    note = f"Biến động trừ trực tiếp trên web chính (trước {prev_bal} → sau {cur_bal} Coin)"
                else:
                    dep_increased = (cur_dep is not None and prev_dep is not None and cur_dep > prev_dep)
                    act = "topup" if dep_increased else "web_direct_credit"
                    if dep_increased:
                        note = f"Nạp thêm +{cur_dep - prev_dep:,}đ trên web chính (Tổng nạp: {cur_dep:,}đ)"
                    else:
                        note = f"Cộng / hoàn Coin trực tiếp trên web chính (trước {prev_bal} → sau {cur_bal} Coin)"

                events = state["events"]
                events.insert(0, {
                    "id": f"reconcile:{now_iso}:{cur_bal}",
                    "action": act,
                    "coin_delta": residual,
                    "coin_amount": _clean_coin_number(abs(residual)),
                    "service": "ctv_wallet",
                    "package_code": "TOPUP" if act == "topup" else "WEB_CHU",
                    "package_name": "Nạp Coin Web Chính" if act == "topup" else "Giao dịch trực tiếp Web Chính",
                    "uid": "",
                    "username": "",
                    "order_id": "",
                    "source": "snapshot_reconcile",
                    "note": note,
                    "created_at": now_iso,
                    "extra_apps": [],
                })
                events.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
                state["events"] = events[:2000]

        state["last_balance"] = cur_bal
        if cur_dep is not None:
            state["last_deposited_vnd"] = cur_dep
        state["last_snapshot_at"] = now_iso
        state["reconciled_uid_sigs"] = merged_sigs
        _save_coin_history(state)
        return state


# ── CTV CẤP 2 NỘI BỘ (/ctv2) & MÃ GIẢM GIÁ CTV2 ────────────────────────────

DB_CTV2 = os.path.join(DATA_DIR, "ctv2.json")
_DEFAULT_DB_CTV2 = DB_CTV2


def _ctv2_path() -> str:
    if DB_CTV2 != _DEFAULT_DB_CTV2:
        return DB_CTV2
    orders_dir = os.path.dirname(DB_ORDERS) or DATA_DIR
    return os.path.join(orders_dir, "ctv2.json")


def _default_ctv2_state() -> dict:
    return {"seq": 0, "accounts": {}, "coupons": {}, "orders": []}


def _load_ctv2() -> dict:
    raw = _load(_ctv2_path(), None)
    if not isinstance(raw, dict):
        return _default_ctv2_state()
    return {
        "seq": int(raw.get("seq") or 0),
        "accounts": raw.get("accounts") if isinstance(raw.get("accounts"), dict) else {},
        "coupons": raw.get("coupons") if isinstance(raw.get("coupons"), dict) else {},
        "orders": raw.get("orders") if isinstance(raw.get("orders"), list) else [],
    }


def _save_ctv2(state: dict) -> None:
    _save(_ctv2_path(), state)


def get_ctv2_overview() -> dict:
    with _db_lock:
        st = _load_ctv2()
        if _purge_expired_code_map(st.get("coupons")) > 0:
            _save_ctv2(st)
        accounts = sorted(
            [dict(a) for a in st["accounts"].values() if isinstance(a, dict)],
            key=lambda x: str(x.get("created_at") or ""),
            reverse=True,
        )
        coupons = sorted(
            [dict(c) for c in st["coupons"].values() if isinstance(c, dict)],
            key=lambda x: str(x.get("created_at") or ""),
            reverse=True,
        )
        orders = list(st["orders"])[:60]
        total_orders = sum(int(a.get("orders_count") or 0) for a in accounts)
        approved_orders = sum(int(a.get("approved_count") or 0) for a in accounts)
        revenue_vnd = sum(int(a.get("total_paid_vnd") or 0) for a in accounts)
        active_coupons = sum(1 for c in coupons if c.get("active", True))
        total_discounted = sum(int(c.get("total_discounted_vnd") or 0) for c in coupons)
        return {
            "stats": {
                "total_ctv2": len(accounts),
                "approved_orders": approved_orders,
                "total_orders": total_orders,
                "revenue_vnd": revenue_vnd,
                "active_coupons": active_coupons,
                "total_coupons": len(coupons),
                "total_discounted_vnd": total_discounted,
            },
            "accounts": accounts,
            "coupons": coupons,
            "orders": orders,
        }


def create_ctv2_account(
    name: str,
    login_code: str = "",
    initial_balance_vnd: int = 0,
    initial_credits: int = 0,
    note: str = "",
) -> dict:
    import random
    clean_name = str(name or "").strip()[:80]
    if len(clean_name) < 2:
        raise ValueError("Tên CTV Cấp 2 phải có ít nhất 2 ký tự.")
    with _db_lock:
        st = _load_ctv2()
        next_seq = int(st.get("seq") or 0) + 1
        while f"CTV2_{next_seq}" in st["accounts"]:
            next_seq += 1
        cid = f"CTV2_{next_seq}"

        raw_code = re.sub(r"[^A-Za-z0-9_-]", "", str(login_code or "").strip().upper())[:32]
        if len(raw_code) < 4:
            chars = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
            raw_code = "CTV2-" + "".join(random.choices(chars, k=6))
        for existing in st["accounts"].values():
            if str((existing or {}).get("login_code") or "").upper() == raw_code:
                raise ValueError(f"Mã đăng nhập '{raw_code}' đã tồn tại!")

        rec = {
            "id": cid,
            "name": clean_name,
            "login_code": raw_code,
            "balance_vnd": max(0, int(initial_balance_vnd or 0)),
            "credits": max(0, int(initial_credits or 0)),
            "orders_count": 0,
            "approved_count": 0,
            "customers_count": 0,
            "total_paid_vnd": 0,
            "active": True,
            "note": str(note or "").strip()[:200],
            "created_at": datetime.now().isoformat(),
        }
        st["seq"] = next_seq
        st["accounts"][cid] = rec
        _save_ctv2(st)
        return dict(rec)


def update_ctv2_account(
    ctv2_id: str,
    *,
    amount_vnd_delta: int = 0,
    credits_delta: int = 0,
    active: bool | None = None,
    name: str | None = None,
    note: str | None = None,
    new_login_code: str | None = None,
) -> dict | None:
    cid = str(ctv2_id or "").strip().upper()
    with _db_lock:
        st = _load_ctv2()
        rec = st["accounts"].get(cid)
        if not isinstance(rec, dict):
            return None
        if amount_vnd_delta:
            rec["balance_vnd"] = max(0, int(rec.get("balance_vnd") or 0) + int(amount_vnd_delta))
        if credits_delta:
            rec["credits"] = max(0, int(rec.get("credits") or 0) + int(credits_delta))
        if active is not None:
            rec["active"] = bool(active)
        if name is not None and str(name).strip():
            rec["name"] = str(name).strip()[:80]
        if note is not None:
            rec["note"] = str(note).strip()[:200]
        if new_login_code is not None:
            nc = re.sub(r"[^A-Za-z0-9_-]", "", str(new_login_code).strip().upper())[:32]
            if len(nc) < 4:
                raise ValueError("Mã đăng nhập mới tối thiểu 4 ký tự.")
            for k, other in st["accounts"].items():
                if k != cid and str((other or {}).get("login_code") or "").upper() == nc:
                    raise ValueError(f"Mã đăng nhập '{nc}' đã trùng với CTV2 khác!")
            rec["login_code"] = nc
        rec["updated_at"] = datetime.now().isoformat()
        _save_ctv2(st)
        return dict(rec)


def delete_ctv2_account(ctv2_id: str) -> bool:
    cid = str(ctv2_id or "").strip().upper()
    with _db_lock:
        st = _load_ctv2()
        if cid in st["accounts"]:
            del st["accounts"][cid]
            _save_ctv2(st)
            return True
        return False


def save_ctv2_coupon(payload: dict) -> dict:
    code = re.sub(r"[^A-Za-z0-9_-]", "", str((payload or {}).get("code") or "").strip().upper())[:32]
    if len(code) < 2:
        raise ValueError("Mã giảm giá CTV2 phải có ít nhất 2 ký tự.")
    d_type = "fixed" if str(payload.get("discount_type") or "pct").lower() == "fixed" else "pct"
    d_val = max(1, int(payload.get("discount_value") or 10))
    if d_type == "pct":
        d_val = min(90, d_val)
    with _db_lock:
        st = _load_ctv2()
        prev = st["coupons"].get(code) if isinstance(st["coupons"].get(code), dict) else {}
        rec = {
            "code": code,
            "discount_type": d_type,
            "discount_value": d_val,
            "max_discount_vnd": max(0, int(payload.get("max_discount_vnd") or 0)),
            "min_order_vnd": max(0, int(payload.get("min_order_vnd") or 0)),
            "bonus_ai_credits": max(0, int(payload.get("bonus_ai_credits") or 0)),
            "bonus_vip_days": max(0, int(payload.get("bonus_vip_days") or 0)),
            "target_ctv2_id": str(payload.get("target_ctv2_id") or "").strip().upper(),
            "max_uses": max(0, int(payload.get("max_uses") or 0)),
            "max_uses_per_ctv2": max(0, int(payload.get("max_uses_per_ctv2") or 0)),
            "expires_at": str(payload.get("expires_at") or "").strip()[:32],
            "note": str(payload.get("note") or "").strip()[:160],
            "used_count": int(prev.get("used_count") or 0),
            "used_by": dict(prev.get("used_by") or {}) if isinstance(prev.get("used_by"), dict) else {},
            "total_discounted_vnd": int(prev.get("total_discounted_vnd") or 0),
            "active": bool(prev.get("active", True)),
            "created_at": prev.get("created_at") or datetime.now().isoformat(),
            "updated_at": datetime.now().isoformat(),
        }
        st["coupons"][code] = rec
        _save_ctv2(st)
        return dict(rec)


def toggle_ctv2_coupon(code: str) -> dict | None:
    c_u = str(code or "").strip().upper()
    with _db_lock:
        st = _load_ctv2()
        rec = st["coupons"].get(c_u)
        if not isinstance(rec, dict):
            return None
        rec["active"] = not bool(rec.get("active", True))
        rec["updated_at"] = datetime.now().isoformat()
        _save_ctv2(st)
        return dict(rec)


def delete_ctv2_coupon(code: str) -> bool:
    c_u = str(code or "").strip().upper()
    with _db_lock:
        st = _load_ctv2()
        if c_u in st["coupons"]:
            del st["coupons"][c_u]
            _save_ctv2(st)
            return True
        return False


def verify_ctv2_login(login_code: str) -> dict | None:
    code_clean = re.sub(r"[^A-Za-z0-9_-]", "", str(login_code or "").strip().upper())
    if not code_clean:
        return None
    with _db_lock:
        st = _load_ctv2()
        for rec in st["accounts"].values():
            if isinstance(rec, dict) and str(rec.get("login_code") or "").upper() == code_clean:
                if not rec.get("active", True):
                    return {"blocked": True, "name": rec.get("name", "")}
                orders = [o for o in st["orders"] if isinstance(o, dict) and o.get("ctv2_id") == rec.get("id")][:30]
                return {"account": dict(rec), "orders": orders}
        return None


def check_ctv2_coupon(code: str, ctv2_id: str, orig_price: int) -> dict:
    import utils
    c_u = str(code or "").strip().upper()
    cid = str(ctv2_id or "").strip().upper()
    if not c_u:
        return {"ok": False, "error": "Vui lòng nhập mã giảm giá CTV2."}
    with _db_lock:
        st = _load_ctv2()
        if _purge_expired_code_map(st.get("coupons")) > 0:
            _save_ctv2(st)
        c = st["coupons"].get(c_u)
        if not isinstance(c, dict) or not c.get("active", True):
            return {"ok": False, "error": f"Mã '{c_u}' không tồn tại, đã hết hạn hoặc đang bị khóa."}
        target = str(c.get("target_ctv2_id") or "").strip().upper()
        if target and target != cid:
            return {"ok": False, "error": f"Mã '{c_u}' chỉ áp dụng cho CTV2 {target}."}
        ex_dt = utils._parse_dt_bound(c.get("expires_at", ""), end_of_day=True)
        if ex_dt and utils._now_vn_naive() > ex_dt:
            return {"ok": False, "error": f"Mã '{c_u}' đã hết hạn."}
        min_ord = int(c.get("min_order_vnd") or 0)
        if min_ord > 0 and orig_price < min_ord:
            return {"ok": False, "error": f"Đơn tối thiểu {utils.fmt_price(min_ord)}."}
        max_u = int(c.get("max_uses") or 0)
        if max_u > 0 and int(c.get("used_count") or 0) >= max_u:
            return {"ok": False, "error": f"Mã '{c_u}' đã hết lượt sử dụng."}
        per_ctv = int(c.get("max_uses_per_ctv2") or 0)
        used_by = c.get("used_by") if isinstance(c.get("used_by"), dict) else {}
        if per_ctv > 0 and cid and int(used_by.get(cid) or 0) >= per_ctv:
            return {"ok": False, "error": f"Bạn đã dùng hết {per_ctv} lượt mã '{c_u}'."}

        d_type = str(c.get("discount_type") or "pct")
        d_val = int(c.get("discount_value") or 0)
        max_d = int(c.get("max_discount_vnd") or 0)
        if d_type == "fixed":
            disc = d_val
        else:
            disc = int(orig_price * (d_val / 100.0))
            if max_d > 0:
                disc = min(disc, max_d)
        disc = min(disc, max(0, orig_price - 1000))
        final_p = max(1000, orig_price - disc)
        return {
            "ok": True,
            "code": c_u,
            "discount_amount": disc,
            "final_price": final_p,
            "bonus_ai_credits": int(c.get("bonus_ai_credits") or 0),
            "bonus_vip_days": int(c.get("bonus_vip_days") or 0),
        }


def record_ctv2_order(
    ctv2_id: str,
    username: str,
    package_code: str,
    platform: str,
    allowed_apps: list[str],
    orig_price: int,
    final_price: int,
    discount_amount: int,
    coupon_code: str,
    dns_link: str,
    expires_at: str = "",
) -> dict | None:
    cid = str(ctv2_id or "").strip().upper()
    with _db_lock:
        st = _load_ctv2()
        rec = st["accounts"].get(cid)
        if not isinstance(rec, dict) or not rec.get("active", True):
            return None
        cur_bal = int(rec.get("balance_vnd") or 0)
        if cur_bal < final_price:
            return None
        rec["balance_vnd"] = cur_bal - final_price
        rec["orders_count"] = int(rec.get("orders_count") or 0) + 1
        rec["approved_count"] = int(rec.get("approved_count") or 0) + 1
        rec["total_paid_vnd"] = int(rec.get("total_paid_vnd") or 0) + final_price

        existing_users = {
            str(o.get("username") or "").lower()
            for o in st["orders"]
            if isinstance(o, dict) and o.get("ctv2_id") == cid
        }
        if str(username or "").lower() not in existing_users:
            rec["customers_count"] = int(rec.get("customers_count") or 0) + 1

        if coupon_code and coupon_code in st["coupons"]:
            cp = st["coupons"][coupon_code]
            cp["used_count"] = int(cp.get("used_count") or 0) + 1
            cp["total_discounted_vnd"] = int(cp.get("total_discounted_vnd") or 0) + discount_amount
            ub = cp.get("used_by") if isinstance(cp.get("used_by"), dict) else {}
            ub[cid] = int(ub.get(cid) or 0) + 1
            cp["used_by"] = ub

        entry = {
            "id": f"C2O_{int(datetime.now().timestamp())}",
            "ctv2_id": cid,
            "ctv2_name": rec.get("name", cid),
            "username": username,
            "package_code": package_code,
            "platform": platform,
            "allowed_apps": list(allowed_apps or []),
            "orig_price": orig_price,
            "final_price": final_price,
            "discount_amount": discount_amount,
            "coupon_code": coupon_code,
            "dns_link": dns_link,
            "expires_at": expires_at,
            "created_at": datetime.now().isoformat(),
        }
        st["orders"].insert(0, entry)
        st["orders"] = st["orders"][:500]
        _save_ctv2(st)
        return {"order": entry, "account": dict(rec)}


# Tự động đồng bộ bảng giá tuỳ chỉnh ngay khi nạp module
try:
    apply_custom_prices()
except Exception:
    pass
