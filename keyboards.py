"""
keyboards.py – Tất cả inline keyboard chuyên nghiệp của bot
Tích hợp copy 1 chạm, hướng dẫn iOS trực quan và điều khiển đơn hàng thông minh.
"""

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
import config
from config import PRODUCTS, SUPPORT_USERNAME, SUPPORT_TELEGRAM, SUPPORT_PHONE


# ── MENU CHÍNH ────────────────────────────────────────────────────────────────

def main_menu_kb() -> InlineKeyboardMarkup:
    import database as db
    import utils
    prods = getattr(utils, "get_dynamic_products", lambda: PRODUCTS)()
    web_url = getattr(config, "WEBSITE_URL", "https://alopremium.shop")
    top_row = [InlineKeyboardButton("🌐 Mở Website Mua Hàng", url=web_url)]
    if db.is_free_tier_enabled():
        top_row.append(InlineKeyboardButton("🎁 Gói FREE (0đ)", callback_data="free_locket"))
    rows = [top_row]

    locket_pv = prods.get("locket", {})
    if db.is_product_enabled("locket"):
        rows.append([InlineKeyboardButton(
            f"{locket_pv.get('emoji', '💛')} {locket_pv.get('name', 'Locket Gold VIP')} (Xem bảng giá)",
            callback_data="product:locket",
        )])
        rows.append([InlineKeyboardButton(
            "🔥 ALL IN ONE (Tự chọn nhiều App · Giảm 8–15%)",
            callback_data="product:all_in_one",
        )])

    row_pair_1 = []
    if db.is_product_enabled("spotify"):
        sp_pv = prods.get("spotify", {})
        row_pair_1.append(InlineKeyboardButton(
            f"{sp_pv.get('emoji', '🎵')} Spotify (UserLocket)",
            callback_data="product:spotify",
        ))
    if db.is_product_enabled("locket_spotify"):
        cb_pv = prods.get("locket_spotify", {})
        row_pair_1.append(InlineKeyboardButton(
            f"{cb_pv.get('emoji', '👑')} Combo Duo VIP",
            callback_data="product:locket_spotify",
        ))
    if row_pair_1:
        rows.append(row_pair_1)

    bundles = getattr(config, "LOCKET_BUNDLE_PLANS", {})
    row_pair_2 = []
    if "meitu" in bundles and any(db.is_plan_enabled("locket_bundle_meitu", k) for k in ("6m", "1y", "ltm")):
        row_pair_2.append(InlineKeyboardButton("🪄 Meitu VIP (+Wink 0đ)", callback_data="product:meitu"))
    if "youtube" in bundles and any(db.is_plan_enabled("locket_bundle_youtube", k) for k in ("6m", "1y", "ltm")):
        row_pair_2.append(InlineKeyboardButton("▶️ YouTube VIP (+Wink 0đ)", callback_data="product:youtube"))
    if row_pair_2:
        rows.append(row_pair_2)

    rows.append([
        InlineKeyboardButton("👤 Tài khoản của tôi", callback_data="my_account"),
        InlineKeyboardButton("📦 Đơn hàng của tôi",  callback_data="my_orders"),
    ])
    rows.append([
        InlineKeyboardButton("🔍 Kiểm tra Gold & DNS",     callback_data="quick_check"),
        InlineKeyboardButton("🛠 Cài rồi chưa lên Gold?", callback_data="troubleshoot"),
    ])
    rows.append([
        InlineKeyboardButton("📖 Hướng dẫn cài đặt iOS", callback_data="show_guide"),
        InlineKeyboardButton("💬 Hỗ trợ CSKH",          callback_data="support"),
    ])
    rows.append([
        InlineKeyboardButton("👥 Nhóm Hỗ Trợ & Share Zalo", callback_data="zalo_group"),
    ])
    rows.append([
        InlineKeyboardButton("🌐 Đổi ngôn ngữ",        callback_data="cmd_setlang"),
    ])
    return InlineKeyboardMarkup(rows)


# ── CHỌN GÓI ─────────────────────────────────────────────────────────────────

