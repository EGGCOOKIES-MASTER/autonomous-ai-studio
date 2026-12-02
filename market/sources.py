"""Free, cookie-free market data sources."""
import csv
import io
import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(url):
    request = Request(url, headers={"User-Agent": "AutonomousAIStudio/0.1"})
    with build_opener(NoRedirect()).open(request, timeout=10) as response:
        body = response.read(1_048_577)
    if len(body) > 1_048_576:
        raise ValueError("response exceeds 1 MiB")
    return body.decode("utf-8-sig")


def count(value):
    if type(value) is not int or not 0 <= value <= 2**63 - 1:
        raise ValueError("invalid count")
    return value


def history(body, universe_id, now):
    reader = csv.DictReader(io.StringIO(body))
    columns = (
        ("date", "day", "day_utc"),
        ("avg_players", "average_players", "avg", "average", "players_avg", "avg_ccu"),
        ("min_players", "lowest_players", "min", "low", "players_min", "min_ccu"),
        ("max_players", "highest_players", "max", "high", "players_max", "max_ccu"),
    )
    headers = reader.fieldnames or []
    keys = [next((key for key in aliases if key in headers), None) for aliases in columns]
    if None in keys or len(headers) != len(set(headers)):
        raise ValueError("unexpected RoWatcher CSV columns")
    records = []
    seen = set()
    for row in reader:
        if None in row or any(row[key] is None for key in keys):
            raise ValueError("incomplete RoWatcher CSV row")
        day = date.fromisoformat(row[keys[0]])
        if day >= now.date():
            continue
        try:
            average = Decimal(row[keys[1]])
        except InvalidOperation as exc:
            raise ValueError("invalid average") from exc
        low = count(int(row[keys[2]]))
        high = count(int(row[keys[3]]))
        if not average.is_finite() or not low <= average <= high or day in seen:
            raise ValueError("invalid or duplicate daily observation")
        seen.add(day)
        records.append(("daily_ccu", day.isoformat(), {
            "average": str(average), "min": low, "max": high,
        }))
    return records


def snapshot(body, universe_id, now):
    payload = json.loads(body)
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("unexpected Roblox response")
    for game in payload["data"]:
        if not isinstance(game, dict) or type(game.get("id")) is not int:
            raise ValueError("invalid game entry")
        if game["id"] == universe_id:
            name = game.get("name")
            if not isinstance(name, str) or not name.strip():
                raise ValueError("missing game name")
            bucket = now.replace(minute=now.minute // 5 * 5, second=0, microsecond=0)
            return [("live_snapshot", bucket.isoformat(), {
                "name": name, "playing": count(game.get("playing")),
                "visits": count(game.get("visits")),
            })]
    return []


@dataclass(frozen=True)
class Source:
    name: str
    daily_limit: int
    url: str
    parse: object


ROWATCHER = Source(
    "rowatcher", 480,
    "https://rowatcher.com/api/v1/games/{id}/history.csv?days={days}", history,
)
ROBLOX = Source(
    "roblox", 60, "https://games.roblox.com/v1/games?universeIds={id}", snapshot,
)
