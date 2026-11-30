"""SQLite storage. Every row records which source it came from and when."""
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_prices (
  symbol TEXT, date TEXT, close REAL, change_pct REAL, volume REAL,
  market_cap REAL, sector TEXT, source TEXT, fetched_at TEXT,
  PRIMARY KEY (symbol, date));
CREATE TABLE IF NOT EXISTS price_history (
  symbol TEXT, date TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL,
  source TEXT, fetched_at TEXT, PRIMARY KEY (symbol, date));
CREATE TABLE IF NOT EXISTS dividends (
  symbol TEXT, ex_date TEXT, amount REAL, record_date TEXT, pay_date TEXT, type TEXT,
  source TEXT, fetched_at TEXT, PRIMARY KEY (symbol, ex_date));
CREATE TABLE IF NOT EXISTS fx_rates (
  date TEXT, currency TEXT, ngn_per_unit REAL, source TEXT, fetched_at TEXT,
  PRIMARY KEY (date, currency));
CREATE TABLE IF NOT EXISTS tbill_rates (
  auction_date TEXT, tenor_days INTEGER, stop_rate REAL, source TEXT, fetched_at TEXT,
  PRIMARY KEY (auction_date, tenor_days));
CREATE TABLE IF NOT EXISTS financials (
  symbol TEXT, period TEXT, period_end TEXT, statement TEXT, item TEXT, value REAL, unit TEXT,
  source TEXT, fetched_at TEXT, PRIMARY KEY (symbol, period, statement, item));
CREATE TABLE IF NOT EXISTS fetch_log (
  at TEXT, dataset TEXT, target TEXT, source TEXT, outcome TEXT, rows INTEGER, detail TEXT);
"""

COLUMNS = {
    "daily_prices": ["symbol", "date", "close", "change_pct", "volume", "market_cap", "sector"],
    "price_history": ["symbol", "date", "open", "high", "low", "close", "volume"],
    "dividends": ["symbol", "ex_date", "amount", "record_date", "pay_date", "type"],
    "fx_rates": ["date", "currency", "ngn_per_unit"],
    "tbill_rates": ["auction_date", "tenor_days", "stop_rate"],
    "financials": ["symbol", "period", "period_end", "statement", "item", "value", "unit"],
}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)

    def save(self, dataset, rows, source):
        cols = COLUMNS[dataset] + ["source", "fetched_at"]
        stamp = now()
        values = [[r.get(c) for c in COLUMNS[dataset]] + [source, stamp] for r in rows]
        self.db.executemany(
            f"INSERT OR REPLACE INTO {dataset} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
            values)
        self.db.commit()
        return len(values)

    def log(self, dataset, target, source, outcome, rows=0, detail=""):
        self.db.execute("INSERT INTO fetch_log VALUES (?,?,?,?,?,?,?)",
                        (now(), dataset, target, source, outcome, rows, detail[:500]))
        self.db.commit()

    def last_ok(self, dataset, target):
        """When this dataset last saved data for this target (ISO time), or None."""
        row = self.db.execute(
            "SELECT MAX(at) FROM fetch_log WHERE dataset=? AND target=? AND outcome='ok'",
            (dataset, target)).fetchone()
        return row[0] if row else None

    def recent_failures(self, days=7):
        return self.db.execute(
            "SELECT at, dataset, target, source, detail FROM fetch_log "
            "WHERE outcome='failed' AND at >= datetime('now', ?) ORDER BY at DESC",
            (f"-{days} days",)).fetchall()