def plan_kb(product_key: str) -> InlineKeyboardMarkup:
    import database as db
    import utils
    from utils import fmt_price
    prods = getattr(utils, "get_dynamic_products", lambda: PRODUCTS)()
    bundles = getattr(config, "LOCKET_BUNDLE_PLANS", {})
    is_bundle_standalone = product_key in ("meitu", "youtube") and product_key in bundles
    if is_bundle_standalone:
        plans = bundles[product_key].get("plans") or {}
    else:
        plans = prods.get(product_key, PRODUCTS[product_key])["plans"]
    rows = []
    for pk, pv in plans.items():
        if product_key == "spotify" and config.is_test_trial_plan(pk, str(pv.get("packageCode") or "")):
            continue
        if is_bundle_standalone:
            if not db.is_plan_enabled(f"locket_bundle_{product_key}", pk):
                continue
        elif not db.is_plan_enabled(product_key, pk):
            continue
        if pk == "6m":
            label_txt = f"🔥 {pv['label']} (Khuyên dùng) ➔ {fmt_price(pv['price'])}"
        elif pk == "1y":
            label_txt = f"🔥 {pv['label']} (Tiết kiệm hơn) ➔ {fmt_price(pv['price'])}"
        else:
            label_txt = f"⚡ {pv['label']} ➔ {fmt_price(pv['price'])}"
        rows.append([InlineKeyboardButton(
            label_txt,
            callback_data=f"plan:{product_key}:{pk}"
        )])
    if not rows:
        rows.append([InlineKeyboardButton("🚫 Hiện chưa có gói mở bán", callback_data="back_products")])
    rows.append([
        InlineKeyboardButton("🔙 Đổi dịch vụ khác", callback_data="back_products"),
        InlineKeyboardButton("🏠 Về trang chủ",      callback_data="back_main")
    ])
    return InlineKeyboardMarkup(rows)


def all_in_one_builder_kb(selected_apps: list[str] | tuple[str, ...], plan_key: str = "6m") -> InlineKeyboardMarkup:
    """Bàn phím tương tác chọn các App trong gói ALL IN ONE trên Telegram."""
    import database as db
    from utils import fmt_price
    bundles = getattr(config, "LOCKET_BUNDLE_PLANS", {})
    sel_set = {str(a).strip().lower() for a in (selected_apps or ()) if str(a).strip()}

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

    dur_btns = []
    for dk, dlabel in (("6m", "6 Tháng"), ("1y", "1 Năm"), ("ltm", "Vĩnh Viễn")):
        mark = "✅ " if dk == plan_key else ""
        dur_btns.append(InlineKeyboardButton(f"{mark}{dlabel}", callback_data=f"aio_dur:{dk}"))

    rows = [
        dur_btns,
        [
            InlineKeyboardButton("⚡ Locket + YT", callback_data="aio_preset:locket_yt"),
            InlineKeyboardButton("⚡ Locket + Meitu", callback_data="aio_preset:locket_meitu"),
            InlineKeyboardButton("👑 Full Tất Cả", callback_data="aio_preset:all"),
        ],
    ]

    meta_map = getattr(config, "ALL_IN_ONE_APP_META", {})
    app_btns = []
    for aid in getattr(config, "ALL_IN_ONE_SELECTABLE_APPS", ("locket", "meitu", "youtube", "spotify", "duolingo")):
        if not _is_aio_comp_enabled(aid, plan_key):
            continue
        pl = config.get_all_in_one_app_plan_obj(aid, plan_key)
        p_val = int((pl or {}).get("price", 0) or 0)
        if p_val <= 0:
            continue
        m = meta_map.get(aid, {})
        prefix = "✅" if aid in sel_set else "➕"
        p_k = f"{p_val // 1000}k" if p_val % 1000 == 0 else fmt_price(p_val)
        app_btns.append(InlineKeyboardButton(
            f"{prefix} {m.get('short', aid)} ({p_k})",
            callback_data=f"aio_pick:{aid}",
        ))
    for i in range(0, len(app_btns), 2):
        rows.append(app_btns[i:i + 2])

    res = config.calc_all_in_one_pricing(
        list(sel_set),
        plan=plan_key,
        combo_cfg=db.get_addon_combo_config() if hasattr(db, "get_addon_combo_config") else None,
        is_enabled_fn=_is_aio_comp_enabled,
    )
    if res.get("ok"):
        rows.append([InlineKeyboardButton(
            f"➡️ Tiếp tục ({fmt_price(res['final_price'])}) — Nhập Locket",
            callback_data="aio_confirm",
        )])
    else:
        rows.append([InlineKeyboardButton(
            "⚠️ Hãy chọn ít nhất 1 App ở trên",
            callback_data="aio_preset:all",
        )])
    rows.append([
        InlineKeyboardButton("🔙 Đổi dịch vụ khác", callback_data="back_products"),
        InlineKeyboardButton("🏠 Về trang chủ",      callback_data="back_main"),
    ])
    return InlineKeyboardMarkup(rows)


