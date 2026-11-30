"""EODHD (paid, from about $20/month). NGX exchange code: XNSA.

Off by default. Switch on in config.yaml and set EODHD_API_KEY.
Note: EODHD says its NGX prices may not come straight from the exchange feed.
"""
from .base import Source

BASE = "https://eodhd.com/api"


class Eodhd(Source):
    name = "eodhd"

    def _json(self, path, **params):
        params.update(api_token=self.api_key(), fmt="json")
        return self.get(f"{BASE}{path}", params=params).json()

    def daily_prices(self):
        return [{"symbol": r["code"], "date": r["date"], "close": r["close"],
                 "change_pct": r.get("change_p"), "volume": r.get("volume"),
                 "market_cap": None, "sector": None}
                for r in self._json("/eod-bulk-last-day/XNSA")]

    def price_history(self, symbol):
        return [{"symbol": symbol, "date": r["date"], "open": r["open"], "high": r["high"],
                 "low": r["low"], "close": r["close"], "volume": r["volume"]}
                for r in self._json(f"/eod/{symbol}.XNSA")]

    def dividends(self, symbol):
        return [{"symbol": symbol, "ex_date": r["date"], "amount": r.get("value"),
                 "record_date": r.get("recordDate"), "pay_date": r.get("paymentDate"), "type": "Cash"}
                for r in self._json(f"/div/{symbol}.XNSA")]

    def fx_rates(self):
        out = []
        for cur in ("USD", "GBP", "EUR"):
            r = self._json(f"/real-time/{cur}NGN.FOREX")
            out.append({"date": None, "currency": cur, "ngn_per_unit": r.get("close")})
        return out
