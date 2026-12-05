"""
database.py – Quản lý dữ liệu JSON (đơn hàng, thống kê, người dùng, mã giảm giá)
"""

import json
import os
import re
import tempfile
import threading
from datetime import datetime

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


def update_order(order_id: str, *, expected_statuses=None, **kwargs) -> bool:
    with _db_lock:
        orders = get_orders()
        order = orders.get(order_id)
        if not order or (
            expected_statuses is not None and order.get("status") not in expected_statuses
        ):
            return False
        order.update(kwargs)
        save_orders(orders)
        return True


def get_order(order_id: str) -> dict | None:
    return get_orders().get(order_id)


def get_user_orders(user_id: int) -> list:
    return [o for o in get_orders().values() if o.get("user_id") == user_id]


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
            # Tự động đồng bộ các user đã từng đặt đơn hàng từ trước
            orders = get_orders()
            for o in orders.values():
                uid = str(o.get("user_id"))
                if uid and uid not in users:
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

def get_codes() -> dict:
    return _load(DB_CODES, {})


def save_codes(codes: dict):
    _save(DB_CODES, codes)


def add_codes_batch(code_list: list, discount_pct: int, max_uses: int = 0) -> list:
    with _db_lock:
        codes = get_codes()
        created = []
        now_iso = datetime.now().isoformat()
        for code in code_list:
            code_clean = (code or "").strip().upper()
            if len(code_clean) >= 2:
                data = {
                    "code": code_clean,
                    "discount_pct": discount_pct,
                    "max_uses": max_uses,
                    "used_count": 0,
                    "created_at": now_iso,
                    "active": True,
                }
                codes[code_clean] = data
                created.append(data)
        save_codes(codes)
        return created


def add_code(code: str, discount_pct: int, max_uses: int = 0) -> dict:
    code_clean = (code or "").strip().upper()
    if not code_clean:
        return {}
    with _db_lock:
        codes = get_codes()
        data = {
            "code": code_clean,
            "discount_pct": discount_pct,
            "max_uses": max_uses,
            "used_count": 0,
            "created_at": datetime.now().isoformat(),
            "active": True,
        }
        codes[code_clean] = data
        save_codes(codes)
        return data


def del_code(code: str) -> bool:
    with _db_lock:
        codes = get_codes()
        code_clean = code.strip().upper()
        if code_clean in codes:
            del codes[code_clean]
            save_codes(codes)
            return True
        return False


def get_code(code: str) -> dict | None:
    codes = get_codes()
    return codes.get(code.strip().upper())


def use_code(code: str) -> bool:
    with _db_lock:
        codes = get_codes()
        code_clean = code.strip().upper()
        if code_clean in codes:
            item = codes[code_clean]
            if item.get("max_uses", 0) > 0 and item.get("used_count", 0) >= item["max_uses"]:
                return False
            item["used_count"] = item.get("used_count", 0) + 1
            save_codes(codes)
            return True
        return False


# ── SEARCH / FIND ─────────────────────────────────────────────────────────────

def find_all(query: str) -> dict:
    """
    Tìm kiếm theo: telegram id, username, order_id, uid locket/spotify
    """
    q = query.strip().lower()
    q_oid = re.sub(r"^order[_\-\s]*", "", q).strip()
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
        if (q in oid_low or
            (q_oid and q_oid in oid_low) or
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


def register_order_payment(order_id: str, tx_id: str, amount: float, *, on_time: bool) -> str | None:
    """Persist verified payment before handing a new, on-time or grace-period order off for processing."""
    if not tx_id:
        return None
    with _db_lock:
        order = get_order(order_id)
        if not order or not (0 < order.get("price", 0) <= amount):
            return None
        status = order.get("status")
        if status not in (*UNPAID_ORDER_STATUSES, "cancelled", "rejected"):
            return None
        existing = get_used_tx_ids().get(tx_id)
        if existing and existing.get("order_id") != order_id:
            return None
        if not existing:
            mark_tx_used(tx_id, order_id)
        update_order(order_id, status="paid_review", payment_tx_id=str(tx_id), paid_amount=amount)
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
            if order and order.get("status") in (*UNPAID_ORDER_STATUSES, "cancelled", "rejected"):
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
}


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


def apply_custom_prices():
    apply_imported_packages()
    prices = get_custom_prices()
    import config
    from config import PRODUCTS
    filter_packs = getattr(config, "FILTER_TOPUP_PACKS", {})
    caption_packs = getattr(config, "CAPTION_TOPUP_PACKS", {})

    for prod_key, plans in prices.items():
        if not isinstance(plans, dict):
            continue
        for plan_key, price_val in plans.items():
            try:
                p_int = int(price_val.get("price") if isinstance(price_val, dict) else price_val)
            except (ValueError, TypeError):
                continue
            if p_int < 0:
                continue
            if prod_key in PRODUCTS and plan_key in PRODUCTS[prod_key].get("plans", {}):
                PRODUCTS[prod_key]["plans"][plan_key]["price"] = p_int
            elif prod_key == "filter_topup":
                _apply_addon_pack_price(filter_packs, plan_key, p_int)
            elif prod_key == "caption_pack":
                _apply_addon_pack_price(caption_packs, plan_key, p_int)


def get_prices() -> dict:
    """Đồng bộ giá tùy chỉnh và trả về toàn bộ cấu trúc PRODUCTS."""
    apply_custom_prices()
    from config import PRODUCTS
    return PRODUCTS


