"""
utils.py – Các hàm tiện ích dùng chung
"""

import config
import random
import re
import string
import unicodedata
from datetime import datetime, timedelta, timezone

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
    """Tạo mã đơn tạm thời chờ chuyển khoản (TMPxxxxxx) — chỉ cấp số ALO1, ALO2... sau khi khách đã chuyển khoản."""
    chars = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
    try:
        import database as db
        orders = db.get_orders()
        for _ in range(20):
            cand = "TMP" + "".join(random.choices(chars, k=6))
            if cand not in orders and not db.get_order(cand):
                return cand
    except Exception:
        pass
    return "TMP" + "".join(random.choices(chars, k=6))


def fmt_price(price: int) -> str:
    """Định dạng giá tiền VNĐ: 99000 → 99.000đ"""
    return f"{price:,}đ".replace(",", ".")

def sanitize_custom_css(raw_css: str, max_len: int = 20000) -> str:
    """Làm sạch Custom CSS để chống thoát thẻ </style> hoặc chèn script/tags."""
    s = str(raw_css or "")[:max_len]
    s = re.sub(r"<\s*/?\s*(?:style|script|iframe)\b[^>]*>", "/* blocked */", s, flags=re.I)
    s = re.sub(r"</\s*style", "/* blocked */", s, flags=re.I)
    s = re.sub(r"expression\s*\(", "/* blocked */(", s, flags=re.I)
    s = re.sub(r"javascript\s*:", "/* blocked */:", s, flags=re.I)
    return s.strip()


def sanitize_custom_html(raw_html: str, max_len: int = 20000) -> str:
    """Tự động lọc bỏ <script>, <iframe>, on*= và javascript: khỏi Custom HTML."""
    s = str(raw_html or "")[:max_len]
    for tag in ("script", "iframe", "object", "embed", "form", "base", "meta", "link"):
        s = re.sub(rf"<\s*{tag}\b[^>]*>[\s\S]*?<\s*/\s*{tag}\s*>", "", s, flags=re.I)
        s = re.sub(rf"<\s*/?\s*{tag}\b[^>]*>", "", s, flags=re.I)
    s = re.sub(r"\s+on[a-z]+\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s>]+)", "", s, flags=re.I)
    s = re.sub(r"(href|src|action|xlink:href)\s*=\s*([\"']?)\s*(?:javascript|vbscript|data:text/html)\s*:[^\"'>\s]*\2", r'\1="#"', s, flags=re.I)
    return s.strip()


def _now_vn_naive() -> datetime:
    """Thời gian hiện tại theo múi giờ Việt Nam (UTC+7, naive) để khớp với input datetime-local."""
    return datetime.now(timezone(timedelta(hours=7))).replace(tzinfo=None)


def _parse_dt_bound(raw: str, end_of_day: bool = False):
    s = str(raw or "").strip()
    if not s:
        return None
    try:
        if len(s) == 10 and s[4] == "-" and s[7] == "-":
            dt = datetime.fromisoformat(s + ("T23:59:59" if end_of_day else "T00:00:00"))
        else:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is not None:
                dt = dt.astimezone(timezone(timedelta(hours=7))).replace(tzinfo=None)
        return dt
    except Exception:
        return None


COUPON_SCOPE_LABELS = {
    "test": "Gói Test 3 Ngày",
    "locket": "Locket Gold VIP",
    "all_in_one": "ALL IN ONE",
    "locket_with_addon": "Locket kèm Meitu/Spotify/YTB",
    "locket_meitu": "Locket + Meitu",
    "locket_youtube": "Locket + YouTube",
    "meitu": "Meitu VIP",
    "youtube": "YouTube Premium",
    "spotify": "Spotify Premium",
    "duolingo": "Duolingo Super",
    "locket_spotify": "Combo Duo VIP",
    "combo": "Combo Duo VIP",
    "apps_upgrade": "Mua App đi kèm",
    "jayteam_ext": "ComBo Vip iOS/APK (JayTeam)",
    "filter_topup": "Nạp Filter AI",
    "caption_pack": "Mua Caption VIP",
}


