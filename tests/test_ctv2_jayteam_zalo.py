import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import HTTPServer
from pathlib import Path
from unittest.mock import patch

import tests._test_env  # noqa: F401
import database as db
import jayteam_client
import web_server as ws
import zalo_bot


class Ctv2JayteamAndZaloTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_orders = db.DB_ORDERS
        self.orig_ctv2 = db.DB_CTV2
        db.DB_ORDERS = os.path.join(self.tmp.name, "orders.json")
        db.DB_CTV2 = os.path.join(self.tmp.name, "ctv2.json")
        Path(db.DB_ORDERS).write_text("{}", encoding="utf-8")
        Path(db.DB_CTV2).write_text("{}", encoding="utf-8")

    def tearDown(self):
        db.DB_ORDERS = self.orig_orders
        db.DB_CTV2 = self.orig_ctv2
        self.tmp.cleanup()

    def test_ctv2_portal_jayteam_order_and_zalo_webhook(self):
        srv = HTTPServer(("127.0.0.1", 0), ws.WebAppHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            # 1. CTV2 admin CRUD + login + coupon + activate
            with patch.object(ws.WebAppHandler, "_require_permission", return_value=True):
                req_c = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/admin/ctv2/create",
                    data=json.dumps({"name": "CTV Test", "login_code": "CTV2-UNIT1", "balance_vnd": 300000}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_c, timeout=5) as r:
                    self.assertTrue(json.loads(r.read().decode("utf-8"))["ok"])

                req_cp = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/admin/ctv2/coupon/save",
                    data=json.dumps({"code": "C2SALE10", "discount_type": "pct", "discount_value": 10}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_cp, timeout=5) as r:
                    self.assertTrue(json.loads(r.read().decode("utf-8"))["ok"])

            with patch.object(jayteam_client, "is_configured", return_value=True), \
                 patch.object(jayteam_client, "activate_customer", return_value={"ok": True, "dns_link": "https://locket.jayteam.click/tai/mock", "expires_at": "2027-06-28"}):
                req_act = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/ctv2/activate",
                    data=json.dumps({"login_code": "CTV2-UNIT1", "username": "khachdemo1", "duration": "180d", "coupon_code": "C2SALE10"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_act, timeout=5) as r:
                    d_act = json.loads(r.read().decode("utf-8"))
                self.assertTrue(d_act["ok"])
                self.assertEqual(d_act["account"]["orders_count"], 1)

            # 2. Public POST /api/create_jayteam_order
            with patch.object(db, "check_legacy_2707226_active", return_value={"is_legacy": False, "source": "none"}):
                req_jt = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/create_jayteam_order",
                    data=json.dumps({"username": "jtuser1", "duration": "180d", "platform": "ios", "ios_mode": "4in1", "apps": ["locket", "youtube", "spotify", "soundcloud"]}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_jt, timeout=5) as r:
                    d_jt = json.loads(r.read().decode("utf-8"))
                self.assertTrue(d_jt["ok"])
                self.assertEqual(d_jt["product"], "jayteam_ext")
                self.assertEqual(d_jt["price"], 130000)

            # 3. POST /api/zalo_webhook rejects wrong secret (403) and accepts valid secret (200)
            bad_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/zalo_webhook",
                data=json.dumps({"event_name": "message.text.received"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-Bot-Api-Secret-Token": "wrong_secret"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(bad_req, timeout=5)
            self.assertEqual(ctx.exception.code, 403)
            ctx.exception.close()

            with patch.object(zalo_bot, "handle_zalo_event") as mock_handle:
                ok_req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/zalo_webhook",
                    data=json.dumps({"event_name": "message.text.received", "message": {"text": "/1"}}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Bot-Api-Secret-Token": os.environ["ZALO_WEBHOOK_SECRET"]},
                    method="POST",
                )
                with urllib.request.urlopen(ok_req, timeout=5) as r:
                    self.assertEqual(r.status, 200)
                    self.assertTrue(json.loads(r.read().decode("utf-8"))["ok"])
                t_wait = 0.0
                while not mock_handle.called and t_wait < 1.0:
                    import time
                    time.sleep(0.05)
                    t_wait += 0.05
                self.assertTrue(mock_handle.called)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_zalo_route_user_text_commands(self):
        txt1, _, _ = zalo_bot.route_user_text("@AloPremiumShop /1", "Khach", is_group=True)
        self.assertIn("Safari", txt1)
        txt4, _, _ = zalo_bot.route_user_text("/4", "Khach")
        self.assertIn("BẢNG GIÁ", txt4.upper())


if __name__ == "__main__":
    unittest.main(verbosity=2)
