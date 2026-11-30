"""Offline tests. Network calls are replaced with saved sample responses shaped
like the providers' documented formats (Nov 2026)."""
import json
import os
import tempfile
import unittest
from unittest import mock

from ngx_collector.collector import Collector
from ngx_collector.sources.base import Source, SourceError
from ngx_collector.sources.dmo import parse_auction_text
from ngx_collector.store import Store

HISTORY_HTML = """<table><thead><tr><th>Date</th><th>Open</th><th>High</th><th>Low</th><th>Close</th>
<th>Adj. Close</th><th>Change</th><th>Volume</th></tr></thead><tbody>
<tr><td>Oct 23, 2026</td><td>152.50</td><td>152.50</td><td>152.50</td><td>152.50</td><td>152.50</td><td>-</td><td>1,081,682</td></tr>
<tr><td>Oct 22, 2026</td><td>152.50</td><td>152.50</td><td>152.50</td><td>152.50</td><td>152.50</td><td>-4.69%</td><td>2,334,098</td></tr>
</tbody></table>"""

DIVIDEND_HTML = """<table><thead><tr><th>Ex-Dividend Date</th><th>Cash Amount</th><th>Record Date</th><th>Pay Date</th></tr></thead>
<tbody><tr><td>Jul 30, 2026</td><td>1.300 NGN</td><td>Jul 30, 2026</td><td>Aug 5, 2026</td></tr>
<tr><td>Apr 13, 2026</td><td>2.000 NGN</td><td>Apr 10, 2026</td><td>Apr 29, 2026</td></tr></tbody></table>"""

COMPANIES = {"success": True, "data": [
    {"symbol": "DANGCEM", "current_price": 302.5, "price_change_percent": 0.83, "volume": 1284729,
     "market_cap": 5.15e12, "sector": "Industrial Goods", "last_updated": "2026-11-27T14:30:00.000Z"},
    {"symbol": "MTNN", "current_price": 250.0, "price_change_percent": -1.2, "volume": 900000,
     "market_cap": 5.0e12, "sector": "ICT", "last_updated": "2026-11-27T14:30:00.000Z"}],
    "meta": {"plan": "free"}}

FOREX = {"success": True, "data": {"target": "NGN", "date": "2026-11-27", "rates": [
    {"currency": "USD", "rate": 1450.5, "last_updated": "2026-11-27"}]}}


class FakeResp:
    def __init__(self, text="", status=200, ctype="text/html"):
        self.text, self.status_code = text, status
        self.headers = {"Content-Type": ctype}
        self.content = text.encode()

    def json(self):
        return json.loads(self.text)


def fake_get(self, url, polite=False, **kw):
    if "api.ngnmarket.com" in url:
        if url.endswith("/companies"):
            return FakeResp(json.dumps(COMPANIES))
        if url.endswith("/forex/current"):
            return FakeResp(json.dumps(FOREX))
        raise SourceError("not mocked")
    if url.endswith("/history/"):
        return FakeResp(HISTORY_HTML)
    if url.endswith("/dividend/"):
        return FakeResp(DIVIDEND_HTML)
    raise SourceError(f"offline test: {url}")


CONFIG = {
    "user_agent": "test", "polite_delay_seconds": 0, "watchlist": ["NGXGROUP"],
    "sources": {"ngnmarket": {"enabled": True, "api_key_env": "NGNMARKET_API_KEY", "plan": "free"},
                "stockanalysis": {"enabled": True}, "dmo": {"enabled": True},
                "ngx_official": {"enabled": True, "api_key_env": "NGX_API_KEY", "base_url": ""},
                "eodhd": {"enabled": True, "api_key_env": "EODHD_API_KEY"}},
    "datasets": {"daily_prices": ["ngnmarket", "ngx_official", "eodhd"],
                 "price_history": ["stockanalysis", "ngnmarket", "ngx_official", "eodhd"],
                 "dividends": ["stockanalysis", "ngnmarket", "ngx_official", "eodhd"],
                 "fx_rates": ["ngnmarket", "eodhd"], "tbill_rates": ["dmo"]},
}