def vip_pkg_detail_kb(pkg_id: str) -> InlineKeyboardMarkup:
    """Bàn phím chi tiết cho 4 gói ứng dụng VIP (không để giá, dẫn sang mua kèm Locket Gold)."""
    import database as db
    vp = getattr(config, "VIP_INFO_PACKAGES_MAP", {}).get(pkg_id) or {}
    addon_id = str(vp.get("addon_id") or pkg_id or "").strip().lower()
    in_addon = (
        addon_id in getattr(config, "APPS_ADDON_MAP", {})
        and db.is_product_enabled("apps_addon")
        and db.is_plan_enabled("apps_addon", addon_id)
    )
    phone = getattr(config, "SUPPORT_PHONE", "0345222802")
    tele_url = getattr(config, "SUPPORT_TELEGRAM", "https://t.me/nguyennhuquynh28")
    rows = []
    if in_addon:
        rows.append([
            InlineKeyboardButton(
                f"💛 Chọn Locket Gold (+ thêm {vp.get('name', addon_id)})",
                callback_data=f"locket_addon:{addon_id}",
            )
        ])
        rows.append([
            InlineKeyboardButton("💬 Chat Zalo Admin", url=f"https://zalo.me/{phone}"),
            InlineKeyboardButton("✈️ Telegram Admin", url=tele_url),
        ])
    else:
        rows.append([
            InlineKeyboardButton("💬 Chat Zalo Admin", url=f"https://zalo.me/{phone}"),
            InlineKeyboardButton("✈️ Telegram Admin", url=tele_url),
        ])
        rows.append([
            InlineKeyboardButton("💛 Xem gói Locket Gold VIP", callback_data="product:locket")
        ])
    rows.append([
        InlineKeyboardButton("🔙 Danh sách dịch vụ", callback_data="back_products"),
        InlineKeyboardButton("🏠 Về trang chủ",      callback_data="back_main"),
    ])
    return InlineKeyboardMarkup(rows)


# ── ĐANG Ở BƯỚC NHẬP USERNAME ────────────────────────────────────────────────

def back_to_plan_kb(product_key: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔙 Đổi gói khác",  callback_data=f"product:{product_key}"),
            InlineKeyboardButton("🏠 Về trang chủ", callback_data="back_main")
        ]
    ])


# ── XÁC NHẬN THANH TOÁN (Khách) ──────────────────────────────────────────────

