"""Persist observations and enforce request budgets across invocations."""
import csv
import json
import sqlite3
from contextlib import closing
from datetime import datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from pathlib import Path
from time import sleep
from urllib.error import HTTPError

from .sources import ROBLOX, ROWATCHER, fetch

SCHEMA = """
CREATE TABLE IF NOT EXISTS observations (
    source TEXT, universe_id INTEGER, kind TEXT, period TEXT,
    fetched_at TEXT NOT NULL, source_url TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY (source, universe_id, kind, period)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS source_state (
    source TEXT PRIMARY KEY, quota_day TEXT NOT NULL, requests INTEGER NOT NULL,
    next_request REAL NOT NULL, blocked_until REAL NOT NULL
) WITHOUT ROWID;
"""


def utc_now():
    return datetime.now(timezone.utc)


def midnight(now):
    return datetime.combine(now.date() + timedelta(days=1), time.min, timezone.utc)


def retry_after(headers, now):
    raw = headers.get("Retry-After", "")
    try:
        return now + timedelta(seconds=max(0, int(raw)))
    except (ValueError, OverflowError):
        try:
            value = parsedate_to_datetime(raw)
            return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        except (ValueError, TypeError, OverflowError):
            return now


def reserve(db, source, now):
    timestamp = now.timestamp()
    day = now.date().isoformat()
    # Serialize reservations, including reservations from other processes.
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT quota_day, requests, next_request, blocked_until "
            "FROM source_state WHERE source = ?", (source.name,),
        ).fetchone()
        previous_day, requests, next_request, blocked = row or (day, 0, 0, 0)
        if day != previous_day:
            requests = 0
        if timestamp < blocked:
            return "cooldown"
        if requests >= source.daily_limit:
            return "daily_limit"
        if timestamp < next_request:
            return "request_spacing"
        db.execute(
            "INSERT INTO source_state VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(source) DO UPDATE SET quota_day=excluded.quota_day, "
            "requests=excluded.requests, next_request=excluded.next_request",
            (source.name, day, requests + 1, timestamp + 2, 0),
        )
    return None


def block_source(db, source, until):
    with db:
        db.execute(
            "UPDATE source_state SET blocked_until=max(blocked_until, ?) WHERE source=?",
            (until.timestamp(), source.name),
        )


def request_records(db, source, universe_id, days, get, clock, pause):
    url = source.url.format(id=universe_id, days=days)
    for attempt in range(4):
        now = clock()
        gate = reserve(db, source, now)
        # Wait once for a local spacing limit, then let a concurrent winner proceed.
        if gate == "request_spacing":
            pause(2)
            gate = reserve(db, source, clock())
        if gate:
            return url, [], gate
        try:
            records = source.parse(get(url), universe_id, clock())
            return url, records, "ok" if records else "no_data"
        except HTTPError as exc:
            status = f"http_{exc.code}"
            headers = exc.headers or {}
            exc.close()
            if exc.code in (401, 403, 429):
                now = clock()
                if exc.code == 429:
                    default = midnight(now) if source == ROWATCHER else now + timedelta(hours=1)
                    until = max(default, retry_after(headers, now))
                else:
                    until = now + timedelta(hours=24)
                block_source(db, source, until)
                return url, [], status
            if exc.code not in (500, 502, 503, 504):
                return url, [], status
            now = clock()
            until = retry_after(headers, now)
            if until > now:
                block_source(db, source, until)
                return url, [], status
        except (OSError, HTTPException) as exc:
            reason = getattr(exc, "reason", exc)
            status = f"network_error: {reason}"
            if "Tunnel connection failed: 403" in str(reason):
                block_source(db, source, clock() + timedelta(minutes=15))
                return url, [], status
        except (ValueError, csv.Error) as exc:
            return url, [], f"invalid_response: {exc}"
        if attempt < 3:
            pause(2 ** (attempt + 1))
    block_source(db, source, clock() + timedelta(minutes=15))
    return url, [], status


def collect(path, universe_ids, days, allow_roblox=False, *, get=fetch,
            clock=utc_now, pause=sleep):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    sources = (ROWATCHER, ROBLOX) if allow_roblox else (ROWATCHER,)
    results = []
    with closing(sqlite3.connect(path)) as db:
        db.executescript(SCHEMA)
        for universe_id in dict.fromkeys(universe_ids):
            attempts = []
            result = {"universe_id": universe_id, "status": "unavailable", "inserted": 0,
                      "attempts": attempts}
            for source in sources:
                url, records, status = request_records(
                    db, source, universe_id, days, get, clock, pause,
                )
                attempts.append({"source": source.name, "status": status})
                if not records:
                    continue
                fetched_at = clock().isoformat()
                with db:
                    cursor = db.executemany(
                        "INSERT INTO observations VALUES (?, ?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT(source, universe_id, kind, period) DO NOTHING",
                        [(source.name, universe_id, kind, period, fetched_at, url,
                          json.dumps(payload, ensure_ascii=False))
                         for kind, period, payload in records],
                    )
                result.update(status="collected" if source == ROWATCHER else "snapshot_fallback",
                              inserted=cursor.rowcount)
                break
            if result["status"] == "unavailable":
                cached = db.execute(
                    "SELECT source, kind, period, fetched_at, source_url, payload "
                    "FROM observations WHERE universe_id=? AND fetched_at>=? "
                    "AND (source=? OR ?=1) "
                    "ORDER BY fetched_at DESC, period DESC LIMIT 1",
                    (universe_id, (clock() - timedelta(hours=24)).isoformat(),
                     ROWATCHER.name, allow_roblox),
                ).fetchone()
                if cached:
                    source, kind, period, fetched_at, url, payload = cached
                    result.update(status="cached", cached={
                        "source": source, "kind": kind, "period": period,
                        "fetched_at": fetched_at, "source_url": url, "payload": json.loads(payload),
                    })
            results.append(result)
    return results
