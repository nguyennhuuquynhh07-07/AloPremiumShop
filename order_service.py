"""
order_service.py – Logic xử lý đơn hàng tập trung (Locket Gold & Spotify Premium)
Tự động kích hoạt bản quyền qua API CTV, cấp DNS profile và thông báo.
"""

import io
import logging
import math
import asyncio
import httpx
import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
try:
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    from telegram.constants import ParseMode
except ImportError:
    InlineKeyboardButton = None
    InlineKeyboardMarkup = None
    class ParseMode:
        HTML = "HTML"

import database as db
import api_client as api
import utils
import config
from config import PRODUCTS, DNS_BASE_URL, DNS_SLUG

logger = logging.getLogger(__name__)
PAYMENT_WINDOW_SECONDS = 1200  # 20 phút giữ đơn chờ thanh toán
AUTO_ACTIVATE_WINDOW_SECONDS = 1200  # 20 phút tự động kích hoạt trước khi tự từ chối
_GRACE_WINDOW_SECONDS = 3600  # Chỉ quét nền nhẹ cho đơn vừa hủy/từ chối trong 1 giờ gần nhất
_GRACE_POLL_INTERVAL = 30.0  # Chu kỳ quét nền cho đơn grace (giây) when không còn đơn đang chờ
_processing_orders = set()
_processing_lock = threading.Lock()
_bank_fetch_lock = threading.Lock()
_bank_scan_lock = threading.Lock()


def _resolve_dns_url(dns_v2_token: str = "", dns_v2_profile_url: str = "") -> str:
    """Lấy URL DNS V2 cá nhân hóa (nếu có token/URL) hoặc URL DNS hồ sơ CTV mặc định."""
    return api.build_dns_v2_url(dns_v2_token=dns_v2_token, dns_v2_profile_url=dns_v2_profile_url)


def _resolve_and_attach_dns_v2(sub_res: dict | None, account: str, service: str) -> tuple[str, str]:
    """Lấy (dnsV2Token, dnsV2ProfileUrl) từ kết quả kích hoạt hoặc tra cứu /api/uid/list."""
    tok, v2_url = api.extract_dns_v2_from_response(sub_res)
    if (not tok or not v2_url) and account:
        try:
            looked = api.lookup_dns_v2_for_customer(account, service, force_refresh=True)
            if looked:
                tok = tok or str(looked.get("dns_v2_token") or "").strip()
                v2_url = v2_url or str(looked.get("dns_v2_profile_url") or "").strip()
        except Exception:
            pass
    return tok, v2_url


def _customer_prior_app_privileges(candidate_accounts: list[str], uid_str: str = "", exclude_order_id: str = "") -> set[str]:
    """Lấy tập appId khách đã mua hợp lệ ở các đơn hoàn tất trước đó để không tắt nhầm khi gia hạn."""
    needles = {
        str(c or "").strip().lower().lstrip("@")
        for c in (*(candidate_accounts or []), uid_str)
        if str(c or "").strip()
    }
    if not needles:
        return set()
    entitled: set[str] = set()
    valid_ids = set(getattr(config, "APPS_ADDON_MAP", {}).keys()) | {"locket", "spotify"}
    for od in (db.get_orders() or {}).values():
        if not od or od.get("order_id") == exclude_order_id or od.get("status") != "done":
            continue
        od_keys = {
            str(od.get(k) or "").strip().lower().lstrip("@")
            for k in ("uid", "account_target", "display_name", "locket_uid", "upstream_uid")
            if od.get(k)
        }
        if not (needles & od_keys):
            continue
        prod = str(od.get("product") or "").strip().lower()
        if od.get("is_all_in_one") and isinstance(od.get("all_in_one_apps"), (list, tuple, set)):
            for raw_aid in od.get("all_in_one_apps"):
                aid = str(raw_aid or "").strip().lower()
                if aid in valid_ids:
                    entitled.add(aid)
        elif prod in ("locket", "combo", "locket_spotify") and not od.get("standalone_app"):
            entitled.add("locket")
        if od.get("standalone_app"):
            ent_st = str(od.get("standalone_app") or "").strip().lower()
            if ent_st in valid_ids:
                entitled.add(ent_st)
        if prod in ("spotify", "combo", "locket_spotify"):
            entitled.add("spotify")
        if prod == "locket_ai":
            entitled.update(valid_ids)
        od_apps = od.get("apps_addon_apps")
        if isinstance(od_apps, (list, tuple, set)):
            for raw_aid in od_apps:
                aid = str(raw_aid or "").strip().lower()
                if aid in valid_ids:
                    entitled.add(aid)
        elif od.get("has_apps_addon"):
            entitled.update(("wink", "duolingo", "spotify"))
    return entitled


def _find_customer_prior_locket_dns(candidate_accounts: list[str], uid_str: str = "") -> tuple[str, str, str]:
    """Tìm lại (locket_uid, dns_v2_token, dns_link) từ các đơn Locket/Combo đã kích hoạt trước đó."""
    needles = {
        str(c or "").strip().lower().lstrip("@")
        for c in (*(candidate_accounts or []), uid_str)
        if str(c or "").strip()
    }
    if not needles:
        return "", "", ""
    prior_orders = sorted(
        (db.get_orders() or {}).values(),
        key=lambda o: o.get("done_at") or o.get("created_at") or "",
        reverse=True,
    )
    for od in prior_orders:
        if not od or od.get("status") != "done" or od.get("product") not in ("locket", "combo", "locket_spotify"):
            continue
        od_keys = {
            str(od.get(k) or "").strip().lower().lstrip("@")
            for k in ("uid", "account_target", "display_name", "locket_uid", "upstream_uid")
            if od.get(k)
        }
        if needles & od_keys:
            return (
                str(od.get("locket_uid") or od.get("upstream_uid") or "").strip(),
                str(od.get("dns_v2_token_locket") or od.get("dns_v2_token") or "").strip(),
                str(od.get("dns_link_locket") or od.get("dns_link") or "").strip(),
            )
    return "", "", ""


_UPSTREAM_KNOWN_APP_IDS = frozenset({"locket", "youtube", "wink", "meitu", "spotify", "duolingo", "rc-unlock", "capcut"})


def _extract_uid_apps_state_map(res_obj: dict | None) -> dict[str, bool]:
    """Chuyển đổi payload /api/uid/apps thành dict {appId: bool} chuẩn hóa."""
    out: dict[str, bool] = {}
    apps_list = (res_obj or {}).get("apps") if isinstance(res_obj, dict) else None
    for a in (apps_list or []):
        if isinstance(a, dict) and str(a.get("appId") or "").strip():
            out[str(a["appId"]).strip().lower()] = bool(a.get("enabled"))
    return out


def _enforce_uid_apps_blocking(
    target_uid: str,
    desired_apps: dict[str, bool],
    required_enable_ids: set[str],
    v2_tok: str = "",
    settle_delay: float = 0.0,
    supported_ids: set[str] | None = None,
) -> dict:
    """Thực thi bật/tắt App DNS V2 với retry 5xx, kiểm tra chéo cả chiều BẬT lẫn chiều TẮT."""
    if settle_delay > 0:
        time.sleep(settle_delay)

    supp_set = {str(x).strip().lower() for x in (supported_ids or set()) if str(x).strip()}
    effective_desired = (
        {k: v for k, v in desired_apps.items() if k in supp_set or k in required_enable_ids}
        if supp_set else dict(desired_apps)
    )
    if not effective_desired:
        effective_desired = dict(desired_apps)

    def _verify_and_patch(res_obj: dict | None) -> tuple[dict | None, dict[str, bool]]:
        state_map = _extract_uid_apps_state_map(res_obj)
        if not state_map:
            try:
                probed = api.get_uid_apps(uid_string=target_uid, token=v2_tok)
                state_map = _extract_uid_apps_state_map(probed)
                if state_map:
                    res_obj = probed
            except Exception:
                pass
        if not state_map:
            return res_obj, {}
        updated_res = res_obj
        for aid, want_on in effective_desired.items():
            if not want_on and aid not in state_map:
                continue
            if state_map.get(aid) is not bool(want_on):
                try:
                    updated_res = api.set_uid_apps(
                        uid_string=target_uid, app_id=aid, enabled=bool(want_on), token=v2_tok
                    )
                    state_map = _extract_uid_apps_state_map(updated_res) or state_map
                    state_map[aid] = bool(want_on)
                except Exception:
                    pass
        return updated_res, state_map

    def _all_matched(smap: dict[str, bool]) -> bool:
        if not smap:
            return False
        for k, v in effective_desired.items():
            if not v and k not in smap:
                continue
            if smap.get(k) is not bool(v):
                return False
        return True

    last_err: Exception | None = None
    # 1. Thử bulk set tối đa 2 lần (nếu HTTP 400 do appId không có trên UID -> probe GET /api/uid/apps lọc đúng tập app hỗ trợ rồi thử lại)
    for attempt in range(2):
        if attempt > 0:
            time.sleep(0.5 if supp_set else 1.1)
        try:
            res = api.set_uid_apps(uid_string=target_uid, apps=effective_desired, token=v2_tok)
            res, smap = _verify_and_patch(res)
            if _all_matched(smap) or (smap and all(aid in smap and smap[aid] for aid in required_enable_ids)):
                enabled_list = [k for k, v in effective_desired.items() if smap.get(k, v)]
                return {
                    "apps_addon_synced": True,
                    "apps_enabled": enabled_list,
                    "apps_sync_error": "",
                }
        except Exception as e_bulk:
            last_err = e_bulk
            sc = getattr(e_bulk, "status_code", None)
            if sc is not None and 400 <= sc < 500 and sc != 429:
                if not supp_set:
                    try:
                        probed_s = api.get_uid_apps(uid_string=target_uid, token=v2_tok)
                        smap_s = _extract_uid_apps_state_map(probed_s)
                        if smap_s:
                            supp_set = set(smap_s.keys())
                            filtered_eff = {k: v for k, v in desired_apps.items() if k in supp_set or k in required_enable_ids}
                            if filtered_eff and len(filtered_eff) < len(effective_desired):
                                effective_desired = filtered_eff
                                continue
                    except Exception:
                        pass
                break

    # 2. Thử bản lọc theo danh sách appId phổ biến nếu upstream từ chối key mới
    filtered_desired = {k: v for k, v in effective_desired.items() if k in _UPSTREAM_KNOWN_APP_IDS}
    if filtered_desired and len(filtered_desired) < len(effective_desired):
        try:
            res_f = api.set_uid_apps(uid_string=target_uid, apps=filtered_desired, token=v2_tok)
            res_f, smap_f = _verify_and_patch(res_f)
            if smap_f:
                enabled_list = [k for k in filtered_desired if smap_f.get(k, filtered_desired[k])]
                return {
                    "apps_addon_synced": True,
                    "apps_enabled": enabled_list,
                    "apps_sync_error": "",
                }
        except Exception as e_filt:
            last_err = e_filt

    # 3. Fallback từng app một cho CẢ BẬT lẫn TẮT (bỏ qua appId không hỗ trợ ở chiều TẮT)
    failed_items: list[tuple[str, bool]] = []
    for aid, want_on in effective_desired.items():
        if not want_on and supp_set and aid not in supp_set:
            continue
        try:
            api.set_uid_apps(uid_string=target_uid, app_id=aid, enabled=bool(want_on), token=v2_tok)
        except Exception as e_single:
            last_err = e_single
            if not want_on and getattr(e_single, "status_code", None) == 400 and "appId" in str(e_single):
                continue
            failed_items.append((aid, bool(want_on)))

    if failed_items:
        time.sleep(0.8)
        for aid, want_on in failed_items:
            try:
                api.set_uid_apps(uid_string=target_uid, app_id=aid, enabled=want_on, token=v2_tok)
            except Exception as e_retry:
                last_err = e_retry

    # 4. Đối soát trạng thái thực tế cuối cùng qua GET /api/uid/apps (tránh báo lỗi oan khi fallback đã khớp)
    final_map: dict[str, bool] = {}
    try:
        probed_final = api.get_uid_apps(uid_string=target_uid, token=v2_tok)
        final_map = _extract_uid_apps_state_map(probed_final)
    except Exception:
        final_map = {}

    if final_map and _all_matched(final_map):
        return {
            "apps_addon_synced": True,
            "apps_enabled": [k for k, v in effective_desired.items() if final_map.get(k) is True],
            "apps_sync_error": "",
        }

    enabled_actual = [k for k in effective_desired if final_map.get(k) is True]
    req_ok = bool(final_map) and all(final_map.get(aid) is True for aid in required_enable_ids)
    off_ok = bool(final_map) and all((aid not in final_map) or (final_map.get(aid) is False) for aid, v in effective_desired.items() if not v)
    if req_ok and off_ok:
        return {
            "apps_addon_synced": True,
            "apps_enabled": enabled_actual,
            "apps_sync_error": "",
        }
    return {
        "apps_addon_synced": False,
        "apps_enabled": enabled_actual,
        "apps_sync_error": str(last_err or "Chưa đồng bộ đủ trạng thái Bật/Tắt App trên DNS V2")[:180],
    }


def _controllable_app_ids() -> tuple[str, ...]:
    return tuple(dict.fromkeys(("locket",) + tuple(item["id"] for item in getattr(config, "APPS_ADDON_CATALOG", ()))))


def enable_uid_apps_preserving_existing(
    target_uid: str,
    enable_ids: set[str] | list[str] | tuple[str, ...],
    v2_tok: str = "",
    settle_delay: float = 0.0,
) -> dict:
    """Chỉ BẬT thêm các appId trong enable_ids, tuyệt đối không tắt bất kỳ app nào đã bật sẵn trên UID."""
    req_set = {str(x or "").strip().lower() for x in (enable_ids or []) if str(x or "").strip()}
    if not req_set or (not target_uid and not v2_tok):
        return {"apps_addon_synced": False, "apps_enabled": [], "apps_sync_error": "Thiếu thông tin UID/App"}
    if settle_delay > 0:
        time.sleep(settle_delay)
    existing_on: set[str] = set()
    try:
        cur_state = api.get_uid_apps(uid_string=target_uid, token=v2_tok)
        for item in (cur_state.get("apps") or []):
            if isinstance(item, dict) and item.get("enabled"):
                aid_on = str(item.get("appId") or "").strip().lower()
                if aid_on:
                    existing_on.add(aid_on)
    except Exception:
        existing_on = set()
    need_to_enable = sorted(req_set - existing_on)
    if not need_to_enable:
        return {
            "apps_addon_synced": True,
            "apps_enabled": sorted(existing_on | req_set),
            "apps_sync_error": "",
        }
    desired_only_on = {aid: True for aid in need_to_enable}
    return _enforce_uid_apps_blocking(
        target_uid=target_uid,
        desired_apps=desired_only_on,
        required_enable_ids=set(need_to_enable),
        v2_tok=v2_tok,
        settle_delay=0.0,
    )


def _is_order_still_active(od: dict, now_utc: datetime) -> bool:
    """Kiểm tra đơn hàng chưa hết hạn (ưu tiên expires_at; nếu thiếu ngày hết hạn vẫn coi là còn hiệu lực)."""
    exp_raw = str(od.get("expires_at") or "").strip()
    if not exp_raw:
        return True
    try:
        dt = datetime.fromisoformat(exp_raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt > now_utc
    except Exception:
        return True


def _is_upstream_item_expired(it: dict | None, now_utc: datetime | None = None) -> bool:
    """Kiểm tra bản ghi UID trên Web Chính (/api/uid/list) đã hết hạn hoặc bị vô hiệu hóa chưa."""
    if not isinstance(it, dict) or not it:
        return False
    now_ref = now_utc or datetime.now(timezone.utc)
    st_up = str(it.get("status") or "").strip().upper()
    if st_up in ("EXPIRED", "CANCELLED", "REVOKED", "DISABLED", "DELETED", "INACTIVE"):
        return True
    exp_raw = str(it.get("expiresAt") or "").strip()
    if exp_raw:
        try:
            dt_e = datetime.fromisoformat(exp_raw.replace("Z", "+00:00"))
            if dt_e.tzinfo is None:
                dt_e = dt_e.replace(tzinfo=timezone.utc)
            if dt_e <= now_ref:
                return True
        except Exception:
            pass
    return False


def compute_expected_apps_for_account(
    orders: dict,
    needles: set[str],
    upstream_item: dict | None = None,
    related_upstream_items: list[dict] | None = None,
) -> tuple[dict[str, bool], set[str], list[str]]:
    """
    Tính chính xác danh sách App được PHÉP BẬT dựa trên:
      1. Nếu tài khoản/UID đã hết hạn -> TẮT TOÀN BỘ App (desired all False).
      2. Toàn bộ đơn hoàn tất trong Bot/Web (orders.json) còn hiệu lực.
      3. Nếu là tài khoản tạo trực tiếp trên Web Chính / Admin thủ công (chỉ có bản ghi CTV_),
         suy luận chuẩn theo gói (bật đúng app gói chính + Wink VIP 0đ tặng kèm cho toàn bộ khách).
    Trả về (desired_apps_dict, entitled_set, matched_shop_order_ids).
    """
    controllable_ids = _controllable_app_ids()
    valid_ids = set(controllable_ids) | {"locket", "spotify"}
    has_wink_in_catalog = "wink" in getattr(config, "APPS_ADDON_MAP", {})
    now_utc = datetime.now(timezone.utc)

    # Tài khoản trên Web Chính đã hết hạn -> luôn TẮT toàn bộ App
    if _is_upstream_item_expired(upstream_item, now_utc):
        return {aid: False for aid in controllable_ids}, set(), []

    matched_shop: list[tuple[str, dict]] = []
    matched_ctv: list[tuple[str, dict]] = []
    for oid, od in (orders or {}).items():
        if not isinstance(od, dict) or od.get("status") != "done":
            continue
        od_keys = {
            str(od.get(k) or "").strip().lower().lstrip("@")
            for k in (
                "uid", "locket_uid", "upstream_uid", "spotify_uid",
                "account_target", "locket_username", "display_name", "username", "identifier",
            )
            if od.get(k)
        }
        if not (needles & od_keys):
            continue
        if str(oid).startswith("CTV_") or od.get("source") == "web_chu":
            matched_ctv.append((oid, od))
        else:
            matched_shop.append((oid, od))

    # Chỉ lấy đơn shop còn hạn; nếu tất cả đơn shop đã hết hạn và không có upstream ACTIVE thì không cấp quyền nữa
    active_shop = [(oid, od) for oid, od in matched_shop if _is_order_still_active(od, now_utc)]
    if not active_shop and matched_shop and not (isinstance(upstream_item, dict) and upstream_item):
        return {aid: False for aid in controllable_ids}, set(), []
    effective_shop = active_shop

    entitled: set[str] = set()
    for _, od in effective_shop:
        prod = str(od.get("product") or "").strip().lower()
        plan_val = str(od.get("plan") or "").strip().lower()
        pkg_hint = str(od.get("package_code") or "").strip().upper()
        is_trial = config.is_test_trial_plan(plan_val, pkg_hint)
        st_app = str(od.get("standalone_app") or "").strip().lower()
        addons = config.normalize_addon_apps(
            od.get("apps_addon_apps"),
            product=prod,
            legacy_has_addon=bool(od.get("has_apps_addon") and not od.get("apps_addon_apps")),
            plan=plan_val,
        )
        if prod == "locket_ai":
            entitled.update(valid_ids)
        elif od.get("is_all_in_one") and isinstance(od.get("all_in_one_apps"), (list, tuple, set)):
            for raw_aid in od.get("all_in_one_apps"):
                aid = str(raw_aid or "").strip().lower()
                if aid in valid_ids:
                    entitled.add(aid)
            entitled.update(a for a in addons if a in valid_ids)
            if has_wink_in_catalog:
                entitled.add("wink")
        elif st_app:
            if st_app in valid_ids:
                entitled.add(st_app)
            entitled.update(a for a in addons if a in valid_ids)
            if has_wink_in_catalog:
                entitled.add("wink")
        elif prod == "apps_upgrade":
            entitled.update(a for a in addons if a in valid_ids)
            if has_wink_in_catalog:
                entitled.add("wink")
        elif prod == "spotify":
            entitled.add("spotify")
            entitled.update(a for a in addons if a in valid_ids)
            if has_wink_in_catalog:
                entitled.add("wink")
        elif prod in ("combo", "locket_spotify"):
            entitled.update(("locket", "spotify"))
            entitled.update(a for a in addons if a in valid_ids)
            if has_wink_in_catalog:
                entitled.add("wink")
        elif prod == "locket":
            entitled.add("locket")
            entitled.update(a for a in addons if a in valid_ids)
            if has_wink_in_catalog:
                entitled.add("wink")

    if not entitled:
        # Không có đơn web/bot nội bộ -> suy luận chuẩn từ bản ghi Web Chính / CTV_* đang còn hạn
        src_items = [
            x for x in (related_upstream_items or [])
            if isinstance(x, dict) and not _is_upstream_item_expired(x, now_utc)
        ]
        if upstream_item and not _is_upstream_item_expired(upstream_item, now_utc) and upstream_item not in src_items:
            src_items.insert(0, upstream_item)
        if src_items:
            for it in src_items:
                svc = str(it.get("service") or "locket").strip().lower()
                if svc in ("combo", "locket_spotify"):
                    entitled.update(("locket", "spotify"))
                    if has_wink_in_catalog:
                        entitled.add("wink")
                elif svc == "spotify":
                    entitled.add("spotify")
                    if has_wink_in_catalog:
                        entitled.add("wink")
                else:
                    entitled.add("locket")
                    if has_wink_in_catalog:
                        entitled.add("wink")
        elif matched_ctv:
            active_ctv = [(oid, od) for oid, od in matched_ctv if _is_order_still_active(od, now_utc)]
            for _, od in active_ctv:
                svc = str(od.get("product") or "locket").strip().lower()
                if svc in ("combo", "locket_spotify"):
                    entitled.update(("locket", "spotify"))
                elif svc == "spotify":
                    entitled.add("spotify")
                else:
                    entitled.add("locket")
                if has_wink_in_catalog:
                    entitled.add("wink")

    desired_apps = {aid: (aid in entitled) for aid in controllable_ids}
    return desired_apps, entitled, [oid for oid, _ in effective_shop]


def reconcile_single_uid_apps(
    uid_string: str = "",
    username: str = "",
    token: str = "",
    upstream_item: dict | None = None,
) -> dict:
    """Đối soát & đồng bộ lại trạng thái Bật/Tắt App chuẩn xác cho 1 UID dựa theo đơn Bot/Web + Web Chính."""
    uid_clean = str(uid_string or "").strip()
    uname_clean = str(username or "").strip().lstrip("@")
    if not uid_clean and uname_clean:
        try:
            looked = api.lookup_dns_v2_for_customer(uname_clean, "locket", force_refresh=True)
            if looked:
                uid_clean = str(looked.get("uid") or "").strip()
                token = token or str(looked.get("dns_v2_token") or "").strip()
        except Exception:
            pass
    if not uid_clean and not token:
        return {"ok": False, "error": "Thiếu UID / Username để đồng bộ App"}

    needles = {x.lower().lstrip("@") for x in (uid_clean, uname_clean) if x}
    desired_apps, entitled, matched_oids = compute_expected_apps_for_account(
        db.get_orders(), needles, upstream_item=upstream_item
    )
    is_expired = _is_upstream_item_expired(upstream_item)
    if not entitled and not is_expired:
        return {"ok": False, "error": "Không tìm thấy gói cước hợp lệ cho tài khoản này"}

    if is_expired:
        sync_res = _enforce_uid_apps_blocking(
            target_uid=uid_clean,
            desired_apps={aid: False for aid in _controllable_app_ids()},
            required_enable_ids=set(),
            v2_tok=token,
        )
    else:
        sync_res = enable_uid_apps_preserving_existing(
            target_uid=uid_clean,
            enable_ids={k for k, v in desired_apps.items() if v},
            v2_tok=token,
        )
    for oid in matched_oids:
        try:
            db.update_order(
                oid,
                apps_addon_synced=bool(sync_res.get("apps_addon_synced")),
                apps_enabled=sync_res.get("apps_enabled") or [k for k, v in desired_apps.items() if v],
                apps_sync_error=sync_res.get("apps_sync_error") or "",
            )
        except Exception:
            pass
    return {"ok": bool(sync_res.get("apps_addon_synced")), "desired": desired_apps, **sync_res}


def reconcile_all_uid_apps(
    apply_changes: bool = True,
    active_only: bool = False,
    max_items: int = 0,
    expired_only: bool = False,
) -> dict:
    """
    Quét tài khoản trên Web Chính (/api/uid/list) đối chiếu với đơn Bot + Web (db.get_orders()):
      - Tài khoản ACTIVE: bật đủ App đã mua (+ Wink VIP 0đ), tắt app chưa mua.
      - Tài khoản EXPIRED (hết hạn): tự động TẮT TOÀN BỘ App đang bật.
    """
    uids = api.get_activated_uids(force_refresh=True) or []
    orders = db.get_orders() or {}
    now_utc = datetime.now(timezone.utc)

    # Gom nhóm bản ghi cùng username để nhận biết khách có song song cả gói Locket và Spotify
    by_uname: dict[str, list[dict]] = {}
    for it in uids:
        un_k = str(it.get("username") or "").strip().lower().lstrip("@")
        if un_k:
            by_uname.setdefault(un_k, []).append(it)

    candidates: list[dict] = []
    for it in sorted(uids, key=lambda x: str(x.get("createdAt") or ""), reverse=True):
        uid_s = str(it.get("uidString") or it.get("uid") or "").strip()
        if not uid_s:
            continue
        is_exp = _is_upstream_item_expired(it, now_utc)
        if expired_only and not is_exp:
            continue
        if active_only and is_exp:
            continue
        candidates.append(it)
        if max_items > 0 and len(candidates) >= max_items:
            break

    def _inspect_and_fix(it: dict) -> dict:
        uid_s = str(it.get("uidString") or it.get("uid") or "").strip()
        uname = str(it.get("username") or "").strip().lstrip("@")
        tok = str(it.get("dnsV2Token") or "").strip()
        pkg_code = str((it.get("package") or {}).get("code") or "").strip().upper()
        is_exp = _is_upstream_item_expired(it, now_utc)
        un_low = uname.lower()
        needles = {x for x in (uid_s.lower(), un_low) if x}
        desired_apps, entitled, matched_oids = compute_expected_apps_for_account(
            orders, needles, upstream_item=it, related_upstream_items=by_uname.get(un_low)
        )
        try:
            cur_res = api.get_uid_apps(uid_string=uid_s, token=tok)
            actual_map = _extract_uid_apps_state_map(cur_res)
        except Exception as e_get:
            return {
                "uid": uid_s,
                "username": uname,
                "package": pkg_code,
                "expired": is_exp,
                "status": "error",
                "error": str(e_get)[:140],
            }

        desired_for_uid = dict(desired_apps)
        if is_exp:
            for k_act, v_act in actual_map.items():
                if v_act is True and k_act not in desired_for_uid:
                    desired_for_uid[k_act] = False
        else:
            # Tài khoản đang ACTIVE: tuyệt đối giữ nguyên mọi app đang BẬT (tránh tắt nhầm app Admin bật tay)
            for k_act, v_act in actual_map.items():
                if v_act is True:
                    desired_for_uid[k_act] = True

        need_on = [k for k, v in desired_for_uid.items() if v and actual_map.get(k) is not True]
        need_off = [k for k, v in desired_for_uid.items() if not v and actual_map.get(k) is True] if is_exp else []
        if not need_on and not need_off:
            return {
                "uid": uid_s,
                "username": uname,
                "package": pkg_code,
                "expired": is_exp,
                "status": "already_ok",
                "desired_on": [k for k, v in desired_for_uid.items() if v],
                "matched_orders": matched_oids,
            }

        if not apply_changes:
            return {
                "uid": uid_s,
                "username": uname,
                "package": pkg_code,
                "expired": is_exp,
                "status": "mismatch",
                "need_on": need_on,
                "need_off": need_off,
                "desired_on": [k for k, v in desired_for_uid.items() if v],
                "matched_orders": matched_oids,
            }

        if is_exp:
            sync_res = _enforce_uid_apps_blocking(
                target_uid=uid_s,
                desired_apps=desired_for_uid,
                required_enable_ids=set(),
                v2_tok=tok,
                supported_ids=set(actual_map.keys()) if actual_map else None,
            )
        else:
            sync_res = enable_uid_apps_preserving_existing(
                target_uid=uid_s,
                enable_ids=need_on,
                v2_tok=tok,
            )
        for oid in matched_oids:
            try:
                db.update_order(
                    oid,
                    apps_addon_synced=bool(sync_res.get("apps_addon_synced")),
                    apps_enabled=sync_res.get("apps_enabled") or [k for k, v in desired_for_uid.items() if v],
                    apps_sync_error=sync_res.get("apps_sync_error") or "",
                )
            except Exception:
                pass
        return {
            "uid": uid_s,
            "username": uname,
            "package": pkg_code,
            "expired": is_exp,
            "status": "fixed" if sync_res.get("apps_addon_synced") else "error",
            "turned_on": need_on,
            "turned_off": need_off,
            "desired_on": [k for k, v in desired_for_uid.items() if v],
            "error": sync_res.get("apps_sync_error") or "",
            "matched_orders": matched_oids,
        }

    results: list[dict] = []
    if candidates:
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(_inspect_and_fix, candidates))

    already_ok = sum(1 for r in results if r["status"] == "already_ok")
    fixed_cnt = sum(1 for r in results if r["status"] == "fixed")
    mismatch_cnt = sum(1 for r in results if r["status"] == "mismatch")
    failed_cnt = sum(1 for r in results if r["status"] == "error")
    expired_checked = sum(1 for r in results if r.get("expired"))
    expired_turned_off = sum(1 for r in results if r.get("expired") and r["status"] == "fixed")
    changed_rows = [r for r in results if r["status"] in ("fixed", "mismatch", "error")]
    return {
        "ok": True,
        "apply_changes": apply_changes,
        "checked": len(results),
        "already_ok": already_ok,
        "fixed": fixed_cnt,
        "expired_checked": expired_checked,
        "expired_turned_off": expired_turned_off,
        "mismatched": mismatch_cnt if not apply_changes else (fixed_cnt + failed_cnt),
        "failed": failed_cnt,
        "details": changed_rows[:120],
    }