def payment_kb(
    order_id: str,
    applied_coupon: str = None,
    show_apps_addon: bool = False,
    has_apps_addon: bool = False,
    addon_apps: list | tuple | None = None,
    product_key: str = "locket",
) -> InlineKeyboardMarkup:
    import database as db
    try:
        db.apply_custom_prices()
    except Exception:
        pass
    rows = [
        [InlineKeyboardButton("✅ Tôi đã chuyển khoản", callback_data=f"paid:{order_id}")],
    ]
    if show_apps_addon:
        selected = set(
            config.normalize_addon_apps(
                addon_apps,
                product=product_key,
                legacy_has_addon=bool(has_apps_addon and not addon_apps),
            )
        )
        excluded = {"spotify"} if product_key in ("combo", "locket_spotify") else set()
        app_btns = []
        for item in getattr(config, "APPS_ADDON_CATALOG", ()):
            aid = item["id"]
            if aid in excluded:
                continue
            # Wink 0đ được tự động tặng kèm trên hóa đơn, không cần nút bấm bật/tắt rườm rà
            if aid == "wink" and int(item.get("price", 0) or 0) == 0:
                continue
            if aid not in selected and not db.is_plan_enabled("apps_addon", aid):
                continue
            p_val = int(item["price"])
            price_k = "0đ" if p_val == 0 else (f"{p_val // 1000}k" if p_val % 1000 == 0 else f"{p_val:,}đ".replace(",", "."))
            prefix = "✅" if aid in selected else item.get("icon", "➕")
            app_btns.append(
                InlineKeyboardButton(
                    f"{prefix} {item.get('short') or item['label']} (+{price_k})",
                    callback_data=f"toggle_apps_addon:{order_id}:{aid}",
                )
            )
        for i in range(0, len(app_btns), 2):
            rows.append(app_btns[i:i + 2])
        visible_ids = [
            item["id"]
            for item in getattr(config, "APPS_ADDON_CATALOG", ())
            if item["id"] not in excluded
            and not (item["id"] == "wink" and int(item.get("price", 0) or 0) == 0)
            and (item["id"] in selected or db.is_plan_enabled("apps_addon", item["id"]))
        ]
        if len(visible_ids) >= 2:
            all_selected = all(aid in selected for aid in visible_ids)
            combo_cfg = db.get_addon_combo_config() if hasattr(db, "get_addon_combo_config") else {}
            pct = config.resolve_bundle_discount_percent(len(visible_ids), combo_cfg) if hasattr(config, "resolve_bundle_discount_percent") else 0
            hide_disc = bool(combo_cfg.get("hide_from_customer", True)) if isinstance(combo_cfg, dict) else True
            if all_selected:
                rows.append([InlineKeyboardButton("🧹 Bỏ chọn hết app đi kèm", callback_data=f"toggle_apps_addon:{order_id}:__ALL__")])
            else:
                pct_note = f" (Giảm {pct}%)" if (pct > 0 and not hide_disc) else ""
                rows.append([InlineKeyboardButton(f"⚡ Chọn tất cả {len(visible_ids)} app{pct_note}", callback_data=f"toggle_apps_addon:{order_id}:__ALL__")])
    if applied_coupon:
        rows.append([InlineKeyboardButton(f"🎟 Đã áp mã: {applied_coupon} ✓", callback_data=f"coupon_info:{order_id}")])
    elif db.is_feature_enabled("coupon"):
        rows.append([InlineKeyboardButton("🎟 Nhập mã giảm giá", callback_data=f"coupon:{order_id}")])
    rows.extend([
        [
            InlineKeyboardButton("📖 Hướng dẫn cài đặt", callback_data="show_guide"),
            InlineKeyboardButton("❌ Huỷ đơn hàng",       callback_data=f"cancel:{order_id}")
        ],
        [InlineKeyboardButton("🏠 Về trang chủ",         callback_data="back_main")],
    ])
    return InlineKeyboardMarkup(rows)


def confirm_buy_kb(order_id: str) -> InlineKeyboardMarkup:
    return payment_kb(order_id)


# ── SAU KHI GỬI XÁC NHẬN HOẶC HOÀN THÀNH ─────────────────────────────────────

def pending_approval_kb() -> InlineKeyboardMarkup:
    """Bàn phím hiển thị khi khách bấm 'Tôi đã chuyển khoản' và đang chờ Admin duyệt.
    TUYỆT ĐỐI KHÔNG CÓ NÚT TẢI FILE / NHẬN DNS Ở ĐÂY."""
    rows = [
        [InlineKeyboardButton("📖 Hướng dẫn cài đặt iOS", callback_data="show_guide")],
        [InlineKeyboardButton("💬 Hỗ trợ kỹ thuật", callback_data="support")],
        [InlineKeyboardButton("🏠 Về menu chính", callback_data="back_main")],
    ]
    return InlineKeyboardMarkup(rows)


