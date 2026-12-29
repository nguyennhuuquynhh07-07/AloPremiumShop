import os
import time
import unittest
from unittest.mock import patch

import tests._test_env  # noqa: F401
import pg_sync


class _FakeCursor:
    def __init__(self, executed):
        self._executed = executed

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql, params=None):
        self._executed.append((sql.strip().splitlines()[0], params))


class _FakeConn:
    def __init__(self, events):
        self.events = events
        self.commits = 0
        self.closed = False

    def cursor(self):
        return _FakeCursor(self.events["queries"])

    def commit(self):
        self.commits += 1
        self.events["commits"] += 1

    def close(self):
        if not self.closed:
            self.closed = True
            self.events["closes"] += 1


class PgSyncOptimizationTests(unittest.TestCase):
    def setUp(self):
        with pg_sync._sync_cond:
            pg_sync._dirty_json.clear()
            pg_sync._dirty_media.clear()
            pg_sync._last_synced_json.clear()
            pg_sync._first_dirty_at = 0.0
            pg_sync._flush_requested = False

    def test_coalesces_burst_skips_identical_and_closes_idle_conn(self):
        events = {"connects": 0, "commits": 0, "closes": 0, "queries": []}

        def fake_connector():
            events["connects"] += 1
            return _FakeConn(events)

        with patch.object(pg_sync, "_connector_override", fake_connector), \
             patch.object(pg_sync, "_DEBOUNCE_SEC", 0.25), \
             patch.object(pg_sync, "_MAX_DEBOUNCE_SEC", 0.6), \
             patch.object(pg_sync, "_IDLE_CLOSE_SEC", 0.2), \
             patch.dict(os.environ, {"DATABASE_URL": "postgresql://user:pass@ep-demo.neon.tech/neondb"}):
            # 1. Burst writes coalesce into one data batch (1 schema commit + 1 batch commit; orders.json upserted once)
            pg_sync.enqueue_json_sync("data/orders.json", {"ALO1": {"status": "waiting_payment"}})
            pg_sync.enqueue_json_sync("data/stats.json", {"total_orders": 1})
            pg_sync.enqueue_json_sync("data/orders.json", {"ALO1": {"status": "done"}})
            self.assertTrue(pg_sync.flush(timeout=3.0))
            upsert_keys = [
                p[0] for sql, p in events["queries"]
                if "INSERT INTO ap_kv_store" in sql and p
            ]
            self.assertEqual(sorted(upsert_keys), ["orders.json", "stats.json"])
            commits_after_burst = events["commits"]
            self.assertLessEqual(commits_after_burst, 2)

            # 2. Re-enqueueing identical payloads does not wake Postgres or commit
            pg_sync.enqueue_json_sync("data/orders.json", {"ALO1": {"status": "done"}})
            pg_sync.enqueue_json_sync("data/stats.json", {"total_orders": 1})
            self.assertTrue(pg_sync.flush(timeout=2.0))
            self.assertEqual(events["commits"], commits_after_burst)

            # 3. Idle timeout closes the Postgres connection cleanly for Neon scale-to-zero
            deadline = time.monotonic() + 2.0
            while events["closes"] == 0 and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertGreaterEqual(events["closes"], 1)
            self.assertTrue(pg_sync.get_status().get("idle_closed"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