async def _sync_uid_apps_for_order(
    order_id: str,
    order: dict,
    product_key: str,
    uid_str: str,
    v2_tok: str,
    candidate_accounts: list[str],
    after_create: bool = True,
) -> dict:
    """Tự động bật đúng các App khách đã chọn (locket, wink, meitu, spotify, youtube, duolingo) lên DNS V2 sau thanh toán."""
    if product_key not in ("locket", "spotify", "combo", "locket_spotify", "apps_upgrade"):
        return {}
    try:
        db.apply_custom_prices()
    except Exception:
        pass

    target_uid = str(
        uid_str
        or (order.get("spotify_uid") if product_key == "spotify" else order.get("locket_uid"))
        or order.get("upstream_uid")
        or ""
    ).strip()
    svc_lookup = "spotify" if product_key == "spotify" else "locket"

    if not target_uid and v2_tok:
        try:
            tok_apps = await asyncio.to_thread(api.get_uid_apps, token=v2_tok)
            if isinstance(tok_apps, dict) and tok_apps.get("uidString"):
                target_uid = str(tok_apps["uidString"]).strip()
        except Exception:
            pass
    if not target_uid and candidate_accounts:
        try:
            r_res = await asyncio.to_thread(api.resolve_uid, candidate_accounts[0], service=svc_lookup)
            r_dt = r_res.get("data") if isinstance(r_res, dict) and isinstance(r_res.get("data"), dict) else (r_res if isinstance(r_res, dict) else {})
            if isinstance(r_dt, dict) and (r_dt.get("uid") or r_dt.get("uidString")):
                target_uid = str(r_dt.get("uidString") or r_dt.get("uid") or "").strip()
        except Exception:
            pass
    if not target_uid and not v2_tok:
        return {"apps_addon_synced": False, "apps_sync_error": "Thiếu uidString hoặc token DNS V2"}

    raw_selected = order.get("apps_addon_apps")
    has_addon_flag = bool(order.get("has_apps_addon"))
    selected_addons = config.normalize_addon_apps(
        raw_selected,
        product=product_key,
        legacy_has_addon=(has_addon_flag and not raw_selected),
        plan=str(order.get("plan") or ""),
    )

    prior_apps = _customer_prior_app_privileges(candidate_accounts, target_uid, exclude_order_id=order_id)
    upstream_enabled_apps: set[str] = set()
    # Chỉ đọc app đang bật sẵn trước đó khi nâng cấp hoặc đơn gia hạn; nếu khách có đơn cũ, bảo toàn mọi app đã bật tay
    has_prior_done_order = bool(prior_apps) or any(
        od and od.get("status") == "done" and od.get("order_id") != order_id
        and (
            {str(c or "").strip().lower().lstrip("@") for c in (*(candidate_accounts or []), target_uid) if str(c or "").strip()}
            & {str(od.get(k) or "").strip().lower().lstrip("@") for k in ("uid", "account_target", "display_name", "locket_uid", "upstream_uid") if od.get(k)}
        )
        for od in (db.get_orders() or {}).values()
    )
    if product_key == "apps_upgrade" or has_prior_done_order:
        # Bảo toàn toàn bộ app Admin đã bật tay hoặc khách đã mở trước đó trên DNS V2
        try:
            cur_state = await asyncio.to_thread(api.get_uid_apps, uid_string=target_uid, token=v2_tok)
            for item in (cur_state.get("apps") or []):
                if isinstance(item, dict) and item.get("enabled"):
                    aid_on = str(item.get("appId") or "").strip().lower()
                    if aid_on:
                        upstream_enabled_apps.add(aid_on)
        except Exception:
            pass

    standalone_app = str(order.get("standalone_app") or "").strip().lower()
    is_trial_order = config.is_test_trial_plan(str(order.get("plan") or ""), "")
    is_aio_order = bool(order.get("is_all_in_one"))
    aio_chosen = {
        str(x or "").strip().lower()
        for x in (order.get("all_in_one_apps") or [])
        if str(x or "").strip()
    }
    has_wink_in_catalog = "wink" in getattr(config, "APPS_ADDON_MAP", {})

    if is_aio_order and aio_chosen:
        entitled_apps: set[str] = set(aio_chosen) | set(selected_addons) | set(prior_apps) | upstream_enabled_apps
        if has_wink_in_catalog:
            entitled_apps.add("wink")
        required_enable_ids = set(aio_chosen) | set(selected_addons)
        if has_wink_in_catalog:
            required_enable_ids.add("wink")
    elif product_key == "spotify":
        entitled_apps = {"spotify"} | set(prior_apps) | upstream_enabled_apps
        if has_wink_in_catalog:
            entitled_apps.add("wink")
        required_enable_ids = {"spotify"} | set(selected_addons)
        if has_wink_in_catalog:
            required_enable_ids.add("wink")
    elif standalone_app:
        entitled_apps = {standalone_app} | set(selected_addons) | set(prior_apps) | upstream_enabled_apps
        if has_wink_in_catalog:
            entitled_apps.add("wink")
        required_enable_ids = {standalone_app} | set(selected_addons)
        if has_wink_in_catalog:
            required_enable_ids.add("wink")
    else:
        entitled_apps = {"locket"} | set(selected_addons) | set(prior_apps) | upstream_enabled_apps
        if product_key in ("combo", "locket_spotify"):
            entitled_apps.add("spotify")
        if product_key in ("locket", "combo", "locket_spotify") and has_wink_in_catalog:
            entitled_apps.add("wink")
        required_enable_ids = {"locket"} | set(selected_addons)
        if product_key in ("combo", "locket_spotify"):
            required_enable_ids.add("spotify")
        if product_key in ("locket", "combo", "locket_spotify") and has_wink_in_catalog:
            required_enable_ids.add("wink")

    controllable_ids = _controllable_app_ids()
    desired_apps = {aid: (aid in entitled_apps) for aid in controllable_ids}

    res_sync = await asyncio.to_thread(
        _enforce_uid_apps_blocking,
        target_uid,
        desired_apps,
        required_enable_ids,
        v2_tok,
        0.6 if after_create else 0.0,
    )
    if not res_sync.get("apps_addon_synced"):
        logger.warning("Auto set_uid_apps failed for %s (%s): %s", order_id, target_uid or v2_tok, res_sync.get("apps_sync_error"))
    return res_sync


def resolve_order_product_meta(order: dict) -> tuple[dict, dict]:
    """Lấy metadata (name, emoji, label, price) an toàn cho mọi loại đơn (bao gồm studio_caption, filter_topup)."""
    product_key = order.get("product", "")
    plan_key = order.get("plan", "")
    if product_key == "studio_caption":
        return (
            {"name": "Studio Chỉnh Chú Thích & Khung Viền", "emoji": "🎨", "service": "studio"},
            {"label": "Bản Quyền Vĩnh Viễn", "packageCode": "STUDIO", "price": order.get("price", 10000)},
        )
    if product_key == "filter_topup":
        pack_info = getattr(config, "FILTER_TOPUP_PACKS", {}).get(str(plan_key), {})
        turns = pack_info.get("turns") or (int(plan_key) if str(plan_key).isdigit() else 20)
        label = order.get("plan_label") or pack_info.get("label") or f"Gói {turns} Lượt Filter AI"
        return (
            {"name": "Nạp Lượt Filter AI", "emoji": "🎭", "service": "filter_topup"},
            {"label": label, "packageCode": f"FILTER_{plan_key}", "price": order.get("price", pack_info.get("price", 7000))},
        )
    if product_key == "caption_pack":
        pack_info = getattr(config, "CAPTION_TOPUP_PACKS", {}).get(str(plan_key), {})
        caps = pack_info.get("captions") or (int(plan_key) if str(plan_key).isdigit() else 10)
        label = order.get("plan_label") or pack_info.get("label") or f"Gói +{caps} Caption VIP"
        return (
            {"name": "Mua Thêm Caption VIP", "emoji": "💬", "service": "caption_pack"},
            {"label": label, "packageCode": f"CAPTION_{plan_key}", "price": order.get("price", pack_info.get("price", 5000))},
        )
    if product_key == "apps_upgrade":
        addon_ids = config.normalize_addon_apps(order.get("apps_addon_apps"), product="apps_upgrade")
        label = order.get("plan_label") or config.format_addon_apps_label(addon_ids) or "Mở thêm App VIP"
        return (
            {"name": "Nâng Cấp Thêm App Đi Kèm", "emoji": "📱", "service": "apps_upgrade"},
            {"label": label, "packageCode": "APPS_UPGRADE", "price": order.get("price", 0)},
        )
    if product_key == "jayteam_ext":
        jt_cfg = db.get_jayteam_ext_config(public_only=True)
        dur_label = order.get("plan_label") or ((jt_cfg.get("durations") or {}).get(str(plan_key)) or {}).get("label") or str(plan_key)
        return (
            {"name": jt_cfg.get("title") or "VIP Đa Ứng Dụng (10 App)", "emoji": "🚀", "service": "jayteam_ext"},
            {"label": dur_label, "packageCode": f"JT_{str(plan_key).upper()}", "price": order.get("price", 0)},
        )
    pv = PRODUCTS.get(product_key, {"name": str(product_key or "Dịch vụ VIP"), "emoji": "📦", "plans": {}})
    plnv = pv.get("plans", {}).get(plan_key, {"label": order.get("plan_label") or str(plan_key or "VIP"), "price": order.get("price", 0)})
    return pv, plnv


def payment_deadline(order: dict) -> float | None:
    try:
        return datetime.fromisoformat(order["created_at"].replace("Z", "+00:00")).timestamp() + PAYMENT_WINDOW_SECONDS
    except (KeyError, ValueError, TypeError, AttributeError):
        return None


def auto_activate_deadline(order: dict) -> float | None:
    try:
        return datetime.fromisoformat(order["created_at"].replace("Z", "+00:00")).timestamp() + AUTO_ACTIVATE_WINDOW_SECONDS
    except (KeyError, ValueError, TypeError, AttributeError):
        return None


def payment_matches_order(order: dict, account: str, content: str, amount: float) -> bool:
    shop_account = re.sub(r"\s+", "", str(getattr(config, "ACCOUNT_NO", "") or "").strip())
    tx_account = re.sub(r"\s+", "", str(account or "").strip())
    candidate_oids = []
    for raw_cand in (order.get("order_id"), order.get("draft_order_id"), order.get("bank_memo")):
        c_u = str(raw_cand or "").upper().strip()
        if c_u and c_u not in candidate_oids:
            candidate_oids.append(c_u)
    if not candidate_oids or not shop_account:
        return False
    # Chuẩn hóa số 0 đầu (vd: 034528022007 vs 34528022007); chỉ từ chối nếu tx_account thực sự là số tài khoản khác
    if tx_account:
        shop_norm = shop_account.lstrip("0") or shop_account
        tx_norm = tx_account.lstrip("0") or tx_account
        if tx_norm != shop_norm and tx_account != shop_account:
            return False
    if not (math.isfinite(amount) and amount > 0):
        return False
    od_price = int(order.get("price", 0) or 0)
    momo_exact = int(order.get("momo_exact_amount") or 0)
    amt_int = int(round(amount))
    valid_amt = (0 < od_price <= amount) or (momo_exact > 0 and amt_int == momo_exact and abs(amount - amt_int) < 1e-4)
    if not valid_amt:
        return False

    raw_up = str(content or "").replace("Đ", "D").replace("đ", "d").upper()
    raw_up = "".join(ch for ch in unicodedata.normalize("NFKD", raw_up) if not unicodedata.combining(ch))
    norm_content = re.sub(r"\s+", " ", raw_up).strip()

    for raw_oid in candidate_oids:
        # Mã đơn tuần tự mới (ALO1, ALO2, ALO3...): chặn khớp nhầm chuỗi con (ALO1 != ALO10, ZALO1 != ALO1)
        m_alo = re.fullmatch(r"(?:ORDER[:.\s_-]*)?ALO(\d+)", raw_oid)
        if m_alo:
            alo_num = re.escape(m_alo.group(1))
            if re.search(
                rf"(?:(?<![A-Z0-9])|(?<![A-Z0-9])ORDER[:.\s_-]*|(?<![A-Z0-9])MOMO[:.\s_-]*)ALO[:.\s_-]*{alo_num}(?![0-9])",
                norm_content,
            ):
                return True
            continue

        escaped_oid = re.escape(raw_oid)
        # Tương thích mọi định dạng ngân hàng/ví VN (kể cả MoMo dính thêm số/trace ngay sau mã đơn hoặc có :, ., _, -)
        if (
            re.search(rf"ORDER[:.\s_-]*{escaped_oid}", norm_content)
            or re.search(rf"(?<![A-Z0-9]){escaped_oid}(?![A-Z0-9])", norm_content)
        ):
            return True

        # Hỗ trợ thêm các mã đơn cũ từng sinh ký tự 0/O hoặc 1/I nếu ngân hàng/khách gõ nhầm
        if len(raw_oid) >= 6:
            fuzzy_oid = "".join(
                "[0O]" if ch in ("0", "O") else ("[1I]" if ch in ("1", "I") else re.escape(ch))
                for ch in raw_oid
            )
            if (
                re.search(rf"ORDER[:.\s_-]*{fuzzy_oid}", norm_content)
                or re.search(rf"(?<![A-Z0-9]){fuzzy_oid}(?![A-Z0-9])", norm_content)
            ):
                return True

    # Khớp tự động cho giao dịch MoMo / ZaloPay dùng số tiền lẻ định danh (khi ví làm mất mã đơn)
    if momo_exact > 0 and amt_int == momo_exact and abs(amount - amt_int) < 1e-4:
        has_other_token = bool(re.search(r"(?<![A-Z0-9])(?:ALO[:.\s_-]*\d+|TMP[A-Z0-9]{5,}|ORDER[:.\s_-]*[A-Z0-9]{5,})(?![A-Z0-9])", norm_content))
        if _detect_tx_wallet(norm_content) or not has_other_token:
            return True
    return False


def is_zalo_group_eligible_order(order: dict | None) -> bool:
    """Chỉ gửi nhắc nhở tham gia Nhóm Zalo cho gói 6 Tháng, 1 Năm hoặc Vĩnh Viễn (ẩn với gói 5k / Test 3 Ngày / gói lẻ)."""
    if not isinstance(order, dict):
        return False
    prod = str(order.get("product") or "").strip().lower()
    plan = str(order.get("plan") or "").strip().lower()
    if prod in ("filter_topup", "caption_pack", "studio_caption", "apps_upgrade"):
        return False
    if plan == "test":
        return False
    if prod == "locket_ai":
        return True
    if plan in ("6m", "1y", "ltm"):
        return True
    return False


async def _send_zalo_group_reminder(bot, chat_id: int) -> None:
    """Gửi nhắc nhở khách tham gia nhóm Zalo kèm ảnh QR (nếu có) sau khi thanh toán thành công."""
    zalo_url = getattr(config, "ZALO_GROUP_URL", "").strip()
    zalo_qr = getattr(config, "ZALO_GROUP_QR", "zalo_group_qr.png").strip()

    # Tạo nội dung tin nhắn nhắc nhở
    reminder_text = (
        "👥 <b>THAM GIA NHÓM ZALO HỖ TRỢ — ALOPREMIUM</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "🎉 Cảm ơn bạn đã mua hàng tại AloPremium!\n\n"
        "📢 Hãy tham gia <b>Nhóm Zalo</b> của chúng tôi để:\n"
        "• Nhận <b>hỗ trợ kỹ thuật nhanh nhất</b> 24/7\n"
        "• Cập nhật <b>khuyến mãi & mã giảm giá VIP</b> độc quyền\n"
        "• Giao lưu cùng cộng đồng người dùng AloPremium\n"
    )
    if zalo_url:
        reminder_text += f"\n🔗 Link tham gia: <a href='{zalo_url}'>{zalo_url}</a>"
    reminder_text += "\n\n📱 <i>Quét mã QR bên dưới bằng Zalo để vào nhóm ngay!</i>"

    # Tạo nút bấm
    try:
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup
        buttons = []
        if zalo_url:
            buttons.append([InlineKeyboardButton("👥 Vào Nhóm Zalo Ngay", url=zalo_url)])
        support_phone = getattr(config, "SUPPORT_PHONE", "").strip()
        if support_phone:
            buttons.append([InlineKeyboardButton(f"📞 Hotline / Zalo CSKH: {support_phone}", url=f"https://zalo.me/{support_phone}")])
        kb = InlineKeyboardMarkup(buttons) if buttons else None
    except Exception:
        kb = None

    # Gửi ảnh QR nhóm Zalo nếu tồn tại file
    qr_sent = False
    if zalo_qr:
        import os
        # Thử tìm file QR ở nhiều vị trí
        qr_candidates = [
            zalo_qr,
            os.path.join(os.path.dirname(__file__), zalo_qr),
            os.path.join(os.path.dirname(__file__), "assets", zalo_qr),
        ]
        for qr_path in qr_candidates:
            if os.path.isfile(qr_path):
                try:
                    with open(qr_path, "rb") as f:
                        await bot.send_photo(
                            chat_id=chat_id,
                            photo=f,
                            caption=reminder_text,
                            parse_mode=ParseMode.HTML,
                            reply_markup=kb,
                        )
                    qr_sent = True
                    break
                except Exception as e_qr:
                    logger.warning(f"Could not send Zalo QR photo: {e_qr}")

    # Nếu không gửi được ảnh QR, gửi tin nhắn text thường
    if not qr_sent:
        try:
            await bot.send_message(
                chat_id=chat_id,
                text=reminder_text,
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
            )
        except Exception as e_txt:
            logger.warning(f"Could not send Zalo group reminder: {e_txt}")


def _is_transient_activation_error(exc: Exception) -> bool:
    """Nhận diện lỗi tạm thời từ upstream CTV (HTTP 500/502/503/504/429 hoặc lỗi mạng/timeout)."""
    st = getattr(exc, "status_code", None)
    if isinstance(st, int) and st in (429, 500, 502, 503, 504):
        return True
    if isinstance(exc, (httpx.TimeoutException, httpx.TransportError)):
        return True
    err_low = str(exc or "").lower()
    return any(tok in err_low for tok in (
        "http 500", "[500]", "http 502", "http 503", "http 504",
        "internal_server_error", "rate_limit_exceeded",
        "timed out", "timeout", "connecterror", "readtimeout",
    ))