def locket_ai_ask_studio_kb(order_id: str) -> InlineKeyboardMarkup:
    """Hỏi khách có muốn thêm quyền năng Chỉnh chú thích & Đổi khung viền Studio (+10.000đ) không."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🎨 Có, thêm Studio (+10.000đ) ➔ 249.000đ", callback_data=f"ai_studio_opt:yes:{order_id}")],
        [InlineKeyboardButton("⚡ Không, chỉ mua gói VIP ➔ 239.000đ", callback_data=f"ai_studio_opt:no:{order_id}")],
        [InlineKeyboardButton("🏠 Về menu chính", callback_data="back_main")],
    ])


def locket_ai_success_kb(download_url: str = None, studio_url: str = None, order_id: str = None) -> InlineKeyboardMarkup:
    """Bàn phím hiển thị khi khách thanh toán thành công gói VIP ALL-IN-ONE (Liên hệ Admin hỗ trợ mua & kích hoạt)."""
    rows = [
        [InlineKeyboardButton("💬 Nhắn Telegram Admin Hỗ Trợ Kích Hoạt", url="https://t.me/nguyennhuquynh28")],
        [InlineKeyboardButton("💬 Chat Zalo Admin (0345.222.802)", url="https://zalo.me/0345222802")],
    ]
    zalo_group = getattr(config, "ZALO_GROUP_URL", "").strip() or "https://zalo.me/0345222802"
    rows.append([
        InlineKeyboardButton("👥 Nhóm Zalo Hỗ Trợ 24/7", url=zalo_group),
    ])
    if order_id:
        import utils
        memo_code = utils.format_bank_memo(order_id) or order_id
        rows.append([
            InlineKeyboardButton(f"📋 Copy Mã Đơn: {memo_code}", api_kwargs={"copy_text": {"text": memo_code}}),
        ])
    rows.extend([
        [InlineKeyboardButton("💬 Hỗ trợ kỹ thuật 24/7", callback_data="support")],
        [InlineKeyboardButton("🏠 Về menu chính", callback_data="back_main")],
    ])
    return InlineKeyboardMarkup(rows)
    return InlineKeyboardMarkup(rows)


def studio_success_kb(studio_url: str) -> InlineKeyboardMarkup:
    """Bàn phím khi khách thanh toán thành công gói phụ Studio 10.000đ."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🎨 Mở Studio Chỉnh Chú Thích & Khung Viền", url=studio_url)],
        [InlineKeyboardButton("📋 Copy Link Studio", api_kwargs={"copy_text": {"text": studio_url}})],
        [InlineKeyboardButton("💬 Hỗ trợ CSKH", callback_data="support"), InlineKeyboardButton("🏠 Về menu chính", callback_data="back_main")],
    ])


def dns_combo_kb() -> InlineKeyboardMarkup:
    dns_url = getattr(config, "DNS_COMBO_URL", f"{config.DNS_BASE_URL}/{config.DNS_SLUG}")
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🌐 Cài Đặt Safari (Locket & Spotify)", url=dns_url)],
        [
            InlineKeyboardButton("📋 Copy Link DNS", api_kwargs={"copy_text": {"text": dns_url}}),
            InlineKeyboardButton("📷 Tạo Mã QR DNS", callback_data="show_qr:combo"),
        ],
        [InlineKeyboardButton("📖 Hướng Dẫn Cài Đặt", callback_data="show_guide")],
        [InlineKeyboardButton("🏠 Về Menu Chính", callback_data="back_main")],
    ])


def combo_success_kb(dns_locket: str = None, dns_spotify: str = None) -> InlineKeyboardMarkup:
    dns_target = dns_locket or getattr(config, "DNS_COMBO_URL", f"{config.DNS_BASE_URL}/{config.DNS_SLUG}")
    rows = [
        [
            InlineKeyboardButton("🌐 Cài Đặt Safari", url=dns_target)
        ],
        [
            InlineKeyboardButton("📋 Copy Link DNS", api_kwargs={"copy_text": {"text": dns_target}}),
            InlineKeyboardButton("📷 Tạo Mã QR DNS", callback_data="show_qr:combo"),
        ],
        [
            InlineKeyboardButton("📖 Hướng dẫn cài đặt iOS", callback_data="show_guide"),
            InlineKeyboardButton("💬 Hỗ trợ CSKH 24/7", callback_data="support"),
        ],
        [
            InlineKeyboardButton("🏠 Về menu chính", callback_data="back_main")
        ]
    ]
    return InlineKeyboardMarkup(rows)


