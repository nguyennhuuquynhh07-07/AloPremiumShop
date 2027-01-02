import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import HTTPServer
from unittest.mock import patch

import tests._test_env  # noqa: F401
import config
import database as db
import order_service as os_svc
import utils
import web_server as ws


class MomoAndOrdersLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig = {
            "DB_ORDERS": db.DB_ORDERS,
            "DB_TX": db.DB_TX,
            "DB_ORDER_SEQ": db.DB_ORDER_SEQ,
            "DB_CODES": db.DB_CODES,
            "DB_USERS": db.DB_USERS,
        }
        db.DB_ORDERS = os.path.join(self.tmp.name, "orders.json")
        db.DB_TX = os.path.join(self.tmp.name, "used_transactions.json")
        db.DB_ORDER_SEQ = os.path.join(self.tmp.name, "order_seq.json")
        db.DB_CODES = os.path.join(self.tmp.name, "codes.json")
        db.DB_USERS = os.path.join(self.tmp.name, "users.json")
        for p in (db.DB_ORDERS, db.DB_TX, db.DB_CODES, db.DB_USERS):
            with open(p, "w", encoding="utf-8") as f:
                f.write("{}")

    def tearDown(self):
        for k, v in self.orig.items():
            setattr(db, k, v)
        self.tmp.cleanup()

    def test_momo_exact_amount_auto_match_and_promotion(self):
        draft_id = utils.gen_order_id()
        self.assertTrue(draft_id.startswith("TMP"))
        db.create_order(
            order_id=draft_id,
            user_id=0,
            username="web_demo",
            product="locket",
            plan="6m",
            price=40000,
            uid="demo_user",
            display_name="demo_user",
            status="waiting_payment",
        )
        momo_amt = db.allocate_momo_exact_amount(draft_id)
        self.assertTrue(39100 < momo_amt < 39900)
        self.assertNotEqual(momo_amt % 100, 0)

        od = db.get_order(draft_id)
        acct = getattr(config, "ACCOUNT_NO", "8030720258")
        self.assertTrue(os_svc.payment_matches_order(od, acct, "CONG TY CO PHAN DICH VU DI DONG TRUC TUYEN Transfer", momo_amt))
        self.assertFalse(os_svc.payment_matches_order(od, acct, "CONG TY CO PHAN DICH VU DI DONG TRUC TUYEN Transfer", momo_amt - 1))
        self.assertFalse(os_svc.payment_matches_order(od, acct, "MBVCB ALO999 CT tu NGUYEN A", momo_amt))

        act = db.register_order_payment(draft_id, "TX_MOMO_1", momo_amt, on_time=True)
        self.assertEqual(act, "process")
        od_promoted = db.get_order(draft_id)
        self.assertEqual(od_promoted["order_id"], "ALO1")
        self.assertEqual(od_promoted["status"], "paid_review")

    def test_unpaid_draft_never_consumes_alo_sequence_or_coupon(self):
        db.add_code("SAVE50", 50, max_uses=5)
        draft_id = utils.gen_order_id()
        db.create_order(
            order_id=draft_id,
            user_id=0,
            username="web_guest",
            product="locket",
            plan="6m",
            price=20000,
            uid="guest_locket",
            display_name="guest_locket",
            coupon_code="SAVE50",
            status="waiting_payment",
        )
        self.assertFalse(os.path.exists(db.DB_ORDER_SEQ))
        self.assertEqual(db.get_codes()["SAVE50"]["used_count"], 0)

    def test_public_lookup_excludes_pending_waiting_payment(self):
        db.create_order(
            order_id="TMPPENDING9",
            user_id=0,
            username="web_wait",
            product="locket",
            plan="6m",
            price=40000,
            uid="pending_u",
            display_name="pending_u",
            status="waiting_payment",
        )
        db.create_order(
            order_id="ALO2",
            user_id=0,
            username="web_paid",
            product="locket",
            plan="1y",
            price=60000,
            uid="pending_u",
            display_name="pending_u",
            status="done",
            done_at=datetime.now().isoformat(),
        )
        srv = HTTPServer(("127.0.0.1", 0), ws.WebAppHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with patch.object(ws.api, "lookup_dns_v2_for_customer", return_value=None), \
                 patch.object(ws.api, "resolve_uid", return_value={}):
                # Tra cuu bang username: khong lo don cho thanh toan, che ma don va khong tra link tai DNS
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/lookup?q=pending_u", timeout=5) as r:
                    data = json.loads(r.read().decode("utf-8"))
                self.assertTrue(data["ok"])
                self.assertEqual(len(data["orders"]), 1)
                it_u = data["orders"][0]
                self.assertTrue(it_u["requires_order_id_for_dns"])
                self.assertNotEqual(it_u["order_id"], "ALO2")
                self.assertIsNone(it_u["download_url"])
                self.assertIsNone(it_u["direct_safari_url"])
                self.assertEqual(it_u["dns_v2_token"], "")

                # Tra cuu dung Ma don hang: tra day du ma don va link tai DNS
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/lookup?q=ALO2", timeout=5) as r2:
                    data2 = json.loads(r2.read().decode("utf-8"))
                self.assertTrue(data2["ok"])
                self.assertEqual([o["order_id"] for o in data2["orders"]], ["ALO2"])
                self.assertFalse(data2["orders"][0]["requires_order_id_for_dns"])
                self.assertIn("order_id=ALO2", data2["orders"][0]["download_url"])

                # Tai truc tiep bang ?username=... khong kem order_id phai bi chan 403
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/api/download_profile?username=pending_u", timeout=5)
                self.assertEqual(ctx.exception.code, 403)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_force_reject_paid_review_and_recovery_guard(self):
        db.create_order(
            order_id="ALO5",
            user_id=0,
            username="hp",
            product="spotify",
            plan="test",
            price=5000,
            status="paid_review",
            payment_tx_id="TX_ALO5",
        )
        db.create_order(
            order_id="ALO99",
            user_id=0,
            username="tm",
            product="locket",
            plan="1y",
            price=60000,
            status="rejected",
            cancel_reason="Tự động từ chối sau 20 phút chưa thanh toán",
        )
        with open(db.DB_TX, "w", encoding="utf-8") as f:
            json.dump({
                "TX_ALO5": {"order_id": "ALO5", "used_at": "2026-12-18T15:04:00"},
                "TX_ALO99": {"order_id": "ALO99", "used_at": "2026-12-20T10:05:00"},
            }, f)

        with patch.object(ws.WebAppHandler, "_require_permission", return_value=True):
            srv = HTTPServer(("127.0.0.1", 0), ws.WebAppHandler)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                req409 = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/admin/reject_order",
                    data=json.dumps({"order_id": "ALO5", "reason": "test"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req409, timeout=5)
                self.assertEqual(ctx.exception.code, 409)
                ctx.exception.close()

                req200 = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/admin/reject_order",
                    data=json.dumps({"order_id": "ALO5", "reason": "Clean test", "force": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req200, timeout=5) as r:
                    self.assertEqual(r.status, 200)
                self.assertEqual(db.get_order("ALO5")["status"], "rejected")

                db.recover_order_payments()
                self.assertEqual(db.get_order("ALO5")["status"], "rejected")
                self.assertEqual(db.get_order("ALO99")["status"], "paid_review")
            finally:
                srv.shutdown()
                srv.server_close()

    def test_unmatched_wallet_alert_ignores_stale_tx_and_old_orders(self):
        now_utc = datetime.now(timezone.utc)
        now_vn = now_utc.astimezone(timezone(timedelta(hours=7)))
        now_ts = now_utc.timestamp()

        orders = {
            "OLD_DEAD": {
                "order_id": "OLD_DEAD",
                "status": "pending",
                "product": "locket",
                "plan": "6m",
                "price": 40000,
                "uid": "iamkieu",
                "created_at": (now_utc - timedelta(days=5)).isoformat(),
            },
            "REJ_OLD": {
                "order_id": "REJ_OLD",
                "status": "rejected",
                "product": "locket",
                "plan": "6m",
                "price": 40000,
                "uid": "kkhangma",
                "created_at": (now_utc - timedelta(minutes=10)).isoformat(),
            },
            "DUP_DONE_WAIT": {
                "order_id": "DUP_DONE_WAIT",
                "status": "waiting_payment",
                "product": "locket",
                "plan": "6m",
                "price": 40000,
                "uid": "Anhtran",
                "created_at": (now_utc - timedelta(minutes=8)).isoformat(),
            },
            "DUP_DONE_OK": {
                "order_id": "DUP_DONE_OK",
                "status": "done",
                "product": "locket",
                "plan": "6m",
                "price": 40000,
                "uid": "Anhtran",
                "created_at": (now_utc - timedelta(minutes=7)).isoformat(),
            },
            "FRESH_WAIT": {
                "order_id": "FRESH_WAIT",
                "status": "waiting_payment",
                "product": "locket",
                "plan": "6m",
                "price": 40000,
                "uid": "khachmoi",
                "created_at": (now_utc - timedelta(minutes=5)).isoformat(),
            },
        }
        cands = list(orders.values())
        stale_tx = {
            "id": "TX_STALE",
            "amount_in": 40000,
            "transaction_date": (now_vn - timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S"),
            "transaction_content": "CONG TY CO PHAN DICH VU DI DONG TRUC TUYEN Transfer",
        }
        self.assertEqual(os_svc._find_unmatched_wallet_candidates(stale_tx, cands, orders, now_ts), [])

        fresh_tx = {
            "id": "TX_FRESH",
            "amount_in": 40000,
            "transaction_date": (now_vn - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S"),
            "transaction_content": "CONG TY CO PHAN DICH VU DI DONG TRUC TUYEN Transfer",
        }
        self.assertEqual(os_svc._find_unmatched_wallet_candidates(fresh_tx, cands, orders, now_ts), ["FRESH_WAIT"])

    def test_cancel_and_purge_stale_legacy_and_draft_orders(self):
        now_utc = datetime.now(timezone.utc)
        db.create_order(
            order_id="JH972SUY",
            user_id=0,
            username="web_iamkieu",
            product="locket",
            plan="6m",
            price=40000,
            uid="iamkieu",
            status="pending",
            created_at=(now_utc - timedelta(days=5)).isoformat(),
        )
        db.create_order(
            order_id="3VR7QEVQ",
            user_id=0,
            username="web_anhtran",
            product="locket",
            plan="6m",
            price=40000,
            uid="Anhtran",
            status="pending_approval",
            created_at=(now_utc - timedelta(days=10)).isoformat(),
        )
        db.create_order(
            order_id="TMPFRESH1",
            user_id=0,
            username="web_fresh",
            product="locket",
            plan="6m",
            price=40000,
            uid="fresh_u",
            status="waiting_payment",
            created_at=(now_utc - timedelta(minutes=5)).isoformat(),
        )
        db.create_order(
            order_id="ALO10",
            user_id=0,
            username="web_paid",
            product="locket",
            plan="6m",
            price=40000,
            uid="paid_u",
            status="done",
            created_at=(now_utc - timedelta(days=10)).isoformat(),
        )

        os_svc.cancel_expired_pending_orders()
        orders_after = db.get_orders()
        self.assertNotIn("JH972SUY", orders_after)
        self.assertNotIn("3VR7QEVQ", orders_after)
        self.assertIn("TMPFRESH1", orders_after)
        self.assertEqual(orders_after["TMPFRESH1"]["status"], "waiting_payment")
        self.assertIn("ALO10", orders_after)

    def test_auto_purge_expired_discount_codes_preserves_valid_and_limit_reached(self):
        now_vn = utils._now_vn_naive()
        past_day = (now_vn - timedelta(days=2)).strftime("%Y-%m-%d")
        future_day = (now_vn + timedelta(days=10)).strftime("%Y-%m-%d")

        db.add_code("NOEL2026", 60, max_uses=0, expires_at=past_day)
        db.add_code("DENBU", 30, max_uses=1, expires_at="")
        db.use_code("DENBU", "testu")
        db.add_code("TET2027", 20, max_uses=5, expires_at=future_day)

        codes_after = db.get_codes()
        self.assertNotIn("NOEL2026", codes_after)
        self.assertIn("DENBU", codes_after)
        self.assertIn("TET2027", codes_after)
        self.assertFalse(utils.check_and_apply_coupon("NOEL2026", 60000)["ok"])

        ctv2_file = os.path.join(self.tmp.name, "ctv2.json")
        with patch.object(db, "_ctv2_path", return_value=ctv2_file):
            db.save_ctv2_coupon({"code": "CTV_OLD", "discount_value": 10, "expires_at": past_day})
            db.save_ctv2_coupon({"code": "CTV_LIVE", "discount_value": 10, "expires_at": future_day})
            overview = db.get_ctv2_overview()
            coupon_codes = [c["code"] for c in overview["coupons"]]
            self.assertNotIn("CTV_OLD", coupon_codes)
            self.assertIn("CTV_LIVE", coupon_codes)


if __name__ == "__main__":
    unittest.main(verbosity=2)
