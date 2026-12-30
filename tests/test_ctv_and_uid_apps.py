import json
import threading
import unittest
import urllib.error
import urllib.request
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

    def test_uid_app_toggle_and_reconcile_features_completely_removed(self):
        self.assertFalse(hasattr(api, "set_uid_apps"))
        for removed_fn in (
            "reconcile_all_uid_apps",
            "reconcile_single_uid_apps",
            "enable_uid_apps_preserving_existing",
            "_sync_uid_apps_for_order",
            "_enforce_uid_apps_blocking",
        ):
            self.assertFalse(hasattr(os_svc, removed_fn), f"{removed_fn} should be removed")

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
