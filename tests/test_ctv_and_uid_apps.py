import json
import threading
import unittest
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import HTTPServer
from unittest.mock import patch

import tests._test_env  # noqa: F401
import api_client as api
import order_service as os_svc
import web_server as ws


class _FakeResp:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.is_error = status_code >= 400
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


class CtvApiAndUidAppsTests(unittest.TestCase):
    def test_create_subscription_forwards_resolved_username(self):
        captured = {}

        def fake_post(url, json=None, headers=None, timeout=20):
            captured["url"] = url
            captured["json"] = json
            return _FakeResp({
                "ok": True,
                "data": {
                    "uid": {"uidString": "uid_abc123", "username": "camsitup", "status": "ACTIVE"},
                    "dnsV2Token": "tok_xyz",
                    "dnsV2ProfileUrl": "https://doh.2707226.xyz/combo-profile/tok_xyz",
                },
            }, 201)

        with patch.object(api, "resolve_uid", return_value={"ok": True, "data": {"uid": "uid_abc123", "username": "camsitup"}}), \
             patch.object(api, "get_package_map", return_value={"LKG6M": {"id": "pkg_6m", "code": "LKG6M"}}), \
             patch.object(api._client, "post", side_effect=fake_post):
            res = api.create_subscription("@Camsitup", "LKG6M", "locket")

        self.assertTrue(res.get("ok"))
        self.assertEqual(captured["json"]["uidString"], "uid_abc123")
        self.assertEqual(captured["json"]["username"], "camsitup")
        self.assertEqual(captured["json"]["packageId"], "pkg_6m")

    def test_uid_apps_scope_all_endpoint_and_client(self):
        get_calls = []
        post_calls = []

        def fake_get(url, params=None, headers=None, timeout=15):
            get_calls.append(params)
            return _FakeResp({"ok": True, "data": {"scope": "all", "apps": [{"appId": "locket", "enabled": True}]}})

        def fake_post(url, json=None, headers=None, timeout=15):
            post_calls.append(json)
            return _FakeResp({"ok": True, "data": {"scope": "all", "apps": [{"appId": "locket", "enabled": True}, {"appId": "spotify", "enabled": False}]}})

        with patch.object(ws.WebAppHandler, "_require_permission", return_value=True), \
             patch.object(api._client, "get", side_effect=fake_get), \
             patch.object(api._client, "post", side_effect=fake_post):
            srv = HTTPServer(("127.0.0.1", 0), ws.WebAppHandler)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/admin/uid/apps?scope=all", timeout=5) as r:
                    dg = json.loads(r.read().decode("utf-8"))
                self.assertEqual(dg.get("scope"), "all")
                self.assertEqual(get_calls[-1], {"scope": "all"})

                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/admin/uid/apps",
                    data=json.dumps({"scope": "all", "appId": "spotify", "enabled": False}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as r2:
                    dp = json.loads(r2.read().decode("utf-8"))
                self.assertEqual(dp.get("scope"), "all")
                self.assertEqual(post_calls[-1], {"scope": "all", "appId": "spotify", "enabled": False})
            finally:
                srv.shutdown()
                srv.server_close()

    def test_entitlement_and_expiry_rules(self):
        now_utc = datetime.now(timezone.utc)
        fut = (now_utc + timedelta(days=30)).isoformat()
        past = (now_utc - timedelta(days=2)).isoformat()

        desired, ent_meitu, matched_ids = os_svc.compute_expected_apps_for_account(
            orders={
                "O1": {
                    "order_id": "O1",
                    "status": "done",
                    "product": "locket_bundle_meitu",
                    "plan": "6m",
                    "uid": "user_m",
                    "standalone_app": "meitu",
                    "apps_addon_apps": ["meitu", "wink"],
                    "done_at": now_utc.isoformat(),
                }
            },
            needles={"user_m"},
            upstream_item=None,
        )
        self.assertEqual(ent_meitu, {"meitu", "wink"})
        self.assertEqual(matched_ids, ["O1"])
        self.assertTrue(desired["meitu"] and desired["wink"] and not desired["locket"])
        self.assertTrue(os_svc._is_upstream_item_expired({"status": "EXPIRED", "expiresAt": fut}, now_utc))
        self.assertTrue(os_svc._is_upstream_item_expired({"status": "ACTIVE", "expiresAt": past}, now_utc))
        self.assertFalse(os_svc._is_upstream_item_expired({"status": "ACTIVE", "expiresAt": fut}, now_utc))

    def test_meitu_6m_keeps_6m_duration_and_admin_alert_shows_discount_and_wink_free(self):
        desired, ent, _ = os_svc.compute_expected_apps_for_account(
            orders={
                "ALO82": {
                    "order_id": "ALO82",
                    "status": "done",
                    "product": "locket",
                    "plan": "6m",
                    "uid": "riine2009",
                    "standalone_app": "meitu",
                    "standalone_app_name": "Meitu VIP",
                    "apps_addon_apps": ["meitu", "wink"],
                    "done_at": datetime.now(timezone.utc).isoformat(),
                }
            },
            needles={"riine2009"},
            upstream_item=None,
        )
        self.assertEqual(ent, {"meitu", "wink"})
        self.assertTrue(desired["meitu"] and desired["wink"])
        self.assertFalse(desired["locket"])

        alert_txt = os_svc._build_admin_success_alert_text(
            order={
                "order_id": "ALO83",
                "product": "locket",
                "plan": "1y",
                "uid": "Niiiiini",
                "display_name": "Niiiiini",
                "source": "web",
                "price": 49000,
                "original_price": 70000,
                "discount_code": "SALE30",
                "standalone_app": "meitu",
                "standalone_app_name": "Meitu VIP",
                "apps_addon_apps": ["meitu", "wink"],
                "apps_addon_synced": True,
                "package_code": "LKG1Y",
                "ctv_cost_coin": 5,
            },
            product_key="locket",
            pv={"name": "Locket Gold VIP"},
            plnv={"label": "1 Năm", "packageCode": "LKG1Y"},
            order_id="ALO83",
        )
        self.assertIn("Meitu VIP + Wink VIP (Tặng 0đ)", alert_txt)
        self.assertIn("Giá gốc: 70.000đ", alert_txt)
        self.assertIn("SALE30", alert_txt)
        self.assertIn("LKG1Y · Wink 0 Coin", alert_txt)

    def test_preserve_manually_enabled_apps_never_auto_turned_off(self):
        set_calls = []

        def fake_get_apps(uid_string="", token="", scope=""):
            return {
                "uidString": uid_string,
                "apps": [
                    {"appId": "locket", "enabled": True},
                    {"appId": "youtube", "enabled": True},
                    {"appId": "wink", "enabled": True},
                    {"appId": "meitu", "enabled": False},
                    {"appId": "spotify", "enabled": False},
                    {"appId": "duolingo", "enabled": False},
                ],
            }

        def fake_set_apps(uid_string="", app_id="", enabled=None, apps=None, token="", scope=""):
            set_calls.append({"uid": uid_string, "app_id": app_id, "enabled": enabled, "apps": apps})
            return {"uidString": uid_string, "apps": []}

        # 1. enable_uid_apps_preserving_existing never sends False for youtube/locket
        with patch.object(os_svc.api, "get_uid_apps", side_effect=fake_get_apps), \
             patch.object(os_svc.api, "set_uid_apps", side_effect=fake_set_apps):
            res = os_svc.enable_uid_apps_preserving_existing("uid_1", {"locket", "meitu", "wink"})
        self.assertTrue(res.get("apps_addon_synced"))
        for c in set_calls:
            if c["apps"]:
                self.assertNotIn("youtube", [k for k, v in c["apps"].items() if v is False])
                self.assertNotIn("locket", [k for k, v in c["apps"].items() if v is False])
            if c["app_id"]:
                self.assertTrue(c["enabled"])

        # 2. reconcile_all_uid_apps on ACTIVE UID never turns OFF manually enabled youtube/locket
        set_calls.clear()
        fut = (datetime.now(timezone.utc) + timedelta(days=90)).isoformat()
        with patch.object(os_svc.api, "get_activated_uids", return_value=[{
                "uidString": "uid_1",
                "username": "khach_tay",
                "status": "ACTIVE",
                "expiresAt": fut,
                "service": "locket",
                "package": {"code": "LKG6M"},
                "dnsV2Token": "tok1",
            }]), \
             patch.object(os_svc.db, "get_orders", return_value={
                 "ALO1": {
                     "order_id": "ALO1",
                     "status": "done",
                     "product": "locket",
                     "plan": "6m",
                     "uid": "khach_tay",
                     "standalone_app": "meitu",
                     "apps_addon_apps": ["meitu", "wink"],
                     "expires_at": fut,
                 }
             }), \
             patch.object(os_svc.db, "update_order", return_value=True), \
             patch.object(os_svc.api, "get_uid_apps", side_effect=fake_get_apps), \
             patch.object(os_svc.api, "set_uid_apps", side_effect=fake_set_apps):
            rep = os_svc.reconcile_all_uid_apps(apply_changes=True, active_only=False)
        self.assertTrue(rep.get("ok"))
        for row in (rep.get("details") or []):
            self.assertEqual(row.get("turned_off") or [], [])
        for c in set_calls:
            if c["apps"]:
                self.assertFalse(any(v is False for v in c["apps"].values()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