def success_kb(dns_link: str = None, service: str = "locket") -> InlineKeyboardMarkup:
    rows = []
    is_spotify = (service == "spotify")
    svc_label = "Spotify" if is_spotify else "Locket"
    qr_text = f"📷 Tạo Mã QR {svc_label}"
    copy_text = f"📋 Copy Link DNS {svc_label}"

    if dns_link:
        rows.append([
            InlineKeyboardButton(qr_text, callback_data=f"show_qr:{service}"),
            InlineKeyboardButton(copy_text, api_kwargs={"copy_text": {"text": dns_link}})
        ])
    else:
        rows.append([
            InlineKeyboardButton(qr_text, callback_data=f"show_qr:{service}")
        ])
    rows.append([
        InlineKeyboardButton("📖 Hướng dẫn cài đặt iOS", callback_data="show_guide"),
        InlineKeyboardButton("💬 Hỗ trợ kỹ thuật", callback_data="support")
    ])
    rows.append([
        InlineKeyboardButton("🏠 Về menu chính", callback_data="back_main")
    ])
    return InlineKeyboardMarkup(rows)


def orders_kb(has_done_order: bool = False, has_spotify: bool = False) -> InlineKeyboardMarkup:
    import database as db
    web_url = getattr(config, "WEBSITE_URL", "https://alopremium.shop")
    rows = []
    if has_done_order:
        rows.append([
            InlineKeyboardButton("📷 Tạo Mã QR DNS", callback_data="show_qr")
        ])
    if has_spotify and db.is_feature_enabled("reset_device"):
        rows.append([InlineKeyboardButton("🔄 Reset thiết bị Spotify", callback_data="user_reset_spotify_menu")])
    rows.append([
        InlineKeyboardButton("📖 Hướng dẫn cài đặt iOS", callback_data="show_guide"),
        InlineKeyboardButton("🛒 Mua thêm gói",         callback_data="back_products")
    ])
    rows.append([InlineKeyboardButton("🌐 Mở Website Tra Cứu & Cài Đặt", url=web_url)])
    rows.append([InlineKeyboardButton("🏠 Về trang chủ", callback_data="back_main")])
    return InlineKeyboardMarkup(rows)


def support_kb() -> InlineKeyboardMarkup:
    tele_url = getattr(config, "SUPPORT_TELEGRAM", "https://t.me/nguyennhuquynh28")
    phone = getattr(config, "SUPPORT_PHONE", "0345222802")
    web_url = getattr(config, "WEBSITE_URL", "https://alopremium.shop")
    rows = [
        [
            InlineKeyboardButton("✈️ Chat Telegram (@nguyennhuquynh28)", url=tele_url),
            InlineKeyboardButton("💬 Chat Zalo CSKH", url=f"https://zalo.me/{phone}"),
        ],
        [InlineKeyboardButton("👥 Nhóm Hỗ Trợ & Giao Lưu Zalo", callback_data="zalo_group")],
        [InlineKeyboardButton("🌐 Mở Website AloPremium.Shop", url=web_url)],
        [InlineKeyboardButton("📖 Hướng dẫn cài đặt iOS", callback_data="show_guide")],
        [InlineKeyboardButton("🏠 Về trang chủ", callback_data="back_main")],
    ]
    return InlineKeyboardMarkup(rows)


def zalo_group_kb() -> InlineKeyboardMarkup:
    """Bàn phím dành riêng cho Nhóm Zalo Hỗ Trợ & Chia Sẻ."""
    phone = getattr(config, "SUPPORT_PHONE", "0345222802")
    zalo_url = getattr(config, "ZALO_GROUP_URL", "").strip() or f"https://zalo.me/{phone}"
    web_url = getattr(config, "WEBSITE_URL", "https://alopremium.shop")
    rows = []
    if getattr(config, "ZALO_GROUP_URL", "").strip():
        rows.append([
            InlineKeyboardButton("🚀 Tham Gia Nhóm Zalo Ngay", url=config.ZALO_GROUP_URL)
        ])
    rows.append([
        InlineKeyboardButton("📋 Copy Link Nhóm Zalo", api_kwargs={"copy_text": {"text": zalo_url}}),
        InlineKeyboardButton("💬 Chat CSKH Zalo", url=f"https://zalo.me/{phone}")
    ])
    rows.append([
        InlineKeyboardButton("🌐 Mở Trên Website", url=f"{web_url}#zalo_group"),
        InlineKeyboardButton("🏠 Về Menu Chính", callback_data="back_main")
    ])
    return InlineKeyboardMarkup(rows)