def get_all_admin_pricing() -> dict:
    """Trả về toàn bộ PRODUCTS + gói Add-ons (Filter AI, Caption VIP) phục vụ Admin quản lý giá."""
    apply_custom_prices()
    import config
    combined = {}
    for pk, pv in config.PRODUCTS.items():
        combined[pk] = pv
    filter_packs = getattr(config, "FILTER_TOPUP_PACKS", {})
    if filter_packs:
        combined["filter_topup"] = {
            "name": "Nạp Lượt Filter AI (Studio)",
            "emoji": "🎭",
            "service": "filter_topup",
            "description": "Các gói nạp thêm lượt chụp Filter AI trong Locket Custom Studio.",
            "plans": {
                k: {
                    "label": v.get("label", f"{k} Lượt"),
                    "packageCode": f"FILTER_{k}",
                    "price": v.get("price", 0),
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
            "description": "Gói cộng thêm slot lưu Caption cá nhân (ngoài 5 Caption miễn phí).",
            "plans": {
                k: {
                    "label": v.get("label", f"+{k} Caption"),
                    "packageCode": f"CAPTION_{k}",
                    "price": v.get("price", 0),
                }
                for k, v in caption_packs.items()
            },
        }
    return combined


def update_plan_price(prod_key: str, plan_key: str, new_price: int) -> bool:
    import config
    from config import PRODUCTS
    valid = (
        (prod_key in PRODUCTS and plan_key in PRODUCTS[prod_key].get("plans", {}))
        or (prod_key == "filter_topup" and plan_key in getattr(config, "FILTER_TOPUP_PACKS", {}))
        or (prod_key == "caption_pack" and plan_key in getattr(config, "CAPTION_TOPUP_PACKS", {}))
    )
    if not valid:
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
    import config
    from config import PRODUCTS
    filter_packs = getattr(config, "FILTER_TOPUP_PACKS", {})
    caption_packs = getattr(config, "CAPTION_TOPUP_PACKS", {})
    with _db_lock:
        prices = get_custom_prices()
        for prod_key, plans in price_map.items():
            if not isinstance(plans, dict):
                continue
            is_valid_prod = (prod_key in PRODUCTS) or prod_key in ("filter_topup", "caption_pack")
            if not is_valid_prod:
                continue
            if prod_key not in prices or not isinstance(prices[prod_key], dict):
                prices[prod_key] = {}
            for plan_key, price_val in plans.items():
                valid_plan = (
                    (prod_key in PRODUCTS and plan_key in PRODUCTS[prod_key].get("plans", {}))
                    or (prod_key == "filter_topup" and plan_key in filter_packs)
                    or (prod_key == "caption_pack" and plan_key in caption_packs)
                )
                if not valid_plan:
                    continue
                try:
                    p_int = int(price_val.get("price") if isinstance(price_val, dict) else price_val)
                    if p_int >= 0:
                        prices[prod_key][plan_key] = p_int
                except (ValueError, TypeError):
                    pass
        save_custom_prices(prices)
        apply_custom_prices()
        return True


def reset_default_prices() -> bool:
    with _db_lock:
        save_custom_prices({})
        import config
        from config import PRODUCTS
        filter_packs = getattr(config, "FILTER_TOPUP_PACKS", {})
        caption_packs = getattr(config, "CAPTION_TOPUP_PACKS", {})
        for pk, plans in DEFAULT_PRICES.items():
            for pl, val in plans.items():
                if pk in PRODUCTS and pl in PRODUCTS[pk]["plans"]:
                    PRODUCTS[pk]["plans"][pl]["price"] = val
                elif pk == "filter_topup":
                    _apply_addon_pack_price(filter_packs, pl, val)
                elif pk == "caption_pack":
                    _apply_addon_pack_price(caption_packs, pl, val)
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
    "bot_auto_replies": {
        "maintenance": "🔧 Bot đang tạm bảo trì để nâng cấp. Vui lòng quay lại sau ít phút hoặc liên hệ Admin!",
        "support_footer": "Hotline / Zalo CSKH: 0345.222.802 (@nguyennhuquynh28)",
    },
}


def get_system_settings() -> dict:
    cfg = _load(DB_SETTINGS, None)
    merged = {}
    for k, v in DEFAULT_SETTINGS.items():
        merged[k] = list(v) if isinstance(v, list) else (dict(v) if isinstance(v, dict) else v)
    if isinstance(cfg, dict):
        for k, v in cfg.items():
            if k == "bot_auto_replies" and isinstance(v, dict):
                merged["bot_auto_replies"].update(v)
            else:
                merged[k] = v
    return merged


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
    on_render = bool(os.getenv("RENDER") or os.getenv("RENDER_SERVICE_ID"))
    storage_mode = (
        "persistent_disk" if is_persistent_mount
        else ("render_ephemeral_warning" if on_render else "local_filesystem")
    )
    return {
        "engine": "JSON File Store (Thread-Safe RLock + Atomic Replace)",
        "data_dir": data_dir,
        "is_persistent_mount": is_persistent_mount,
        "on_render": on_render,
        "storage_mode": storage_mode,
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
                    except OSError:
                        pass
        return True, removed

# Tự động đồng bộ bảng giá tuỳ chỉnh ngay khi nạp module
try:
    apply_custom_prices()
except Exception:
    pass
