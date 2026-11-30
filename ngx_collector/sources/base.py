"""Common interface every data source follows.

Each dataset method returns a list of plain dicts. A source that cannot provide a
dataset raises NotSupported (skipped quietly). A source that should work but
fails raises SourceError (logged, then the next source is tried).
"""
import os
import time

import requests


class NotSupported(Exception):
    """This source does not offer this dataset (or not on the current plan)."""


class SourceError(Exception):
    """This source should have worked but did not."""


class Source:
    name = "base"

    def __init__(self, settings, config):
        self.settings = settings or {}
        self.config = config
        self.session = requests.Session()
        self.session.headers["User-Agent"] = config.get("user_agent", "ngx-collector")
        self.delay = float(config.get("polite_delay_seconds", 3))
        self._last_request = 0.0

    # --- helpers ---------------------------------------------------------
    def api_key(self, required=True):
        env = self.settings.get("api_key_env")
        key = os.environ.get(env, "") if env else ""
        if required and not key:
            raise NotSupported(f"{self.name}: no API key in ${env}")
        return key

    def get(self, url, polite=False, **kwargs):
        if polite:
            wait = self.delay - (time.time() - self._last_request)
            if wait > 0:
                time.sleep(wait)
        kwargs.setdefault("timeout", 30)
        try:
            resp = self.session.get(url, **kwargs)
        except requests.RequestException as exc:
            raise SourceError(f"{self.name}: network error for {url}: {exc}") from exc
        finally:
            self._last_request = time.time()
        if resp.status_code >= 400:
            raise SourceError(f"{self.name}: HTTP {resp.status_code} for {url}: {resp.text[:200]}")
        return resp

    # --- datasets (override what the source supports) --------------------
    def daily_prices(self):
        """Today's price for every listed stock: symbol, date, close, change_pct, volume, ..."""
        raise NotSupported

    def price_history(self, symbol):
        """Daily OHLCV rows: symbol, date, open, high, low, close, volume."""
        raise NotSupported

    def dividends(self, symbol):
        """Rows: symbol, ex_date, amount, record_date, pay_date, type."""
        raise NotSupported

    def fx_rates(self):
        """Rows: date, currency, ngn_per_unit."""
        raise NotSupported

    def tbill_rates(self):
        """Rows: auction_date, tenor_days, stop_rate."""
        raise NotSupported

    def financials(self, symbol):
        """Rows: symbol, period, period_end, statement, item, value, unit."""
        raise NotSupported