def format_coupon_scope_names(keys) -> str:
    """Chuyển danh sách mã gói thành tên tiếng Việt dễ đọc."""
    names = []
    seen = set()
    for raw in (keys or []):
        k = str(raw or "").strip().lower()
        if not k:
            continue
        label = COUPON_SCOPE_LABELS.get(k, k)
        if label not in seen:
            seen.add(label)
            names.append(label)
    return ", ".join(names)


def resolve_coupon_order_tags(
    product: str = "",
    plan: str = "",
    addon_apps=None,
    standalone_app: str = "",
    is_all_in_one: bool = False,
) -> tuple[set[str], set[str], bool]:
    """
    Trả về (allow_tags, exclude_tags, is_test) dùng thống nhất để đối chiếu
    applicable_products (Chỉ áp dụng) và excluded_products (Không áp dụng).
    """
    import config
    prod_norm = str(product or "").strip().lower()
    plan_norm = str(plan or "").strip().lower()
    st_app = str(standalone_app or "").strip().lower()
    addon_clean = {str(a or "").strip().lower() for a in (addon_apps or []) if str(a or "").strip()}
    bundle_pool = ("meitu", "spotify", "youtube", "duolingo")
    paid_bundle_apps = {a for a in addon_clean if a in bundle_pool}
    if st_app in bundle_pool:
        paid_bundle_apps.add(st_app)

    aio_flag = bool(is_all_in_one) or (prod_norm == "all_in_one")
    is_test = bool(plan_norm) and (
        plan_norm in ("test", "test_3d", "trial", "3d", "3day")
        or bool(getattr(config, "is_test_trial_plan", lambda *_: False)(plan_norm, ""))
    )

    allow_tags: set[str] = set()
    exclude_tags: set[str] = set()
    if is_test:
        allow_tags.add("test")
        exclude_tags.add("test")

    if aio_flag:
        allow_tags.update({"all_in_one", "locket_with_addon", "apps_upgrade"})
        allow_tags.update(paid_bundle_apps)
        exclude_tags.update({"all_in_one", "locket_with_addon", "apps_upgrade"})
        exclude_tags.update(paid_bundle_apps)
        if "locket" in addon_clean:
            allow_tags.add("locket")
            exclude_tags.add("locket")
        if "meitu" in paid_bundle_apps:
            allow_tags.add("locket_meitu")
        if "youtube" in paid_bundle_apps:
            allow_tags.add("locket_youtube")
        if "spotify" in paid_bundle_apps:
            allow_tags.update({"locket_spotify", "combo"})
    elif st_app:
        # Gói lẻ trên Web (Meitu/YouTube/Spotify/Duolingo): không gắn nhãn 'locket' vào exclude_tags
        # để chặn nhầm khi Admin chỉ muốn chặn Locket Gold.
        allow_tags.update({st_app, "locket_with_addon", "apps_upgrade"})
        exclude_tags.add(st_app)
        if prod_norm and prod_norm != "locket":
            allow_tags.add(prod_norm)
            exclude_tags.add(prod_norm)
        if st_app == "meitu":
            allow_tags.add("locket_meitu")
        elif st_app == "youtube":
            allow_tags.add("locket_youtube")
        elif st_app == "spotify":
            allow_tags.update({"locket_spotify", "combo"})
    else:
        if prod_norm:
            allow_tags.add(prod_norm)
            exclude_tags.add(prod_norm)
        if prod_norm in ("combo", "locket_spotify"):
            allow_tags.update({"combo", "locket_spotify", "spotify"})
            exclude_tags.update({"combo", "locket_spotify", "spotify"})
        if paid_bundle_apps:
            allow_tags.update({"locket_with_addon", "apps_upgrade"})
            allow_tags.update(paid_bundle_apps)
            exclude_tags.update({"locket_with_addon", "apps_upgrade"})
            exclude_tags.update(paid_bundle_apps)
            if "meitu" in paid_bundle_apps:
                allow_tags.add("locket_meitu")
                exclude_tags.add("locket_meitu")
            if "youtube" in paid_bundle_apps:
                allow_tags.add("locket_youtube")
                exclude_tags.add("locket_youtube")
            if "spotify" in paid_bundle_apps:
                allow_tags.update({"locket_spotify", "combo"})
                exclude_tags.update({"locket_spotify", "combo"})

    return allow_tags, exclude_tags, is_test