def _parse_utc_iso_dt(val) -> datetime | None:
    if not val:
        return None
    try:
        dt = datetime.fromisoformat(str(val).strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _try_recover_post_error_activation(
    acc: str,
    package_code: str,
    service: str,
    call_started_utc: datetime,
    uid_string: str = "",
) -> dict | None:
    """
    Khi POST /api/uid/create bị 5xx hoặc timeout, kiểm tra lại Web Chính xem UID đã được
    kích hoạt xong ở server upstream hay chưa để giao đơn luôn mà không trừ Coin 2 lần.
    """
    target_q = str(uid_string or acc or "").strip().lstrip("@")
    pkg_up = str(package_code or "").strip().upper()
    svc_l = str(service or "locket").strip().lower()
    if not target_q or not pkg_up:
        return None

    try:
        chk = api.check_uid_details(acc or target_q, service=svc_l, force_refresh=True)
    except Exception:
        chk = None
    data = chk.get("data") if isinstance(chk, dict) and isinstance(chk.get("data"), dict) else (chk if isinstance(chk, dict) else {})
    if not isinstance(data, dict) or not (data.get("active") or str(data.get("status") or "").upper() == "ACTIVE"):
        return None
    if data.get("isMine") is False:
        return None

    pkg_obj = data.get("package") if isinstance(data.get("package"), dict) else {}
    cur_pkg_code = str(pkg_obj.get("code") or "").strip().upper()
    if cur_pkg_code and cur_pkg_code != pkg_up:
        return None

    resolved_uid = str(data.get("uidString") or data.get("uid") or uid_string or "").strip()
    resolved_uname = str(data.get("username") or acc or "").strip().lstrip("@")
    exp_str = str(data.get("expiresAt") or "").strip()
    exp_dt = _parse_utc_iso_dt(exp_str)
    dur_days = 0
    try:
        dur_days = int(pkg_obj.get("durationDays") or 0)
    except (TypeError, ValueError):
        dur_days = 0
    if dur_days <= 0:
        try:
            dur_days = int((api.get_package_map().get(pkg_up) or {}).get("durationDays") or 0)
        except Exception:
            dur_days = 0

    matched_list_item = None
    try:
        items = api.search_uid_list(resolved_uname or resolved_uid, service=svc_l, force_refresh=True) or []
        for it in items:
            if not isinstance(it, dict):
                continue
            it_uid = str(it.get("uidString") or it.get("uid") or "").strip()
            it_un = str(it.get("username") or "").strip().lower()
            if (resolved_uid and it_uid == resolved_uid) or (resolved_uname and it_un == resolved_uname.lower()):
                matched_list_item = it
                break
    except Exception:
        matched_list_item = None

    freshly_activated = False
    if exp_dt and 0 < dur_days < 3650:
        derived_start = exp_dt - timedelta(days=dur_days)
        if abs((derived_start - call_started_utc).total_seconds()) <= 180:
            freshly_activated = True
    if not freshly_activated and matched_list_item:
        cr_dt = _parse_utc_iso_dt(matched_list_item.get("createdAt"))
        if cr_dt and (cr_dt - call_started_utc).total_seconds() >= -60:
            freshly_activated = True

    if not freshly_activated:
        return None

    tok = ""
    v2_url = ""
    if matched_list_item:
        tok, v2_url = api.extract_dns_v2_from_response(matched_list_item)
        if not exp_str:
            exp_str = str(matched_list_item.get("expiresAt") or "").strip()
        if not pkg_obj and isinstance(matched_list_item.get("package"), dict):
            pkg_obj = matched_list_item["package"]

    price_coin = pkg_obj.get("priceCoin")
    if price_coin is None:
        try:
            price_coin = (api.get_package_map().get(pkg_up) or {}).get("priceCoin")
        except Exception:
            price_coin = None

    logger.info("Recovered post-5xx/timeout activation from upstream state for %s (%s)", resolved_uname or resolved_uid, pkg_up)
    return {
        "ok": True,
        "recovered": True,
        "data": {
            "uid": {
                "uidString": resolved_uid,
                "username": resolved_uname,
                "status": "ACTIVE",
                "expiresAt": exp_str,
            },
            "order": {
                "packageCode": pkg_up,
                "priceCoin": price_coin,
                "expiresAt": exp_str,
            },
            "dnsV2Token": tok,
            "dnsV2ProfileUrl": v2_url,
        },
    }


async def _create_subscription_with_recovery(
    uid: str,
    package_code: str,
    service: str,
    note: str = "",
    uid_string: str = "",
    max_attempts: int = 3,
) -> dict:
    """
    Gọi POST /api/uid/create kèm chống trừ Coin 2 lần & tự động thử lại khi Web Chính
    trả lỗi tạm thời (HTTP 500/502/503/504/429 hoặc timeout).
    """
    call_started_utc = datetime.now(timezone.utc)
    attempts = max(1, min(3, int(max_attempts or 3)))
    last_exc = None
    for attempt in range(attempts):
        try:
            return await asyncio.to_thread(
                api.create_subscription,
                uid=uid,
                package_code=package_code,
                service=service,
                note=note,
                uid_string=uid_string,
            )
        except Exception as exc:
            last_exc = exc
            if not _is_transient_activation_error(exc):
                raise
            logger.warning(
                "Transient activation error (attempt %s/%s) for %s (%s/%s): %s",
                attempt + 1, attempts, uid, service, package_code, exc,
            )
            await asyncio.sleep(0.6)
            try:
                recovered = await asyncio.to_thread(
                    _try_recover_post_error_activation,
                    uid,
                    package_code,
                    service,
                    call_started_utc,
                    uid_string,
                )
            except Exception:
                recovered = None
            if recovered is not None:
                return recovered
            if attempt + 1 < attempts:
                await asyncio.sleep(1.0 * (attempt + 1))
    raise last_exc


def format_activation_failure_hint(err_msg: str, order_id: str = "") -> str:
    """Sinh gợi ý xử lý đúng nguyên nhân lỗi (phân biệt lỗi 5xx Web Chính vs hết Coin vs sai Username)."""
    err_low = str(err_msg or "").lower()
    if any(tok in err_low for tok in (
        "500", "502", "503", "504", "internal_server_error",
        "lỗi máy chủ api", "timed out", "timeout", "connecterror", "readtimeout",
    )):
        return (
            "💡 <b>Nguyên nhân &amp; Cách xử lý:</b>\n"
            "Lỗi tạm thời từ máy chủ Web Chính (<code>locket.2707226.xyz</code>), <b>không phải do sai Username</b>.\n"
            "Hệ thống đã tự thử lại nhưng máy chủ gốc vẫn bận. Vui lòng đợi 10–30 giây rồi bấm <b>✅ Duyệt &amp; Kích hoạt</b> lại "
            "(hoặc kiểm tra UID trong Admin để chắc chắn đơn chưa kích hoạt trước đó)."
        )
    if "402" in err_low or "insufficient" in err_low or "hết coin" in err_low or "không đủ coin" in err_low:
        return "🚨 <b>KHẨN: Ví Coin CTV không đủ!</b> Vui lòng nạp thêm Coin trên <code>locket.2707226.xyz</code> rồi bấm <b>✅ Duyệt &amp; Kích hoạt</b> lại."
    if "401" in err_low or "403" in err_low or "unauthorized" in err_low or "150k" in err_low:
        return "🚨 <b>KHẨN: Lỗi xác thực API Key CTV!</b> Kiểm tra Secret Key / kích hoạt tài khoản CTV trên <code>locket.2707226.xyz</code>."
    if "409" in err_low or "ctv khác" in err_low or "người khác" in err_low:
        return "⚠️ <b>Lưu ý:</b> UID này đang còn hạn hoạt động thuộc một tài khoản CTV khác."
    oid_clean = str(order_id or "").strip() or "<mã_đơn>"
    return (
        "💡 <b>Cách xử lý nếu khách nhập sai Username:</b>\n"
        "Nhắn khách gửi lại Username/Link chuẩn, sau đó gửi lệnh:\n"
        f"<code>/duyet {oid_clean} &lt;username_đúng&gt;</code> để hệ thống sửa và tự động duyệt lại!"
    )


def _build_admin_success_alert_text(order: dict, product_key: str, pv: dict, plnv: dict, order_id: str) -> str:
    """Tạo nội dung thông báo Telegram Admin khi kích hoạt đơn thành công, hiển thị rõ giá gốc/mã giảm và quà Wink 0đ."""
    from html import escape as _html_esc
    if product_key == "filter_topup":
        admin_header = "🎭 <b>[CẦN CỘNG LƯỢT FILTER AI — ĐÃ THANH TOÁN]</b>"
    elif product_key == "caption_pack":
        admin_header = "💬 <b>[ĐÃ CỘNG QUOTA CAPTION TỰ ĐỘNG]</b>"
    elif product_key == "apps_upgrade":
        admin_header = "📱 <b>[ĐÃ NÂNG CẤP THÊM APP ĐI KÈM — LÃI 0 XU]</b>"
    else:
        admin_header = "💰 <b>[KÍCH HOẠT THÀNH CÔNG]</b>"

    pkg_code_disp = str(order.get("package_code") or plnv.get("packageCode") or "").strip().upper()
    order_addons = config.normalize_addon_apps(
        order.get("apps_addon_apps"),
        product=product_key,
        legacy_has_addon=bool(order.get("has_apps_addon") and not order.get("apps_addon_apps")),
        plan=str(order.get("plan") or ""),
        package_code=pkg_code_disp,
    )
    order_standalone = str(order.get("standalone_app") or "").strip().lower()
    order_standalone_name = str(order.get("standalone_app_name") or "").strip()
    has_free_wink = ("wink" in order_addons and order_standalone != "wink")

    apps_line = ""
    if order_standalone:
        non_wink_ids = [a for a in order_addons if a != "wink"] or [order_standalone]
        base_lbl = config.format_addon_apps_label(non_wink_ids) or order_standalone_name or order_standalone
        wink_suffix = " + Wink VIP (Tặng 0đ)" if has_free_wink else ""
        apps_state = "✅ Đã tự động BẬT" if order.get("apps_addon_synced") else f"⚠️ Lỗi tự bật: {_html_esc(str(order.get('apps_sync_error') or 'Kiểm tra nút App'))}"
        apps_line = f"\n• Chế độ DNS: <b>✨ Chỉ bật {_html_esc(base_lbl + wink_suffix)} (Tắt Locket)</b> ({apps_state})"
    elif order_addons:
        addons_label = config.format_addon_apps_label(order_addons) or getattr(config, "APPS_ADDON_LABEL", "App VIP")
        addon_p_val = int(order.get("apps_addon_price") or 0)
        fee_note = f"+{utils.fmt_price(addon_p_val)}" if addon_p_val > 0 else "Trọn gói"
        apps_state = "✅ Đã tự động BẬT" if order.get("apps_addon_synced") else f"⚠️ Lỗi tự bật: {_html_esc(str(order.get('apps_sync_error') or 'Kiểm tra nút App'))}"
        apps_line = f"\n• App đi kèm ({fee_note}): <b>✨ {_html_esc(addons_label)}</b> ({apps_state})"

    paid_price = int(order.get("price") or 0)
    orig_price = int(order.get("original_price") or order.get("orig_price") or paid_price)
    disc_code = str(order.get("discount_code") or "").strip().upper()
    if orig_price > paid_price or disc_code:
        disc_parts = []
        if orig_price > paid_price:
            disc_parts.append(f"Giá gốc: {utils.fmt_price(orig_price)}")
        if disc_code:
            disc_parts.append(f"Mã: <code>{_html_esc(disc_code)}</code>")
        price_note = f" <i>({' · '.join(disc_parts)})</i>"
    else:
        price_note = ""

    coin_val = order.get("ctv_cost_coin")
    if coin_val is not None:
        coin_notes = [p for p in (pkg_code_disp, "Wink 0 Coin" if has_free_wink else "") if p]
        coin_extra = f" <i>({' · '.join(coin_notes)})</i>" if coin_notes else ""
        coin_line = f"\n• Phí API: <b>{coin_val} Coin</b>{coin_extra}"
    else:
        coin_line = ""

    exp_line = (
        f"\n• Hết hạn: <code>{utils.fmt_datetime(order.get('expires_at'))}</code>"
        if order.get("expires_at") and not str(order.get("expires_at")).startswith("2099")
        else ""
    )
    pkg_display_name = order_standalone_name or str(pv["name"])
    return (
        f"{admin_header}\n"
        f"• Mã đơn: <code>{utils.format_bank_memo(order_id)}</code>\n"
        f"• Gói: <b>{_html_esc(pkg_display_name)} ({_html_esc(str(plnv['label']))})</b>\n"
        f"• Khách: {_html_esc(str(order.get('display_name') or ''))} (<code>@{_html_esc(str(order.get('uid') or ''))}</code>)\n"
        f"• Nguồn: <b>{_html_esc(str(order.get('source', 'Telegram')).upper())}</b>\n"
        f"• Số tiền: <b>{utils.fmt_price(paid_price)}</b>{price_note}{apps_line}{coin_line}{exp_line}"
    )


async def execute_order_activation(bot, order_id: str) -> tuple[bool, str]:
    with _processing_lock:
        if order_id in _processing_orders:
            return False, "Đơn hàng đang được xử lý."
        _processing_orders.add(order_id)
    try:
        return await _execute_order_activation(bot, order_id)
    finally:
        with _processing_lock:
            _processing_orders.discard(order_id)


async def _execute_order_activation(bot, order_id: str) -> tuple[bool, str]:
    """
    Thực hiện kích hoạt gói và giao hàng tự động cho khách:
    - Chuyển mã tạm (TMP...) sang mã chính thức (ALO1, ALO2...) khi thanh toán/duyệt hợp lệ
    - Gọi API locket.2707226.xyz trừ Coin CTV và cấp DNS Profile Locket/Spotify
    - Gửi ảnh mã QR để khách quét cài bằng Camera iPhone
    - Gửi file cấu hình .mobileconfig và hướng dẫn cài đặt iOS
    """
    order_id = db.promote_order_to_official_id(order_id)
    order = db.get_order(order_id)
    if not order:
        return False, "Không tìm thấy đơn hàng trong hệ thống."
    order_id = str(order.get("order_id") or order_id)
    if order.get("status") == "done":
        return True, "Đơn hàng đã được duyệt trước đó."

    product_key = order["product"]
    plan_key = order["plan"]
    if product_key in ("studio_caption", "filter_topup", "caption_pack", "apps_upgrade", "jayteam_ext"):
        pv, plnv = resolve_order_product_meta(order)
    else:
        pv = PRODUCTS.get(product_key)
        if not pv:
            return False, f"Sản phẩm {product_key} không tồn tại."
        plnv = pv["plans"].get(plan_key)
        if not plnv:
            return False, f"Gói cước {plan_key} không tồn tại."

    try:
        # Danh sách tài khoản thử kích hoạt:
        # Đối với Locket & Combo & Nâng cấp App: API yêu cầu Username Locket chứ KHÔNG nhận UID Firebase 28 ký tự hay Tên hiển thị có dấu.
        if pv.get("service") in ("locket", "combo") or product_key in ("locket", "combo", "locket_spotify", "apps_upgrade"):
            raw_cands = [
                str(order.get("locket_username") or "").strip().lstrip("@"),
                str(order.get("account_target") or "").strip().lstrip("@"),
                str(order.get("display_name") or "").strip().lstrip("@"),
                utils.clean_input(str(order.get("username") or "")),
                str(order.get("uid") or "").strip(),
            ]
        else:
            raw_cands = [
                str(order.get("uid") or "").strip(),
                str(order.get("account_target") or "").strip(),
                str(order.get("display_name") or "").strip(),
                utils.clean_input(str(order.get("username") or "")),
            ]

        candidate_accounts = []
        for cand in raw_cands:
            # Loại bỏ tiền tố web_ nếu có
            if cand.startswith("web_"):
                cand = cand[4:]
            if cand and cand not in candidate_accounts:
                candidate_accounts.append(cand)
        if not candidate_accounts:
            return False, "Đơn hàng thiếu thông tin tài khoản (UID / Username)."

        target_account = candidate_accounts[0]
        dns_link = _resolve_dns_url()
        dns_link_locket = dns_link
        dns_link_spotify = dns_link

        if product_key == "locket_ai":
            # Cấu hình VIP All-in-One độc lập, tự động cấp kèm luôn Link Studio cá nhân
            vip_url = getattr(config, "VIP_DOWNLOAD_URL", "https://locket.jayteam.click/download.php?token=jt_8b08db1702f75cc06d1c4516989913a0&server=1")
            username_target = utils.clean_input(str(order.get("uid") or order.get("username") or order.get("account_target") or order.get("display_name") or "")).lstrip("@")
            studio_url = f"https://locket.jayteam.click/caption.html?u={username_target}"
            db.update_order(
                order_id, 
                status="done", 
                done_at=datetime.now().isoformat(), 
                dns_link=vip_url,
                vip_download_url=vip_url,
                has_studio=True,
                studio_link=studio_url
            )
        elif product_key == "studio_caption":
            # Gói phụ 10.000đ Studio Chỉnh chú thích & Đổi khung viền
            username_target = utils.clean_input(str(order.get("uid") or order.get("username") or order.get("account_target") or order.get("display_name") or "")).lstrip("@")
            studio_url = f"https://locket.jayteam.click/caption.html?u={username_target}"
            db.update_order(
                order_id, 
                status="done", 
                done_at=datetime.now().isoformat(), 
                studio_link=studio_url
            )
        elif product_key == "filter_topup":
            # Gói nạp thêm lượt Filter AI (7k/17k/33k) - đối soát tự động TPBank và Admin cộng lượt trực tiếp
            db.update_order(
                order_id,
                status="done",
                done_at=datetime.now().isoformat(),
            )
        elif product_key == "caption_pack":
            # Gói mua thêm Caption VIP (+10: 5.000đ, +30: 10.000đ) -> cộng quota tự động 100%
            pack_caps = int(order.get("caption_amount") or (30 if str(plan_key) == "30" else 10))
            locket_uid = str(order.get("locket_uid") or "").strip()
            uname = str(order.get("account_target") or order.get("display_name") or order.get("uid") or "").strip().lstrip("@")
            db.add_caption_quota(uid=locket_uid, extra_captions=pack_caps, username=uname, order_id=order_id)
            db.update_order(
                order_id,
                status="done",
                done_at=datetime.now().isoformat(),
            )
        elif product_key == "apps_upgrade":
            # Nâng cấp thêm App đi kèm cho khách ĐÃ mua Locket (chỉ gọi POST /api/uid/apps, không tốn xu API CTV)
            prior_uid, prior_tok, prior_dns = _find_customer_prior_locket_dns(
                candidate_accounts,
                str(order.get("locket_uid") or order.get("upstream_uid") or ""),
            )
            eff_uid = str(order.get("locket_uid") or order.get("upstream_uid") or prior_uid or "").strip()
            eff_tok = str(order.get("dns_v2_token") or prior_tok or "").strip()
            eff_dns = str(order.get("dns_link") or prior_dns or "").strip()
            if (not eff_tok or not eff_dns or not eff_uid) and candidate_accounts:
                try:
                    looked = await asyncio.to_thread(api.lookup_dns_v2_for_customer, candidate_accounts[0], "locket", True)
                    if looked:
                        eff_uid = eff_uid or str(looked.get("uid") or "").strip()
                        eff_tok = eff_tok or str(looked.get("dns_v2_token") or "").strip()
                        eff_dns = eff_dns or str(looked.get("dns_v2_profile_url") or "").strip()
                except Exception:
                    pass
            if eff_tok and not eff_dns:
                eff_dns = _resolve_dns_url(dns_v2_token=eff_tok)
            if not eff_dns:
                eff_dns = _resolve_dns_url()
            dns_link = eff_dns

            upgrade_upd = {
                "status": "done",
                "done_at": datetime.now().isoformat(),
                "dns_link": eff_dns,
            }
            if eff_uid:
                upgrade_upd["locket_uid"] = eff_uid
                upgrade_upd["upstream_uid"] = eff_uid
            if eff_tok:
                upgrade_upd["dns_v2_token"] = eff_tok
            db.update_order(order_id, **upgrade_upd)

            apps_sync_res = await _sync_uid_apps_for_order(
                order_id, order, product_key, eff_uid, eff_tok, candidate_accounts
            )
            if apps_sync_res and not apps_sync_res.get("apps_addon_synced"):
                await asyncio.sleep(0.8)
                retry_up = await _sync_uid_apps_for_order(
                    order_id, order, product_key, eff_uid, eff_tok, candidate_accounts
                )
                if retry_up:
                    apps_sync_res = retry_up
            if apps_sync_res:
                db.update_order(order_id, **apps_sync_res)
                if not apps_sync_res.get("apps_addon_synced") and apps_sync_res.get("apps_sync_error"):
                    logger.warning("Upgrade apps_sync_error for %s: %s", order_id, apps_sync_res.get("apps_sync_error"))
        elif product_key == "jayteam_ext":
            # Gói Mở Rộng JayTeam API v2.0 (iOS 9-App DNS / Locket Android APK)
            import jayteam_client
            jt_cfg = db.get_jayteam_ext_config(public_only=False)
            jt_apps = order.get("jayteam_apps") or []
            if isinstance(jt_apps, str):
                jt_apps = [x.strip().lower() for x in jt_apps.split(",") if x.strip()]
            jt_platform = str(order.get("jayteam_platform") or "ios").strip().lower()
            jt_pkg_code = str(order.get("jayteam_package_code") or plan_key or "VIP_1MONTH").strip()
            if jt_pkg_code.upper().startswith("ANDROID_"):
                jt_platform = "android"
            jt_user = str(
                order.get("locket_username")
                or order.get("account_target")
                or order.get("display_name")
                or order.get("uid")
                or ""
            ).strip().lstrip("@")
            if not jt_cfg.get("auto_activate_enabled", True):
                db.update_order(
                    order_id,
                    jayteam_pending_manual=True,
                    jayteam_error="Tự động kích hoạt đang tắt trong Admin — chờ Admin kích hoạt trên Jayteam.",
                )
                return False, "Đơn đã nhận thanh toán nhưng chế độ tự kích hoạt Jayteam đang tắt. Vui lòng chờ Admin duyệt và cấp link cài."
            jt_service_tier = "locket" if jt_platform == "android" else str(order.get("jayteam_service_tier") or "")
            jt_ios_mode = str(order.get("jayteam_ios_mode") or "").lower()
            if jt_ios_mode == "locket":
                jt_service_tier = "locket"
                jt_apps = ["locket"]
            elif jt_ios_mode == "standalone" and jt_apps:
                jt_apps = [str(jt_apps[0]).strip().lower()]
                jt_service_tier = "locket" if jt_apps[0] == "locket" else "custom"
            # Nếu khách mua lẻ app ngoài Locket và không nhập username -> truyền chuỗi rỗng để JayTeam tự sinh <app>_<8hex>
            api_username = jt_user
            if jt_platform != "android" and "locket" not in jt_apps and (
                not api_username or api_username.lower().startswith("kh_") or api_username.lower().startswith("st_")
            ):
                api_username = ""
            act_res = await asyncio.to_thread(
                jayteam_client.activate_customer,
                username=api_username,
                apps=jt_apps,
                package=jt_pkg_code,
                service_tier=jt_service_tier,
                merge_apps=bool(jt_cfg.get("merge_apps_default", True)) and jt_ios_mode == "4in1",
                platform=jt_platform,
                allow_ai=bool(jt_cfg.get("allow_ai_default", True)),
                action_mode="auto",
                idempotency_key=order_id,
            )
            if not act_res.get("ok"):
                err_txt = str(act_res.get("error") or "Không kích hoạt được qua Jayteam API v2.0")[:240]
                db.update_order(
                    order_id,
                    jayteam_activated=False,
                    jayteam_error=err_txt,
                )
                return False, f"Lỗi kích hoạt Jayteam: {err_txt}"
            jt_dns = str(act_res.get("dns_link") or "").strip()
            jt_apk = str(act_res.get("apk_download_url") or "").strip()
            jt_is_android = bool(act_res.get("is_android") or jt_platform == "android")
            returned_jt_user = ""
            if isinstance(act_res.get("data"), dict):
                _d_in = act_res["data"].get("data") if isinstance(act_res["data"].get("data"), dict) else act_res["data"]
                if isinstance(_d_in, dict):
                    returned_jt_user = str(_d_in.get("username") or "").strip().lstrip("@")
            lookup_u = returned_jt_user or api_username or jt_user
            if not jt_dns and not jt_apk and lookup_u:
                lk_res = await asyncio.to_thread(jayteam_client.lookup_customer, lookup_u)
                if lk_res.get("ok") and isinstance(lk_res.get("data"), dict):
                    lk_data = lk_res["data"]
                    jt_dns = jayteam_client._extract_dns_link(lk_data)
                    inner_lk = lk_data.get("data") if isinstance(lk_data.get("data"), dict) else lk_data
                    if not jt_apk and isinstance(inner_lk, dict):
                        jt_apk = str(inner_lk.get("apk_download_url") or lk_data.get("apk_download_url") or "").strip()
            dns_link = jt_apk if (jt_is_android and jt_apk) else jt_dns
            extra_user_upd = {}
            if returned_jt_user and (not api_username or not jt_user or jt_user.lower().startswith("st_")):
                extra_user_upd = {
                    "locket_username": returned_jt_user,
                    "account_target": returned_jt_user,
                    "uid": returned_jt_user,
                }
            db.update_order(
                order_id,
                status="done",
                done_at=datetime.now().isoformat(),
                dns_link=dns_link,
                apk_download_url=jt_apk,
                jayteam_platform=("android" if jt_is_android else "ios"),
                is_android=jt_is_android,
                jayteam_activated=True,
                jayteam_expires_at=str(act_res.get("expires_at") or ""),
                jayteam_charge_mode=str(act_res.get("charge_mode") or ""),
                requires_profile_reinstall=bool(act_res.get("requires_profile_reinstall")),
                jayteam_error="",
                **extra_user_upd,
            )
        elif product_key in ("combo", "locket_spotify"):
            # GÓI COMBO DUO CHÍNH CHỦ (LOCKET + SPOTIFY QUA API CTV locket.2707226.xyz)
            dns_base = _resolve_dns_url()
            dns_link = dns_base
            dns_link_locket = dns_base
            dns_link_spotify = dns_base

            # Tách biệt 2 mã API cho Locket (dùng Username Locket) và Spotify (dùng UID Spotify)
            combo_map = {
                "6m":  {"locket": "LKG6M",  "spotify": "SP6M"},
                "1y":  {"locket": "LKG1Y",  "spotify": "SPOTIFY1Y"},
                "ltm": {"locket": "LKGVV",  "spotify": "SPVV"},
            }
            pkg_map = combo_map.get(plan_key, {"locket": "LKGVV", "spotify": "SPVV"})

            # 1. Kích hoạt Locket trên web chính
            locket_ok = False
            last_lk_err = None
            lk_res = None
            prefetched_lk_uid = str(order.get("locket_uid") or "").strip()
            for acc in candidate_accounts:
                try:
                    lk_res = await _create_subscription_with_recovery(
                        uid=acc,
                        package_code=pkg_map["locket"],
                        service="locket",
                        note=f"Combo {order_id} Locket",
                        uid_string=prefetched_lk_uid,
                    )
                    locket_ok = True
                    target_account = acc
                    break
                except Exception as e_lk:
                    last_lk_err = e_lk
                    logger.warning(f"Combo Locket API ({acc}): {e_lk}")

            # 2. Chỉ gọi API Spotify riêng khi đơn có kèm spotify_uid rõ ràng; Combo nâng qua UserLocket sẽ bật spotify trên DNS V2
            sp_raw = str(order.get("spotify_uid") or "").strip()
            sp_candidates = []
            if sp_raw:
                try:
                    clean_sp = utils.extract_spotify_uid(sp_raw)
                except Exception:
                    clean_sp = sp_raw
                if clean_sp:
                    sp_candidates.append(clean_sp)
                if sp_raw not in sp_candidates:
                    sp_candidates.append(sp_raw)

            spotify_ok = False
            last_sp_err = None
            sp_res = None
            sp_target_ok = ""
            for sp_acc in sp_candidates:
                try:
                    sp_res = await _create_subscription_with_recovery(
                        uid=sp_acc,
                        package_code=pkg_map["spotify"],
                        service="spotify",
                        note=f"Combo {order_id} Spotify",
                        uid_string=sp_acc,
                    )
                    spotify_ok = True
                    sp_target_ok = sp_acc
                    break
                except Exception as e_sp:
                    last_sp_err = e_sp
                    logger.warning(f"Combo Spotify API ({sp_acc}): {e_sp}")

            if not locket_ok:
                logger.error(f"Combo Locket activation failed: {last_lk_err}")
                if not spotify_ok:
                    return False, str(last_lk_err or "Kích hoạt Combo thất bại")

            lk_tok, lk_url = (
                await asyncio.to_thread(_resolve_and_attach_dns_v2, lk_res, target_account, "locket")
                if locket_ok else ("", "")
            )
            sp_tok, sp_url = (
                await asyncio.to_thread(_resolve_and_attach_dns_v2, sp_res, sp_target_ok, "spotify")
                if (spotify_ok and (not lk_url or not lk_tok)) else api.extract_dns_v2_from_response(sp_res)
            )
            final_lk_url = lk_url or sp_url or dns_base
            final_sp_url = sp_url or lk_url or dns_base
            final_v2_tok = lk_tok or sp_tok

            combo_update = {
                "status": "done",
                "done_at": datetime.now().isoformat(),
                "dns_link": final_lk_url,
                "dns_link_locket": final_lk_url,
                "dns_link_spotify": final_sp_url,
            }
            if final_v2_tok:
                combo_update["dns_v2_token"] = final_v2_tok
            if lk_tok:
                combo_update["dns_v2_token_locket"] = lk_tok
            if sp_tok:
                combo_update["dns_v2_token_spotify"] = sp_tok
            total_coin = 0
            combo_coin_logs = []
            for sub_res, sub_key in ((lk_res, "locket"), (sp_res, "spotify")):
                if not isinstance(sub_res, dict):
                    continue
                sub_data = sub_res.get("data") if isinstance(sub_res.get("data"), dict) else sub_res
                u_obj = sub_data.get("uid") if isinstance(sub_data.get("uid"), dict) else {}
                o_obj = sub_data.get("order") if isinstance(sub_data.get("order"), dict) else {}
                exp_val = u_obj.get("expiresAt") or o_obj.get("expiresAt")
                if exp_val and not combo_update.get("expires_at"):
                    combo_update["expires_at"] = exp_val
                u_uid_val = str(u_obj.get("uidString") or u_obj.get("uid") or u_obj.get("id") or "").strip()
                if sub_key == "locket" and u_uid_val:
                    combo_update["locket_uid"] = u_uid_val
                if sub_key == "spotify" and u_uid_val:
                    combo_update["spotify_uid"] = u_uid_val
                raw_sub_coin = o_obj.get("priceCoin")
                if raw_sub_coin is None and pkg_map.get(sub_key):
                    try:
                        p_map_cached = await asyncio.to_thread(api.get_package_map)
                        raw_sub_coin = (p_map_cached.get(str(pkg_map.get(sub_key) or "").strip().upper()) or {}).get("priceCoin")
                    except Exception:
                        raw_sub_coin = None
                try:
                    sub_coin_num = float(raw_sub_coin or 0)
                    total_coin += sub_coin_num
                except (TypeError, ValueError):
                    sub_coin_num = 0.0
                combo_coin_logs.append({
                    "action": "deduct" if sub_coin_num > 0 else "free",
                    "coin_delta": -sub_coin_num if sub_coin_num > 0 else 0,
                    "service": sub_key,
                    "package_code": str(o_obj.get("packageCode") or pkg_map.get(sub_key) or "").strip().upper(),
                    "package_name": str((plnv or {}).get("label") or "").strip(),
                    "uid": u_uid_val,
                    "username": str(u_obj.get("username") or (target_account if sub_key == "locket" else sp_target_ok) or order.get("username") or "").strip(),
                    "order_id": order_id,
                    "source": "shop_order",
                    "note": f"Đơn Combo {order_id} ({sub_key})",
                    "tx_id": f"order:{order_id}:{sub_key}",
                })
            if total_coin > 0:
                combo_update["ctv_cost_coin"] = total_coin

            db.update_order(order_id, **combo_update)
            for _cl in combo_coin_logs:
                try:
                    db.record_coin_tx(**_cl)
                except Exception as e_coin_log:
                    logger.warning("Combo record_coin_tx skipped (%s): %s", order_id, e_coin_log)
            lk_target_uid = combo_update.get("locket_uid") or str(order.get("locket_uid") or "").strip()
            lk_target_tok = lk_tok or final_v2_tok
            apps_sync_res = await _sync_uid_apps_for_order(
                order_id, order, product_key, lk_target_uid, lk_target_tok, candidate_accounts
            )
            if apps_sync_res and not apps_sync_res.get("apps_addon_synced"):
                await asyncio.sleep(0.8)
                retry_cb = await _sync_uid_apps_for_order(
                    order_id, order, product_key, lk_target_uid, lk_target_tok, candidate_accounts
                )
                if retry_cb:
                    apps_sync_res = retry_cb
            if apps_sync_res:
                db.update_order(order_id, **apps_sync_res)
            sp_target_uid = str(combo_update.get("spotify_uid") or "").strip()
            if spotify_ok and ((sp_tok and sp_tok != lk_target_tok) or (sp_target_uid and sp_target_uid != lk_target_uid)):
                try:
                    await asyncio.to_thread(
                        api.set_uid_apps,
                        uid_string=sp_target_uid,
                        app_id="spotify",
                        enabled=True,
                        token=sp_tok,
                    )
                except Exception as e_sp_app:
                    logger.warning("Combo separate Spotify UID app enable skipped for %s: %s", order_id, e_sp_app)
        else:
            pkg_code = str(plnv.get("packageCode") or "").strip().upper()
            is_test_3d = (plan_key == "test" or pkg_code in ("LKGT3D", "SPT"))
            if is_test_3d:
                # Mỗi tài khoản chỉ được dùng thử gói Test 3 Ngày duy nhất 1 lần (chặn lần 2)
                trial_cands = list(candidate_accounts)
                if order.get("locket_uid"):
                    trial_cands.append(str(order["locket_uid"]))
                if utils.has_used_test_trial(product_key, trial_cands, exclude_order_id=order_id):
                    return False, "Mỗi tài khoản chỉ được dùng thử gói Test 3 Ngày 1 lần! Tài khoản này đã dùng thử trước đó."

            # Gói Locket hoặc Spotify đơn lẻ: tự động fallback các candidate nếu dính 404
            act_success = False
            last_err = None
            result = None
            prefetched_single_uid = str(order.get("locket_uid") or "").strip() if pv.get("service") == "locket" else ""
            for acc in candidate_accounts:
                try:
                    result = await _create_subscription_with_recovery(
                        uid=acc,
                        package_code=plnv["packageCode"],
                        service=pv["service"],
                        note=f"Order {order_id} via {order.get('source', 'Bot/Web')}",
                        uid_string=prefetched_single_uid,
                    )
                    act_success = True
                    target_account = acc
                    if acc != order.get("uid"):
                        db.update_order(order_id, uid=acc, account_target=acc)
                    break
                except Exception as e_act:
                    last_err = e_act
                    err_status = getattr(e_act, "status_code", None)
                    err_str = str(e_act).lower()
                    if err_status != 404 and "404" not in err_str and "không tồn tại" not in err_str:
                        # Nếu không phải lỗi 404 không tồn tại (vd: hết coin 402, 401, 409...) thì ngắt ngay
                        break
            if not act_success:
                return False, str(last_err or "Kích hoạt thất bại")

            v2_tok, v2_url = await asyncio.to_thread(_resolve_and_attach_dns_v2, result, target_account, pv["service"])
            dns_link = v2_url or _resolve_dns_url()
            single_update = {
                "status": "done",
                "done_at": datetime.now().isoformat(),
                "dns_link": dns_link,
            }
            if pkg_code:
                single_update["package_code"] = pkg_code
            if v2_tok:
                single_update["dns_v2_token"] = v2_tok
            single_coin_val = None
            single_uid_val = ""
            single_u_obj = {}
            single_o_obj = {}
            if isinstance(result, dict):
                res_data = result.get("data") if isinstance(result.get("data"), dict) else result
                u_obj = res_data.get("uid") if isinstance(res_data.get("uid"), dict) else {}
                o_obj = res_data.get("order") if isinstance(res_data.get("order"), dict) else {}
                single_u_obj = u_obj
                single_o_obj = o_obj
                resolved_pkg_code = str(o_obj.get("packageCode") or pkg_code or "").strip().upper()
                if resolved_pkg_code:
                    single_update["package_code"] = resolved_pkg_code
                exp_val = u_obj.get("expiresAt") or o_obj.get("expiresAt")
                if exp_val:
                    single_update["expires_at"] = exp_val
                uid_val = str(u_obj.get("uidString") or u_obj.get("uid") or u_obj.get("id") or "").strip()
                single_uid_val = uid_val
                if uid_val:
                    single_update["upstream_uid"] = uid_val
                    if product_key == "locket" and not order.get("locket_uid"):
                        single_update["locket_uid"] = uid_val
                single_coin_val = o_obj.get("priceCoin")
                if single_coin_val is None and pkg_code:
                    try:
                        p_map_cached = await asyncio.to_thread(api.get_package_map)
                        single_coin_val = (p_map_cached.get(pkg_code) or {}).get("priceCoin")
                    except Exception:
                        single_coin_val = None
                if single_coin_val is not None:
                    single_update["ctv_cost_coin"] = single_coin_val

            db.update_order(order_id, **single_update)
            try:
                _s_coin = float(single_coin_val or 0)
            except (TypeError, ValueError):
                _s_coin = 0.0
            try:
                db.record_coin_tx(
                    action="deduct" if _s_coin > 0 else "free",
                    coin_delta=-_s_coin if _s_coin > 0 else 0,
                    service=str(pv.get("service") or product_key or "locket").strip().lower(),
                    package_code=str(single_o_obj.get("packageCode") or pkg_code or "").strip().upper(),
                    package_name=str((plnv or {}).get("label") or "").strip(),
                    uid=single_uid_val,
                    username=str(single_u_obj.get("username") or target_account or order.get("username") or "").strip(),
                    order_id=order_id,
                    source="shop_order",
                    note=f"Đơn Web/Bot {order_id} ({str(order.get('source') or 'Shop').strip()})",
                    tx_id=f"order:{order_id}:{str(pv.get('service') or product_key)}",
                    extra_apps=list(order.get("apps_addon_apps") or []),
                )
            except Exception as e_coin_log:
                logger.warning("Single record_coin_tx skipped (%s): %s", order_id, e_coin_log)
            if pv.get("service") in ("locket", "spotify"):
                sync_uid = single_update.get("locket_uid") or single_update.get("upstream_uid") or str(order.get("locket_uid") or "").strip()
                apps_sync_res = await _sync_uid_apps_for_order(
                    order_id, order, product_key, sync_uid, v2_tok, candidate_accounts
                )
                if apps_sync_res and not apps_sync_res.get("apps_addon_synced"):
                    await asyncio.sleep(0.8)
                    retry_res = await _sync_uid_apps_for_order(
                        order_id, order, product_key, sync_uid, v2_tok, candidate_accounts
                    )
                    if retry_res:
                        apps_sync_res = retry_res
                if apps_sync_res:
                    db.update_order(order_id, **apps_sync_res)

        order = db.get_order(order_id) or order
        dns_link = order.get("dns_link") or dns_link
        web_base = str(getattr(config, "WEBSITE_URL", "https://alopremium.shop") or "https://alopremium.shop").rstrip("/")
        delivery_dns_link = (
            dns_link
            if product_key in ("jayteam_ext", "locket_ai")
            else f"{web_base}/api/download_profile?order_id={order_id}"
        )
        db.record_sale(product_key, plan_key, order["price"])

        # Trừ lượt mã giảm giá chỉ khi thanh toán & kích hoạt thành công (chống spam đốt mã)
        applied_coupon = str(order.get("discount_code") or "").strip().upper()
        buyer_ukey = str(order.get("uid") or order.get("account_target") or order.get("username") or "").strip().lower().lstrip("@")
        if applied_coupon and not order.get("coupon_counted"):
            db.use_code(applied_coupon, user_key=buyer_ukey)
            db.update_order(order_id, coupon_counted=True)

        # Tự động sinh mã Quà Tặng Sau Mua (nếu Admin đã bật)
        gift_coupon = None
        try:
            gift_coupon = db.issue_post_purchase_gift_coupon(order_id)
        except Exception as e_gf:
            logger.warning("Gift voucher issue skipped for %s: %s", order_id, e_gf)

        # Tự động dọn tin nhắn [ĐƠN HÀNG WEB MỚI] cũ (có nút Duyệt/Từ chối) để tránh nhầm lẫn
        if bot and order.get("admin_alert_messages"):
            for alert_ref in order.get("admin_alert_messages", []):
                try:
                    c_id = alert_ref.get("chat_id")
                    m_id = alert_ref.get("message_id")
                    if c_id and m_id:
                        await bot.delete_message(chat_id=c_id, message_id=m_id)
                except Exception:
                    pass
            db.update_order(order_id, admin_alert_messages=[])

        from handlers.user_handlers import _build_success_message
        from keyboards import success_kb, combo_success_kb
        success_text = _build_success_message(order, pv, plnv, delivery_dns_link)

        if bot and isinstance(order.get("user_id"), int) and order.get("user_id") > 0:
            uid_display = order.get('display_name') or order.get('uid')

            if product_key == "locket_ai":
                from keyboards import locket_ai_success_kb
                username_target = utils.clean_input(str(order.get("uid") or order.get("username") or order.get("account_target") or order.get("display_name") or "")).lstrip("@")
                
                ai_msg = (
                    f"🎉 <b>BẠN ĐÃ THANH TOÁN THÀNH CÔNG GÓI VIP ALL-IN-ONE!</b>\n\n"
                    f"📦 <b>Gói cước:</b> Gói Vĩnh Viễn (VIP ALL-IN-ONE)\n"
                    f"🆔 <b>Mã đơn hàng:</b> <code>{utils.format_bank_memo(order.get('order_id'))}</code>\n"
                    f"👤 <b>Tài khoản Locket:</b> @{username_target}\n"
                    f"💵 <b>Số tiền đã thanh toán:</b> {utils.fmt_price(order['price'])}\n"
                    f"━━━━━━━━━━━━━━━━━━\n"
                    f"🎁 <b>ĐẶC QUYỀN MỞ KHÓA TRỌN BỘ:</b>\n"
                    f"👑 <b>Locket Gold:</b> Viền vàng Avatar VIP, Video 60s, Kho 38 khung viền, Tải ảnh 4K.\n"
                    f"🎭 <b>AI Filters Mới:</b> Mở full 8 danh mục bộ lọc (Events, Goofy, Looks, Celebrate...).\n"
                    f"✨ <b>Nút [✨ Tạo diện mạo]:</b> Tự do nhập prompt sáng tạo diện mạo AI cá nhân.\n"
                    f"🎵 <b>Spotify Premium:</b> Chặn 100% Ads quảng cáo, Next bài vô hạn, Âm thanh 320kbps.\n"
                    f"🟠 <b>SoundCloud Go+:</b> Mở khóa SoundCloud Go+ (Plus), Tải nghe Offline.\n"
                    f"🎬 <b>YouTube Premium:</b> Chặn 100% Ads video, Phát âm thanh tắt màn hình & PiP.\n"
                    f"━━━━━━━━━━━━━━━━━━\n"
                    f"👑 <b>HƯỚNG DẪN KÍCH HOẠT:</b>\n"
                    f"Vì đây là gói VIP ALL-IN-ONE độc quyền, bạn vui lòng <b>bấm nút Liên hệ Admin bên dưới</b> kèm Mã đơn hàng <code>{utils.format_bank_memo(order.get('order_id'))}</code> để Admin trực tiếp cấu hình và hỗ trợ kích hoạt ngay lập tức cho bạn nhé!"
                )
                try:
                    await bot.send_message(
                        chat_id=order["user_id"],
                        text=ai_msg,
                        parse_mode=ParseMode.HTML,
                        reply_markup=locket_ai_success_kb(order_id=order.get('order_id'))
                    )
                except Exception as e_ai_send:
                    logger.error(f"Error sending Locket AI delivery: {e_ai_send}")

            elif product_key == "studio_caption":
                from keyboards import studio_success_kb
                username_target = utils.clean_input(str(order.get("uid") or order.get("username") or order.get("account_target") or order.get("display_name") or "")).lstrip("@")
                studio_url = f"https://locket.jayteam.click/caption.html?u={username_target}"
                studio_msg = (
                    f"🎉 <b>KÍCH HOẠT THÀNH CÔNG STUDIO CHÚ THÍCH & KHUNG VIỀN!</b>\n"
                    f"━━━━━━━━━━━━━━━━━━\n"
                    f"👤 <b>Tài khoản Locket:</b> @{username_target}\n"
                    f"🎨 <b>Link Studio Chỉnh Chú Thích & Đổi Khung Viền:</b>\n"
                    f"{studio_url}\n\n"
                    f"💵 <b>Số tiền thanh toán:</b> {utils.fmt_price(order['price'])}\n"
                    f"💡 <i>Mở link trên Safari để tạo chú thích độc quyền và đổi khung viền không giới hạn!</i>"
                )
                try:
                    await bot.send_message(
                        chat_id=order["user_id"],
                        text=studio_msg,
                        parse_mode=ParseMode.HTML,
                        reply_markup=studio_success_kb(studio_url)
                    )
                except Exception as e_st_send:
                    logger.error(f"Error sending Studio delivery: {e_st_send}")

            elif product_key == "filter_topup":
                from keyboards import locket_ai_success_kb
                username_target = utils.clean_input(str(order.get("uid") or order.get("username") or order.get("account_target") or order.get("display_name") or "")).lstrip("@")
                filter_msg = (
                    f"🎭 <b>THANH TOÁN THÀNH CÔNG GÓI NẠP LƯỢT FILTER AI!</b>\n"
                    f"━━━━━━━━━━━━━━━━━━\n"
                    f"📦 <b>Gói:</b> {plnv['label']}\n"
                    f"👤 <b>Tài khoản Locket:</b> @{username_target}\n"
                    f"🆔 <b>Mã đơn hàng:</b> <code>{utils.format_bank_memo(order.get('order_id'))}</code>\n"
                    f"💵 <b>Số tiền đã thanh toán:</b> {utils.fmt_price(order['price'])}\n"
                    f"⚡ <i>Hệ thống đã ghi nhận thanh toán. Admin sẽ cộng lượt chụp Filter AI vào tài khoản cho bạn ngay!</i>"
                )
                try:
                    await bot.send_message(
                        chat_id=order["user_id"],
                        text=filter_msg,
                        parse_mode=ParseMode.HTML,
                        reply_markup=locket_ai_success_kb(order_id=order.get('order_id'))
                    )
                except Exception as e_ft_send:
                    logger.error(f"Error sending Filter Topup delivery: {e_ft_send}")

            elif product_key in ("combo", "locket_spotify"):
                dns_lk = delivery_dns_link
                dns_sp = delivery_dns_link
                try:
                    qr_combo = utils.generate_qr_code(dns_lk)
                    await bot.send_photo(
                        chat_id=order["user_id"],
                        photo=qr_combo,
                        caption=(
                            f"👑 <b>MÃ QR CẤU HÌNH: COMBO DUO VIP</b>\n"
                            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                            f"👤 Khách hàng: <b>@{uid_display}</b>\n"
                            f"📦 Gói: <b>Combo Duo VIP ({plnv.get('label', 'Vĩnh Viễn')})</b>\n\n"
                            f"⚡ <b>Cách cài đặt:</b>\n"
                            f"1️⃣ Dùng <b>Camera iPhone</b> quét mã QR trên màn hình.\n"
                            f"2️⃣ Chạm vào thông báo vàng <b>\"Mở trong Safari\"</b> để cài cấu hình dùng song song cả Locket Gold & Spotify!"
                        ),
                        parse_mode=ParseMode.HTML
                    )
                except Exception as e_qr:
                    logger.warning(f"Could not send Combo Duo QR photo: {e_qr}")

                try:
                    await bot.send_message(
                        chat_id=order["user_id"],
                        text=success_text,
                        parse_mode=ParseMode.HTML,
                        reply_markup=combo_success_kb(dns_lk, dns_sp)
                    )
                except Exception as e:
                    logger.error(f"Error sending Combo Duo delivery: {e}")

            elif product_key == "spotify":
                # GÓI ĐƠN LẺ: CHỈ KÍCH HOẠT VÀ GỬI DUY NHẤT SPOTIFY PREMIUM
                try:
                    qr_sp = utils.generate_qr_code(delivery_dns_link)
                    await bot.send_photo(
                        chat_id=order["user_id"],
                        photo=qr_sp,
                        caption=(
                            f"🎵 <b>MÃ QR CÀI ĐẶT SPOTIFY PREMIUM</b>\n"
                            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                            f"👤 Khách hàng: <b>@{uid_display}</b>\n"
                            f"📦 Gói: <b>Spotify Premium ({plnv['label']})</b>\n\n"
                            f"⚡ <b>Cách cài đặt:</b>\n"
                            f"1️⃣ Dùng <b>Camera iPhone</b> quét mã QR trên màn hình.\n"
                            f"2️⃣ Chạm vào thông báo vàng <b>\"Mở trong Safari\"</b> để tải hồ sơ cấu hình Spotify!"
                        ),
                        parse_mode=ParseMode.HTML
                    )
                except Exception as e_qr:
                    logger.warning(f"Could not send Spotify QR photo: {e_qr}")

                try:
                    await bot.send_message(
                        chat_id=order["user_id"],
                        text=success_text,
                        parse_mode=ParseMode.HTML,
                        reply_markup=success_kb(delivery_dns_link, service="spotify")
                    )
                except Exception as e:
                    logger.error(f"Error sending Spotify delivery: {e}")

            else:
                # GÓI ĐƠN LẺ: CHỈ KÍCH HOẠT VÀ GỬI DUY NHẤT LOCKET GOLD VIP
                try:
                    qr_lk = utils.generate_qr_code(delivery_dns_link)
                    await bot.send_photo(
                        chat_id=order["user_id"],
                        photo=qr_lk,
                        caption=(
                            f"💛 <b>MÃ QR CÀI ĐẶT LOCKET GOLD VIP</b>\n"
                            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                            f"👤 Khách hàng: <b>@{uid_display}</b>\n"
                            f"📦 Gói: <b>Locket Gold VIP ({plnv['label']})</b>\n\n"
                            f"⚡ <b>Cách cài đặt siêu tốc:</b>\n"
                            f"1️⃣ Dùng <b>Camera iPhone</b> quét mã QR trên màn hình.\n"
                            f"2️⃣ Chạm vào thông báo vàng <b>\"Mở trong Safari\"</b> để tải hồ sơ Locket Gold!"
                        ),
                        parse_mode=ParseMode.HTML
                    )
                except Exception as e_qr:
                    logger.warning(f"Could not send Locket QR photo: {e_qr}")

                try:
                    await bot.send_message(
                        chat_id=order["user_id"],
                        text=success_text,
                        parse_mode=ParseMode.HTML,
                        reply_markup=success_kb(delivery_dns_link, service="locket")
                    )
                except Exception as e:
                    logger.error(f"Error sending Locket delivery: {e}")
        if bot and isinstance(gift_coupon, dict) and gift_coupon.get("code") and isinstance(order.get("user_id"), int) and order.get("user_id") > 0:
            try:
                exp_line_g = f"\n⏰ <b>Hạn dùng:</b> <code>{gift_coupon['expires_at']}</code>" if gift_coupon.get("expires_at") else ""
                await bot.send_message(
                    chat_id=order["user_id"],
                    text=(
                        f"🎁 <b>{gift_coupon.get('gift_title', 'Một món quà dành cho bạn ♡')}</b>\n"
                        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                        f"🎟 <b>Mã giảm giá của bạn:</b> <code>{gift_coupon['code']}</code>\n"
                        f"✨ <b>Ưu đãi:</b> {gift_coupon.get('discount_desc', '')}{exp_line_g}\n"
                        f"💡 <i>Dùng mã này cho đơn tiếp theo trên Web hoặc Bot nhé!</i>"
                    ),
                    parse_mode=ParseMode.HTML,
                )
            except Exception as e_gmsg:
                logger.warning("Could not send gift voucher to user: %s", e_gmsg)
        # ── GỬI NHẮC NHỞ THAM GIA NHÓM ZALO SAU KHI THANH TOÁN THÀNH CÔNG (CHỈ GÓI 6M / 1Y / LTM) ──
        if bot and isinstance(order.get("user_id"), int) and order.get("user_id") > 0 and is_zalo_group_eligible_order(order):
            await _send_zalo_group_reminder(bot, order["user_id"])

        if bot:
            admin_msg_text = _build_admin_success_alert_text(order, product_key, pv, plnv, order_id)
            for aid in config.ADMIN_IDS:
                try:
                    await bot.send_message(
                        chat_id=aid,
                        text=admin_msg_text,
                        parse_mode=ParseMode.HTML
                    )
                except Exception:
                    pass

        if product_key == "filter_topup":
            return True, "Đã xác nhận thanh toán gói Nạp Lượt Filter AI!"
        if product_key == "caption_pack":
            return True, f"Đã cộng thêm lượt Caption ({plnv['label']}) tự động!"
        if product_key == "apps_upgrade":
            return True, f"Đã bật thêm App đi kèm ({plnv['label']}) trên DNS V2!"
        return True, "Kích hoạt API CTV thành công!"

    except Exception as e:
        logger.error(f"Error activating order {order_id}: {e}")
        return False, str(e)


# ═══════════════════════════════════════════════════════════════════════════════
#  CƠ CHẾ QUÉT THANH TOÁN TPBANK QUA THUEAPIBANK.VN (KEEP-ALIVE + MAXACENTRYSMO)
# ═══════════════════════════════════════════════════════════════════════════════

import time
import httpx

_BANK_CACHE_TTL = 1.8
_BANK_CACHE = {
    "timestamp": 0.0,
    "transactions": [],
    "credit_transactions": [],
    "max_acentrysmo": "",
    "total_rows": "",
    "fingerprint": "",
    "live_ok": None,
    "last_error": "",
    "last_http_status": None,
    "consecutive_errors": 0,
    "next_retry_at": 0.0,
    "last_attempt_at": 0.0,
    "last_grace_poll_at": 0.0,
    "endpoint": "",
}
_BANK_ALERT_STATE = {
    "alerting": False,
    "last_alert_ts": 0.0,
    "last_error": "",
    "last_handled_attempt_at": 0.0,
}
_BANK_ALERT_COOLDOWN_SEC = 1800.0
_SCAN_STATE = {
    "api_fp": "",
    "candidates_fp": None,
}
_BANK_HTTP_CLIENT: httpx.Client | None = None
_BANK_HTTP_TIMEOUT: float = 0.0


def _get_bank_http_client(timeout_sec: float) -> httpx.Client:
    """Giữ kết nối HTTP Keep-Alive dùng chung tới thueapibank.vn để giảm độ trễ bắt tay TCP/TLS."""
    global _BANK_HTTP_CLIENT, _BANK_HTTP_TIMEOUT
    is_closed = bool(getattr(_BANK_HTTP_CLIENT, "is_closed", False)) if _BANK_HTTP_CLIENT is not None else True
    if _BANK_HTTP_CLIENT is None or is_closed or abs(_BANK_HTTP_TIMEOUT - timeout_sec) > 0.5:
        if _BANK_HTTP_CLIENT is not None and not is_closed:
            try:
                _BANK_HTTP_CLIENT.close()
            except Exception:
                pass
        _BANK_HTTP_CLIENT = httpx.Client(
            timeout=timeout_sec,
            limits=httpx.Limits(max_keepalive_connections=4, max_connections=8, keepalive_expiry=60.0),
            headers={"Accept": "application/json", "User-Agent": "AloPremiumEngine/2.0"},
        )
        _BANK_HTTP_TIMEOUT = timeout_sec
    return _BANK_HTTP_CLIENT


def _get_bank_display_name() -> str:
    return str(getattr(config, "BANK_NAME", "") or getattr(config, "BANK_ID", "") or "ACB").strip()


def _resolve_thueapibank_endpoints(token: str) -> list[tuple[str, str]]:
    """Tạo danh sách endpoint ThueAPIBank (hỗ trợ ACB /historyapiacb, /openapiacbv2 và TPBank V2/V1)."""
    from urllib.parse import urlparse

    default_url = (
        "https://thueapibank.vn/historyapitpbv2"
        if str(getattr(config, "BANK_ID", "ACB") or "ACB").strip().upper() in ("TPB", "TPBANK", "970423")
        else "https://thueapibank.vn/historyapiacb"
    )
    base_url = str(getattr(config, "THUEAPIBANK_API_URL", default_url) or default_url).strip().rstrip("/")
    if token and base_url.endswith(f"/{token}"):
        base_url = base_url[: -len(token) - 1].rstrip("/")
    low = base_url.lower()
    if low.endswith("/historyapitpb") or low.endswith("/historyapitpbv2"):
        prefix = base_url[: base_url.rfind("/")]
        return [
            (f"{prefix}/historyapitpbv2/{token}", "/historyapitpbv2/***"),
            (f"{prefix}/historyapitpb/{token}", "/historyapitpb/***"),
        ]
    route_path = (urlparse(base_url).path or "").rstrip("/") or "/historyapiacb"
    return [(f"{base_url}/{token}", f"{route_path}/***")]


def _calc_bank_backoff_seconds(consecutive_errors: int) -> float:
    """Giãn nhịp gọi lại khi ThueAPIBank đang lỗi để tránh spam khóa phiên."""
    if consecutive_errors <= 0:
        return 0.0
    schedule = (5.0, 15.0, 30.0, 60.0)
    return schedule[min(consecutive_errors - 1, len(schedule) - 1)]


def _extract_thueapibank_error_msg(parsed_json) -> str:
    if not isinstance(parsed_json, dict):
        return ""
    for k in ("msg", "message", "error"):
        val = str(parsed_json.get(k) or "").strip()
        if val:
            return val
    ms = str(parsed_json.get("messageStatus") or "").strip()
    if ms and ms.lower() not in ("success", "ok", "true", "200"):
        desc = str(parsed_json.get("description") or "").strip()
        return f"{ms}: {desc}" if desc else ms
    return ""


def _extract_thueapibank_raw_list(parsed_json) -> tuple[bool, list]:
    """Tách danh sách giao dịch từ API ACB (data/transactions) và TPBank V2/V1 (transactions/transactionInfos)."""
    if not isinstance(parsed_json, dict):
        return False, []
    st = str(parsed_json.get("status") or "").strip().lower()
    ms = str(parsed_json.get("messageStatus") or "").strip().lower()
    cs = parsed_json.get("codeStatus")
    bad_status = (
        (st and st not in ("success", "ok", "true", "200"))
        or (ms and ms not in ("success", "ok", "true", "200"))
        or (cs not in (None, "", 200, "200", True))
    )

    if isinstance(parsed_json.get("transactions"), list):
        return (False, []) if bad_status else (True, parsed_json["transactions"])
    if isinstance(parsed_json.get("transactionInfos"), list):
        return (False, []) if bad_status else (True, parsed_json["transactionInfos"])
    data_box = parsed_json.get("data")
    if isinstance(data_box, list):
        return (False, []) if bad_status else (True, data_box)
    if isinstance(data_box, dict):
        for inner_k in ("transactions", "transactionInfos", "items", "list"):
            if isinstance(data_box.get(inner_k), list):
                return (False, []) if bad_status else (True, data_box[inner_k])
    return False, []


def _reset_bank_http_client() -> None:
    global _BANK_HTTP_CLIENT, _BANK_HTTP_TIMEOUT
    if _BANK_HTTP_CLIENT is not None:
        try:
            _BANK_HTTP_CLIENT.close()
        except Exception:
            pass
    _BANK_HTTP_CLIENT = None
    _BANK_HTTP_TIMEOUT = 0.0


def _parse_thueapibank_perform_date(perform_date, fallback_date="") -> str:
    vn_tz = timezone(timedelta(hours=7))
    candidate = perform_date if (perform_date is not None and str(perform_date).strip()) else fallback_date
    if candidate is None:
        return ""
    if isinstance(candidate, (int, float)) or re.fullmatch(r"\d{10,13}", str(candidate).strip()):
        try:
            ts = float(candidate)
            if ts > 1e12:
                ts /= 1000.0
            if ts > 0:
                return datetime.fromtimestamp(ts, tz=vn_tz).strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            pass
    raw = str(candidate).strip()
    if raw:
        for fmt in ("%d-%m-%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S"):
            try:
                return datetime.strptime(raw, fmt).strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                continue
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt.tzinfo is not None:
                dt = dt.astimezone(vn_tz)
            return dt.strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            pass
    return raw


def _parse_tx_amount(raw_amount) -> float:
    s = str(raw_amount or "0").replace(",", "").strip()
    if not s:
        return 0.0
    # Nếu chuỗi có dạng ngăn cách hàng nghìn bằng dấu chấm (vd: "60.000" hoặc "1.200.000")
    if re.fullmatch(r"[+-]?\d{1,3}(?:\.\d{3})+", s):
        s = s.replace(".", "")
    try:
        return float(s)
    except (ValueError, TypeError):
        return 0.0


def _normalize_thueapibank_tx(item: dict) -> dict | None:
    if not isinstance(item, dict):
        return None
    tx_id = ""
    for k in ("transactionID", "transactionNumber", "txId", "id", "reference"):
        v = item.get(k)
        if v is not None and str(v).strip():
            tx_id = str(v).strip()
            break
    if not tx_id:
        return None

    amt_val = _parse_tx_amount(item.get("amount"))
    amt_abs = abs(amt_val)

    cd_raw = str(item.get("creditDebitIndicator") or "").strip().upper()
    type_raw = str(item.get("type") or "").strip().upper()
    if cd_raw:
        is_credit = cd_raw in ("CRDT", "CREDIT", "IN")
        indicator = "CRDT" if is_credit else cd_raw
    elif type_raw:
        is_credit = type_raw in ("IN", "CRDT", "CREDIT", "RECEIVE")
        indicator = "CRDT" if is_credit else ("DBIT" if type_raw in ("OUT", "DBIT", "DEBIT") else type_raw)
    else:
        is_credit = amt_val > 0
        indicator = "CRDT" if is_credit else ("DBIT" if amt_val < 0 else "")

    shop_acct = re.sub(r"\s+", "", str(getattr(config, "ACCOUNT_NO", "") or "").strip())
    explicit_acct = ""
    for ak in ("accountNumber", "accountNo", "acctNo", "account"):
        av = item.get(ak)
        if av is not None and str(av).strip():
            explicit_acct = str(av).strip()
            break
    arrangement = str(item.get("arrangementId") or "").strip()
    arr_acct = arrangement.split(",")[0].strip() if arrangement else ""
    acct_no = explicit_acct
    if not acct_no and arr_acct:
        # arrangementId đôi khi là mã nội bộ (không phải STK): chỉ dùng nếu khớp STK shop (bỏ số 0 đầu)
        arr_clean = re.sub(r"\s+", "", arr_acct)
        if not shop_acct or (arr_clean.lstrip("0") == shop_acct.lstrip("0")):
            acct_no = arr_clean
    if not acct_no:
        acct_no = shop_acct

    raw_dt = None
    for dk in ("performDate", "transactionDate", "bookingDate", "activeDatetime", "postingDate", "effectiveDate"):
        dv = item.get(dk)
        if dv is not None and str(dv).strip():
            raw_dt = dv
            break
    tx_date = _parse_thueapibank_perform_date(raw_dt)

    ref_val = ""
    for rk in ("reference", "transactionID", "transactionNumber"):
        rv = item.get(rk)
        if rv is not None and str(rv).strip():
            ref_val = str(rv).strip()
            break

    return {
        "id": tx_id,
        "reference": ref_val or tx_id,
        "transaction_date": tx_date,
        "account_number": acct_no,
        "amount_in": amt_abs if is_credit else 0.0,
        "amount_out": 0.0 if is_credit else amt_abs,
        "transaction_content": str(item.get("description") or "").strip(),
        "credit_debit": indicator,
    }


def fetch_bank_transactions(force_refresh: bool = False) -> list:
    """Tải lịch sử giao dịch ngân hàng (ACB / TPBank) từ thueapibank.vn (Keep-Alive + Backoff)."""
    token = str(getattr(config, "THUEAPIBANK_TOKEN", "") or "").strip()
    if not token:
        return []

    endpoints = _resolve_thueapibank_endpoints(token)

    with _bank_fetch_lock:
        now = time.time()
        if not force_refresh and (now - _BANK_CACHE["timestamp"] < _BANK_CACHE_TTL):
            return _BANK_CACHE["transactions"]
        if not force_refresh and _BANK_CACHE.get("live_ok") is False:
            if now < float(_BANK_CACHE.get("next_retry_at") or 0.0):
                return _BANK_CACHE.get("transactions", [])

        try:
            t_sec = float(db.get_system_settings().get("api_timeout_seconds", 8) or 8)
            t_sec = max(3.0, min(30.0, t_sec))
        except Exception:
            t_sec = 8.0

        _BANK_CACHE["last_attempt_at"] = time.time()
        last_err = ""
        last_status = None
        for url, endpoint_label in endpoints:
            t0 = time.perf_counter()
            try:
                try:
                    client = _get_bank_http_client(t_sec)
                    r = client.get(url)
                except httpx.TransportError:
                    _reset_bank_http_client()
                    client = _get_bank_http_client(t_sec)
                    r = client.get(url)

                ms = (time.perf_counter() - t0) * 1000.0
                last_status = r.status_code
                parsed_json = None
                err_txt = ""
                if r.status_code == 200:
                    try:
                        parsed_json = r.json()
                    except Exception as je:
                        err_txt = f"JSON parse error: {je}"
                else:
                    err_txt = f"HTTP {r.status_code}: {r.text[:160]}"

                is_ok, raw_list = (
                    _extract_thueapibank_raw_list(parsed_json)
                    if (r.status_code == 200 and parsed_json is not None)
                    else (False, [])
                )
                if r.status_code == 200 and not is_ok and not err_txt:
                    api_msg = _extract_thueapibank_error_msg(parsed_json)
                    err_txt = api_msg or "Unexpected JSON schema from thueapibank.vn"

                try:
                    import admin_security as adm_sec
                    adm_sec.record_api_call(
                        service="thueapibank_api",
                        method="GET",
                        endpoint=endpoint_label,
                        status_code=r.status_code,
                        latency_ms=ms,
                        ok=is_ok,
                        error=err_txt[:160],
                    )
                    adm_sec.update_bot_runtime(
                        last_bank_scan_at=datetime.now().isoformat(),
                        _inc_bank_scan=True,
                        bank_last_error="" if is_ok else (err_txt[:180] or f"HTTP {r.status_code}"),
                    )
                except Exception:
                    pass

                if is_ok:
                    max_ac = str(parsed_json.get("maxAcentrysmo") or "").strip()
                    total_rows = str(parsed_json.get("totalRows") or len(raw_list)).strip()
                    head_fp = "|".join(
                        f"{it.get('transactionID') or it.get('transactionNumber') or it.get('id') or it.get('reference') or ''}:{it.get('amount') or ''}:{it.get('type') or it.get('creditDebitIndicator') or ''}:{it.get('activeDatetime') or ''}"
                        for it in raw_list if isinstance(it, dict)
                    )
                    fp = f"{max_ac}|{total_rows}|{len(raw_list)}|{head_fp}"

                    _BANK_CACHE["live_ok"] = True
                    _BANK_CACHE["last_error"] = ""
                    _BANK_CACHE["last_http_status"] = r.status_code
                    _BANK_CACHE["consecutive_errors"] = 0
                    _BANK_CACHE["next_retry_at"] = 0.0
                    _BANK_CACHE["endpoint"] = endpoint_label

                    if fp == _BANK_CACHE.get("fingerprint") and _BANK_CACHE.get("transactions"):
                        _BANK_CACHE["timestamp"] = time.time()
                        return _BANK_CACHE["transactions"]

                    normalized = []
                    credits = []
                    for raw_it in raw_list:
                        ntx = _normalize_thueapibank_tx(raw_it)
                        if ntx:
                            normalized.append(ntx)
                            if ntx["amount_in"] > 0:
                                credits.append(ntx)
                    _BANK_CACHE["timestamp"] = time.time()
                    _BANK_CACHE["transactions"] = normalized
                    _BANK_CACHE["credit_transactions"] = credits
                    _BANK_CACHE["max_acentrysmo"] = max_ac
                    _BANK_CACHE["total_rows"] = total_rows
                    _BANK_CACHE["fingerprint"] = fp
                    return normalized
                last_err = err_txt
                # Nếu server thueapibank.vn đã trả JSON báo lỗi nghiệp vụ rõ ràng (vd: lỗi TPBank HTTP 400, sai token/IP),
                # không cần gọi lặp ngay V1 vì dùng chung phiên TPBank — tránh tăng gấp đôi tần suất spam.
                st_val = str(parsed_json.get("status") or "").strip().lower() if isinstance(parsed_json, dict) else ""
                if (
                    r.status_code == 200
                    and st_val
                    and st_val not in ("success", "ok", "true", "200")
                    and not any(k in err_txt.lower() for k in ("not found", "endpoint", "deprecated", "unsupported"))
                ):
                    break
            except Exception as e:
                ms = (time.perf_counter() - t0) * 1000.0
                last_status = None
                last_err = str(e)
                try:
                    import admin_security as adm_sec
                    adm_sec.record_api_call(
                        service="thueapibank_api",
                        method="GET",
                        endpoint=endpoint_label,
                        status_code=None,
                        latency_ms=ms,
                        ok=False,
                        error=last_err,
                    )
                    adm_sec.update_bot_runtime(bank_last_error=last_err[:200])
                except Exception:
                    pass
        consec = int(_BANK_CACHE.get("consecutive_errors") or 0) + 1
        _BANK_CACHE["live_ok"] = False
        _BANK_CACHE["last_error"] = str(last_err or "Không thể kết nối ThueAPIBank API")[:240]
        _BANK_CACHE["last_http_status"] = last_status
        _BANK_CACHE["consecutive_errors"] = consec
        _BANK_CACHE["next_retry_at"] = time.time() + _calc_bank_backoff_seconds(consec)
        if last_err and (force_refresh or consec in (1, 3) or consec % 10 == 0):
            logger.warning(f"ThueAPIBank API issue (x{consec}): {last_err[:200]}")
        return _BANK_CACHE.get("transactions", [])


def get_outbound_ipv4() -> str:
    """Lấy IPv4 Outbound hiện tại của máy chủ (dùng để Admin thêm IP Whitelist trên ThueAPIBank)."""
    for url in ("https://api.ipify.org", "https://ipv4.icanhazip.com"):
        try:
            r = httpx.get(url, timeout=2.0)
            if r.status_code == 200:
                ip_txt = str(r.text or "").strip()
                if re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", ip_txt):
                    return ip_txt
        except Exception:
            continue
    return ""


def get_bank_health_status() -> dict:
    """Trả về trạng thái kết nối trực tiếp gần nhất của ThueAPIBank TPBank API."""
    return {
        "live_ok": _BANK_CACHE.get("live_ok"),
        "last_error": str(_BANK_CACHE.get("last_error") or ""),
        "consecutive_errors": int(_BANK_CACHE.get("consecutive_errors") or 0),
        "endpoint": str(_BANK_CACHE.get("endpoint") or ""),
    }


def probe_bank_api_live(limit: int = 5, include_ip: bool = False) -> dict:
    """Kiểm tra trực tiếp API ThueAPIBank (ưu tiên V2, dự phòng V1) phục vụ Web Admin & Bot /checkbank."""
    outbound_ip = get_outbound_ipv4() if include_ip else ""
    token = str(getattr(config, "THUEAPIBANK_TOKEN", "") or "").strip()
    if not token:
        res = {"ok": False, "error": "Chưa cấu hình THUEAPIBANK_TOKEN trong biến môi trường!"}
        if outbound_ip:
            res["outbound_ip"] = outbound_ip
        return res
    t0 = time.perf_counter()
    txs = fetch_bank_transactions(force_refresh=True)
    ms = (time.perf_counter() - t0) * 1000.0
    sample = []
    for ntx in (txs or [])[:max(1, int(limit or 5))]:
        sample.append({
            "id": ntx["id"],
            "date": ntx["transaction_date"],
            "amount_in": ntx["amount_in"],
            "amount_out": ntx["amount_out"],
            "credit_debit": ntx["credit_debit"],
            "content": str(ntx["transaction_content"] or "")[:80],
        })
    live_ok = _BANK_CACHE.get("live_ok")
    err_msg = str(_BANK_CACHE.get("last_error") or "").strip()
    if not err_msg:
        try:
            import admin_security as adm_sec
            err_msg = adm_sec.get_bot_runtime().get("bank_last_error", "")
        except Exception:
            err_msg = ""
    bank_lbl = _get_bank_display_name()
    if live_ok is True:
        ep = _BANK_CACHE.get("endpoint") or ""
        ep_tag = f" [{ep}]" if ep else ""
        res = {
            "ok": True,
            "http_status": 200,
            "endpoint": ep,
            "latency_ms": round(ms, 1),
            "tx_count": len(txs),
            "recent_transactions": sample,
            "message": f"ThueAPIBank {bank_lbl} 200 OK{ep_tag} · Đọc được {len(txs)} giao dịch ({round(ms)}ms)!",
        }
        if outbound_ip:
            res["outbound_ip"] = outbound_ip
        return res
    res = {
        "ok": False,
        "http_status": _BANK_CACHE.get("last_http_status"),
        "latency_ms": round(ms, 1),
        "cached_tx_count": len(txs or []),
        "recent_transactions": sample,
        "error": f"Lỗi ThueAPIBank {bank_lbl} API: {err_msg or 'Không nhận được dữ liệu giao dịch hợp lệ'}",
    }
    if outbound_ip:
        res["outbound_ip"] = outbound_ip
    return res


def _parse_tx_date_ts(tx_date: str) -> float | None:
    s = str(tx_date or "").strip()
    if not s:
        return None
    vn_tz = timezone(timedelta(hours=7))
    try:
        return datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=vn_tz).timestamp()
    except Exception:
        return None


