"""Runs each dataset through its source list, first working source wins."""
from datetime import datetime, timedelta, timezone

from .sources import REGISTRY
from .sources.base import NotSupported, SourceError

PER_SYMBOL = {"price_history", "dividends", "financials"}
# Datasets that change slowly: refetched only when older than this many days (config can override).
REFRESH_DAYS = {"financials": 7}


class Collector:
    def __init__(self, config, store):
        self.config = config
        self.store = store
        self.sources = {}
        for name, settings in config.get("sources", {}).items():
            if settings and settings.get("enabled") and name in REGISTRY:
                self.sources[name] = REGISTRY[name](settings, config)

    def _try(self, dataset, target, call):
        """Try each enabled source in order. Returns (source, rows) or (None, [])."""
        for name in self.config["datasets"].get(dataset, []):
            src = self.sources.get(name)
            if src is None:
                continue
            try:
                rows = call(src)
            except NotSupported as exc:
                self.store.log(dataset, target, name, "skipped", detail=str(exc))
                continue
            except (SourceError, Exception) as exc:  # one bad source must not stop the run
                self.store.log(dataset, target, name, "failed", detail=f"{type(exc).__name__}: {exc}")
                continue
            if not rows:
                self.store.log(dataset, target, name, "failed", detail="returned no rows")
                continue
            n = self.store.save(dataset, rows, name)
            self.store.log(dataset, target, name, "ok", rows=n)
            return name, rows
        self.store.log(dataset, target, "-", "failed", detail="every source failed or was off")
        return None, []

    def _fresh(self, dataset, target):
        days = (self.config.get("refresh_days") or {}).get(dataset, REFRESH_DAYS.get(dataset))
        last = self.store.last_ok(dataset, target) if days else None
        if not last:
            return False
        return datetime.fromisoformat(last) > datetime.now(timezone.utc) - timedelta(days=days)

    def watchlist(self):
        """Your named stocks plus every stock that paid a dividend recently (auto_watchlist)."""
        named = [s.upper() for s in self.config.get("watchlist", [])]
        auto = self.config.get("auto_watchlist") or {}
        if not auto.get("dividend_payers"):
            return named
        years = int(auto.get("paid_within_years", 2))
        rows = self.store.db.execute(
            "SELECT DISTINCT symbol FROM dividends WHERE ex_date >= date('now', ?) ORDER BY symbol",
            (f"-{years} years",)).fetchall()
        return list(dict.fromkeys(named + [r[0] for r in rows]))

    def discover(self):
        """Check every listed stock for dividends, so new payers join the watchlist."""
        symbols = [r[0] for r in self.store.db.execute(
            "SELECT DISTINCT symbol FROM daily_prices ORDER BY symbol").fetchall()]
        return self.run(["dividends"], symbols)

    def run(self, datasets=None, symbols=None):
        datasets = datasets or list(self.config["datasets"])
        symbols = symbols or self.watchlist()
        summary = []
        for ds in datasets:
            if ds in PER_SYMBOL:
                for sym in symbols:
                    if self._fresh(ds, sym):
                        summary.append((ds, sym, "already fresh", 0))
                        continue
                    src, rows = self._try(ds, sym, lambda s, sym=sym, ds=ds: getattr(s, ds)(sym))
                    summary.append((ds, sym, src, len(rows)))
            else:
                src, rows = self._try(ds, "all", lambda s, ds=ds: getattr(s, ds)())
                summary.append((ds, "all", src, len(rows)))
        return summary
