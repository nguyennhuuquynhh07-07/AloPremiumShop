"""
cloudflare_purge.py – Tự động xóa cache Cloudflare (Purge Cache) sau khi deploy/cập nhật code.
Đọc CLOUDFLARE_ZONE_ID và CLOUDFLARE_API_TOKEN từ biến môi trường hoặc file .env local.
Tuyệt đối không in giá trị token hoặc zone_id ra log.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request


def _load_local_env_pair(env_path: str | None = None) -> dict[str, str]:
    target = env_path or os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    out: dict[str, str] = {}
    if not os.path.exists(target):
        return out
    try:
        with open(target, "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith("#") or "=" not in s:
                    continue
                k, v = s.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k in ("CLOUDFLARE_ZONE_ID", "CLOUDFLARE_API_TOKEN") and v:
                    out[k] = v
    except OSError:
        pass
    return out


def purge_cloudflare_cache(
    files: list[str] | None = None,
    *,
    purge_everything: bool = True,
    timeout: int = 15,
) -> tuple[bool, str]:
    """Gọi Cloudflare Purge Cache API; trả về (thành_công, thông_báo_an_toàn)."""
    env_vals = _load_local_env_pair()
    zone_id = str(os.getenv("CLOUDFLARE_ZONE_ID") or env_vals.get("CLOUDFLARE_ZONE_ID") or "").strip()
    token = str(os.getenv("CLOUDFLARE_API_TOKEN") or env_vals.get("CLOUDFLARE_API_TOKEN") or "").strip()
    if not zone_id or not token:
        return False, "Missing CLOUDFLARE_ZONE_ID or CLOUDFLARE_API_TOKEN"

    url = f"https://api.cloudflare.com/client/v4/zones/{zone_id}/purge_cache"
    payload = {"files": list(files)} if files else {"purge_everything": bool(purge_everything)}
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "AloPremiumShop-Deploy/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
            data = json.loads(raw) if raw else {}
            if data.get("success") is True:
                return True, f"Cloudflare Purge Cache OK (HTTP {resp.status})"
            errs = data.get("errors") or []
            return False, f"Cloudflare API rejected purge (HTTP {resp.status}): {errs}"
    except urllib.error.HTTPError as e:
        err_msg = ""
        try:
            err_json = json.loads(e.read().decode("utf-8", errors="ignore") or "{}")
            err_msg = str(err_json.get("errors") or "")
        except Exception:
            pass
        return False, f"Cloudflare HTTP {e.code} {err_msg}".strip()
    except Exception as e:
        return False, f"Cloudflare request error: {type(e).__name__}"


if __name__ == "__main__":
    ok, msg = purge_cloudflare_cache()
    print(msg)
    sys.exit(0 if ok else 1)