def _detect_tx_wallet(content: str) -> str:
    up = str(content or "").replace("Đ", "D").replace("đ", "d").upper()
    up = "".join(ch for ch in unicodedata.normalize("NFKD", up) if not unicodedata.combining(ch))
    if "CONG TY CO PHAN DICH VU DI DONG TRUC TUYEN" in up or "MOMO" in up or "M_SERVICE" in up:
        return "MoMo"
    if "ZALOPAY" in up or "CONG TY CO PHAN ZION" in up:
        return "ZaloPay"
    if "VNPAY" in up:
        return "VNPay"
    return ""


def get_bank_reconciliation_list() -> list[dict]:
    """Lấy danh sách 30 giao dịch ngân hàng gần nhất từ thueapibank.vn và đối chiếu/gợi ý với đơn hàng thực tế."""
    txs = fetch_bank_transactions(force_refresh=True)
    orders = db.get_orders()
    used_tx = db.get_used_tx_ids()
    settled_orders = [od for od in orders.values() if od and od.get("status") in ("done", "paid_review")]
    unsettled_orders = [
        od for od in orders.values()
        if od and od.get("status") in (*db.UNPAID_ORDER_STATUSES, "paid_review", "rejected", "cancelled", "failed")
    ]
    result = []
    for tx in (txs or [])[:30]:
        tx_id = str(tx.get("id", "")).strip()
        used_info = used_tx.get(tx_id) if tx_id else None
        matched_oid = used_info.get("order_id") if isinstance(used_info, dict) else None
        if not matched_oid and tx_id:
            for oid, od in orders.items():
                if tx_id in (str(od.get("tx_id", "")).strip(), str(od.get("payment_tx_id", "")).strip()):
                    matched_oid = oid
                    break
        amt_in = float(tx.get("amount_in") or 0)
        tx_content = str(tx.get("transaction_content") or "")
        tx_date_str = str(tx.get("transaction_date") or "")
        if not matched_oid and amt_in > 0:
            tx_acct = str(tx.get("account_number") or "").strip()
            for od in settled_orders:
                if payment_matches_order(od, tx_acct, tx_content, amt_in):
                    matched_oid = od.get("order_id")
                    break
        matched_order = orders.get(matched_oid) if matched_oid else None

        suggested_orders = []
        if not matched_oid and amt_in > 0:
            amt_int = int(round(amt_in))
            tx_ts = _parse_tx_date_ts(tx_date_str)
            cands = []
            for od in unsettled_orders:
                od_price = int(od.get("price") or 0)
                momo_exact = int(od.get("momo_exact_amount") or 0)
                if od_price <= 0 or (od_price != amt_int and momo_exact != amt_int):
                    continue
                ord_ts = _order_created_ts(od)
                if tx_ts is not None and ord_ts is not None:
                    diff_s = tx_ts - ord_ts
                    # Ưu tiên đơn tạo trước lúc nhận tiền (tối đa 24h) hoặc chênh đồng hồ nhỏ <= 15p
                    if diff_s < -900 or diff_s > 86400:
                        continue
                    dist = abs(diff_s)
                else:
                    dist = 999999.0
                st_rank = 0 if od.get("status") in (*db.UNPAID_ORDER_STATUSES, "paid_review") else 1
                pv, plnv = resolve_order_product_meta(od)
                cands.append((
                    st_rank,
                    dist,
                    {
                        "order_id": od.get("order_id") or "",
                        "status": od.get("status") or "",
                        "user": od.get("display_name") or od.get("locket_username") or od.get("username") or "",
                        "product_name": f"{pv.get('name', 'VIP')} ({plnv.get('label', '')})".strip(),
                        "price": od_price,
                        "created_at": str(od.get("created_at") or "")[:19].replace("T", " "),
                    },
                ))
            cands.sort(key=lambda x: (x[0], x[1]))
            suggested_orders = [x[2] for x in cands[:3]]

        wallet_name = _detect_tx_wallet(tx_content) if amt_in > 0 else ""
        has_order_code = bool(
    re.search(r"ORDER[:.\s_-]*[A-Z0-9]{5,}", tx_content.upper())
    or re.search(r"(?<![A-Z0-9])(?:ALO[:.\s_-]*\d+|TMP[A-Z0-9]{5,})(?![A-Z0-9])", tx_content.upper())
)
        result.append({
            "tx_id": tx_id,
            "transaction_date": tx_date_str,
            "account_number": tx.get("account_number") or "",
            "amount_in": amt_in,
            "amount_out": float(tx.get("amount_out") or 0),
            "content": tx_content,
            "wallet_name": wallet_name,
            "has_order_code": has_order_code,
            "reconciled": bool(matched_oid),
            "order_id": matched_oid or "",
            "order_status": matched_order.get("status", "") if matched_order else "",
            "order_user": (matched_order.get("display_name") or matched_order.get("username") or "") if matched_order else "",
            "suggested_orders": suggested_orders,
        })
    return result