def account_kb(dns_link: str = None) -> InlineKeyboardMarkup:
    rows = []
    if dns_link:
        rows.append([
            InlineKeyboardButton("📋 Copy Link DNS Profile", api_kwargs={"copy_text": {"text": dns_link}})
        ])
        rows.append([
            InlineKeyboardButton("📷 Tạo Mã QR DNS", callback_data="show_qr"),
        ])
        rows.append([
            InlineKeyboardButton("📦 Đơn hàng của tôi",        callback_data="my_orders"),
            InlineKeyboardButton("📖 Hướng dẫn cài đặt iOS",  callback_data="show_guide"),
        ])
    else:
        rows.append([
            InlineKeyboardButton("🛍️ Mua gói ngay",           callback_data="back_products"),
        ])
        rows.append([
            InlineKeyboardButton("📖 Hướng dẫn cài đặt iOS",  callback_data="show_guide"),
            InlineKeyboardButton("💬 Hỗ trợ CSKH",           callback_data="support"),
        ])
    rows.append([
        InlineKeyboardButton("🏠 Về menu chính",          callback_data="back_main"),
    ])
    return InlineKeyboardMarkup(rows)


def back_main_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📖 Hướng dẫn cài đặt iOS", callback_data="show_guide")],
        [InlineKeyboardButton("🏠 Về trang chủ", callback_data="back_main")]
    ])


def language_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("Tiếng Việt 🇻🇳", callback_data="lang:vi"),
            InlineKeyboardButton("English 🇬🇧",    callback_data="lang:en"),
        ],
        [InlineKeyboardButton("🏠 Về trang chủ", callback_data="back_main")]
    ])


def apidocs_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📑 Bảng tra cứu mã lỗi HTTP", callback_data="apidocs:errors"),
            InlineKeyboardButton("🏠 Về trang chủ",            callback_data="back_main"),
        ]
    ])


def apierrors_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📘 Tổng quan tài liệu API", callback_data="apidocs:overview"),
            InlineKeyboardButton("🏠 Về trang chủ",          callback_data="back_main"),
        ]
    ])


# ── ADMIN KEYBOARDS ──────────────────────────────────────────────────────────

def admin_approval_kb(order_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ Duyệt & Kích hoạt", callback_data=f"admin_approve:{order_id}"),
            InlineKeyboardButton("❌ Từ chối",           callback_data=f"admin_reject:{order_id}"),
        ]
    ])


def admin_kb(pending_count: int = 0) -> InlineKeyboardMarkup:
    import database as db
    pending_label = f"⚡ Duyệt đơn chờ ({pending_count})" if pending_count > 0 else "⚡ Đơn chờ duyệt"
    free_btn_label = "🟢 Gói Free 0đ: ĐANG MỞ (Bấm để tắt)" if db.is_free_tier_enabled() else "🔴 Gói Free 0đ: ĐANG TẮT (Bấm để mở)"
    web_admin_url = str(getattr(config, "WEBSITE_URL", "https://alopremium.shop") or "https://alopremium.shop").rstrip("/") + "/admin"
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🌐 Mở Web Admin (Đơn & Auto Bank)", url=web_admin_url),
        ],
        [
            InlineKeyboardButton(pending_label,           callback_data="admin:orders:pending"),
            InlineKeyboardButton("📊 Doanh thu & Thống kê", callback_data="admin:stats"),
        ],
        [
            InlineKeyboardButton("📦 Tất cả đơn hàng",    callback_data="admin:orders:all"),
            InlineKeyboardButton("👥 Quản lý khách hàng", callback_data="admin:users_list"),
        ],
        [
            InlineKeyboardButton("💰 Chỉnh sửa bảng giá", callback_data="admin:edit_prices"),
            InlineKeyboardButton("🎟 Mã giảm giá",         callback_data="admin:codes_list"),
        ],
        [
            InlineKeyboardButton("🪙 Số dư Coin CTV",     callback_data="admin:balance"),
            InlineKeyboardButton("🏦 Sao kê AutoBank & QR", callback_data="admin:checkbank"),
        ],
        [
            InlineKeyboardButton("🔄 Đồng bộ Web Chủ",    callback_data="admin:sync_upstream"),
            InlineKeyboardButton("🧹 Xóa Cache API",      callback_data="admin:clear_cache"),
        ],
        [
            InlineKeyboardButton("🔍 Tìm kiếm đơn/user",   callback_data="admin:find_menu"),
            InlineKeyboardButton("🔎 Tra cứu UID API",    callback_data="admin:check_uid_menu"),
        ],
        [
            InlineKeyboardButton("🔄 Reset máy Spotify",  callback_data="admin:reset_menu"),
            InlineKeyboardButton("🎁 Cấp Caption VIP",    callback_data="admin:grant_caption_menu"),
        ],
        [
            InlineKeyboardButton(free_btn_label,          callback_data="admin:toggle_free"),
        ],
        [
            InlineKeyboardButton("📢 Gửi thông báo toàn bot", callback_data="admin:broadcast"),
        ],
        [
            InlineKeyboardButton("🏠 Đóng bảng điều khiển", callback_data="admin:close"),
        ]
    ])


