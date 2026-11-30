"""Command line:  python -m ngx_collector [run|discover|status] [--only DATASET ...] [--symbols A B]"""
import argparse
import sys
from pathlib import Path

import yaml

from .collector import Collector
from .store import Store


def main(argv=None):
    p = argparse.ArgumentParser(prog="ngx_collector")
    p.add_argument("command", choices=["run", "discover", "status"], nargs="?", default="run")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--only", nargs="*", help="datasets to run, e.g. daily_prices dividends")
    p.add_argument("--symbols", nargs="*", help="override the watchlist")
    args = p.parse_args(argv)

    config = yaml.safe_load(Path(args.config).read_text())
    store = Store(config.get("database", "data/ngx.db"))

    if args.command == "status":
        fails = store.recent_failures()
        print(f"{len(fails)} failed pulls in the last 7 days")
        for row in fails[:30]:
            print(" | ".join(str(x) for x in row))
        return 0

    collector = Collector(config, store)
    if args.command == "discover":
        summary = collector.discover()
        print(f"Watchlist is now {len(collector.watchlist())} stocks: {' '.join(collector.watchlist())}")
    else:
        summary = collector.run(args.only, args.symbols)
    missing = 0
    for ds, target, src, n in summary:
        mark = ("up to date, not refetched" if src == "already fresh"
                else f"{n} rows from {src}" if src else "NO DATA (see status)")
        missing += src is None
        print(f"{ds:14} {target:12} {mark}")
    print(f"\n{len(summary) - missing} of {len(summary)} pulls got data.")
    return 1 if missing == len(summary) else 0


if __name__ == "__main__":
    sys.exit(main())