def register_verified_payment(order: dict, tx_id: str, amount: float) -> str | None:
    deadline = auto_activate_deadline(order)
    return db.register_order_payment(
        order["order_id"], tx_id, amount, on_time=deadline is not None and time.time() < deadline
    )


async def process_registered_payment(bot, order_id: str, action: str) -> None:
    err_detail = ""
    try:
        auto_deliv = bool(db.get_system_settings().get("auto_delivery_enabled", True))
    except Exception:
        auto_deliv = True

    if action == "process" and auto_deliv:
        ok, err_detail = await execute_order_activation(bot, order_id)
        if ok:
            return
    elif action == "process" and not auto_deliv:
        db.update_order(order_id, status="paid_review")
        err_detail = "Tự động giao hàng đang TẠM TẮT trong System Settings — chuyển Admin duyệt tay."
    if not bot:
        return

    order = db.get_order(order_id)
    if not order:
        return
    try:
        from keyboards import admin_approval_kb
        adm_kb = admin_approval_kb(order_id)
    except Exception:
        adm_kb = None

    from html import escape as _html_esc
    reason_line = f"\n⚠️ Lý do chưa tự kích hoạt: <code>{_html_esc(str(err_detail))}</code>" if err_detail else ""
    hint_line = ("\n" + format_activation_failure_hint(str(err_detail or ""), order_id)) if err_detail else ""

    for aid in getattr(config, "ADMIN_IDS", []):
        try:
            await bot.send_message(
                chat_id=aid,
                text=(
                    f"💳 <b>ĐÃ NHẬN TIỀN ĐƠN <code>{utils.format_bank_memo(order_id)}</code> (CẦN KIỂM TRA)</b>\n"
                    f"• Tài khoản: <b>{_html_esc(str(order.get('display_name') or order.get('uid') or ''))}</b>\n"
                    f"• Số tiền: <b>{utils.fmt_price(order.get('price', 0))}</b>{reason_line}{hint_line}\n"
                    f"👉 Bấm nút bên dưới để kích hoạt lại nếu cần."
                ),
                parse_mode=ParseMode.HTML,
                reply_markup=adm_kb,
            )
        except Exception:
            logger.warning("Could not send admin payment review alert for %s", order_id)

    if order.get("user_id", 0) > 0:
        try:
            await bot.send_message(
                chat_id=order["user_id"],
                text=f"Đã nhận tiền cho đơn {utils.format_bank_memo(order_id)}. Đơn đang chờ đối soát. "
                     "Vui lòng giữ mã đơn và không chuyển khoản lại.",
            )
        except Exception:
            logger.warning("Could not send buyer payment review alert for %s", order_id)