def check_and_apply_coupon(
    code: str,
    original_price: int,
    product: str = "",
    user_key: str = "",
    addon_apps=None,
    standalone_app: str = "",
    plan: str = "",
    is_all_in_one: bool = False,
) -> dict:
    """
    Kiểm tra mã giảm giá (từ DB: hỗ trợ giảm % / VNĐ, giảm tối đa, đơn tối thiểu, hạn dùng,
    chỉ áp dụng cho gói / không áp dụng cho gói, lượt/khách).
    Trả về dict: {"ok": bool, "code": str, "discount_amount": int, "final_price": int, "desc": str, "error": str}
    """
    code_clean = (code or "").strip().upper()
    if not code_clean:
        return {"ok": False, "error": "Vui lòng nhập mã giảm giá."}

    try:
        import database as db
        db_item = db.get_code(code_clean)
        if db_item and db_item.get("active", True):
            now_dt = _now_vn_naive()
            st_dt = _parse_dt_bound(db_item.get("starts_at", ""), end_of_day=False)
            if st_dt and now_dt < st_dt:
                return {"ok": False, "error": f"Mã '{code_clean}' chưa tới thời gian áp dụng."}
            ex_dt = _parse_dt_bound(db_item.get("expires_at", ""), end_of_day=True)
            if ex_dt and now_dt > ex_dt:
                return {"ok": False, "error": f"Mã '{code_clean}' đã hết hạn sử dụng."}

            app_prods = [str(p).strip().lower() for p in (db_item.get("applicable_products") or []) if str(p).strip()]
            excl_prods = [str(p).strip().lower() for p in (db_item.get("excluded_products") or []) if str(p).strip()]
            prod_norm = str(product or "").strip().lower()
            st_app = str(standalone_app or "").strip().lower()
            has_context = bool(prod_norm or plan or st_app or is_all_in_one)

            if has_context and (excl_prods or app_prods):
                allow_tags, exclude_tags, is_test = resolve_coupon_order_tags(
                    product=prod_norm,
                    plan=plan,
                    addon_apps=addon_apps,
                    standalone_app=st_app,
                    is_all_in_one=is_all_in_one,
                )
                excl_hits = [p for p in excl_prods if p in exclude_tags]
                if excl_hits:
                    if "test" in excl_hits:
                        return {"ok": False, "error": f"Mã '{code_clean}' không áp dụng cho Gói Test 3 Ngày / Dùng thử."}
                    return {"ok": False, "error": f"Mã '{code_clean}' không áp dụng cho gói đang chọn ({format_coupon_scope_names(excl_hits)})."}

                if app_prods and not (set(app_prods) & allow_tags):
                    if prod_norm in ("locket", "all_in_one") and any(x in app_prods for x in ("locket_with_addon", "apps_upgrade", "locket_meitu", "locket_youtube")):
                        return {"ok": False, "error": f"Mã '{code_clean}' chỉ áp dụng khi kèm Meitu / Spotify / YouTube (không áp dụng mua lẻ Locket)."}
                    return {"ok": False, "error": f"Mã '{code_clean}' chỉ áp dụng cho: {format_coupon_scope_names(app_prods)}."}

            min_order = int(db_item.get("min_order_vnd", 0) or 0)
            if min_order > 0 and original_price < min_order:
                return {"ok": False, "error": f"Đơn tối thiểu {fmt_price(min_order)} mới dùng được mã '{code_clean}'."}

            max_uses = int(db_item.get("max_uses", 0) or 0)
            used_count = int(db_item.get("used_count", 0) or 0)
            if max_uses > 0 and used_count >= max_uses:
                return {"ok": False, "error": f"Mã '{code_clean}' đã hết số lượt sử dụng."}

            per_user = int(db_item.get("max_uses_per_user", 0) or 0)
            ukey = str(user_key or "").strip().lower().lstrip("@")
            if per_user > 0 and ukey:
                used_by_map = db_item.get("used_by") if isinstance(db_item.get("used_by"), dict) else {}
                if int(used_by_map.get(ukey, 0) or 0) >= per_user:
                    return {"ok": False, "error": f"Bạn đã dùng hết {per_user} lượt cho mã '{code_clean}'."}

            d_type = str(db_item.get("discount_type") or "pct").strip().lower()
            d_val = int(db_item.get("discount_value") if db_item.get("discount_value") is not None else (db_item.get("discount_pct") or 0))
            max_disc = int(db_item.get("max_discount_vnd", 0) or 0)

            if d_type == "fixed":
                discount_amount = max(0, d_val)
                desc = f"Giảm {fmt_price(d_val)}"
            else:
                discount_amount = int(original_price * (d_val / 100.0))
                if max_disc > 0:
                    discount_amount = min(discount_amount, max_disc)
                desc = f"Giảm {d_val}%" + (f" (tối đa {fmt_price(max_disc)})" if max_disc > 0 else "")

            discount_amount = min(discount_amount, max(0, original_price - 1000))
            final_price = max(1000, original_price - discount_amount)
            return {
                "ok": True,
                "code": code_clean,
                "discount_type": d_type,
                "discount_value": d_val,
                "discount_amount": discount_amount,
                "final_price": final_price,
                "desc": desc,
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
    try:
        import database as db
        b = db.get_banner_config()
    except Exception:
        b = None
    banner_line = ""
    if b and b.get("enabled", True) and b.get("text"):
        badge = b.get("tag") or b.get("badge") or "✨ UY TÍN"
        banner_line = f"🎉 <b>[{badge}]</b> {b.get('text')}\n━━━━━━━━━━━━━━━━━━━━━━━━━\n"

    lines = [
        "✨ <b>HỆ THỐNG ALOPREMIUM.SHOP TỰ ĐỘNG</b> ✨",
        "━━━━━━━━━━━━━━━━━━━━━━━━━",
        banner_line + "⚡ <b>Kích hoạt siêu tốc qua DNS Profile</b>",
        "🛡 <b>Bảo hành trọn gói — Không cần mật khẩu</b>",
        "📱 <b>Dùng chung Username Locket cho mọi gói VIP</b>",
        f"🌐 <b>Website chính thức:</b> <a href='{getattr(config, 'WEBSITE_URL', 'https://alopremium.shop')}'>AloPremium.Shop</a>",
        "━━━━━━━━━━━━━━━━━━━━━━━━━\n",
        "🛒 <b>6 GÓI DỊCH VỤ ĐANG MỞ BÁN:</b>\n",
    ]

    locket_pv = prods.get("locket", {})
    spotify_pv = prods.get("spotify", {})
    combo_pv = prods.get("locket_spotify", {})
    bundles = getattr(config, "LOCKET_BUNDLE_PLANS", {})
    meitu_pv = bundles.get("meitu", {})
    yt_pv = bundles.get("youtube", {})

    lines.append(f"{locket_pv.get('emoji', '💛')} <b>{locket_pv.get('name', 'Locket Gold VIP').upper()}</b>")
    lines.append(f"   └ <i>{locket_pv.get('description', 'Mở khóa full tính năng Locket Gold + chọn thêm App VIP')}</i>\n")

    lines.append("🔥 <b>ALL IN ONE — TỰ CHỌN ĐA ỨNG DỤNG</b>")
    lines.append("   └ <i>Tự chọn Locket · Meitu · YouTube · Spotify · Duolingo (giảm 8–15%)</i>\n")

    lines.append(f"{spotify_pv.get('emoji', '🎵')} <b>{spotify_pv.get('name', 'Spotify Premium').upper()}</b>")
    lines.append("   └ <i>Nâng qua UserLocket · Lossless không quảng cáo</i>\n")

    lines.append(f"{combo_pv.get('emoji', '👑')} <b>{combo_pv.get('name', 'Combo Duo VIP').upper()}</b>")
    lines.append(f"   └ <i>{combo_pv.get('description', 'Locket Gold + Spotify Premium siêu tiết kiệm')}</i>\n")

    if meitu_pv:
        lines.append(f"{meitu_pv.get('emoji', '🪄')} <b>MEITU VIP</b>")
        lines.append("   └ <i>Chỉnh ảnh & làm đẹp AI · Nâng qua UserLocket</i>\n")

    if yt_pv:
        lines.append(f"{yt_pv.get('emoji', '▶️')} <b>YOUTUBE PREMIUM</b>")
        lines.append("   └ <i>Xem video không Ads & phát nhạc tắt màn hình · Nâng qua UserLocket</i>\n")

    lines.append("🎁 <b>QUÀ TẶNG TỰ ĐỘNG 0Đ:</b> Mọi gói từ 6 Tháng trở lên tự động bật kèm <b>✨ Wink Video VIP (0đ)</b>!")
    lines.append("👇 <i>Chọn dịch vụ bạn muốn đăng ký hoặc xem bảng giá bên dưới:</i>")
    return "\n".join(lines)


def build_plan_text(product_key: str) -> str:
    prods = get_dynamic_products()
    import database as db
    bundles = getattr(config, "LOCKET_BUNDLE_PLANS", {})
    if product_key in ("meitu", "youtube") and product_key in bundles:
        bpv = bundles[product_key]
        lines = [
            f"{bpv['emoji']} <b>BẢNG GIÁ {bpv['name'].upper()} (QUA USERLOCKET)</b>",
            "━━━━━━━━━━━━━━━━━━━━━━━━━",
            f"📋 <i>Kích hoạt tự động bằng Username Locket — Tự động tặng kèm ✨ Wink VIP (0đ)!</i>\n",
            "💎 <b>CÁC GÓI ĐANG MỞ BÁN:</b>",
        ]
        for pk, pln in (bpv.get("plans") or {}).items():
            if not db.is_plan_enabled(f"locket_bundle_{product_key}", pk):
                continue
            lines.append(f"  • <b>{pln['label']:10s}</b> ➔ <code>{fmt_price(pln['price'])}</code>")
        lines.extend([
            "\n━━━━━━━━━━━━━━━━━━━━━━━━━",
            "🔒 <b>Cam kết:</b> Bảo hành 1 đổi 1 · Cài 1 cấu hình DNS Profile cho cả máy.",
            "👇 <i>Chọn gói thời hạn bạn muốn mua bên dưới:</i>",
        ])
        return "\n".join(lines)

    pv = prods.get(product_key, PRODUCTS[product_key])
    lines = [
        f"{pv['emoji']} <b>BẢNG GIÁ {pv['name'].upper()}</b>",
        "━━━━━━━━━━━━━━━━━━━━━━━━━",
        f"📋 <i>{pv['description']}</i>",
        "🎁 <i>Các gói từ 6 Tháng trở lên tự động tặng kèm ✨ Wink Video VIP (0đ).</i>\n",
        "💎 <b>CÁC GÓI ĐANG MỞ BÁN:</b>",
    ]
    for pk, pln in pv["plans"].items():
        if product_key == "spotify" and config.is_test_trial_plan(pk, str(pln.get("packageCode") or "")):
            continue
        if not db.is_plan_enabled(product_key, pk):
            continue
        lines.append(f"  • <b>{pln['label']:10s}</b> ➔ <code>{fmt_price(pln['price'])}</code>")
    if product_key == "spotify":
        lines.append("\n💡 <i>Gói Spotify Test 3 Ngày (5.000đ) nằm bên mục Locket Gold → Test 3 Ngày.</i>")
    lines.extend([
        "\n━━━━━━━━━━━━━━━━━━━━━━━━━",
        "🔒 <b>Cam kết:</b> Bảo hành 1 đổi 1 trong suốt thời gian sử dụng.",
        "👇 <i>Chọn gói thời hạn bạn muốn mua bên dưới:</i>",
    ])
    return "\n".join(lines)


def build_all_in_one_text(selected_apps: list[str] | tuple[str, ...], plan_key: str = "6m") -> str:
    """Tạo nội dung giao diện chọn tổ hợp App linh hoạt cho gói ALL IN ONE trên Telegram."""
    import database as db
    bundles = getattr(config, "LOCKET_BUNDLE_PLANS", {})
    dur_label = getattr(config, "UPGRADE_DURATION_LABELS", {}).get(plan_key, plan_key)

    def _is_aio_comp_enabled(aid: str, pk: str) -> bool:
        if aid == "locket":
            return db.is_product_enabled("locket") and db.is_plan_enabled("locket", pk)
        if aid == "spotify":
            return db.is_product_enabled("spotify") and db.is_plan_enabled("spotify", pk)
        if aid == "locket_spotify":
            return db.is_product_enabled("locket_spotify") and db.is_plan_enabled("locket_spotify", pk)
        if aid in bundles:
            return db.is_plan_enabled(f"locket_bundle_{aid}", pk)
        return False

    res = config.calc_all_in_one_pricing(
        selected_apps,
        plan=plan_key,
        combo_cfg=db.get_addon_combo_config() if hasattr(db, "get_addon_combo_config") else None,
        is_enabled_fn=_is_aio_comp_enabled,
    )
    meta_map = getattr(config, "ALL_IN_ONE_APP_META", {})
    lines = [
        "🔥 <b>GÓI ALL IN ONE — TỰ CHỌN APP LINH HOẠT</b>",
        "━━━━━━━━━━━━━━━━━━━━━━━━━",
        f"⏱ <b>Thời hạn đang chọn:</b> <b>{dur_label}</b>",
        "📱 <i>Chỉ cần nhập 1 Username Locket — Bật đồng thời mọi App đã chọn + Tặng kèm ✨ Wink VIP (0đ)!</i>\n",
    ]
    if res.get("ok"):
        lines.append("✅ <b>CÁC ỨNG DỤNG ĐÃ CHỌN:</b>")
        for aid in res["chosen_apps"]:
            m = meta_map.get(aid, {})
            p_val = res["item_prices"].get(aid, 0)
            lines.append(f"  • {m.get('emoji', '✨')} <b>{m.get('name', aid)}</b>: <code>{fmt_price(p_val)}</code>")
        lines.append("  • ✨ <b>Wink Video VIP</b>: <code>0đ (Tặng kèm)</code>")
        lines.append("")
        if res["discount_amount"] > 0:
            lines.append(f"💵 Tổng lẻ: <s>{fmt_price(res['raw_price'])}</s>")
            lines.append(f"🏷 <b>Ưu đãi gộp ({res['discount_percent']}%):</b> <b>-{fmt_price(res['discount_amount'])}</b>")
        lines.append(f"🔥 <b>TỔNG THANH TOÁN:</b> <code>{fmt_price(res['final_price'])}</code>")
    else:
        lines.append("⚠️ <i>Vui lòng bấm chọn ít nhất 1 ứng dụng bên dưới để xem tổng giá!</i>")
    lines.append("\n👇 <i>Bấm từng App để Thêm/Bớt hoặc chọn nhanh tổ hợp gợi ý:</i>")
    return "\n".join(lines)


def build_vip_pkg_detail_text(pkg_id: str) -> str:
    """Tạo nội dung chi tiết các tính năng nổi bật cho gói ứng dụng VIP (không hiển thị giá)."""
    vp = getattr(config, "VIP_INFO_PACKAGES_MAP", {}).get(pkg_id)
    if not vp:
        return "⚠️ Không tìm thấy thông tin gói dịch vụ này."

    import database as db
    addon_id = str(vp.get("addon_id") or pkg_id or "").strip().lower()
    in_addon = (
        addon_id in getattr(config, "APPS_ADDON_MAP", {})
        and db.is_product_enabled("apps_addon")
        and db.is_plan_enabled("apps_addon", addon_id)
    )
    lines = [
        f"{vp['emoji']} <b>{vp['name'].upper()} — {vp['subtitle']}</b>",
        "━━━━━━━━━━━━━━━━━━━━━━━━━",
        "✨ <b>Các tính năng nổi bật:</b>",
    ]
    for feat in vp.get("features") or ():
        lines.append(f"  • {feat}")
    lines.append("\n━━━━━━━━━━━━━━━━━━━━━━━━━")
    if in_addon:
        lines.append(
            f"💡 <b>Cách mua:</b> Chọn gói <b>💛 Locket Gold VIP</b> bên dưới "
            f"(áp dụng từ gói 6 Tháng trở lên) — hệ thống sẽ tự động <b>+ thêm {vp['name']}</b> ngay trên hoá đơn của bạn!"
        )
    else:
        lines.append(
            f"💡 <b>Cách mua / tư vấn:</b> Nhắn trực tiếp Admin Zalo hoặc Telegram bên dưới "
            f"để được hỗ trợ kích hoạt <b>{vp['name']}</b> (hoặc mua kèm gói Locket Gold VIP)."
        )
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
    "ACBBANK": "970416",
    "NGAN HANG A CHAU": "970416",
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
    """Tách & chuẩn hóa mã đơn gốc từ chuỗi người dùng/admin nhập (ALO1, TMPxxxxxx hoặc ORDER_ABC12345)."""
    s = re.sub(r"\s+", " ", str(raw or "").strip().upper())
    s = re.sub(r"^ORDER[:.\s_-]*", "", s).strip()
    m_alo = re.fullmatch(r"ALO[:.\s_-]*(\d+)", s)
    if m_alo:
        return f"ALO{m_alo.group(1)}"
    m_tmp = re.fullmatch(r"TMP[:.\s_-]*([A-Z0-9]+)", s)
    if m_tmp:
        return f"TMP{m_tmp.group(1)}"
    return s


def format_bank_memo(order_id: str) -> str:
    """Tạo nội dung chuyển khoản chuẩn mọi ngân hàng VN (ALO1, TMPxxxxxx hoặc ORDER<ID> cho đơn cũ)."""
    oid = extract_order_id(order_id)
    if not oid:
        return ""
    if re.fullmatch(r"ALO\d+", oid) or re.fullmatch(r"TMP[A-Z0-9]+", oid):
        return sanitize_vietqr_memo(oid, max_len=50)
    return sanitize_vietqr_memo(f"ORDER{oid}", max_len=50)


def build_vietqr_emv_payload(amount: int, add_info: str = "") -> str:
    """Tạo chuỗi QR chuẩn NAPAS VietQR EMVCo CRC-16 (hỗ trợ mọi app ngân hàng VN)."""
    bank_id = str(getattr(config, "BANK_ID", "ACB") or "ACB").strip().upper()
    account_no = re.sub(r"\s+", "", str(getattr(config, "ACCOUNT_NO", "") or "").strip())
    bank_bin = _VIETQR_BANK_BINS.get(bank_id, bank_id if bank_id.isdigit() and len(bank_id) == 6 else "970416")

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




