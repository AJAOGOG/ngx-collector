"""Command line:  python -m ngx_reports [--symbols A B] [--date YYYY-MM-DD]

Reads data/ngx.db (filled by ngx_collector) and research/SYMBOL.yaml (written research notes),
then writes reports/latest/README.md (ranked summary) and one page per stock.
"""
import argparse
import json
import sqlite3
import sys
from datetime import date
from pathlib import Path

import yaml

from ngx_collector.collector import Collector
from ngx_collector.store import Store

from . import banks as bk
from . import funds as fd
from . import metrics as m
from .opportunities import find as find_opportunities
from . import peers as pr
from .report import append_history, read_history, read_previous, stock_report, summary_report, write_all


def main(argv=None):
    p = argparse.ArgumentParser(prog="ngx_reports")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--report-config", default="report_config.yaml")
    p.add_argument("--symbols", nargs="*")
    p.add_argument("--date", help="report date (default today)")
    args = p.parse_args(argv)

    config = yaml.safe_load(Path(args.config).read_text())
    rcfg = yaml.safe_load(Path(args.report_config).read_text())
    today = date.fromisoformat(args.date) if args.date else date.today()
    db = sqlite3.connect(config.get("database", "data/ngx.db"))
    symbols = args.symbols or Collector(config, Store(config.get("database", "data/ngx.db"))).watchlist()
    aliases = config.get("aliases") or {}

    tbill = m.tbill_benchmark(db)
    out = Path(rcfg.get("reports_dir", "reports"))
    pages, rows, data_by_sym = {}, [], {}
    for sym in symbols:
        data = m.load(db, sym, aliases.get(sym, []), rcfg.get("statement_currency"))
        if not data["latest"] and not data["history"]:
            print(f"{sym:10} skipped: no price data in the database")
            continue
        data_by_sym[sym] = data
    # Peer-group P/E multiples need every stock's data first.
    peers = pr.build(data_by_sym, rcfg)
    cfg = dict(rcfg, _peers=peers)
    for sym, data in data_by_sym.items():
        rpath = Path("research") / f"{sym}.yaml"
        research = yaml.safe_load(rpath.read_text()) if rpath.exists() else None
        bank = bk.load_notes(sym) if bk.is_bank(sym, rcfg) else None
        fund = fd.load_notes(sym) if fd.is_fund(sym, rcfg) else None
        md, row = stock_report(sym, data, research, cfg, today, tbill, bank, fund)
        pages[sym] = md
        rows.append(row)
        print(f"{sym:10} score {row['score']:5.1f}  checked {row['coverage']:3}  fit {row['fit']:2}  {row['label']}")

    fails = []
    try:
        fails = db.execute("SELECT at, dataset, target, source, detail FROM fetch_log WHERE outcome='failed' "
                           "AND at >= datetime('now','-7 days') ORDER BY at DESC").fetchall()
    except sqlite3.Error:
        pass
    hist = out / "history.csv"
    out.mkdir(parents=True, exist_ok=True)
    summary = summary_report(rows, read_previous(hist), today, tbill, data_by_sym, fails, peers, rcfg,
                             read_history(hist))
    write_all(out, today, pages, summary)
    items, _ = find_opportunities(rows, read_history(hist), today, tbill)
    (out / "latest" / "opportunities.json").write_text(json.dumps(
        {"date": today.isoformat(), "items": [{"priority": i[0], "symbol": i[1], "category": i[2], "key": i[3],
                                               "text": i[4]} for i in items]}, indent=1, ensure_ascii=False))
    append_history(hist, rows, today)
    print(f"\nWrote {len(pages)} stock reports to {out}/latest/")
    return 0 if pages else 1


if __name__ == "__main__":
    sys.exit(main())
