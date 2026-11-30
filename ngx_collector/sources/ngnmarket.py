"""NGN Market API (https://docs.ngnmarket.com). Free tier: 3,000 calls/month, 30/minute.

Free endpoints used: /companies (all prices, 1 call per 200 stocks), /forex/current.
Paid endpoints (chart history, dividends) switch on by raising `plan` in config.yaml.
"""
from datetime import date

from .base import NotSupported, Source, SourceError

BASE = "https://api.ngnmarket.com/v1"
PLAN_ORDER = ["free", "hobby", "starter", "pro", "business"]


def _first(d, *keys):
    for k in keys:
        if d.get(k) is not None:
            return d[k]
    return None


class NgnMarket(Source):
    name = "ngnmarket"

    def _needs(self, plan):
        have = self.settings.get("plan", "free")
        if PLAN_ORDER.index(have) < PLAN_ORDER.index(plan):
            raise NotSupported(f"ngnmarket: needs the {plan} plan (config says {have})")

    def _call(self, path, params=None):
        key = self.api_key()
        resp = self.get(f"{BASE}{path}", params=params,
                        headers={"Authorization": f"Bearer {key}"})
        body = resp.json()
        if not body.get("success", False):
            err = body.get("error", {})
            if err.get("code") == "PLAN_REQUIRED":
                raise NotSupported(f"ngnmarket: {err.get('message')}")
            raise SourceError(f"ngnmarket: {err.get('code')}: {err.get('message')}")
        return body["data"]

    @staticmethod
    def _items(data):
        if isinstance(data, list):
            return data
        for k in ("companies", "items", "data", "results"):
            if isinstance(data.get(k), list):
                return data[k]
        raise SourceError("ngnmarket: unexpected /companies response shape")

    def daily_prices(self):
        rows, page = [], 1
        today = date.today().isoformat()
        while True:
            items = self._items(self._call("/companies", {"page": page, "limit": 200, "sort": "symbol", "order": "asc"}))
            for it in items:
                close = _first(it, "current_price", "price", "close")
                if it.get("symbol") is None or close is None:
                    continue
                rows.append({
                    "symbol": it["symbol"].upper(),
                    "date": (_first(it, "last_updated", "updated_at") or today)[:10],
                    "close": float(close),
                    "change_pct": _first(it, "price_change_percent", "change_percent"),
                    "volume": _first(it, "volume"),
                    "market_cap": _first(it, "market_cap"),
                    "sector": _first(it, "sector"),
                })
            if len(items) < 200 or page >= 5:
                break
            page += 1
        if not rows:
            raise SourceError("ngnmarket: /companies returned no prices")
        return rows

    def fx_rates(self):
        data = self._call("/forex/current")
        return [{"date": (r.get("last_updated") or data.get("date") or "")[:10] or None,
                 "currency": r["currency"], "ngn_per_unit": float(r["rate"])}
                for r in data.get("rates", [])]

    def price_history(self, symbol):
        self._needs("hobby")
        data = self._call(f"/companies/{symbol}/chart", {"period": "1y", "format": "detailed"})
        return [{"symbol": symbol, "date": r["date"], "open": r.get("open"), "high": r.get("high"),
                 "low": r.get("low"), "close": r["close"], "volume": r.get("volume")}
                for r in data.get("data", []) if r.get("close") is not None]

    def dividends(self, symbol):
        self._needs("starter")
        data = self._call(f"/companies/{symbol}/dividends", {"limit": 100})
        return [{"symbol": symbol,
                 "ex_date": d.get("ex_dividend_date"),
                 "amount": _first(d, "dividend", "cash_amount"),
                 "record_date": None,
                 "pay_date": _first(d, "payment_date", "pay_date"),
                 "type": d.get("type")}
                for d in data.get("dividends", [])]