@mock.patch.object(Source, "get", fake_get)
@mock.patch.dict(os.environ, {"NGNMARKET_API_KEY": "ngm_live_test"}, clear=False)
class CollectorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.tmp.name, "t.db"))

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def run_ds(self, *ds, config=CONFIG):
        return {(d, t): (s, n) for d, t, s, n in Collector(config, self.store).run(list(ds))}

    def test_free_sources_fill_every_dataset_but_tbills(self):
        out = self.run_ds("daily_prices", "price_history", "dividends", "fx_rates", "tbill_rates")
        self.assertEqual(out[("daily_prices", "all")], ("ngnmarket", 2))
        self.assertEqual(out[("price_history", "NGXGROUP")], ("stockanalysis", 2))
        self.assertEqual(out[("dividends", "NGXGROUP")], ("stockanalysis", 2))
        self.assertEqual(out[("fx_rates", "all")], ("ngnmarket", 1))
        self.assertEqual(out[("tbill_rates", "all")], (None, 0))  # DMO offline here

    def test_rows_are_stored_with_their_source(self):
        self.run_ds("dividends")
        row = self.store.db.execute(
            "SELECT ex_date, amount, record_date, pay_date, source FROM dividends ORDER BY ex_date DESC").fetchone()
        self.assertEqual(row, ("2026-07-30", 1.3, "2026-07-30", "2026-08-05", "stockanalysis"))

    def test_falls_back_when_first_source_breaks(self):
        cfg = dict(CONFIG, datasets=dict(CONFIG["datasets"], price_history=["dmo", "stockanalysis"]))
        out = self.run_ds("price_history", config=cfg)
        self.assertEqual(out[("price_history", "NGXGROUP")][0], "stockanalysis")

    def test_paid_sources_without_keys_are_skipped_not_failed(self):
        cfg = dict(CONFIG, datasets=dict(CONFIG["datasets"], daily_prices=["eodhd", "ngx_official", "ngnmarket"]))
        out = self.run_ds("daily_prices", config=cfg)
        self.assertEqual(out[("daily_prices", "all")][0], "ngnmarket")
        outcomes = dict(self.store.db.execute(
            "SELECT source, outcome FROM fetch_log WHERE dataset='daily_prices'").fetchall())
        self.assertEqual(outcomes["eodhd"], "skipped")
        self.assertEqual(outcomes["ngx_official"], "skipped")

    def test_free_plan_does_not_call_paid_ngnmarket_endpoints(self):
        cfg = dict(CONFIG, datasets=dict(CONFIG["datasets"], dividends=["ngnmarket"]))
        self.run_ds("dividends", config=cfg)
        detail = self.store.db.execute(
            "SELECT outcome, detail FROM fetch_log WHERE source='ngnmarket'").fetchone()
        self.assertEqual(detail[0], "skipped")
        self.assertIn("starter", detail[1])

    def test_failures_are_reported(self):
        self.run_ds("tbill_rates")
        self.assertTrue(self.store.recent_failures())


@mock.patch.object(Source, "get", fake_get)
@mock.patch.dict(os.environ, {"NGNMARKET_API_KEY": "ngm_live_test"}, clear=False)
class AutoWatchlistTest(unittest.TestCase):
    def test_discover_adds_dividend_payers(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(os.path.join(tmp, "t.db"))
            cfg = dict(CONFIG, watchlist=["VITAFOAM"],
                       auto_watchlist={"dividend_payers": True, "paid_within_years": 2})
            c = Collector(cfg, store)
            c.run(["daily_prices"])
            c.discover()
            self.assertEqual(c.watchlist(), ["VITAFOAM", "DANGCEM", "MTNN"])
            store.db.close()


class DmoParseTest(unittest.TestCase):
    def test_reads_stop_rates(self):
        text = ("NTB AUCTION RESULT 04/12/2025\nTenor Offer Subscription Allotment Stop Rate\n"
                "91 Day 50.00 120.5 50.00 15.30%\n182 Day 60.00 90.1 60.00 15.50%\n364 Day 600.00 2100.0 709.62 17.50%")
        rows = parse_auction_text(text)
        self.assertEqual([(r["tenor_days"], r["stop_rate"]) for r in rows], [(91, 15.3), (182, 15.5), (364, 17.5)])
        self.assertEqual(rows[0]["auction_date"], "2025-12-04")


if __name__ == "__main__":
    unittest.main()