def _order_created_ts(order: dict) -> float | None:
    try:
        return datetime.fromisoformat(str(order["created_at"]).replace("Z", "+00:00")).timestamp()
    except (KeyError, ValueError, TypeError, AttributeError):
        return None


_PENDING_WALLET_TX_ACTIONS: dict[str, dict] = {}
_UNMATCHED_WALLET_QUEUE: list[dict] = []
_NOTIFIED_WALLET_TX_IDS: set[str] = set()


def get_pending_wallet_tx(short_key: str) -> dict | None:
    return _PENDING_WALLET_TX_ACTIONS.get(str(short_key or "").strip())


def dismiss_pending_wallet_tx(short_key: str) -> dict | None:
    info = _PENDING_WALLET_TX_ACTIONS.pop(str(short_key or "").strip(), None)
    if info and info.get("tx_id"):
        _NOTIFIED_WALLET_TX_IDS.add(str(info["tx_id"]))
    return info


def _find_unmatched_wallet_candidates(
    tx: dict,
    candidates: list[dict],
    orders: dict,
    now_ts: float,
) -> list[str]:
    """Lọc đơn chưa thanh toán tạo gần đây (<= 2h) khớp số tiền giao dịch ví mới (<= 1h), bỏ qua đơn cũ/đã hoàn tất."""
    try:
        amount = float(tx.get("amount_in") or 0)
    except (ValueError, TypeError):
        return []
    if amount <= 0:
        return []
    amt_int = int(round(amount))
    tx_ts = _parse_tx_date_ts(str(tx.get("transaction_date") or ""))
    if tx_ts is not None:
        if (now_ts - tx_ts) > 3600 or (tx_ts - now_ts) > 900:
            return []

    recent_done_keys: list[tuple[set[str], str, str, float]] = []
    for od in (orders or {}).values():
        if not isinstance(od, dict) or od.get("status") != "done":
            continue
        d_ts = _order_created_ts(od) or 0.0
        if d_ts <= 0 or (now_ts - d_ts) > 86400:
            continue
        ident_set = {
            str(od.get(k) or "").strip().lower().lstrip("@")
            for k in ("uid", "account_target", "locket_uid", "display_name")
            if od.get(k)
        }
        if ident_set:
            recent_done_keys.append((
                ident_set,
                str(od.get("product") or "").strip().lower(),
                str(od.get("plan") or "").strip().lower(),
                d_ts,
            ))

    matched: list[tuple[float, float, str]] = []
    for o in candidates:
        if not isinstance(o, dict) or o.get("status") not in db.UNPAID_ORDER_STATUSES:
            continue
        od_price = int(o.get("price") or 0)
        momo_exact = int(o.get("momo_exact_amount") or 0)
        if od_price != amt_int and momo_exact != amt_int:
            continue
        ord_ts = _order_created_ts(o)
        if ord_ts is None or (now_ts - ord_ts) > 7200 or (ord_ts - now_ts) > 900:
            continue
        if tx_ts is not None:
            diff_s = tx_ts - ord_ts
            if diff_s < -900 or diff_s > 7200:
                continue
        o_idents = {
            str(o.get(k) or "").strip().lower().lstrip("@")
            for k in ("uid", "account_target", "locket_uid", "display_name")
            if o.get(k)
        }
        o_prod = str(o.get("product") or "").strip().lower()
        o_plan = str(o.get("plan") or "").strip().lower()
        if o_idents and any(
            (o_idents & d_ids) and d_prod == o_prod and d_plan == o_plan and d_ts >= (ord_ts - 3600)
            for d_ids, d_prod, d_plan, d_ts in recent_done_keys
        ):
            continue
        dist = abs(tx_ts - ord_ts) if tx_ts is not None else abs(now_ts - ord_ts)
        matched.append((dist, -ord_ts, str(o.get("order_id") or "")))

    matched.sort(key=lambda x: (x[0], x[1]))
    return [oid for _, _, oid in matched[:3] if oid]


def _scan_and_register_bank_sync(force_refresh: bool = False) -> list[tuple[str, str]]:
    """Quét giao dịch TPBank qua thueapibank.vn (ưu tiên lọc CRDT & bỏ qua khi maxAcentrysmo không đổi)."""
    with _bank_scan_lock:
        db.recover_order_payments()
        orders = db.get_orders()
        now_ts = time.time()
        active_unpaid = [
            order for order in orders.values()
            if order and order.get("status") in db.UNPAID_ORDER_STATUSES
        ]
        if force_refresh:
            candidates = [
                order for order in orders.values()
                if order and order.get("status") in (*db.UNPAID_ORDER_STATUSES, "cancelled", "rejected")
            ]
        else:
            grace_candidates = [
                order for order in orders.values()
                if order
                and order.get("status") in ("cancelled", "rejected")
                and (_order_created_ts(order) or 0.0) >= (now_ts - _GRACE_WINDOW_SECONDS)
            ]
            if not active_unpaid:
                if not grace_candidates:
                    return []
                if (now_ts - float(_BANK_CACHE.get("last_grace_poll_at") or 0.0)) < _GRACE_POLL_INTERVAL:
                    return []
                _BANK_CACHE["last_grace_poll_at"] = now_ts
            candidates = active_unpaid + grace_candidates
        if not candidates:
            return []

        transactions = fetch_bank_transactions(force_refresh=force_refresh)
        if _BANK_CACHE.get("live_ok") is False or not transactions:
            return []

        used_ids = db.get_used_tx_ids()
        api_fp = _BANK_CACHE.get("fingerprint") or ""
        cand_fp = hash((
            len(used_ids),
            tuple(sorted(
                (str(o.get("order_id") or ""), str(o.get("status") or ""), int(o.get("price") or 0))
                for o in candidates
            )),
        ))
        if not force_refresh and api_fp and api_fp == _SCAN_STATE["api_fp"] and cand_fp == _SCAN_STATE["candidates_fp"]:
            return []

        credit_txs = (
            _BANK_CACHE["credit_transactions"]
            if api_fp and _BANK_CACHE.get("transactions") is transactions
            else [tx for tx in transactions if float(tx.get("amount_in") or 0) > 0]
        )

        matched_actions = []
        for tx in credit_txs:
            tx_id = str(tx.get("id", "")).strip()
            try:
                amount = float(tx.get("amount_in") or 0)
            except (ValueError, TypeError):
                continue
            if amount <= 0 or not tx_id or tx_id in used_ids:
                continue
            matches = [
                order for order in candidates if payment_matches_order(
                    order, str(tx.get("account_number", "")).strip(),
                    str(tx.get("transaction_content", "")), amount
                )
            ]
            if len(matches) == 1:
                order = matches[0]
                action = register_verified_payment(order, tx_id, amount)
                if action:
                    resolved_od = db.get_order(order["order_id"]) or order
                    resolved_oid = str(resolved_od.get("order_id") or order["order_id"])
                    used_ids[tx_id] = {"order_id": resolved_oid}
                    matched_actions.append((resolved_oid, action))
            elif not matches and tx_id not in _NOTIFIED_WALLET_TX_IDS:
                w_name = _detect_tx_wallet(str(tx.get("transaction_content", "")))
                if w_name:
                    matched_oids = _find_unmatched_wallet_candidates(tx, candidates, orders, now_ts)
                    if matched_oids:
                        _NOTIFIED_WALLET_TX_IDS.add(tx_id)
                        if len(_NOTIFIED_WALLET_TX_IDS) > 500:
                            _NOTIFIED_WALLET_TX_IDS.clear()
                        _UNMATCHED_WALLET_QUEUE.append({
                            "tx_id": tx_id,
                            "wallet": w_name,
                            "amount": amount,
                            "tx_date": str(tx.get("transaction_date") or "")[:19],
                            "content": str(tx.get("transaction_content") or "")[:120],
                            "order_ids": matched_oids,
                        })
        _SCAN_STATE["api_fp"] = api_fp
        _SCAN_STATE["candidates_fp"] = cand_fp
        return matched_actions


async def notify_admin_bank_health_if_needed(bot) -> None:
    """Cảnh báo Telegram cho Admin khi ThueAPIBank/TPBank mất kết nối liên tục và báo khi phục hồi."""
    if not bot or not str(getattr(config, "THUEAPIBANK_TOKEN", "") or "").strip():
        return
    live_ok = _BANK_CACHE.get("live_ok")
    last_attempt = float(_BANK_CACHE.get("last_attempt_at") or 0.0)
    if live_ok is None or last_attempt <= 0.0:
        return
    if last_attempt == float(_BANK_ALERT_STATE.get("last_handled_attempt_at") or 0.0):
        return
    _BANK_ALERT_STATE["last_handled_attempt_at"] = last_attempt

    now = time.time()
    consec = int(_BANK_CACHE.get("consecutive_errors") or 0)
    err_msg = str(_BANK_CACHE.get("last_error") or "").strip()

    if live_ok is False and consec >= 3:
        last_ts = float(_BANK_ALERT_STATE.get("last_alert_ts") or 0.0)
        if (not _BANK_ALERT_STATE.get("alerting")) or ((now - last_ts) >= _BANK_ALERT_COOLDOWN_SEC):
            _BANK_ALERT_STATE["alerting"] = True
            _BANK_ALERT_STATE["last_alert_ts"] = now
            _BANK_ALERT_STATE["last_error"] = err_msg
            from html import escape as _html_esc
            bank_lbl = _get_bank_display_name()
            bank_esc = _html_esc(bank_lbl)
            err_safe = _html_esc(err_msg or f"Không lấy được sao kê {bank_lbl}")
            for aid in getattr(config, "ADMIN_IDS", []):
                try:
                    await bot.send_message(
                        chat_id=aid,
                        text=(
                            f"🚨 <b>CẢNH BÁO: AUTOBANK {bank_esc.upper()} ĐANG MẤT KẾT NỐI!</b>\n"
                            "━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                            f"• Lỗi từ ThueAPIBank.vn: <code>{err_safe}</code>\n"
                            "• Ảnh hưởng: Hệ thống <b>tạm thời không thể tự động kích hoạt</b> đơn khi khách chuyển khoản.\n"
                            f"• Cách xử lý: Kiểm tra phiên/kết nối {bank_esc} trên <b>thueapibank.vn</b> (làm mới Token / IP Whitelist nếu cần), chạy <code>/checkbank</code> để kiểm tra, và duyệt tay đơn chờ qua <code>/duyet</code> hoặc Web Admin."
                        ),
                        parse_mode=ParseMode.HTML,
                    )
                except Exception:
                    logger.warning("Could not send admin AutoBank outage alert to %s", aid)
    elif live_ok is True and _BANK_ALERT_STATE.get("alerting"):
        _BANK_ALERT_STATE["alerting"] = False
        _BANK_ALERT_STATE["last_error"] = ""
        from html import escape as _html_esc
        bank_esc = _html_esc(_get_bank_display_name().upper())
        for aid in getattr(config, "ADMIN_IDS", []):
            try:
                await bot.send_message(
                    chat_id=aid,
                    text=(
                        f"🟢 <b>AUTOBANK {bank_esc} ĐÃ HOẠT ĐỘNG TRỞ LẠI!</b>\n"
                        "• Kết nối ThueAPIBank.vn đã phục hồi bình thường và tự động quét tiếp các đơn hàng chờ."
                    ),
                    parse_mode=ParseMode.HTML,
                )
            except Exception:
                pass


async def check_bank_payments(bot=None, order_id=None, force_refresh: bool = False) -> None:
    if order_id:
        cur_order = db.get_order(order_id)
        if cur_order and cur_order.get("status") in ("done", "paid_review"):
            return

    matched_actions = await asyncio.to_thread(_scan_and_register_bank_sync, force_refresh)
    await notify_admin_bank_health_if_needed(bot)
    for matched_oid, act in matched_actions:
        await process_registered_payment(bot, matched_oid, act)

    if bot and _UNMATCHED_WALLET_QUEUE:
        import hashlib
        from html import escape as _html_esc
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup
        items_to_send = []
        while _UNMATCHED_WALLET_QUEUE:
            items_to_send.append(_UNMATCHED_WALLET_QUEUE.pop(0))
        for it in items_to_send:
            kb_rows = []
            sugg_lines = []
            first_skey = ""
            for oid_c in it["order_ids"]:
                od_c = db.get_order(oid_c)
                if not od_c or od_c.get("status") == "done":
                    continue
                skey = hashlib.sha1(f"{it['tx_id']}|{oid_c}".encode("utf-8")).hexdigest()[:12]
                if not first_skey:
                    first_skey = skey
                _PENDING_WALLET_TX_ACTIONS[skey] = {
                    "order_id": oid_c,
                    "tx_id": it["tx_id"],
                    "amount": it["amount"],
                    "wallet": it["wallet"],
                }
                if len(_PENDING_WALLET_TX_ACTIONS) > 300:
                    _PENDING_WALLET_TX_ACTIONS.pop(next(iter(_PENDING_WALLET_TX_ACTIONS)))
                disp_u = _html_esc(str(od_c.get("display_name") or od_c.get("uid") or oid_c))
                pv_c, pl_c = resolve_order_product_meta(od_c)
                sugg_lines.append(f"• <code>{_html_esc(oid_c)}</code> · <b>@{disp_u}</b> ({_html_esc(str(pv_c.get('name', 'VIP')))} - {_html_esc(str(pl_c.get('label', '')))})")
                kb_rows.append([InlineKeyboardButton(f"✅ Duyệt {oid_c} (@{str(od_c.get('display_name') or od_c.get('uid') or '')[:18]})", callback_data=f"admin:mm:{skey}")])
            if not kb_rows:
                continue
            if first_skey:
                kb_rows.append([InlineKeyboardButton("🚫 Bỏ qua / Không phải các đơn trên", callback_data=f"admin:mmx:{first_skey}")])
            tx_time_line = f"\n• Thời gian bank: <code>{_html_esc(str(it.get('tx_date') or ''))}</code>" if it.get("tx_date") else ""
            msg_txt = (
                f"📱 <b>NHẬN TIỀN {_html_esc(it['wallet'].upper())} THIẾU MÃ ĐƠN</b>\n"
                f"• Số tiền: <b>{utils.fmt_price(int(round(it['amount'])))}</b>{tx_time_line}\n"
                f"• Nội dung bank: <code>{_html_esc(it['content'])}</code>\n\n"
                f"<b>Đơn khớp số tiền đang chờ:</b>\n" + "\n".join(sugg_lines) +
                "\n\n<i>Bấm nút bên dưới để duyệt &amp; kích hoạt 1 chạm:</i>"
            )
            for aid in getattr(config, "ADMIN_IDS", []):
                try:
                    await bot.send_message(chat_id=aid, text=msg_txt, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb_rows))
                except Exception:
                    pass


def _expire_admin_telegram_alerts(order: dict) -> None:
    """Cập nhật tin nhắn [ĐƠN HÀNG WEB MỚI] sang trạng thái Đã tự động từ chối & gỡ nút bấm."""
    refs = order.get("admin_alert_messages") or []
    if not refs:
        return
    bot_token = str(getattr(config, "BOT_TOKEN", "") or "").strip()
    if not bot_token:
        return
    from html import escape as _html_esc
    oid = str(order.get("order_id") or "")
    pv, plnv = resolve_order_product_meta(order)
    disp = _html_esc(str(order.get("display_name") or order.get("uid") or ""))
    ident = _html_esc(str(order.get("uid") or order.get("account_target") or ""))
    expired_text = (
        f"🚫 <b>[ĐÃ TỰ ĐỘNG TỪ CHỐI - QUÁ 20 PHÚT]</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• Mã đơn: <code>{utils.format_bank_memo(oid)}</code>\n"
        f"• Dịch vụ: <b>{_html_esc(str(pv.get('name', 'Gói VIP')))} - {_html_esc(str(plnv.get('label', '')))}</b>\n"
        f"• Khách: {disp} (<code>@{ident}</code>)\n"
        f"• Số tiền: <b>{utils.fmt_price(int(order.get('price') or 0))}</b>\n"
        f"• Lý do: <i>Quá 20 phút chưa nhận được chuyển khoản.</i>"
    )
    try:
        with httpx.Client(timeout=4.0) as client:
            for ref in refs:
                cid = ref.get("chat_id")
                mid = ref.get("message_id")
                if not cid or not mid:
                    continue
                try:
                    r = client.post(
                        f"https://api.telegram.org/bot{bot_token}/editMessageText",
                        json={
                            "chat_id": cid,
                            "message_id": mid,
                            "text": expired_text,
                            "parse_mode": "HTML",
                            "reply_markup": {"inline_keyboard": []},
                        },
                    )
                    if r.status_code != 200:
                        client.post(
                            f"https://api.telegram.org/bot{bot_token}/editMessageReplyMarkup",
                            json={"chat_id": cid, "message_id": mid, "reply_markup": {"inline_keyboard": []}},
                        )
                except Exception:
                    pass
    except Exception:
        pass


def _is_purgeable_stale_draft(order_id: str, order: dict, now_ts: float, max_age_sec: float) -> bool:
    """Chỉ cho phép xóa tự động đơn nháp (TMP... hoặc mã ngẫu nhiên cũ) chưa hoàn tất & không có TX thanh toán."""
    if not isinstance(order, dict):
        return False
    oid_up = str(order_id or order.get("order_id") or "").strip().upper()
    if oid_up.startswith(("ALO", "CTV_", "VIP_")):
        return False
    st = str(order.get("status") or "").strip().lower()
    if st not in (*db.UNPAID_ORDER_STATUSES, "rejected", "cancelled", "expired", "failed"):
        return False
    if order.get("payment_tx_id") or order.get("tx_id"):
        return False
    ord_ts = _order_created_ts(order)
    if ord_ts is None:
        return True
    return (now_ts - ord_ts) >= max_age_sec


def cancel_expired_pending_orders() -> list[str]:
    expired_ids = []
    purge_ids = []
    now = time.time()
    for order_id, order in db.get_orders().items():
        if not isinstance(order, dict):
            continue
        st = str(order.get("status") or "").strip().lower()
        oid_up = str(order_id or "").strip().upper()
        if st in db.UNPAID_ORDER_STATUSES:
            deadline = payment_deadline(order)
            is_expired = (deadline is None) or (now >= deadline)
            if is_expired and db.update_order(
                order_id,
                expected_statuses=db.UNPAID_ORDER_STATUSES,
                status="rejected",
                cancel_reason="Tự động từ chối sau 20 phút chưa thanh toán",
                rejected_at=datetime.now().isoformat(),
            ):
                expired_ids.append(order_id)
                _expire_admin_telegram_alerts(order)
                if order.get("admin_alert_messages"):
                    try:
                        db.update_order(order_id, admin_alert_messages=[])
                    except Exception:
                        pass
                order = db.get_order(order_id) or order

        # Dọn đơn nháp quá hạn: mã ngẫu nhiên đời cũ (>2h) hoặc TMP nháp (>24h) chưa thanh toán
        draft_ttl = 7200.0 if not oid_up.startswith("TMP") else 86400.0
        if _is_purgeable_stale_draft(order_id, order, now, draft_ttl):
            purge_ids.append(order_id)

    if purge_ids:
        try:
            db.delete_orders_by_ids(purge_ids)
        except Exception as e_purge:
            logger.warning("Auto purge stale drafts failed: %s", e_purge)
    return expired_ids


def cleanup_stale_unpaid_orders(max_draft_age_hours: float = 0.0) -> dict:
    """Hủy toàn bộ đơn chờ thanh toán đã quá hạn 20 phút và xóa các đơn nháp/đã hủy không có giao dịch bank."""
    now = time.time()
    before_keys = set((db.get_orders() or {}).keys())
    cancelled = cancel_expired_pending_orders()
    min_age_sec = max(0.0, float(max_draft_age_hours or 0.0) * 3600.0)
    to_delete = []
    for order_id, order in (db.get_orders() or {}).items():
        if not isinstance(order, dict):
            continue
        st = str(order.get("status") or "").strip().lower()
        if st in db.UNPAID_ORDER_STATUSES:
            dl = payment_deadline(order)
            if dl is not None and now < dl:
                continue
        if _is_purgeable_stale_draft(order_id, order, now, min_age_sec):
            to_delete.append(order_id)
    if to_delete:
        db.delete_orders_by_ids(to_delete)
    after_keys = set((db.get_orders() or {}).keys())
    removed_ids = sorted(before_keys - after_keys)
    return {
        "ok": True,
        "cancelled_count": len(cancelled),
        "deleted_count": len(removed_ids),
        "cancelled_ids": cancelled[:50],
        "deleted_ids": removed_ids[:50],
    }


_pkg_sync_lock = threading.Lock()
_last_pkg_sync_ts = 0.0
_PKG_SYNC_TTL = 300.0
_feature_sync_lock = threading.Lock()
_last_feature_sync_report: dict | None = None


def _known_package_codes() -> set[str]:
    codes: set[str] = set()
    for prod_val in config.PRODUCTS.values():
        for plan_val in (prod_val.get("plans") or {}).values():
            if isinstance(plan_val, dict) and plan_val.get("packageCode"):
                codes.add(str(plan_val["packageCode"]).strip().upper())
    for pack_val in getattr(config, "FILTER_TOPUP_PACKS", {}).values():
        if isinstance(pack_val, dict) and pack_val.get("packageCode"):
            codes.add(str(pack_val["packageCode"]).strip().upper())
    return codes


def sync_upstream_package_specs(force: bool = False) -> bool:
    """
    Đồng bộ thời hạn (durationDays), giá Coin nhập, và tên gói Test từ web chính
    (https://locket.2707226.xyz/api/packages?service=all&includeFilter=true)
    về config.PRODUCTS trong RAM (giữ nguyên giá bán lẻ VNĐ của shop).
    """
    global _last_pkg_sync_ts
    now = time.time()
    if not force and (now - _last_pkg_sync_ts) < _PKG_SYNC_TTL:
        return False
    if not _pkg_sync_lock.acquire(blocking=False):
        return False
    try:
        if not force and (time.time() - _last_pkg_sync_ts) < _PKG_SYNC_TTL:
            return False
        db.apply_custom_prices()
        import api_client
        res = api_client.get_packages("all", include_filter=True)
        items = res.get("data") or []
        if not isinstance(items, list) or not items:
            return False
        by_code = {
            str(item.get("code") or "").strip().upper(): item
            for item in items if isinstance(item, dict) and item.get("code")
        }
        updated = False
        for prod_val in config.PRODUCTS.values():
            plans = prod_val.get("plans") or {}
            for plan_key, plan_val in plans.items():
                if not isinstance(plan_val, dict):
                    continue
                code = str(plan_val.get("packageCode") or "").strip().upper()
                upstream = by_code.get(code)
                if not upstream:
                    continue
                try:
                    days = int(upstream.get("durationDays") or 0)
                except (TypeError, ValueError):
                    days = 0
                if days > 0:
                    plan_val["durationDays"] = days
                    if plan_key == "test" and days < 30:
                        new_label = f"Test {days} Ngày"
                        if plan_val.get("label") != new_label:
                            plan_val["label"] = new_label
                            updated = True
                if "priceCoin" in upstream:
                    plan_val["priceCoin"] = upstream.get("priceCoin", 0)
                if "wholesaleCoin" in upstream:
                    plan_val["wholesaleCoin"] = upstream.get("wholesaleCoin", 0)

        # Đồng bộ thông số gói nạp lượt Filter AI (nếu upstream trả về trong includeFilter=true)
        filter_packs = getattr(config, "FILTER_TOPUP_PACKS", {})
        for item in items:
            if not isinstance(item, dict):
                continue
            svc = str(item.get("service") or "").strip().lower()
            code = str(item.get("code") or "").strip().upper()
            if "filter" in svc or code.startswith("FILTER"):
                turns_val = item.get("turns") or item.get("quota") or item.get("amount")
                if not turns_val:
                    m_t = re.search(r"(\d+)", code)
                    if m_t:
                        turns_val = int(m_t.group(1))
                if turns_val and str(turns_val) in filter_packs:
                    fp = filter_packs[str(turns_val)]
                    fp["packageCode"] = code or fp.get("packageCode")
                    if "priceCoin" in item:
                        fp["priceCoin"] = item.get("priceCoin", 0)
        _last_pkg_sync_ts = time.time()
        if updated:
            logger.info("🔄 Đã đồng bộ nhãn & thời hạn gói Test từ web chính API.")
        return True
    except Exception as e:
        logger.debug(f"sync_upstream_package_specs skipped: {e}")
        return False
    finally:
        _pkg_sync_lock.release()


def trigger_upstream_package_sync_bg() -> None:
    """Kích hoạt đồng bộ gói cước ở thread nền nếu cache đã hết hạn (không chặn request)."""
    if (time.time() - _last_pkg_sync_ts) < _PKG_SYNC_TTL:
        return
    threading.Thread(target=sync_upstream_package_specs, daemon=True).start()


def _infer_plan_key_from_pkg(pkg_code: str, pkg_name: str) -> str:
    code_up = str(pkg_code or "").upper()
    name_up = str(pkg_name or "").upper()
    if "6M" in code_up or "6 THÁNG" in name_up:
        return "6m"
    if "1Y" in code_up or "1 NĂM" in name_up:
        return "1y"
    if code_up in ("LKGT3D", "SPT") or "T3D" in code_up or "TEST" in name_up:
        return "test"
    return "ltm"


