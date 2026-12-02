"""Run the market collector with Python's standard library."""
import argparse
import json

from .collector import collect


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("universe_ids", nargs="+", type=int, metavar="UNIVERSE_ID")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--db", default="data/market.sqlite3")
    parser.add_argument("--allow-roblox", action="store_true",
                        help="enable the public Roblox endpoint after reviewing its terms")
    args = parser.parse_args()
    if not 1 <= args.days <= 730:
        parser.error("--days must be between 1 and 730")
    if any(not 1 <= value <= 2**63 - 1 for value in args.universe_ids):
        parser.error("universe IDs must be positive SQLite integers")
    results = collect(args.db, args.universe_ids, args.days, args.allow_roblox)
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return int(any(result["status"] == "unavailable" for result in results))


if __name__ == "__main__":
    raise SystemExit(main())
