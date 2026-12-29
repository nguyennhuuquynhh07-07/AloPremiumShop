import gzip
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from http.server import HTTPServer

import tests._test_env as test_env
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
