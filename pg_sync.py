"""
pg_sync.py – Lớp đồng bộ dữ liệu JSON & media sang PostgreSQL miễn phí (Supabase / Neon / Render Postgres).

Khi biến môi trường DATABASE_URL (hoặc POSTGRES_URL / SUPABASE_DB_URL) được cấu hình:
1. Lúc khởi động (bootstrap_pull_to_dir): kéo toàn bộ bảng .json từ bảng `ap_kv_store`
   và ảnh showcase từ `ap_media_store` về DATA_DIR trước khi ứng dụng đọc dữ liệu.
2. Khi có thay đổi dữ liệu (.json / media): ghi file cục bộ xong sẽ đẩy đồng bộ lên Postgres
   qua worker nền gom lô (coalescing), tự nối lại khi mất kết nối và flush khi tắt app.
3. Khi không có DATABASE_URL: không làm gì (giữ nguyên hành vi file JSON thuần).
"""

from __future__ import annotations

import atexit
import base64
import json
import logging
import os
import tempfile
import threading
import time
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

logger = logging.getLogger("pg_sync")

_ALLOWED_MEDIA_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif")

_sync_cond = threading.Condition()
_dirty_json: dict[str, str] = {}
_dirty_media: dict[str, bytes | None] = {}  # bytes = upsert, None = delete
_last_synced_json: dict[str, str] = {}
_dirty_gen: int = 0
_first_dirty_at: float = 0.0
_flush_requested = False
_in_flight = False
_worker_started = False
_bootstrapped_dirs: set[str] = set()
_connector_override = None  # Dùng cho unit test với mock DB

# Tối ưu Neon / Serverless Postgres: gom batch ghi (debounce) + tự đóng kết nối khi rảnh để DB Auto-Suspend
_DEBOUNCE_SEC = 4.0
_MAX_DEBOUNCE_SEC = 12.0
_IDLE_CLOSE_SEC = 15.0

_state_lock = threading.Lock()
_sync_state = {
    "enabled": False,
    "connected": False,
    "provider": "none",
    "masked_url": "",
    "driver": "",
    "pulled_tables": 0,
    "pulled_media": 0,
    "synced_writes": 0,
    "last_pull_at": None,
    "last_sync_at": None,
    "last_error": "",
}


def get_database_url() -> str:
    """Lấy & chuẩn hóa DATABASE_URL từ môi trường."""
    raw = (
        os.getenv("DATABASE_URL")
        or os.getenv("POSTGRES_URL")
        or os.getenv("SUPABASE_DB_URL")
        or ""
    ).strip()
    if not raw:
        return ""
    if raw.startswith("postgres://"):
        raw = "postgresql://" + raw[len("postgres://"):]
    try:
        parsed = urlparse(raw)
        host = (parsed.hostname or "").lower()
        q = dict(parse_qsl(parsed.query, keep_blank_values=True))
        if host and host not in ("localhost", "127.0.0.1", "::1") and "sslmode" not in q:
            q["sslmode"] = "require"
            raw = urlunparse(parsed._replace(query=urlencode(q)))
    except Exception:
        pass
    return raw


def mask_database_url(url: str) -> str:
    """Che mật khẩu trong DATABASE_URL để hiển thị an toàn trên Admin."""
    s = str(url or "").strip()
    if not s:
        return ""
    try:
        parsed = urlparse(s)
        user = parsed.username or "postgres"
        host = parsed.hostname or "db"
        port = f":{parsed.port}" if parsed.port else ""
        path = parsed.path or ""
        return f"{parsed.scheme}://{user}:***@{host}{port}{path}"
    except Exception:
        return "postgresql://***"


def detect_provider(url: str) -> str:
    s = str(url or "").lower()
    if "supabase" in s:
        return "Supabase PostgreSQL"
    if "neon.tech" in s:
        return "Neon PostgreSQL"
    if "render.com" in s or "dpg-" in s:
        return "Render PostgreSQL"
    return "PostgreSQL Cloud" if s else "none"


