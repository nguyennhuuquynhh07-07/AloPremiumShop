import asyncio
import json
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import HTTPServer
from unittest.mock import patch

import tests._test_env  # noqa: F401
import api_client as api
import database as db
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

    def test_admin_uid_app_reconcile_routes_remain_removed(self):
        self.assertTrue(hasattr(api, "set_uid_apps"))
        for removed_fn in (
            "reconcile_all_uid_apps",
            "reconcile_single_uid_apps",
            "_sync_uid_apps_for_order",
            "_enforce_uid_apps_blocking",
        ):
            self.assertFalse(hasattr(os_svc, removed_fn), f"{removed_fn} should remain removed")

        with patch.object(ws.WebAppHandler, "_require_permission", return_value=True):
            srv = HTTPServer(("127.0.0.1", 0), ws.WebAppHandler)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                for path in ("/api/admin/uid/apps", "/api/admin/reconcile_uid_apps"):
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}{path}",
                        data=b"{}",
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        urllib.request.urlopen(req, timeout=5)
                    self.assertEqual(ctx.exception.code, 404)
                    ctx.exception.close()
            finally:
                srv.shutdown()
                srv.server_close()

    def test_second_different_package_same_user_skips_coin_and_enables_apps(self):
        db.save_orders({})
        exp_future = (datetime.now(timezone.utc) + timedelta(days=364)).isoformat()
        db.create_order(
            order_id="ALO86",
            user_id=0,
            username="web_Hngoclexinhgai",
            product="locket",
            plan="1y",
            price=42000,
            uid="Hngoclexinhgai",
            display_name="Hngoclexinhgai",
            account_target="Hngoclexinhgai",
            locket_username="Hngoclexinhgai",
            locket_uid="uid_hngoc_01",
            dns_v2_token="tok_hngoc_01",
            dns_link="https://doh.2707226.xyz/combo-profile/tok_hngoc_01",
            package_code="LKG1Y",
            ctv_cost_coin=5,
            expires_at=exp_future,
            status="done",
            done_at=datetime.now(timezone.utc).isoformat(),
        )
        db.create_order(
            order_id="ALO87",
            user_id=0,
            username="web_Hngoclexinhgai",
            product="locket",
            plan="1y",
            price=49000,
            uid="Hngoclexinhgai",
            display_name="Hngoclexinhgai",
            account_target="Hngoclexinhgai",
            locket_username="Hngoclexinhgai",
            standalone_app="meitu",
            standalone_app_name="Meitu VIP",
            apps_addon_apps=["meitu", "wink"],
            package_code="LKG1Y",
            source="web",
            status="pending",
        )

        set_calls = []

        def fake_set_uid_apps(**kwargs):
            set_calls.append(kwargs)
            return {
                "uidString": "uid_hngoc_01",
                "apps": [
                    {"appId": "locket", "enabled": True},
                    {"appId": "meitu", "enabled": True},
                    {"appId": "wink", "enabled": True},
                ],
            }

        with patch.object(api, "resolve_uid", return_value={"ok": True, "data": {"uid": "uid_hngoc_01", "username": "Hngoclexinhgai"}}), \
             patch.object(api, "lookup_dns_v2_for_customer", return_value={
                 "uid": "uid_hngoc_01",
                 "username": "Hngoclexinhgai",
                 "status": "ACTIVE",
                 "expires_at": exp_future,
                 "package": {"code": "LKG1Y"},
                 "dns_v2_token": "tok_hngoc_01",
                 "dns_v2_profile_url": "https://doh.2707226.xyz/combo-profile/tok_hngoc_01",
             }), \
             patch.object(api, "get_uid_apps", return_value={
                 "uidString": "uid_hngoc_01",
                 "apps": [
                     {"appId": "locket", "enabled": True},
                     {"appId": "meitu", "enabled": False},
                     {"appId": "wink", "enabled": True},
                 ],
             }), \
             patch.object(api, "set_uid_apps", side_effect=fake_set_uid_apps), \
             patch.object(api, "create_subscription", side_effect=AssertionError("Must not call create_subscription twice")):
            ok, _msg = asyncio.run(os_svc.execute_order_activation(None, "ALO87"))

        self.assertTrue(ok)
        od87 = db.get_order("ALO87")
        self.assertEqual(od87["status"], "done")
        self.assertEqual(od87["ctv_cost_coin"], 0)
        self.assertTrue(od87.get("reused_existing_profile"))
        self.assertTrue(od87.get("apps_addon_synced"))
        self.assertEqual(od87.get("dns_v2_token"), "tok_hngoc_01")
        self.assertEqual(len(set_calls), 1)
        self.assertEqual(set_calls[0]["apps"], {"meitu": True})

        alert = os_svc._build_admin_success_alert_text(
            order=od87,
            product_key="locket",
            pv={"name": "Locket Gold VIP"},
            plnv={"label": "1 Năm", "packageCode": "LKG1Y"},
            order_id="ALO87",
        )
        self.assertIn("0 Coin", alert)
        self.assertIn("Đã tự động BẬT", alert)

    def test_same_package_renewal_still_calls_create_subscription(self):
        db.save_orders({})
        exp_future = (datetime.now(timezone.utc) + timedelta(days=364)).isoformat()
        db.create_order(
            order_id="ALO90",
            user_id=0,
            username="web_renewuser",
            product="locket",
            plan="1y",
            price=60000,
            uid="renewuser",
            account_target="renewuser",
            locket_username="renewuser",
            locket_uid="uid_renew_01",
            dns_v2_token="tok_renew_01",
            package_code="LKG1Y",
            ctv_cost_coin=5,
            expires_at=exp_future,
            status="done",
            done_at=datetime.now(timezone.utc).isoformat(),
        )
        db.create_order(
            order_id="ALO91",
            user_id=0,
            username="web_renewuser",
            product="locket",
            plan="1y",
            price=60000,
            uid="renewuser",
            account_target="renewuser",
            locket_username="renewuser",
            package_code="LKG1Y",
            status="pending",
        )

        create_calls = []

        def fake_create(**kwargs):
            create_calls.append(kwargs)
            return {
                "ok": True,
                "data": {
                    "uid": {"uidString": "uid_renew_01", "username": "renewuser", "expiresAt": exp_future},
                    "order": {"packageCode": "LKG1Y", "priceCoin": 5},
                    "dnsV2Token": "tok_renew_01",
                    "dnsV2ProfileUrl": "https://doh.2707226.xyz/combo-profile/tok_renew_01",
                },
            }

        with patch.object(api, "resolve_uid", return_value={"ok": True, "data": {"uid": "uid_renew_01", "username": "renewuser"}}), \
             patch.object(api, "lookup_dns_v2_for_customer", return_value={
                 "uid": "uid_renew_01",
                 "username": "renewuser",
                 "status": "ACTIVE",
                 "expires_at": exp_future,
                 "package": {"code": "LKG1Y"},
                 "dns_v2_token": "tok_renew_01",
             }), \
             patch.object(api, "get_uid_apps", return_value={"uidString": "uid_renew_01", "apps": [{"appId": "locket", "enabled": True}, {"appId": "wink", "enabled": True}]}), \
             patch.object(api, "create_subscription", side_effect=fake_create):
            ok, _ = asyncio.run(os_svc.execute_order_activation(None, "ALO91"))

        self.assertTrue(ok)
        self.assertEqual(len(create_calls), 1)
        self.assertEqual(db.get_order("ALO91").get("ctv_cost_coin"), 5)

    def test_trial_then_paid_package_calls_create_subscription(self):
        db.save_orders({})
        exp_trial = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        exp_year = (datetime.now(timezone.utc) + timedelta(days=365)).isoformat()
        db.create_order(
            order_id="ALO92",
            user_id=0,
            username="web_trialuser",
            product="locket",
            plan="test",
            price=5000,
            uid="trialuser",
            account_target="trialuser",
            locket_username="trialuser",
            locket_uid="uid_trial_01",
            dns_v2_token="tok_trial_01",
            package_code="LKGT3D",
            ctv_cost_coin=0,
            expires_at=exp_trial,
            status="done",
            done_at=datetime.now(timezone.utc).isoformat(),
        )
        db.create_order(
            order_id="ALO93",
            user_id=0,
            username="web_trialuser",
            product="locket",
            plan="1y",
            price=49000,
            uid="trialuser",
            account_target="trialuser",
            locket_username="trialuser",
            standalone_app="meitu",
            standalone_app_name="Meitu VIP",
            apps_addon_apps=["meitu", "wink"],
            package_code="LKG1Y",
            status="pending",
        )

        create_calls = []

        def fake_create(**kwargs):
            create_calls.append(kwargs)
            return {
                "ok": True,
                "data": {
                    "uid": {"uidString": "uid_trial_01", "username": "trialuser", "expiresAt": exp_year},
                    "order": {"packageCode": "LKG1Y", "priceCoin": 5},
                    "dnsV2Token": "tok_trial_01",
                    "dnsV2ProfileUrl": "https://doh.2707226.xyz/combo-profile/tok_trial_01",
                },
            }

        with patch.object(api, "resolve_uid", return_value={"ok": True, "data": {"uid": "uid_trial_01", "username": "trialuser"}}), \
             patch.object(api, "lookup_dns_v2_for_customer", return_value={
                 "uid": "uid_trial_01",
                 "username": "trialuser",
                 "status": "ACTIVE",
                 "expires_at": exp_trial,
                 "package": {"code": "LKGT3D"},
                 "dns_v2_token": "tok_trial_01",
             }), \
             patch.object(api, "get_uid_apps", return_value={"uidString": "uid_trial_01", "apps": [{"appId": "meitu", "enabled": True}, {"appId": "wink", "enabled": True}]}), \
             patch.object(api, "create_subscription", side_effect=fake_create):
            ok, _ = asyncio.run(os_svc.execute_order_activation(None, "ALO93"))

        self.assertTrue(ok)
        self.assertEqual(len(create_calls), 1)
        self.assertEqual(db.get_order("ALO93").get("ctv_cost_coin"), 5)

    def test_admin_success_alert_shows_discount_and_wink_free(self):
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