def _resolve_synced_plan_pricing(service: str, plan_key: str, pkg: dict | None = None) -> tuple[int, float | None]:
    """Suy ra giá bán lẻ VNĐ theo bảng giá shop và phí Coin CTV cho đơn đồng bộ từ web chủ."""
    svc = str(service or "locket").strip().lower()
    if svc == "locket_spotify":
        svc = "combo"
    plans_map = (config.PRODUCTS.get(svc, {}) or {}).get("plans", {}) or {}
    plan_meta = plans_map.get(plan_key, {}) if isinstance(plans_map, dict) else {}
    try:
        retail_price = max(0, int(plan_meta.get("price") or 0))
    except (TypeError, ValueError):
        retail_price = 0

    raw_coin = (pkg or {}).get("priceCoin")
    if raw_coin in (None, "", 0, 0.0):
        raw_coin = plan_meta.get("priceCoin")
    coin_cost: float | None = None
    if raw_coin not in (None, ""):
        try:
            coin_val = float(raw_coin)
            if coin_val >= 0:
                coin_cost = coin_val
        except (TypeError, ValueError):
            coin_cost = None
    return retail_price, coin_cost


def _resolve_synced_done_at(
    created_at: str | None,
    expires_at: str | None,
    duration_days: int | float | None,
) -> str:
    """Khi UID được gia hạn/nâng cấp gói sau ngày tạo đầu tiên, suy ra thời điểm kích hoạt mới từ expiresAt - durationDays."""
    base_str = str(created_at or "").strip() or datetime.now(timezone.utc).isoformat()
    try:
        days = int(duration_days or 0)
    except (TypeError, ValueError):
        days = 0
    if not expires_at or days <= 0 or days >= 3650:
        return base_str
    try:
        exp_dt = datetime.fromisoformat(str(expires_at).strip().replace("Z", "+00:00"))
        if exp_dt.tzinfo is None:
            exp_dt = exp_dt.replace(tzinfo=timezone.utc)
        derived_dt = exp_dt - timedelta(days=days)
        now_utc = datetime.now(timezone.utc)
        created_dt = datetime.fromisoformat(base_str.replace("Z", "+00:00"))
        if created_dt.tzinfo is None:
            created_dt = created_dt.replace(tzinfo=timezone.utc)
        if derived_dt > created_dt and derived_dt <= (now_utc + timedelta(minutes=15)):
            return derived_dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except Exception:
        pass
    return base_str


def sync_upstream_orders(sync_specs: bool = True) -> int:
    """
    Đồng bộ toàn bộ danh sách tài khoản đã kích hoạt từ máy chủ API CTV (web chủ)
    vào cơ sở dữ liệu nội bộ để khách hàng cũ có thể tra cứu và tải lại DNS bất cứ lúc nào.
    """
    if sync_specs:
        sync_upstream_package_specs(force=True)
    else:
        try:
            db.apply_custom_prices()
        except Exception:
            pass
    try:
        import api_client
        uids = api_client.get_activated_uids(force_refresh=True)
        if not uids:
            return 0

        orders = db.get_orders()
        synced_count = 0
        changes = {}

        for item in uids:
            username = str(item.get("username") or "").strip()
            uid_str = str(item.get("uidString") or "").strip()
            if not username and not uid_str:
                continue

            service = item.get("service") or "locket"
            pkg = item.get("package") or {}
            pkg_name = pkg.get("name") or ("Locket Gold VIP" if service == "locket" else "Spotify Premium")
            pkg_code = (pkg.get("code") or "").upper()
            plan_key = _infer_plan_key_from_pkg(pkg_code, pkg_name)
            est_price, est_coin = _resolve_synced_plan_pricing(service, plan_key, pkg)

            clean_u = username.lower().lstrip("@")
            clean_uid = uid_str.lower()
            matched_oid = None

            for oid, od in orders.items():
                if od.get("status") != "done":
                    continue
                od_u = str(od.get("username", "")).lower().lstrip("@")
                od_disp = str(od.get("display_name", "")).lower().lstrip("@")
                od_uid = str(od.get("uid", "")).lower()
                od_target = str(od.get("account_target", "")).lower().lstrip("@")

                if (clean_u and (clean_u == od_u or clean_u == od_disp or clean_u == od_target)) or \
                   (clean_uid and (clean_uid == od_uid or clean_uid == od_target)):
                    matched_oid = oid
                    break

            dns_v2_tok, dns_v2_url = api_client.extract_dns_v2_from_response(item)
            dns_link = dns_v2_url or f"{config.DNS_BASE_URL}/{config.DNS_SLUG}"
            up_status = str(item.get("status") or "").strip()
            created_at = item.get("createdAt") or datetime.now().isoformat()
            expires_at = item.get("expiresAt")
            avatar_url = item.get("avatarUrl")
            dur_days = pkg.get("durationDays")
            if not dur_days:
                svc_norm = "combo" if service == "locket_spotify" else service
                dur_days = ((config.PRODUCTS.get(svc_norm, {}) or {}).get("plans", {}) or {}).get(plan_key, {}).get("durationDays")
            effective_done_at = _resolve_synced_done_at(created_at, expires_at, dur_days)

            if matched_oid:
                cur_od = orders[matched_oid]
                cur_od["status"] = "done"
                if dns_v2_tok:
                    cur_od["dns_v2_token"] = dns_v2_tok
                    cur_od["dns_link"] = dns_link
                elif not cur_od.get("dns_link"):
                    cur_od["dns_link"] = dns_link
                if up_status:
                    cur_od["upstream_status"] = up_status
                if expires_at:
                    cur_od["expires_at"] = expires_at
                if avatar_url and not cur_od.get("avatar"):
                    cur_od["avatar"] = avatar_url
                if not cur_od.get("uid"):
                    cur_od["uid"] = uid_str
                is_synced_rec = (cur_od.get("source") == "web_chu") or str(matched_oid).startswith("CTV_")
                if is_synced_rec:
                    cur_od["plan"] = plan_key
                    cur_od["plan_label"] = pkg_name
                if is_synced_rec and (int(cur_od.get("price") or 0) <= 0 or cur_od.get("price_estimated")) and est_price > 0:
                    cur_od["price"] = est_price
                    cur_od["price_estimated"] = True
                if is_synced_rec and (cur_od.get("ctv_cost_coin") is None or cur_od.get("price_estimated")) and est_coin is not None:
                    cur_od["ctv_cost_coin"] = est_coin
                if is_synced_rec and effective_done_at != created_at:
                    cur_od["done_at"] = effective_done_at
                changes[matched_oid] = cur_od
            else:
                safe_oid_suffix = (uid_str[:8] if len(uid_str) >= 8 else username[:8]).upper()
                new_oid = f"CTV_{safe_oid_suffix}"
                orders[new_oid] = {
                    "order_id": new_oid,
                    "user_id": 0,
                    "username": username or uid_str,
                    "display_name": username or uid_str,
                    "account_target": username or uid_str,
                    "uid": uid_str or username,
                    "product": service,
                    "plan": plan_key,
                    "plan_label": pkg_name,
                    "price": est_price,
                    "price_estimated": True,
                    "ctv_cost_coin": est_coin,
                    "status": "done",
                    "upstream_status": up_status or "ACTIVE",
                    "avatar": avatar_url,
                    "created_at": created_at,
                    "done_at": effective_done_at,
                    "expires_at": expires_at,
                    "dns_link": dns_link,
                    "dns_v2_token": dns_v2_tok,
                    "source": "web_chu"
                }
                changes[new_oid] = orders[new_oid]
                synced_count += 1

        db.save_synced_orders(changes)
        logger.info(f"🔄 [SYNC WEB CHỦ] Đã đồng bộ thành công {len(uids)} tài khoản ({synced_count} đơn mới)!")
        return len(uids)
    except Exception as e:
        logger.error(f"Lỗi đồng bộ từ web chủ: {e}")
        return 0


def _pick_frame_group(nm: str, cat: str) -> str:
    txt = f"{nm} {cat}".lower()
    if any(k in txt for k in ("sanrio", "kitty", "kuromi", "melody", "cinnamoroll", "pompom")):
        return "sanrio"
    if "shin" in txt or "bút chì" in txt:
        return "shin"
    if any(k in txt for k in ("conan", "killua", "gojo", "luffy", "one piece", "dragon ball", "doraemon", "đô dê mon", "sukuna", "zenitsu", "kimetsu", "muichiro", "chú thuật", "totoro", "anime")):
        return "anime"
    if any(k in txt for k in ("chiikawa", "gấu", "thỏ", "mèo", "vịt", "heo", "cáo", "teddy", "lotso", "pink panther", "love&heart", "dễ thương", "cute", "niko")):
        return "cute"
    if any(k in txt for k in ("noel", "halloween", "christmas", "20/10", "phụ nữ", "lễ hội", "tết")):
        return "holiday"
    if any(k in txt for k in ("bá khí", "sang trọng", "galaxy", "huyền thoại", "cr7", "y2k", "holo")):
        return "luxury"
    return "community"


def _extract_shared_frames_list(obj) -> list:
    if isinstance(obj, list):
        return obj
    if isinstance(obj, dict):
        inner = obj.get("data") if isinstance(obj.get("data"), dict) else obj
        for key in ("sharedFrames", "communityFrames", "templates", "shared", "catalog", "library", "presetFrames", "items", "frames"):
            val = inner.get(key)
            if isinstance(val, list):
                return val
        if isinstance(obj.get("data"), list):
            return obj["data"]
    return []


def normalize_and_save_shared_frames(source_payload, action: str = "sync", frames_path: str = "", backup_path: str = "") -> list[dict]:
    """Chuẩn hóa và lưu danh sách khung mẫu dùng chung vào data/frames.json an toàn."""
    import json, os, shutil, tempfile

    if not frames_path:
        frames_path = os.path.join("data", "frames.json")
        backup_path = os.path.join("data", "frames.backup.json")

    normalized: list[dict] = []
    if action != "clear":
        if isinstance(source_payload, str):
            s_trim = source_payload.strip()
            if not s_trim:
                raise ValueError("Vui lòng dán JSON từ https://locket.2707226.xyz/api/ctv/brand/shared hoặc Cookie đăng nhập!")
            source_payload = json.loads(s_trim)

        raw_items = _extract_shared_frames_list(source_payload)
        if not raw_items:
            raise ValueError("Không tìm thấy danh sách khung mẫu hợp lệ trong dữ liệu gửi lên.")

        grp_labels = {
            "anime": "Anime",
            "cyber": "Anime & Game",
            "sanrio": "Sanrio",
            "shin": "Shin Bút Chì",
            "cute": "Dễ Thương",
            "holiday": "Lễ Hội",
            "luxury": "VIP Bá Khí",
            "community": "Khung VIP",
        }
        seen_u = set()
        for it in raw_items:
            if not isinstance(it, dict):
                continue
            u_raw = str(it.get("rawImage") or it.get("url") or it.get("image") or it.get("src") or "").strip()
            if not u_raw or not (u_raw.startswith("https://") or u_raw.startswith("http://")):
                continue
            if u_raw in seen_u:
                continue
            seen_u.add(u_raw)

            fr_name = str(it.get("name") or it.get("title") or f"Khung Mẫu #{len(normalized)+1}").strip()
            raw_cat = str(it.get("category") or it.get("groupName") or "").strip()
            grp_code = _pick_frame_group(fr_name, raw_cat)
            clean_lbl = grp_labels.get(grp_code, "Khung VIP")
            fr_cat = clean_lbl if (not raw_cat or raw_cat.startswith("@")) else raw_cat
            raw_bdg = str(it.get("badge") or "").strip()
            fr_badge = clean_lbl if (not raw_bdg or raw_bdg.startswith("@")) else raw_bdg
            normalized.append({
                "id": str(it.get("id") or it.get("_id") or f"shared_{len(normalized)+1}").strip(),
                "name": fr_name,
                "category": fr_cat,
                "group": grp_code,
                "image": u_raw,
                "rawImage": u_raw,
                "badge": fr_badge,
            })

        if not normalized:
            raise ValueError("Không có khung nào có URL ảnh HTTP/HTTPS hợp lệ.")

    os.makedirs(os.path.dirname(frames_path), exist_ok=True)
    if os.path.exists(frames_path) and backup_path and not os.path.exists(backup_path):
        try:
            shutil.copy2(frames_path, backup_path)
        except Exception:
            pass

    out_doc = {
        "success": True,
        "source": "ctv_live_only" if action == "clear" else "locket_2707226_brand",
        "count": len(normalized),
        "frames": normalized,
        "syncedAt": datetime.now().isoformat(),
    }
    fd, tmp_p = tempfile.mkstemp(dir=os.path.dirname(frames_path), suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tf:
            json.dump(out_doc, tf, ensure_ascii=False, indent=2)
        os.replace(tmp_p, frames_path)
    except Exception:
        if os.path.exists(tmp_p):
            try:
                os.remove(tmp_p)
            except OSError:
                pass
        raise
    return normalized


def _get_known_services() -> set[str]:
    svcs = {"locket", "spotify", "combo", "locket_spotify", "locket_ai", "filter", "filter_topup"}
    for pv in config.PRODUCTS.values():
        if isinstance(pv, dict) and pv.get("service"):
            svcs.add(str(pv["service"]).strip().lower())
    return svcs


def sync_all_upstream_features(
    force: bool = True,
    brand_cookie: str = "",
    include_orders: bool = True,
    apply_changes: bool = True,
    notify_admin: bool = False,
) -> dict:
    """
    Quét & đồng bộ toàn diện mọi dữ liệu, tính năng mới từ https://locket.2707226.xyz/:
      1. Gói cước & dịch vụ (/api/packages?service=all&includeFilter=true)
      2. Danh sách UID kích hoạt (/api/uid/list -> orders)
      3. Bộ lọc màu 3D LUT (/api/v1/ctv/filters)
      4. Thư viện Apple SF Symbols & Danh mục (/api/v1/ctv/captions/symbols)
      5. Khung Widget Live CTV (/api/v1/ctv/frames)
      6. Brand Captions CTV (/api/v1/ctv/captions)
      7. Khung mẫu dùng chung (/api/ctv/brand/shared nếu cookie/key được chấp nhận)
    Nếu apply_changes=False, chỉ quét phát hiện cái mới và giữ ở trạng thái chờ Admin duyệt
    trước khi áp dụng thay đổi bảng giá/thông số gói ra web.
    """
    global _last_feature_sync_report
    with _feature_sync_lock:
        import api_client

        prev_state = db.get_upstream_sync_state()
        if not prev_state and isinstance(_last_feature_sync_report, dict):
            prev_state = _last_feature_sync_report
        prev_snap = prev_state.get("approved_snapshot")
        if not isinstance(prev_snap, dict):
            prev_snap = prev_state.get("snapshot") if isinstance(prev_state.get("snapshot"), dict) else {}

        if force and apply_changes:
            api_client.clear_all_caches()
        db.apply_custom_prices()

        errors: dict[str, str] = {}
        synced_uids_count = 0
        if include_orders:
            try:
                synced_uids_count = sync_upstream_orders(sync_specs=apply_changes)
            except Exception as e_o:
                errors["orders"] = str(e_o)
        elif apply_changes:
            sync_upstream_package_specs(force=force)

        # 1. Lấy thông tin gói cước & dịch vụ upstream
        upstream_packages: list[dict] = []
        try:
            pkg_res = api_client.get_packages("all", include_filter=True)
            if isinstance(pkg_res.get("data"), list):
                upstream_packages = [p for p in pkg_res["data"] if isinstance(p, dict)]
        except Exception as e_p:
            errors["packages"] = str(e_p)

        # 2. Lấy bộ lọc màu LUT
        sample_luts: list[dict] = []
        custom_luts: list[dict] = []
        try:
            flt_res = api_client.ctv_get_filters(force_refresh=force)
            sample_luts = [x for x in (flt_res.get("sampleLuts") or []) if isinstance(x, dict)]
            custom_luts = [x for x in (flt_res.get("customFilters") or []) if isinstance(x, dict)]
        except Exception as e_f:
            errors["filters"] = str(e_f)

        # 3. Lấy Apple SF Symbols & danh mục
        symbols_list: list = []
        symbol_categories: list[dict] = []
        symbol_total = 0
        try:
            sym_res = api_client.ctv_get_symbols(category="all", q="", force_refresh=force)
            if isinstance(sym_res, dict):
                symbols_list = sym_res.get("symbols") or []
                symbol_categories = [c for c in (sym_res.get("categories") or []) if isinstance(c, dict)]
                symbol_total = int(sym_res.get("total") or len(symbols_list))
        except Exception as e_s:
            errors["symbols"] = str(e_s)

        # 4. Lấy Khung Widget Live CTV
        ctv_frames: list[dict] = []
        try:
            fr_res = api_client.ctv_get_frames(force_refresh=force)
            ctv_frames = [f for f in (fr_res.get("frames") or []) if isinstance(f, dict)]
        except Exception as e_fr:
            errors["frames"] = str(e_fr)

        # 5. Lấy Brand Captions
        ctv_captions: list[dict] = []
        try:
            cp_res = api_client.ctv_get_captions()
            ctv_captions = [c for c in (cp_res.get("captions") or []) if isinstance(c, dict)]
        except Exception as e_cp:
            errors["captions"] = str(e_cp)

        # 6. Lấy thông tin tài khoản CTV (để phát hiện quyền/trường tính năng mới)
        acc_data: dict = {}
        try:
            acc_data = (api_client.get_account_info(force_refresh=force) or {}).get("data") or {}
        except Exception as e_ac:
            errors["account"] = str(e_ac)

        # 7. Thử đồng bộ Kho Khung Dùng Chung nếu admin cung cấp cookie (chỉ ghi khi apply_changes=True)
        shared_frames_synced = False
        shared_frames_count = None
        shared_frames_note = ""
        if apply_changes:
            try:
                shared_payload = api_client.ctv_get_shared_brand_frames(cookie=brand_cookie)
                saved_shared = normalize_and_save_shared_frames(shared_payload, action="sync")
                shared_frames_synced = True
                shared_frames_count = len(saved_shared)
            except Exception as e_sh:
                if brand_cookie and brand_cookie.strip():
                    errors["shared_frames"] = str(e_sh)
                else:
                    shared_frames_note = "Kho khung dùng chung cần Cookie web chính nếu muốn kéo tự động (có thể dán Cookie/JSON ở mục Kho Khung Mẫu)."

        # ── Phát hiện "Cái Mới" so với baseline & lần quét trước ────────────
        known_codes = _known_package_codes()
        known_services = _get_known_services()
        std_lut_ids = {it["id"] for it in getattr(api_client, "STANDARD_SAMPLE_LUTS_VN", [])}
        std_lut_cats = set(getattr(api_client, "_LUT_CATEGORY_LABELS", {}).keys())

        prev_pkg_meta = prev_snap.get("packages_meta") if isinstance(prev_snap.get("packages_meta"), dict) else {}
        prev_lut_ids = set(prev_snap.get("lut_ids") or std_lut_ids)
        prev_lut_cats = set(prev_snap.get("lut_categories") or std_lut_cats)
        prev_sym_cats = set(prev_snap.get("symbol_categories") or [])
        prev_frame_ids = set(prev_snap.get("frame_ids") or [])
        prev_caption_ids = set(prev_snap.get("caption_ids") or [])
        prev_acc_keys = set(prev_snap.get("account_keys") or [])

        new_packages: list[dict] = []
        unseen_new_package_codes: list[str] = []
        new_services: list[str] = []
        updated_packages: list[dict] = []
        cur_pkg_meta: dict[str, dict] = {}

        for p in upstream_packages:
            code = str(p.get("code") or "").strip().upper()
            if not code:
                continue
            svc = str(p.get("service") or "").strip().lower()
            meta = {
                "code": code,
                "name": str(p.get("name") or code).strip(),
                "service": svc,
                "durationDays": p.get("durationDays"),
                "priceCoin": p.get("priceCoin"),
                "wholesaleCoin": p.get("wholesaleCoin"),
                "description": str(p.get("description") or "").strip(),
            }
            cur_pkg_meta[code] = meta
            if svc and svc not in known_services and svc not in new_services:
                new_services.append(svc)
            if code not in known_codes:
                new_packages.append(meta)
                if code not in prev_pkg_meta:
                    unseen_new_package_codes.append(code)
            elif code in prev_pkg_meta:
                old_m = prev_pkg_meta[code]
                diffs = []
                for fld, lbl in (("durationDays", "Thời hạn"), ("priceCoin", "Giá Coin"), ("wholesaleCoin", "Giá Sỉ")):
                    if old_m.get(fld) != meta.get(fld):
                        diffs.append(f"{lbl}: {old_m.get(fld)} → {meta.get(fld)}")
                if diffs:
                    updated_packages.append({**meta, "changes": diffs})

        cur_lut_ids: set[str] = set()
        cur_lut_cats: set[str] = set(std_lut_cats)
        new_luts: list[dict] = []
        new_lut_categories: list[str] = []
        for lt in sample_luts + custom_luts:
            lid = str(lt.get("id") or "").strip()
            if not lid:
                continue
            cur_lut_ids.add(lid)
            cat = str(lt.get("category") or "").strip().lower()
            if cat:
                cur_lut_cats.add(cat)
            if cat and cat not in std_lut_cats and cat not in prev_lut_cats and cat not in new_lut_categories:
                new_lut_categories.append(cat)
            if lid not in std_lut_ids and lid not in prev_lut_ids:
                new_luts.append({
                    "id": lid,
                    "name": lt.get("name") or lid,
                    "category": cat,
                    "categoryLabel": lt.get("categoryLabel") or cat,
                })
            elif prev_snap.get("lut_ids") and lid not in prev_lut_ids:
                new_luts.append({
                    "id": lid,
                    "name": lt.get("name") or lid,
                    "category": cat,
                    "categoryLabel": lt.get("categoryLabel") or cat,
                })

        cur_sym_cats = {str(c.get("id") or "").strip() for c in symbol_categories if c.get("id")}
        new_symbol_categories = [
            {"id": c.get("id"), "name": c.get("name") or c.get("id"), "count": c.get("count", 0)}
            for c in symbol_categories
            if prev_sym_cats and str(c.get("id") or "").strip() not in prev_sym_cats
        ]
        prev_sym_total = int(prev_snap.get("symbol_total") or 0)
        symbol_delta = (symbol_total - prev_sym_total) if prev_sym_total > 0 else 0

        cur_frame_ids = {str(f.get("id") or f.get("_id") or f.get("url") or "").strip() for f in ctv_frames if f.get("id") or f.get("_id") or f.get("url")}
        new_frames = [
            {"id": f.get("id") or f.get("_id"), "name": f.get("name") or "Khung CTV"}
            for f in ctv_frames
            if prev_frame_ids and str(f.get("id") or f.get("_id") or f.get("url") or "").strip() not in prev_frame_ids
        ]

        cur_caption_ids = {str(c.get("id") or c.get("_id") or c.get("text") or "").strip() for c in ctv_captions if c.get("id") or c.get("_id") or c.get("text")}
        new_captions = [
            {"id": c.get("id") or c.get("_id"), "text": c.get("text") or ""}
            for c in ctv_captions
            if prev_caption_ids and str(c.get("id") or c.get("_id") or c.get("text") or "").strip() not in prev_caption_ids
        ]

        cur_acc_keys = {str(k) for k in acc_data.keys()} if isinstance(acc_data, dict) else set()
        new_account_fields = sorted(cur_acc_keys - prev_acc_keys) if prev_acc_keys else []

        whats_new = {
            "new_packages": new_packages,
            "new_services": new_services,
            "updated_packages": updated_packages,
            "new_luts": new_luts,
            "new_lut_categories": new_lut_categories,
            "new_symbol_categories": new_symbol_categories,
            "symbol_delta": symbol_delta,
            "new_frames": new_frames,
            "new_captions": new_captions,
            "new_account_fields": new_account_fields,
        }
        has_unreviewed = any([
            unseen_new_package_codes,
            new_services,
            updated_packages,
            new_luts,
            new_lut_categories,
            new_symbol_categories,
            symbol_delta > 0,
            new_frames,
            new_captions,
            new_account_fields,
        ])
        has_new = has_unreviewed or bool(new_packages)

        counts = {
            "packages": len(upstream_packages),
            "orders_synced": synced_uids_count,
            "sample_luts": len(sample_luts),
            "custom_filters": len(custom_luts),
            "symbols": symbol_total,
            "symbol_categories": len(symbol_categories),
            "ctv_frames": len(ctv_frames),
            "brand_captions": len(ctv_captions),
            "shared_frames": shared_frames_count,
        }

        import hashlib, json as _json
        fp_obj = {
            "new_packages": sorted(unseen_new_package_codes),
            "new_services": sorted(new_services),
            "updated_packages": sorted((u["code"], tuple(u.get("changes") or [])) for u in updated_packages),
            "new_luts": sorted(x["id"] for x in new_luts),
            "new_lut_categories": sorted(new_lut_categories),
            "new_symbol_categories": sorted(str(c.get("id") or "") for c in new_symbol_categories),
            "new_frames": sorted(str(f.get("id") or "") for f in new_frames),
            "new_captions": sorted(str(c.get("id") or "") for c in new_captions),
            "new_account_fields": sorted(new_account_fields),
        }
        alert_fingerprint = hashlib.sha256(_json.dumps(fp_obj, sort_keys=True).encode("utf-8")).hexdigest()[:16] if has_unreviewed else ""

        prev_approved_fp = str(prev_state.get("approved_fingerprint") or "")
        prev_notified_fp = str(prev_state.get("last_notified_fingerprint") or "")
        notified_at = prev_state.get("notified_at")

        if apply_changes:
            approved_fp = alert_fingerprint
            pending_approval = False
        else:
            approved_fp = prev_approved_fp
            pending_approval = bool(has_unreviewed and alert_fingerprint != prev_approved_fp)

        cur_snap = {
            "packages_meta": cur_pkg_meta,
            "lut_ids": sorted(cur_lut_ids),
            "lut_categories": sorted(cur_lut_cats),
            "symbol_categories": sorted(cur_sym_cats),
            "symbol_total": symbol_total,
            "frame_ids": sorted(cur_frame_ids),
            "caption_ids": sorted(cur_caption_ids),
            "account_keys": sorted(cur_acc_keys),
        }
        approved_snap = cur_snap if (apply_changes or (not prev_snap and not has_unreviewed)) else prev_snap

        report = {
            "ok": True,
            "synced_at": datetime.now().isoformat(),
            "has_new": has_new,
            "pending_approval": pending_approval,
            "applied": bool(apply_changes),
            "alert_fingerprint": alert_fingerprint,
            "approved_fingerprint": approved_fp,
            "last_notified_fingerprint": prev_notified_fp,
            "notified_at": notified_at,
            "whats_new": whats_new,
            "counts": counts,
            "shared_frames_synced": shared_frames_synced,
            "shared_frames_note": shared_frames_note,
            "errors": errors,
            "snapshot": cur_snap,
            "approved_snapshot": approved_snap,
        }

        if has_unreviewed and notify_admin and alert_fingerprint and alert_fingerprint != prev_notified_fp:
            if notify_admins_upstream_telegram(report):
                report["last_notified_fingerprint"] = alert_fingerprint
                report["notified_at"] = datetime.now().isoformat()

        _last_feature_sync_report = report
        try:
            db.save_upstream_sync_state(report)
        except Exception as e_st:
            logger.debug(f"Could not persist upstream_sync_state: {e_st}")

        if has_new:
            logger.info(
                "✨ [UPSTREAM SYNC] Phát hiện cập nhật mới từ locket.2707226.xyz: "
                f"gói mới={len(new_packages)}, LUT mới={len(new_luts)}, danh mục symbol mới={len(new_symbol_categories)} "
                f"(pending_approval={pending_approval})"
            )
        return report


def notify_admins_upstream_telegram(report: dict) -> bool:
    """Gửi thông báo ngay cho Admin qua Telegram Bot khi phát hiện tính năng/gói mới từ locket.2707226.xyz."""
    try:
        sys_cfg = db.get_system_settings()
        if not sys_cfg.get("system_notifications_enabled", True):
            return False
        if not sys_cfg.get("upstream_telegram_alerts_enabled", False):
            return False
    except Exception:
        return False
    bot_token = str(getattr(config, "BOT_TOKEN", "") or "").strip()
    admin_ids = list(getattr(config, "ADMIN_IDS", []) or [])
    if not bot_token or not admin_ids:
        return False

    wn = report.get("whats_new") or {}
    lines = [
        "🔔 <b>PHÁT HIỆN CẬP NHẬT MỚI TỪ LOCKET.2707226.XYZ!</b>",
        "⏳ <i>Hệ thống đã giữ thay đổi ở trạng thái chờ bạn xác nhận trước khi áp dụng ra web.</i>\n",
    ]
    if wn.get("new_services"):
        lines.append("🆕 <b>Dịch vụ mới:</b> " + ", ".join(f"<code>{s}</code>" for s in wn["new_services"][:8]))
    if wn.get("new_packages"):
        pkg_txt = ", ".join(f"<code>{p.get('code')}</code> ({p.get('name')})" for p in wn["new_packages"][:6])
        lines.append(f"📦 <b>Gói cước mới ({len(wn['new_packages'])}):</b> {pkg_txt}")
    if wn.get("updated_packages"):
        upd_txt = "; ".join(f"<code>{u.get('code')}</code>: {', '.join(u.get('changes') or [])}" for u in wn["updated_packages"][:5])
        lines.append(f"🔄 <b>Thay đổi gói hiện có:</b> {upd_txt}")
    if wn.get("new_luts"):
        lines.append(f"🎨 <b>+{len(wn['new_luts'])} bộ lọc màu LUT mới:</b> " + ", ".join(str(x.get("name") or x.get("id")) for x in wn["new_luts"][:6]))
    if wn.get("new_lut_categories"):
        lines.append("🏷️ <b>Danh mục LUT mới:</b> " + ", ".join(str(c) for c in wn["new_lut_categories"][:6]))
    if wn.get("new_symbol_categories"):
        lines.append("✨ <b>Nhóm SF Symbols mới:</b> " + ", ".join(str(c.get("name") or c.get("id")) for c in wn["new_symbol_categories"][:6]))
    elif int(wn.get("symbol_delta") or 0) > 0:
        lines.append(f"✨ <b>+{wn['symbol_delta']} biểu tượng SF Symbols mới</b>")
    if wn.get("new_frames"):
        lines.append(f"🖼️ <b>+{len(wn['new_frames'])} khung widget CTV mới</b>")
    if wn.get("new_captions"):
        lines.append(f"💬 <b>+{len(wn['new_captions'])} Brand Captions mới</b>")
    if wn.get("new_account_fields"):
        lines.append("ℹ️ <b>Thuộc tính tài khoản CTV mới:</b> " + ", ".join(f"<code>{k}</code>" for k in wn["new_account_fields"][:6]))

    lines.append("\n👉 Bấm <b>Duyệt &amp; Đồng Bộ Lên Web</b> bên dưới hoặc mở Web Admin để kiểm tra chi tiết.")
    web_url = str(getattr(config, "WEBSITE_URL", "https://alopremium.shop") or "https://alopremium.shop").rstrip("/")
    reply_markup = {
        "inline_keyboard": [
            [{"text": "✅ Duyệt & Đồng Bộ Lên Web", "callback_data": "admin:approve_upstream_sync"}],
            [
                {"text": "🌐 Mở Web Admin", "url": f"{web_url}/admin"},
                {"text": "🔕 Đã xem", "callback_data": "admin:dismiss_upstream_alert"},
            ],
        ]
    }
    sent_any = False
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    try:
        with httpx.Client(timeout=8.0) as client:
            for aid in admin_ids:
                try:
                    r = client.post(url, json={
                        "chat_id": aid,
                        "text": "\n".join(lines),
                        "parse_mode": "HTML",
                        "reply_markup": reply_markup,
                    })
                    if r.status_code == 200:
                        sent_any = True
                except Exception:
                    pass
    except Exception as e_tg:
        logger.warning(f"Failed sending upstream alert to Telegram Admin: {e_tg}")
    return sent_any


def approve_and_apply_upstream_sync(brand_cookie: str = "") -> dict:
    """Admin xác nhận duyệt & đồng bộ toàn bộ tính năng/gói mới phát hiện lên website."""
    return sync_all_upstream_features(
        force=True,
        brand_cookie=brand_cookie,
        include_orders=True,
        apply_changes=True,
        notify_admin=False,
    )


def dismiss_upstream_alert() -> dict:
    """Đánh dấu đã xem thông báo cái mới từ web chủ mà chưa áp dụng thay đổi bảng giá/gói."""
    global _last_feature_sync_report
    with _feature_sync_lock:
        rep = dict(get_last_upstream_sync_report())
        fp = str(rep.get("alert_fingerprint") or "")
        if fp:
            rep["approved_fingerprint"] = fp
        if isinstance(rep.get("snapshot"), dict):
            rep["approved_snapshot"] = rep["snapshot"]
        rep["pending_approval"] = False
        rep["dismissed_at"] = datetime.now().isoformat()
        _last_feature_sync_report = rep
        try:
            db.save_upstream_sync_state(rep)
        except Exception:
            pass
        return rep


def get_last_upstream_sync_report() -> dict:
    if isinstance(_last_feature_sync_report, dict) and _last_feature_sync_report:
        return _last_feature_sync_report
    saved = db.get_upstream_sync_state()
    if isinstance(saved, dict) and saved:
        return saved
    return {
        "ok": True,
        "synced_at": None,
        "has_new": False,
        "whats_new": {
            "new_packages": [],
            "new_services": [],
            "updated_packages": [],
            "new_luts": [],
            "new_lut_categories": [],
            "new_symbol_categories": [],
            "symbol_delta": 0,
            "new_frames": [],
            "new_captions": [],
            "new_account_fields": [],
        },
        "counts": {},
        "errors": {},
    }


def import_upstream_package(
    code: str,
    price_vnd: int,
    target_product: str = "",
    plan_key: str = "",
    label: str = "",
) -> dict:
    """Nhập một gói cước mới phát hiện từ locket.2707226.xyz vào config.PRODUCTS / FILTER_TOPUP_PACKS để bán trên web."""
    import api_client
    code_clean = str(code or "").strip().upper()
    if not code_clean:
        raise ValueError("Thiếu mã gói (packageCode) cần nhập.")
    price_int = int(price_vnd)
    if price_int < 0:
        raise ValueError("Giá bán VNĐ không hợp lệ.")

    pkg_res = api_client.get_packages("all", include_filter=True)
    items = [p for p in (pkg_res.get("data") or []) if isinstance(p, dict)]
    matched = next((p for p in items if str(p.get("code") or "").strip().upper() == code_clean), None)
    if not matched:
        raise ValueError(f"Không tìm thấy mã gói {code_clean} trên máy chủ locket.2707226.xyz.")

    svc = str(matched.get("service") or "").strip().lower()
    if not target_product:
        if "filter" in svc or code_clean.startswith("FILTER"):
            target_product = "filter_topup"
        elif "spotify" in svc or code_clean.startswith("SP"):
            target_product = "spotify"
        elif "combo" in svc:
            target_product = "locket_spotify"
        else:
            target_product = "locket"

    if target_product != "filter_topup" and target_product not in config.PRODUCTS:
        raise ValueError(f"Nhóm sản phẩm '{target_product}' chưa hỗ trợ tự nhập.")

    if not plan_key:
        plan_key = re.sub(r"[^a-z0-9_]+", "_", code_clean.lower()).strip("_") or code_clean.lower()
    else:
        plan_key = re.sub(r"[^a-z0-9_]+", "_", plan_key.strip().lower()).strip("_")

    days = int(matched.get("durationDays") or 0)
    final_label = (label or matched.get("name") or code_clean).strip()
    entry = {
        "packageCode": code_clean,
        "target_product": target_product,
        "plan_key": plan_key,
        "label": final_label,
        "price": price_int,
        "durationDays": days,
        "priceCoin": matched.get("priceCoin", 0),
        "service": svc,
    }
    saved = db.upsert_imported_package(code_clean, entry)
    sync_all_upstream_features(force=False, include_orders=False)
    return saved


def _coin_parse_ts_ms(ts_val) -> int:
    if not ts_val:
        return 0
    s = str(ts_val).strip()
    if not s:
        return 0
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone(timedelta(hours=7)))
        return int(dt.timestamp() * 1000)
    except Exception:
        return 0


