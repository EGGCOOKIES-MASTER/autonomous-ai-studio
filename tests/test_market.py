import io
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError, URLError

from market.collector import SCHEMA, collect, reserve
from market.sources import ROWATCHER, Source

# Synthetic fixtures only. Each test uses a fresh temporary database.
CSV = "date,avg_players,min_players,max_players\n2026-12-01,12.5,10,15\n"
JSON = json.dumps({"data": [{"id": 42, "name": "Fixture", "playing": 5, "visits": 10}]})


class CollectorTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "fixture.sqlite3"
        self.now = datetime(2026, 12, 2, tzinfo=timezone.utc)

    def pause(self, seconds):
        self.now += timedelta(seconds=seconds)

    def run_collector(self, get, fallback=False, ids=(42,)):
        return collect(self.path, ids, 7, fallback, get=get,
                       clock=lambda: self.now, pause=self.pause)

    def rows(self):
        with sqlite3.connect(self.path) as db:
            return db.execute(
                "SELECT source, kind, period, payload FROM observations ORDER BY period"
            ).fetchall()

    def test_persist_history_and_deduplicate(self):
        calls = []

        def get(url):
            calls.append(url)
            return CSV

        first = self.run_collector(get, ids=(42, 42))[0]
        self.assertEqual((first["status"], first["inserted"]), ("collected", 1))
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.run_collector(get)[0]["inserted"], 0)
        source, kind, period, payload = self.rows()[0]
        self.assertEqual((source, kind, period), ("rowatcher", "daily_ccu", "2026-12-01"))
        self.assertEqual(json.loads(payload), {"average": "12.5", "min": 10, "max": 15})

    def test_quota_fallback_and_persistent_cooldown(self):
        calls = []

        def get(url):
            calls.append(url)
            if "rowatcher.com" in url:
                raise HTTPError(url, 429, "limit", Message(), io.BytesIO())
            return JSON

        first = self.run_collector(get, fallback=True)[0]
        self.assertEqual(first["status"], "snapshot_fallback")
        second = self.run_collector(get, fallback=True)[0]
        self.assertEqual(second["attempts"][0]["status"], "cooldown")
        self.assertEqual(second["inserted"], 0)
        self.assertEqual(len(calls), 3)
        self.assertEqual(self.rows()[0][:2], ("roblox", "live_snapshot"))
        self.pause(86400)
        self.assertEqual(self.run_collector(lambda _: CSV)[0]["status"], "collected")

    def test_api_outage_switches_after_three_retries(self):
        calls = []

        def get(url):
            calls.append(url)
            if "rowatcher.com" in url:
                raise HTTPError(url, 503, "unavailable", Message(), io.BytesIO())
            return JSON

        result = self.run_collector(get, fallback=True)[0]
        self.assertEqual([url.split("/")[2] for url in calls],
                         ["rowatcher.com"] * 4 + ["games.roblox.com"])
        self.assertEqual(result["attempts"], [
            {"source": "rowatcher", "status": "http_503"},
            {"source": "roblox", "status": "ok"},
        ])
        self.assertEqual((result["status"], result["inserted"]), ("snapshot_fallback", 1))
        self.assertEqual([row[:2] for row in self.rows()], [("roblox", "live_snapshot")])

    def test_three_retries_then_cache(self):
        self.run_collector(lambda _: CSV)
        calls = []

        def get(url):
            calls.append(url)
            raise URLError("timed out")

        result = self.run_collector(get)[0]
        self.assertEqual(len(calls), 4)
        self.assertEqual(result["status"], "cached")
        self.assertEqual(result["cached"]["source"], "rowatcher")
        self.assertEqual(len(self.rows()), 1)
        self.pause(86401)
        self.assertEqual(self.run_collector(get)[0]["status"], "unavailable")

    def test_retry_after_does_not_wait_inside_run(self):
        calls = []
        start = self.now

        def get(url):
            calls.append(url)
            headers = Message()
            headers["Retry-After"] = "3600"
            raise HTTPError(url, 503, "unavailable", headers, io.BytesIO())

        self.assertEqual(self.run_collector(get)[0]["attempts"][0]["status"], "http_503")
        self.assertEqual(self.run_collector(get)[0]["attempts"][0]["status"], "cooldown")
        self.assertEqual(self.now, start)
        self.assertEqual(len(calls), 1)

    def test_invalid_response_is_not_persisted(self):
        for body in ("<html>error</html>", CSV + "2026-11-30,99,0,4\n"):
            result = self.run_collector(lambda _: body)[0]
            self.assertEqual(result["status"], "unavailable")
            self.assertTrue(result["attempts"][0]["status"].startswith("invalid_response"))
        self.assertEqual(self.rows(), [])

    def test_current_day_history_is_not_persisted(self):
        result = self.run_collector(lambda _: CSV + "2026-12-02,1,1,1\n")[0]
        self.assertEqual(result["inserted"], 1)

    def test_local_daily_limit_and_reset(self):
        source = Source("fixture", 1, ROWATCHER.url, ROWATCHER.parse)
        with sqlite3.connect(self.path) as db:
            db.executescript(SCHEMA)
            self.assertIsNone(reserve(db, source, self.now))
            self.pause(2)
            self.assertEqual(reserve(db, source, self.now), "daily_limit")
            self.pause(86400)
            self.assertIsNone(reserve(db, source, self.now))

    def test_atomic_reservations(self):
        with sqlite3.connect(self.path) as db:
            db.executescript(SCHEMA)

        def take_slot(_):
            with sqlite3.connect(self.path) as db:
                return reserve(db, ROWATCHER, self.now)

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(take_slot, range(2)))
        self.assertCountEqual(results, [None, "request_spacing"])

    def test_forbidden_not_retried_and_roblox_disabled_by_default(self):
        calls = []

        def get(url):
            calls.append(url)
            raise HTTPError(url, 403, "forbidden", Message(), io.BytesIO())

        self.assertEqual(self.run_collector(get)[0]["attempts"],
                         [{"source": "rowatcher", "status": "http_403"}])
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.rows(), [])

    def test_fallback_never_fills_missing_daily_history(self):
        result = self.run_collector(
            lambda url: CSV.splitlines()[0] if "rowatcher.com" in url else JSON,
            fallback=True,
        )[0]
        self.assertEqual(result["status"], "snapshot_fallback")
        self.assertEqual([row[1] for row in self.rows()], ["live_snapshot"])