def is_enabled() -> bool:
    return bool(get_database_url())


def _connect():
    if _connector_override is not None:
        return _connector_override(), "mock"
    url = get_database_url()
    if not url:
        raise RuntimeError("DATABASE_URL is not configured")
    try:
        import psycopg  # type: ignore

        conn = psycopg.connect(url, connect_timeout=10)
        return conn, "psycopg3"
    except ImportError:
        import psycopg2  # type: ignore

        conn = psycopg2.connect(url, connect_timeout=10)
        return conn, "psycopg2"


def _ensure_schema(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS ap_kv_store (
                file_key TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS ap_media_store (
                file_key TEXT PRIMARY KEY,
                content_b64 TEXT NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
    conn.commit()


def _atomic_write_bytes(target_path: str, raw_bytes: bytes) -> None:
    parent = os.path.dirname(target_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="wb", dir=parent or ".", delete=False) as tf:
        tmp = tf.name
        try:
            tf.write(raw_bytes)
            tf.close()
            os.replace(tmp, target_path)
        finally:
            if not tf.closed:
                tf.close()
            if os.path.exists(tmp):
                os.unlink(tmp)


def _is_safe_json_key(name: str) -> bool:
    fn = os.path.basename(str(name or "").strip())
    return bool(fn) and fn == name and fn.endswith(".json") and ".." not in fn and "/" not in fn and "\\" not in fn


def _is_safe_media_key(name: str) -> bool:
    fn = os.path.basename(str(name or "").strip())
    if not fn or fn != name or ".." in fn or "/" in fn or "\\" in fn:
        return False
    return os.path.splitext(fn)[1].lower() in _ALLOWED_MEDIA_EXTS


def bootstrap_pull_to_dir(data_dir: str, force: bool = False) -> dict:
    """
    Kéo toàn bộ JSON & ảnh showcase từ Postgres về `data_dir` lúc khởi động.
    Các file local hợp lệ chưa có trên Postgres sẽ được seed lên trong lần đầu tiên.
    """
    abs_dir = os.path.abspath(data_dir)
    url = get_database_url()
    if not url:
        with _state_lock:
            _sync_state.update({
                "enabled": False,
                "connected": False,
                "provider": "none",
                "masked_url": "",
                "last_error": "",
            })
        return {"enabled": False, "pulled": 0}

    with _state_lock:
        if not force and abs_dir in _bootstrapped_dirs:
            return {"enabled": True, "already_bootstrapped": True}
        _sync_state.update({
            "enabled": True,
            "provider": detect_provider(url),
            "masked_url": mask_database_url(url),
        })

    pulled_tables = 0
    pulled_media = 0
    seeded_tables = 0
    conn = None
    try:
        conn, driver = _connect()
        _ensure_schema(conn)

        cloud_keys: set[str] = set()
        with conn.cursor() as cur:
            cur.execute("SELECT file_key, payload_json FROM ap_kv_store")
            rows = cur.fetchall()
            for file_key, payload_json in rows:
                if not _is_safe_json_key(file_key):
                    continue
                try:
                    json.loads(payload_json)
                except Exception:
                    continue
                cloud_keys.add(file_key)
                _atomic_write_bytes(
                    os.path.join(abs_dir, file_key),
                    payload_json.encode("utf-8"),
                )
                with _sync_cond:
                    _last_synced_json[file_key] = payload_json
                pulled_tables += 1

            # Seed lên Postgres các file JSON local hợp lệ chưa có trên cloud (lần đầu cài DB)
            if os.path.isdir(abs_dir):
                for fname in sorted(os.listdir(abs_dir)):
                    if not _is_safe_json_key(fname) or fname in cloud_keys:
                        continue
                    fpath = os.path.join(abs_dir, fname)
                    if not os.path.isfile(fpath):
                        continue
                    try:
                        with open(fpath, "r", encoding="utf-8") as f:
                            raw_txt = f.read()
                        json.loads(raw_txt)
                    except Exception:
                        continue
                    cur.execute(
                        """
                        INSERT INTO ap_kv_store (file_key, payload_json, updated_at)
                        VALUES (%s, %s, NOW())
                        ON CONFLICT (file_key) DO NOTHING
                        """,
                        (fname, raw_txt),
                    )
                    seeded_tables += 1

            cur.execute("SELECT file_key, content_b64 FROM ap_media_store")
            media_rows = cur.fetchall()
            showcase_dir = os.path.join(abs_dir, "uploads", "showcase")
            os.makedirs(showcase_dir, exist_ok=True)
            cloud_media_keys: set[str] = set()
            for m_key, b64_txt in media_rows:
                if not _is_safe_media_key(m_key):
                    continue
                try:
                    raw_img = base64.b64decode(b64_txt.encode("ascii"))
                except Exception:
                    continue
                cloud_media_keys.add(m_key)
                _atomic_write_bytes(os.path.join(showcase_dir, m_key), raw_img)
                pulled_media += 1

            # Seed ảnh local chưa có trên cloud
            if os.path.isdir(showcase_dir):
                for mname in sorted(os.listdir(showcase_dir)):
                    if not _is_safe_media_key(mname) or mname in cloud_media_keys:
                        continue
                    mpath = os.path.join(showcase_dir, mname)
                    if not os.path.isfile(mpath):
                        continue
                    try:
                        with open(mpath, "rb") as mf:
                            mb64 = base64.b64encode(mf.read()).decode("ascii")
                        cur.execute(
                            """
                            INSERT INTO ap_media_store (file_key, content_b64, updated_at)
                            VALUES (%s, %s, NOW())
                            ON CONFLICT (file_key) DO NOTHING
                            """,
                            (mname, mb64),
                        )
                    except Exception:
                        pass

        conn.commit()
        now_iso = datetime.now(timezone.utc).isoformat()
        with _state_lock:
            _bootstrapped_dirs.add(abs_dir)
            _sync_state.update({
                "enabled": True,
                "connected": True,
                "driver": driver,
                "pulled_tables": pulled_tables,
                "pulled_media": pulled_media,
                "last_pull_at": now_iso,
                "last_error": "",
            })
        _ensure_worker_started()
        logger.info(
            f"☁️ [PG SYNC] Đã đồng bộ từ {detect_provider(url)}: "
            f"kéo {pulled_tables} bảng JSON, {pulled_media} ảnh (seed mới {seeded_tables} bảng)."
        )
        return {
            "enabled": True,
            "connected": True,
            "pulled_tables": pulled_tables,
            "pulled_media": pulled_media,
            "seeded_tables": seeded_tables,
        }
    except Exception as e:
        with _state_lock:
            _sync_state.update({
                "enabled": True,
                "connected": False,
                "last_error": str(e)[:240],
            })
        logger.error(f"⚠️ [PG SYNC] Lỗi kéo dữ liệu khởi động từ Postgres: {e}")
        return {"enabled": True, "connected": False, "error": str(e)}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _sync_worker_loop() -> None:
    global _in_flight, _first_dirty_at, _flush_requested
    conn = None
    backoff = 1.0
    last_activity_at = time.monotonic()
    while True:
        with _sync_cond:
            while not _dirty_json and not _dirty_media:
                _flush_requested = False
                if conn is not None:
                    remain_idle = _IDLE_CLOSE_SEC - (time.monotonic() - last_activity_at)
                    if remain_idle <= 0:
                        try:
                            conn.close()
                        except Exception:
                            pass
                        conn = None
                        with _state_lock:
                            _sync_state["idle_closed"] = True
                        continue
                    _sync_cond.wait(timeout=remain_idle)
                else:
                    _sync_cond.wait(timeout=30.0)

            # Gom batch nhiều lượt ghi liên tiếp (trừ khi flush() yêu cầu đẩy ngay)
            while not _flush_requested and (_dirty_json or _dirty_media):
                elapsed = time.monotonic() - (_first_dirty_at or time.monotonic())
                max_left = _MAX_DEBOUNCE_SEC - elapsed
                if max_left <= 0:
                    break
                wait_for = min(_DEBOUNCE_SEC, max_left)
                gen_before = _dirty_gen
                _sync_cond.wait(timeout=wait_for)
                if _flush_requested:
                    break
                # Nếu không có thêm ghi mới trong suốt khoảng debounce -> commit luôn
                if _dirty_gen == gen_before:
                    break

            batch_json = dict(_dirty_json)
            batch_media = dict(_dirty_media)
            _dirty_json.clear()
            _dirty_media.clear()
            _first_dirty_at = 0.0
            _flush_requested = False
            _in_flight = True

        # Loại bỏ JSON trùng hệt bản đã đồng bộ trước đó để tránh đánh thức Postgres vô ích
        filtered_json: dict[str, str] = {}
        with _sync_cond:
            for fk, pj in batch_json.items():
                if _last_synced_json.get(fk) != pj:
                    filtered_json[fk] = pj
        batch_json = filtered_json

        if not batch_json and not batch_media:
            with _sync_cond:
                _in_flight = False
                _sync_cond.notify_all()
            continue

        try:
            if not get_database_url():
                with _sync_cond:
                    _in_flight = False
                    _sync_cond.notify_all()
                continue

            if conn is None:
                conn, driver = _connect()
                _ensure_schema(conn)
                with _state_lock:
                    _sync_state["driver"] = driver
                    _sync_state["idle_closed"] = False

            with conn.cursor() as cur:
                for file_key, payload_json in batch_json.items():
                    cur.execute(
                        """
                        INSERT INTO ap_kv_store (file_key, payload_json, updated_at)
                        VALUES (%s, %s, NOW())
                        ON CONFLICT (file_key) DO UPDATE
                        SET payload_json = EXCLUDED.payload_json, updated_at = NOW()
                        """,
                        (file_key, payload_json),
                    )
                for m_key, raw_bytes in batch_media.items():
                    if raw_bytes is None:
                        cur.execute("DELETE FROM ap_media_store WHERE file_key = %s", (m_key,))
                    else:
                        b64_txt = base64.b64encode(raw_bytes).decode("ascii")
                        cur.execute(
                            """
                            INSERT INTO ap_media_store (file_key, content_b64, updated_at)
                            VALUES (%s, %s, NOW())
                            ON CONFLICT (file_key) DO UPDATE
                            SET content_b64 = EXCLUDED.content_b64, updated_at = NOW()
                            """,
                            (m_key, b64_txt),
                        )
            conn.commit()
            backoff = 1.0
            last_activity_at = time.monotonic()
            now_iso = datetime.now(timezone.utc).isoformat()
            with _sync_cond:
                for fk, pj in batch_json.items():
                    _last_synced_json[fk] = pj
            with _state_lock:
                _sync_state["connected"] = True
                _sync_state["idle_closed"] = False
                _sync_state["last_sync_at"] = now_iso
                _sync_state["last_error"] = ""
                _sync_state["synced_writes"] = int(_sync_state.get("synced_writes", 0)) + len(batch_json) + len(batch_media)
        except Exception as e:
            logger.warning(f"⚠️ [PG SYNC] Lỗi ghi đồng bộ Postgres (sẽ tự thử lại): {e}")
            with _state_lock:
                _sync_state["connected"] = False
                _sync_state["last_error"] = str(e)[:240]
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
                conn = None
            # Trả lại các key chưa đẩy được nếu chưa bị ghi đè bởi bản mới hơn
            with _sync_cond:
                for k, v in batch_json.items():
                    _dirty_json.setdefault(k, v)
                for k, v in batch_media.items():
                    _dirty_media.setdefault(k, v)
                if (_dirty_json or _dirty_media) and _first_dirty_at <= 0:
                    _first_dirty_at = time.monotonic()
            time.sleep(backoff)
            backoff = min(15.0, backoff * 2.0)
        finally:
            with _sync_cond:
                _in_flight = False
                _sync_cond.notify_all()


def _ensure_worker_started() -> None:
    global _worker_started
    with _sync_cond:
        if _worker_started:
            return
        _worker_started = True
        t = threading.Thread(target=_sync_worker_loop, name="pg-sync-worker", daemon=True)
        t.start()


def enqueue_json_sync(path: str, data, data_dir: str | None = None) -> None:
    """Đưa file .json vào hàng đợi đồng bộ lên Postgres nếu thuộc DATA_DIR."""
    global _first_dirty_at, _dirty_gen
    if not is_enabled():
        return
    try:
        file_key = os.path.basename(os.path.abspath(path))
        if not _is_safe_json_key(file_key):
            return
        if data_dir is not None:
            if os.path.abspath(os.path.dirname(os.path.abspath(path))) != os.path.abspath(data_dir):
                return
        payload_json = json.dumps(data, ensure_ascii=False, indent=2)
        _ensure_worker_started()
        with _sync_cond:
            if file_key not in _dirty_json and _last_synced_json.get(file_key) == payload_json:
                return
            if not _dirty_json and not _dirty_media:
                _first_dirty_at = time.monotonic()
            _dirty_json[file_key] = payload_json
            _dirty_gen += 1
            _sync_cond.notify_all()
    except Exception as e:
        logger.debug(f"enqueue_json_sync skipped: {e}")


def enqueue_media_upsert(filename: str, raw_bytes: bytes) -> None:
    global _first_dirty_at, _dirty_gen
    if not is_enabled() or not _is_safe_media_key(filename):
        return
    _ensure_worker_started()
    with _sync_cond:
        if not _dirty_json and not _dirty_media:
            _first_dirty_at = time.monotonic()
        _dirty_media[os.path.basename(filename)] = bytes(raw_bytes)
        _dirty_gen += 1
        _sync_cond.notify_all()


def enqueue_media_delete(filename: str) -> None:
    global _first_dirty_at, _dirty_gen
    if not is_enabled() or not _is_safe_media_key(filename):
        return
    _ensure_worker_started()
    with _sync_cond:
        if not _dirty_json and not _dirty_media:
            _first_dirty_at = time.monotonic()
        _dirty_media[os.path.basename(filename)] = None
        _dirty_gen += 1
        _sync_cond.notify_all()


def flush(timeout: float = 5.0) -> bool:
    """Chờ worker đồng bộ hết các bản ghi đang chờ lên Postgres."""
    global _flush_requested
    if not is_enabled():
        return True
    deadline = time.monotonic() + max(0.1, float(timeout))
    with _sync_cond:
        if _dirty_json or _dirty_media:
            _flush_requested = True
        _sync_cond.notify_all()
        while _dirty_json or _dirty_media or _in_flight:
            remain = deadline - time.monotonic()
            if remain <= 0:
                return False
            _sync_cond.wait(timeout=remain)
    return True


def get_status() -> dict:
    url = get_database_url()
    with _sync_cond:
        pending_count = len(_dirty_json) + len(_dirty_media)
        in_flight = _in_flight
    with _state_lock:
        snap = dict(_sync_state)
    snap["enabled"] = bool(url)
    snap["provider"] = detect_provider(url) if url else "none"
    snap["masked_url"] = mask_database_url(url) if url else ""
    snap["pending_writes"] = pending_count
    snap["in_flight"] = in_flight
    return snap


atexit.register(lambda: flush(timeout=3.0))
