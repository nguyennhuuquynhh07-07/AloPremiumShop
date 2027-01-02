import gzip
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from http.server import HTTPServer

import tests._test_env as test_env
import config
import web_server as ws


class WebRoutesAndSecurityTests(unittest.TestCase):
    def test_manifests_and_inline_js_syntax(self):
        root = test_env.ROOT_DIR
        manifest = json.loads((root / "site.webmanifest").read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("start_url"), "/")
        ET.parse(str(root / "sitemap.xml"))

        node_bin = shutil.which("node")
        html_targets = ("index.html", "admin.html", "ctv2.html", "huong-dan.html")
        ctv2_txt = (root / "ctv2.html").read_text(encoding="utf-8")
        self.assertNotIn("/assets/vendor/tailwind-v4.css", ctv2_txt)
        self.assertIn("cdn.tailwindcss.com", ctv2_txt)
        for fname in html_targets:
            txt = (root / fname).read_text(encoding="utf-8")
            scripts = re.findall(
                r'<script\b(?![^>]*type=["\']application/ld\+json["\'])(?![^>]*\bsrc=)[^>]*>([\s\S]*?)</script>',
                txt,
                re.I,
            )
            self.assertTrue(scripts, f"Expected inline scripts in {fname}")
            if node_bin:
                for idx, sc in enumerate(scripts):
                    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
                        tf.write(sc)
                        tmp_p = tf.name
                    try:
                        cp = subprocess.run([node_bin, "--check", tmp_p], capture_output=True, text=True)
                        self.assertEqual(cp.returncode, 0, f"{fname} JS block {idx} failed:\n{cp.stderr}")
                    finally:
                        os.unlink(tmp_p)

    def test_all_authenticated_admin_post_routes_enforce_csrf_and_permission(self):
        root = test_env.ROOT_DIR
        for fname in ("web_server.py", "admin_api.py"):
            lines = (root / fname).read_text(encoding="utf-8").splitlines(True)
            cur_method = None
            for idx, ln in enumerate(lines, 1):
                if "def do_POST(" in ln or "def handle_admin_post(" in ln:
                    cur_method = "POST"
                elif "def do_GET(" in ln or "def handle_admin_get(" in ln:
                    cur_method = "GET"
                if cur_method is None:
                    continue
                for m in re.finditer(r'path\s*==\s*"(/api/admin[^"]*)"', ln):
                    ep = m.group(1)
                    if ep == "/api/admin/login":
                        continue
                    chunk = "".join(lines[idx - 1 : idx + 12])
                    self.assertIn("_require_permission", chunk, f"Missing permission check on {fname}:{idx} {ep}")
                    if cur_method == "POST":
                        self.assertIn("require_csrf=True", chunk, f"Missing require_csrf=True on {fname}:{idx} {ep}")

    def test_clean_spa_routes_static_assets_and_sensitive_block(self):
        srv = HTTPServer(("127.0.0.1", 0), ws.WebAppHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as r:
                self.assertEqual(r.status, 200)
                base_body = r.read()
                self.assertIn(b"AloPremium.Shop", base_body)

            for p in ("/combo-vip", "/tinh-nang", "/tinh-nang/", "/tra-cuu", "/cai-dat", "/nhom-zalo", "/goi-free"):
                with urllib.request.urlopen(f"http://127.0.0.1:{port}{p}", timeout=5) as r:
                    self.assertEqual(r.status, 200)
                    self.assertEqual(r.read(), base_body)

            for p, ct in (
                ("/huong-dan", "text/html"),
                ("/ctv2", "text/html"),
                ("/robots.txt", "text/plain"),
                ("/sitemap.xml", "application/xml"),
                ("/site.webmanifest", "application/manifest+json"),
                ("/api/packages", "application/json"),
            ):
                req = urllib.request.Request(f"http://127.0.0.1:{port}{p}", headers={"Accept-Encoding": "gzip"})
                with urllib.request.urlopen(req, timeout=5) as r:
                    self.assertEqual(r.status, 200)
                    self.assertIn(ct, r.headers.get("Content-Type", ""))
                    raw = r.read()
                    if r.headers.get("Content-Encoding") == "gzip":
                        raw = gzip.decompress(raw)
                    self.assertTrue(len(raw) > 50)

            for bad_path in ("/.env", "/config.py", "/data/orders.json"):
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}{bad_path}", timeout=5)
                self.assertEqual(ctx.exception.code, 403)
                ctx.exception.close()

            with self.assertRaises(urllib.error.HTTPError) as ctx404:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/nonexistent-route-xyz", timeout=5)
            self.assertEqual(ctx404.exception.code, 404)
            ctx404.exception.close()
        finally:
            srv.shutdown()
            srv.server_close()

    def test_website_config_zalo_group_section_roundtrip(self):
        import os
        import tempfile
        import database as db
        import admin_security as adm_sec

        with tempfile.TemporaryDirectory() as tmpdir:
            orig_settings = db.DB_SETTINGS
            db.DB_SETTINGS = os.path.join(tmpdir, "settings.json")
            try:
                fake_actor = {"username": "superadmin", "role": adm_sec.ROLE_SUPER_ADMIN}
                with patch.object(ws.WebAppHandler, "_require_permission", return_value=fake_actor):
                    srv = HTTPServer(("127.0.0.1", 0), ws.WebAppHandler)
                    port = srv.server_address[1]
                    t = threading.Thread(target=srv.serve_forever, daemon=True)
                    t.start()
                    try:
                        payload = {
                            "zalo_group_section": {
                                "badge": "ZALO VIP CLUB",
                                "title": "Cộng Đồng AloPremium",
                                "subtitle": "Hỗ trợ riêng 24/7",
                                "group_url": "https://zalo.me/g/customvip99",
                                "qr_url": "/api/showcase_media/custom_zg.png",
                                "join_btn_text": "Vào Nhóm Ngay",
                                "cskh_text": "CSKH: 0999.888.777",
                                "cskh_url": "https://zalo.me/0999888777",
                                "benefits": [
                                    {"icon": "⚡", "title": "Nhanh", "desc": "Hỗ trợ 24/7"},
                                ],
                            }
                        }
                        req = urllib.request.Request(
                            f"http://127.0.0.1:{port}/api/admin/website_config",
                            data=json.dumps(payload).encode("utf-8"),
                            headers={"Content-Type": "application/json"},
                            method="POST",
                        )
                        with urllib.request.urlopen(req, timeout=5) as r:
                            self.assertEqual(r.status, 200)

                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/packages", timeout=5) as rp:
                            raw = rp.read()
                            if rp.headers.get("Content-Encoding") == "gzip":
                                raw = gzip.decompress(raw)
                            pdata = json.loads(raw.decode("utf-8"))
                        self.assertEqual(pdata["zalo_group_url"], "https://zalo.me/g/customvip99")
                        self.assertEqual(pdata["zalo_group_qr"], "/api/showcase_media/custom_zg.png")
                        zg = pdata["website_meta"]["zalo_group_section"]
                        self.assertEqual(zg["badge"], "ZALO VIP CLUB")
                        self.assertEqual(zg["cskh_text"], "CSKH: 0999.888.777")
                        self.assertEqual(len(zg["benefits"]), 1)
                    finally:
                        srv.shutdown()
                        srv.server_close()
            finally:
                db.DB_SETTINGS = orig_settings

    def test_safe_public_error_and_no_hardcoded_vip_token(self):
        self.assertNotIn("jt_8b08db1702f75cc06d1c4516989913a0", config.VIP_DOWNLOAD_URL)
        leaked = ws._safe_public_error(
            "HTTPSConnectionPool(host='locket.2707226.xyz', port=443): Max retries exceeded",
            default_msg="Lỗi kết nối máy chủ",
        )
        self.assertEqual(leaked, "Lỗi kết nối máy chủ")
        biz = ws._safe_public_error("Tài khoản không tồn tại")
        self.assertEqual(biz, "Tài khoản không tồn tại")


if __name__ == "__main__":
    unittest.main(verbosity=2)