def admin_orders_kb(filter_type: str = "all") -> InlineKeyboardMarkup:
    all_btn = f"{'🔘' if filter_type == 'all' else '⚪'} Tất cả"
    done_btn = f"{'🔘' if filter_type == 'done' else '⚪'} Đã duyệt"
    pending_btn = f"{'🔘' if filter_type == 'pending' else '⚪'} Chờ TT"
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(all_btn, callback_data="admin:orders:all"),
            InlineKeyboardButton(done_btn, callback_data="admin:orders:done"),
            InlineKeyboardButton(pending_btn, callback_data="admin:orders:pending"),
        ],
        [
            InlineKeyboardButton("🔄 Làm mới", callback_data=f"admin:orders:{filter_type}"),
            InlineKeyboardButton("🔙 Menu Admin", callback_data="admin:menu"),
        ]
    ])


def back_admin_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔙 Về bảng điều khiển", callback_data="admin:menu")]
    ])


def admin_prices_overview_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("💛 Sửa giá Locket Gold", callback_data="admin:price_prod:locket"),
            InlineKeyboardButton("🎵 Sửa giá Spotify",     callback_data="admin:price_prod:spotify"),
        ],
        [
            InlineKeyboardButton("👑 Combo Duo VIP",       callback_data="admin:price_prod:locket_spotify"),
            InlineKeyboardButton("✨ VIP All-in-One",      callback_data="admin:price_prod:locket_ai"),
        ],
        [
            InlineKeyboardButton("🎨 Giá Filter AI",       callback_data="admin:price_prod:filter_topup"),
            InlineKeyboardButton("💬 Giá Caption VIP",     callback_data="admin:price_prod:caption_pack"),
        ],
        [
            InlineKeyboardButton("🔄 Khôi phục giá mặc định", callback_data="admin:reset_prices_confirm"),
        ],
        [
            InlineKeyboardButton("🔙 Menu Admin", callback_data="admin:menu"),
        ]
    ])


def admin_prices_plans_kb(product_key: str) -> InlineKeyboardMarkup:
    import database as db
    all_pricing = db.get_all_admin_pricing()
    prod = all_pricing.get(product_key, all_pricing.get("locket_spotify", {}))
    plans = prod.get("plans", {})
    rows = []
    for plan_key, plan_data in plans.items():
        lbl = plan_data.get("label", plan_key)
        p = plan_data.get("price", 0)
        p_str = f"{p:,}đ".replace(",", ".")
        btn_text = f"✏️ {lbl} — {p_str}"
        rows.append([InlineKeyboardButton(btn_text, callback_data=f"admin:setprice:{product_key}:{plan_key}")])
    rows.append([
        InlineKeyboardButton("🔙 Chọn dịch vụ khác", callback_data="admin:edit_prices"),
        InlineKeyboardButton("🔙 Menu Admin", callback_data="admin:menu")
    ])
    return InlineKeyboardMarkup(rows)