def _coin_round(val) -> float | int:
    try:
        num = round(float(val or 0), 2)
    except (TypeError, ValueError):
        return 0
    return int(num) if num == int(num) else num


def build_ctv_coin_history(force_refresh: bool = False, limit: int = 500) -> dict:
    """
    Tổng hợp lịch sử biến động Coin trên Web Chính (locket.2707226.xyz):
    - Sổ cái coin_history.json (trừ khi kích hoạt, hoàn <=60p, tặng 0đ, đối soát số dư web chính)
    - Đơn hàng lịch sử đã kích hoạt từ orders.json (nếu chưa có trong sổ cái)
    - Danh sách UID thực tế trên /api/uid/list (kích hoạt trực tiếp trên web chính)
    Loại bỏ trùng lặp sạch sẽ và tính tổng Coin trừ/hoàn theo giờ Việt Nam (UTC+7).
    """
    account: dict = {}
    uid_items: list = []
    pkg_map: dict = {}
    upstream_error = ""

    try:
        account = api.get_account_info(force_refresh=bool(force_refresh)) or {}
    except Exception as e_acc:
        upstream_error = str(e_acc)
        logger.warning("build_ctv_coin_history get_account_info skipped: %s", e_acc)

    try:
        uid_items = api.get_activated_uids(force_refresh=bool(force_refresh)) or []
    except Exception as e_uids:
        if not upstream_error:
            upstream_error = str(e_uids)
        logger.warning("build_ctv_coin_history get_activated_uids skipped: %s", e_uids)

    try:
        pkg_map = api.get_package_map(force_refresh=bool(force_refresh)) or {}
    except Exception:
        pkg_map = {}

    cur_balance = None
    if isinstance(account, dict) and account:
        raw_bal = account.get("balanceCoin") if account.get("balanceCoin") is not None else account.get("coinBalance")
        if raw_bal is not None:
            cur_balance = _coin_round(raw_bal)
    total_deposited_vnd = account.get("totalDepositedVnd") if isinstance(account, dict) else None

    ledger = db.get_coin_history()
    ledger_events = [dict(ev) for ev in (ledger.get("events") or []) if isinstance(ev, dict)]
    prev_snapshot_at = str(ledger.get("last_snapshot_at") or "").strip()
    prev_snapshot_ms = _coin_parse_ts_ms(prev_snapshot_at)
    prev_sigs = set(str(s) for s in (ledger.get("reconciled_uid_sigs") or []) if s)

    seen_order_ids: set[str] = set()
    unified_rows: list[dict] = []

    def _normalize_row(raw: dict) -> dict:
        act = str(raw.get("action") or "deduct").strip().lower()
        delta = _coin_round(raw.get("coin_delta") or 0)
        ts_str = str(raw.get("created_at") or "").strip()
        ts_ms = _coin_parse_ts_ms(ts_str)
        return {
            "id": str(raw.get("id") or "").strip(),
            "action": act,
            "coin_delta": delta,
            "coin_amount": _coin_round(abs(delta)),
            "service": str(raw.get("service") or "locket").strip().lower(),
            "package_code": str(raw.get("package_code") or "").strip().upper(),
            "package_name": str(raw.get("package_name") or "").strip(),
            "uid": str(raw.get("uid") or "").strip(),
            "username": str(raw.get("username") or "").strip(),
            "display_name": str(raw.get("display_name") or "").strip(),
            "avatar_url": str(raw.get("avatar_url") or "").strip(),
            "order_id": str(raw.get("order_id") or "").strip(),
            "source": str(raw.get("source") or "system").strip(),
            "note": str(raw.get("note") or "").strip(),
            "created_at": ts_str,
            "expires_at": str(raw.get("expires_at") or "").strip(),
            "upstream_status": str(raw.get("upstream_status") or "").strip(),
            "extra_apps": list(raw.get("extra_apps") or []),
            "ts_ms": ts_ms,
        }

    # 1. Nạp sự kiện từ sổ cái persistent
    for ev in ledger_events:
        row = _normalize_row(ev)
        if row["order_id"]:
            seen_order_ids.add(row["order_id"])
        unified_rows.append(row)

    # 2. Bổ sung đơn hàng Shop đã hoàn thành trước khi có coin_history.json (trừ đơn ctv_sync)
    all_orders = db.get_orders()
    for oid, ord_obj in (all_orders or {}).items():
        if not isinstance(ord_obj, dict):
            continue
        if ord_obj.get("status") != "done":
            continue
        oid_str = str(oid or ord_obj.get("order_id") or "").strip()
        if not oid_str or oid_str in seen_order_ids:
            continue
        if oid_str.startswith("CTV_") or str(ord_obj.get("source") or "").strip() == "upstream_sync":
            continue

        prod = str(ord_obj.get("product") or "").strip().lower()
        if prod in ("apps_upgrade", "filter_topup", "caption_pack", "studio_caption"):
            continue

        raw_coin = ord_obj.get("ctv_cost_coin")
        plan_k = str(ord_obj.get("plan") or "").strip().lower()
        pv = config.PRODUCTS.get(prod, {}) if isinstance(config.PRODUCTS, dict) else {}
        plnv = (pv.get("plans") or {}).get(plan_k, {}) if isinstance(pv, dict) else {}
        pkg_code = str(ord_obj.get("upstream_package_code") or plnv.get("packageCode") or "").strip().upper()

        if raw_coin is None and plan_k == "test":
            raw_coin = 0
        if raw_coin is None and pkg_code and pkg_code in pkg_map:
            raw_coin = pkg_map[pkg_code].get("priceCoin")
        if raw_coin is None and prod in ("locket", "spotify", "combo", "locket_spotify"):
            if prod in ("combo", "locket_spotify") and isinstance(plnv.get("packages"), dict):
                combo_sum = 0.0
                found_any = False
                for sub_k, sub_code in plnv["packages"].items():
                    sub_meta = pkg_map.get(str(sub_code or "").strip().upper())
                    if sub_meta and sub_meta.get("priceCoin") is not None:
                        combo_sum += float(sub_meta["priceCoin"])
                        found_any = True
                    else:
                        _, sub_fallback = _resolve_synced_plan_pricing(sub_k, plan_k, None)
                        if sub_fallback is not None:
                            combo_sum += float(sub_fallback)
                            found_any = True
                if found_any:
                    raw_coin = combo_sum
            else:
                _, fallback_coin = _resolve_synced_plan_pricing(prod, plan_k, None)
                if fallback_coin is not None:
                    raw_coin = fallback_coin

        if raw_coin is None:
            continue
        coin_num = _coin_round(raw_coin)
        ts_str = str(ord_obj.get("done_at") or ord_obj.get("updated_at") or ord_obj.get("created_at") or "").strip()
        uid_val = str(ord_obj.get("upstream_uid") or ord_obj.get("locket_uid") or ord_obj.get("spotify_uid") or "").strip()
        target_user = str(
            ord_obj.get("locket_username")
            or ord_obj.get("account_target")
            or ord_obj.get("uid")
            or ord_obj.get("username")
            or ""
        ).strip().lstrip("@")
        seen_order_ids.add(oid_str)
        unified_rows.append(_normalize_row({
            "id": f"order_hist:{oid_str}",
            "action": "deduct" if coin_num > 0 else "free",
            "coin_delta": -coin_num if coin_num > 0 else 0,
            "service": "combo" if prod in ("combo", "locket_spotify") else prod,
            "package_code": pkg_code or str(plan_k).upper(),
            "package_name": str(ord_obj.get("plan_label") or plnv.get("label") or "").strip(),
            "uid": uid_val,
            "username": target_user,
            "display_name": str(ord_obj.get("display_name") or "").strip(),
            "order_id": oid_str,
            "source": "shop_order",
            "note": f"Đơn Shop {oid_str} ({ord_obj.get('source') or 'Web/Bot'})",
            "created_at": ts_str,
            "expires_at": str(ord_obj.get("expires_at") or "").strip(),
            "extra_apps": list(ord_obj.get("apps_addon_apps") or []),
        }))

    # Tạo chỉ mục nhanh các giao dịch deduct/free hiện có để không trùng với /api/uid/list
    existing_deduct_rows = [
        r for r in unified_rows
        if r.get("action") in ("deduct", "free") and r.get("source") != "upstream_uid"
    ]

    # 3. Hợp nhất danh sách UID trực tiếp từ web chính (/api/uid/list)
    seen_uid_sigs: list[str] = []
    unlogged_upstream_coin = 0.0

    for item in uid_items:
        if not isinstance(item, dict):
            continue
        uid_str = str(item.get("uidString") or item.get("uid") or item.get("id") or "").strip()
        uname = str(item.get("username") or "").strip()
        dname = str(item.get("displayName") or "").strip()
        avatar = str(item.get("avatarUrl") or "").strip()
        svc = str(item.get("service") or "locket").strip().lower()
        status_str = str(item.get("status") or "").strip().upper()
        pkg = item.get("package") if isinstance(item.get("package"), dict) else {}
        pkg_code = str(pkg.get("code") or "").strip().upper()
        pkg_name = str(pkg.get("name") or "").strip()
        pkg_id = str(pkg.get("id") or "").strip()
        dur_days = pkg.get("durationDays")
        raw_created = str(item.get("createdAt") or "").strip()
        raw_expires = str(item.get("expiresAt") or "").strip()

        raw_coin = pkg.get("priceCoin")
        if raw_coin is None and pkg_code and pkg_code in pkg_map:
            raw_coin = pkg_map[pkg_code].get("priceCoin")
        if raw_coin is None and pkg_id and pkg_id in pkg_map:
            raw_coin = pkg_map[pkg_id].get("priceCoin")
        if raw_coin is None and (pkg_code or pkg_name):
            inferred_pk = _infer_plan_key_from_pkg(pkg_code, pkg_name)
            _, fallback_c = _resolve_synced_plan_pricing(svc, inferred_pk, pkg)
            raw_coin = fallback_c

        unknown_pkg_note = ""
        if raw_coin is None:
            coin_num = 0
            unknown_pkg_note = "Gói chưa gắn priceCoin trên Web Chính"
        else:
            coin_num = _coin_round(raw_coin)

        done_iso = _resolve_synced_done_at(raw_created, raw_expires, dur_days)
        done_ms = _coin_parse_ts_ms(done_iso)
        sig = f"{uid_str}|{pkg_code or 'NONE'}|{raw_expires or raw_created or done_iso}"
        seen_uid_sigs.append(sig)

        matched_row = None
        for r in existing_deduct_rows:
            same_uid = bool(uid_str and r.get("uid") and r["uid"] == uid_str)
            same_user = bool(uname and r.get("username") and r["username"].lower() == uname.lower())
            if not (same_uid or same_user):
                continue
            if r.get("service") not in (svc, "combo"):
                continue
            ts_diff = abs((r.get("ts_ms") or 0) - done_ms)
            if ts_diff > 7_200_000:
                continue
            if r.get("service") == "combo" or abs((r.get("coin_amount") or 0) - coin_num) <= 0.01:
                matched_row = r
                break

        if matched_row is not None:
            if avatar and not matched_row.get("avatar_url"):
                matched_row["avatar_url"] = avatar
            if dname and not matched_row.get("display_name"):
                matched_row["display_name"] = dname
            if raw_expires and not matched_row.get("expires_at"):
                matched_row["expires_at"] = raw_expires
            if status_str and not matched_row.get("upstream_status"):
                matched_row["upstream_status"] = status_str
            continue

        # Phát hiện UID mới xuất hiện trên web chính kể từ snapshot trước (chưa có trong sổ cái)
        if prev_snapshot_ms > 0 and sig not in prev_sigs and done_ms > prev_snapshot_ms and coin_num > 0:
            unlogged_upstream_coin += float(coin_num)

        note_text = unknown_pkg_note or f"Kích hoạt trực tiếp trên Web Chính ({pkg_name or pkg_code or svc.upper()})"
        unified_rows.append(_normalize_row({
            "id": f"upstream:{sig}",
            "action": "deduct" if coin_num > 0 else "free",
            "coin_delta": -coin_num if coin_num > 0 else 0,
            "service": svc,
            "package_code": pkg_code or "WEB_CHU",
            "package_name": pkg_name or pkg_code or "Gói Web Chính",
            "uid": uid_str,
            "username": uname,
            "display_name": dname,
            "avatar_url": avatar,
            "order_id": "",
            "source": "upstream_uid",
            "note": note_text,
            "created_at": done_iso,
            "expires_at": raw_expires,
            "upstream_status": status_str,
        }))

    # 4. Đối soát số dư Coin hiện tại trên Web Chính (phát hiện nạp coin / trừ trực tiếp không qua UID list)
    if cur_balance is not None:
        try:
            existing_ids = {r["id"] for r in unified_rows if r.get("id")}
            reconciled_state = db.reconcile_coin_balance_snapshot(
                current_balance=cur_balance,
                total_deposited_vnd=total_deposited_vnd,
                unlogged_upstream_coin=unlogged_upstream_coin,
                seen_uid_sigs=seen_uid_sigs,
            )
            for ev in (reconciled_state.get("events") or []):
                if isinstance(ev, dict) and ev.get("id") and ev["id"] not in existing_ids:
                    unified_rows.append(_normalize_row(ev))
                    existing_ids.add(ev["id"])
        except Exception as e_rec:
            logger.warning("build_ctv_coin_history reconcile skipped: %s", e_rec)

    unified_rows.sort(key=lambda r: (r.get("ts_ms") or 0, str(r.get("created_at") or "")), reverse=True)

    # 5. Tính thống kê theo giờ Việt Nam (UTC+7)
    vn_tz = timezone(timedelta(hours=7))
    now_vn = datetime.now(vn_tz)
    today_start_ms = int(now_vn.replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)
    month_start_ms = int(now_vn.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)

    total_deducted = 0.0
    total_refunded = 0.0
    total_topup = 0.0
    today_deducted = 0.0
    today_refunded = 0.0
    today_tx_count = 0
    month_deducted = 0.0
    month_refunded = 0.0
    month_tx_count = 0
    free_count = 0

    for r in unified_rows:
        act = r.get("action")
        delta = float(r.get("coin_delta") or 0)
        amt = abs(delta)
        ts_ms = r.get("ts_ms") or 0

        if act in ("deduct", "web_direct_deduct"):
            total_deducted += amt
            if ts_ms >= today_start_ms:
                today_deducted += amt
                today_tx_count += 1
            if ts_ms >= month_start_ms:
                month_deducted += amt
                month_tx_count += 1
        elif act == "refund":
            total_refunded += amt
            if ts_ms >= today_start_ms:
                today_refunded += amt
                today_tx_count += 1
            if ts_ms >= month_start_ms:
                month_refunded += amt
                month_tx_count += 1
        elif act == "free":
            free_count += 1
            if ts_ms >= today_start_ms:
                today_tx_count += 1
            if ts_ms >= month_start_ms:
                month_tx_count += 1
        elif act in ("topup", "web_direct_credit"):
            total_topup += amt

    max_rows = max(1, min(2000, int(limit or 500)))
    return {
        "ok": True,
        "upstream_error": upstream_error,
        "account": {
            "username": str(account.get("username") or "").strip(),
            "balance_coin": cur_balance,
            "total_deposited_vnd": total_deposited_vnd,
        },
        "summary": {
            "balance_coin": cur_balance,
            "total_deposited_vnd": total_deposited_vnd,
            "total_deducted_coin": _coin_round(total_deducted),
            "total_refunded_coin": _coin_round(total_refunded),
            "total_topup_coin": _coin_round(total_topup),
            "net_spent_coin": _coin_round(max(0.0, total_deducted - total_refunded)),
            "today_deducted_coin": _coin_round(today_deducted),
            "today_refunded_coin": _coin_round(today_refunded),
            "today_tx_count": today_tx_count,
            "month_deducted_coin": _coin_round(month_deducted),
            "month_refunded_coin": _coin_round(month_refunded),
            "month_tx_count": month_tx_count,
            "free_tx_count": free_count,
            "total_items": len(unified_rows),
            "last_synced_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
        },
        "items": unified_rows[:max_rows],
    }
