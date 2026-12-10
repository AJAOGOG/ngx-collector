"""Offline tests for the financials reader and the report agent."""
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

import yaml

from ngx_collector.sources.stockanalysis_fin import parse_statement, parse_statistics
from ngx_collector.store import Store
from ngx_reports import metrics as m
from ngx_reports.report import stock_report
from ngx_reports.scoring import classify

INCOME_HTML = """<table><thead><tr><th>Fiscal Year</th><th>TTM</th><th>FY 2025</th><th>FY 2024</th>
<th>FY 2023</th><th>FY 2022</th></tr></thead><tbody>
<tr><td>Period Ending</td><td>Jun '26 Jun 30, 2026</td><td>Dec '25 Dec 31, 2025</td><td>Dec '24 Dec 31, 2024</td>
<td>Dec '23 Dec 31, 2023</td><td>Dec '22 Dec 31, 2022</td></tr>
<tr><td><span>Revenue</span><span class="tip">Revenue Growth</span></td><td>5,818,126</td><td>5,204,436</td>
<td>3,360,000</td><td>2,470,000</td><td>2,010,000</td></tr>
<tr><td>Net Income</td><td>1,405,531</td><td>1,112,846</td><td>-400,000</td><td>-130,000</td><td>348,000</td></tr>
<tr><td>Earnings Per Share</td><td>67.03</td><td>53.07</td><td>-19.07</td><td>-6.2</td><td>17.1</td></tr>
<tr><td>Operating Margin</td><td>42.14%</td><td>39.95%</td><td>20%</td><td>25%</td><td>30%</td></tr>
<tr><td>FCF Margin</td><td>31.98%</td><td>31.95%</td><td>-</td><td>-</td><td>-</td></tr>
<tr><td>PE Ratio</td><td>12.13</td><td>9.63</td><td>-</td><td>-</td><td>-</td></tr>
<tr><td>Free Cash Flow</td><td>1,860,752</td><td>1,662,866</td><td>-</td><td>-</td><td>-</td></tr>
</tbody></table>"""

BALANCE_HTML = """<table><thead><tr><th>Fiscal Year</th><th>TTM</th><th>FY 2025</th></tr></thead><tbody>
<tr><td>Period Ending</td><td>Jun '26 Jun 30, 2026</td><td>Dec '25 Dec 31, 2025</td></tr>
<tr><td>Book Value Per Share</td><td>44.41</td><td>26.17</td></tr>
<tr><td>Total Common Shares Outstanding</td><td>20,956</td><td>20,970</td></tr></tbody></table>"""

STATS_HTML = "<table>" + "".join(
    f"<tr><td><a href='#'>{k}</a></td><td>{v}</td></tr>" for k, v in [
        ("Market Cap", "17.29T"), ("PE Ratio", "12.31"), ("Debt / Equity", "2.98"),
        ("Return on Equity (ROE)", "316.51%"), ("Payout Ratio", "29.85%"), ("Interest Coverage", "5.13"),
        ("Price Target", "1,079.48"), ("Float", "5.54B"), ("Analyst Count", "5"),
        ("Owned by Insiders (%)", "0.03%"), ("Lynch Fair Value", "Upgrade")]) + "</table>"


class FinancialsParser(unittest.TestCase):
    def test_statement(self):
        rows = parse_statement(INCOME_HTML, "MTNN", "income")
        rev = {r["period"]: r for r in rows if r["item"] == "Revenue"}
        self.assertEqual(rev["FY2025"]["value"], 5_204_436e6)
        self.assertEqual(rev["TTM"]["period_end"], "2026-06-30")
        eps = next(r for r in rows if r["item"] == "Earnings Per Share" and r["period"] == "TTM")
        self.assertEqual((eps["value"], eps["unit"]), (67.03, "NGN per share"))
        opm = next(r for r in rows if r["item"] == "Operating Margin" and r["period"] == "TTM")
        self.assertAlmostEqual(opm["value"], 0.4214)
        pe = next(r for r in rows if r["item"] == "PE Ratio" and r["period"] == "TTM")
        self.assertEqual(pe["unit"], "x")

    def test_statistics(self):
        rows = {r["item"]: r for r in parse_statistics(STATS_HTML, "MTNN")}
        self.assertEqual(rows["Market Cap"]["value"], 17.29e12)
        self.assertAlmostEqual(rows["Return on Equity (ROE)"]["value"], 3.1651)
        self.assertEqual(rows["Price Target"]["value"], 1079.48)
        self.assertNotIn("Lynch Fair Value", rows)


class ReportAgent(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        path = str(Path(self.tmp.name) / "t.db")
        s = Store(path)
        today = date(2026, 11, 30)
        hist = []
        for i in range(60):
            d = (today - timedelta(days=60 - i)).isoformat()
            hist.append({"symbol": "MTNN", "date": d, "open": None, "high": None, "low": None,
                         "close": 700 + i, "volume": 1e6})
        s.save("price_history", hist, "stockanalysis")
        s.save("daily_prices", [{"symbol": "MTNN", "date": today.isoformat(), "close": 760,
                                 "volume": 1e6, "market_cap": 760 * 20.956e9, "sector": "ICT"}], "ngnmarket")
        s.save("dividends", [{"symbol": "MTNN", "ex_date": f"{y}-04-09", "amount": a} for y, a in
                             [(2021, 10), (2022, 14), (2023, 15.6), (2024, 18), (2025, 20), (2026, 41)]],
               "stockanalysis")
        s.save("financials", parse_statement(INCOME_HTML, "MTNN", "income")
               + parse_statement(BALANCE_HTML, "MTNN", "balance") + parse_statistics(STATS_HTML, "MTNN"),
               "stockanalysis_fin")
        self.db, self.today = sqlite3.connect(path), today
        self.cfg = yaml.safe_load(Path("report_config.yaml").read_text())

    def tearDown(self):
        self.tmp.cleanup()

    def test_report_without_research_is_unclassified(self):
        data = m.load(self.db, "MTNN")
        md, row = stock_report("MTNN", data, None, self.cfg, self.today, None)
        self.assertEqual(row["label"], "Not enough data to classify")
        self.assertIn("P/E multiples", md)
        self.assertIn("GUESS", md)
        self.assertGreater(row["coverage"], 50)
        self.assertIsNotNone(row["base_value"])

    def test_missing_data_earns_no_points(self):
        data = m.load(self.db, "MTNN")
        data["financials"] = []
        _, row = stock_report("MTNN", data, None, self.cfg, self.today, None)
        _, full = stock_report("MTNN", m.load(self.db, "MTNN"), None, self.cfg, self.today, None)
        self.assertLess(row["score"], full["score"])
        self.assertLess(row["coverage"], full["coverage"])

    def test_research_notes_count_until_stale(self):
        research = {"reviewed": "2026-11-01", "dimensions": {
            k: {"points": 5, "max": 10, "why": "test", "sources": [{"title": "t", "url": "u", "date": "d"}]}
            for k in ("business", "management", "industry", "growth_catalysts", "macro", "risk_flags", "ownership")}}
        data = m.load(self.db, "MTNN")
        _, fresh = stock_report("MTNN", data, research, self.cfg, self.today, None)
        _, stale = stock_report("MTNN", data, research, self.cfg, date(2027, 6, 1), None)
        self.assertGreaterEqual(fresh["coverage"], 90)
        self.assertNotEqual(fresh["label"], "Not enough data to classify")
        self.assertLess(stale["coverage"], fresh["coverage"])

    def test_valuation_can_override_quality(self):
        label, why = classify(80, 90, -0.30, self.cfg)
        self.assertEqual(label, "Hold/Monitor")
        self.assertEqual(classify(80, 90, 0.2, self.cfg)[0], "Buy Candidate")
        self.assertEqual(classify(80, 60, 0.2, self.cfg)[0], "Not enough data to classify")


class BankModel(ReportAgent):
    SRC = [{"title": "t", "url": "u", "date": "2026-11-01"}]

    def notes(self, restricted=False, car=0.26, period_end="2026-09-30"):
        fig = lambda v: {"value": v, "period": "9M 2026", "period_end": period_end, "sources": self.SRC}  # noqa: E731
        return {"reviewed": "2026-11-20",
                "figures": {"capital_adequacy_ratio": fig(car), "npl_ratio": fig(0.04),
                            "cost_to_income": fig(0.35)},
                "dividend_restriction": {"restricted": restricted, "why": "test", "sources": self.SRC}}

    def test_bank_checks_replace_generic_ones(self):
        data = m.load(self.db, "MTNN")
        md, row = stock_report("MTNN", data, None, self.cfg, self.today, None, self.notes())
        self.assertEqual(row["model"], "bank")
        for name in ("Capital adequacy ratio: 4/4", "Non-performing loan ratio: 2/3", "Cost-to-income ratio: 3/3",
                     "Free to pay dividends (no CBN or legal hold): 2/2", "[reported figure]"):
            self.assertIn(name, md)
        for gone in ("Debt to equity", "Free cash flow margin", "Operating margin", "Interest cover"):
            self.assertNotIn(gone, md)
        _, generic = stock_report("MTNN", data, None, self.cfg, self.today, None)
        self.assertEqual(generic["model"], "generic")

    def test_bank_weights_still_add_to_100(self):
        from ngx_reports.scoring import score
        dims, *_ = score(m.load(self.db, "MTNN"), None, self.cfg, self.today, None, self.notes())
        for d in dims:
            self.assertEqual(sum(c.max for c in d.checks), d.weight, d.key)

    def test_old_figures_stop_counting(self):
        data = m.load(self.db, "MTNN")
        _, fresh = stock_report("MTNN", data, None, self.cfg, self.today, None, self.notes())
        _, old = stock_report("MTNN", data, None, self.cfg, self.today, None, self.notes(period_end="2024-12-31"))
        self.assertLess(old["coverage"], fresh["coverage"])
        _, none = stock_report("MTNN", data, None, self.cfg, self.today, None, {})
        self.assertLess(none["score"], fresh["score"])

    def test_dividend_hold_and_weak_capital_cap_the_label(self):
        self.assertEqual(classify(80, 90, 0.2, self.cfg, [("Hold/Monitor", "held")])[0], "Hold/Monitor")
        self.assertEqual(classify(55, 90, 0.2, self.cfg, [("Hold/Monitor", "held")])[0], "Hold/Monitor (weak case)")
        from ngx_reports.scoring import score
        data = m.load(self.db, "MTNN")
        *_, x = score(data, None, self.cfg, self.today, None, self.notes(restricted=True, car=0.12))
        self.assertEqual([c[0] for c in x["caps"]], ["Hold/Monitor", "Hold/Monitor (weak case)"])

    def test_no_dividend_earns_no_payout_points(self):
        data = m.load(self.db, "MTNN")
        data["dividends"] = [d for d in data["dividends"] if d["ex_date"] < "2025-01-01"]
        md, _ = stock_report("MTNN", data, None, self.cfg, self.today, None, self.notes())
        self.assertIn("Dividend covered by earnings (payout ratio): 0/3", md)

    def test_cost_of_risk(self):
        from ngx_reports import banks
        rows = [{"item": "Provision for Credit Losses", "period": "TTM", "value": 20.0, "source": "s",
                 "period_end": "2026-09-30"},
                {"item": "Gross Loans", "period": "TTM", "value": 1100.0, "source": "s", "period_end": "2026-09-30"},
                {"item": "Gross Loans", "period": "FY2025", "value": 900.0, "source": "s", "period_end": "2025-12-31"}]
        f = banks.cost_of_risk({"financials": rows})
        self.assertAlmostEqual(f.value, 0.02)
        self.assertIsNone(banks.justified_pb(0.10, 0.25, 0.10))
        self.assertAlmostEqual(banks.justified_pb(0.30, 0.25, 0.10), 4 / 3)


class TbillFeed(unittest.TestCase):
    ITEMS = [
        {"auctionDate": "November-25-2026", "securityType": "NTB", "tenor": "364", "auction": "Primary Market",
         "rate": "16.6000", "trueYield": "0.0000"},
        {"auctionDate": "November-25-2026", "securityType": "NTB", "tenor": "91DAY", "auction": "Primary Market",
         "rate": "16.0000"},
        {"auctionDate": "November-11-2026", "securityType": "NTB", "tenor": "182 DAY", "auction": "Primary Market",
         "rate": "15.7900"},
        {"auctionDate": "March-26-2001", "securityType": "CBN Certificate", "tenor": "180", "rate": "19.0"},
        {"auctionDate": "bad", "securityType": "NTB", "tenor": "91", "rate": "1"},
    ]

    def test_parse_and_benchmark(self):
        from ngx_collector.sources.cbn import parse_ntb
        rows = parse_ntb(self.ITEMS)
        self.assertEqual(len(rows), 3)
        self.assertIn({"auction_date": "2026-11-25", "tenor_days": 364, "stop_rate": 16.6}, rows)
        with tempfile.TemporaryDirectory() as tmp:
            s = Store(str(Path(tmp) / "t.db"))
            s.save("tbill_rates", rows, "cbn")
            b = m.tbill_benchmark(s.db)
            self.assertEqual(b.as_of, "2026-11-25")
            self.assertAlmostEqual(b.value, 0.166 / (1 - 0.166), places=6)   # discount rate -> yield
            s.db.close()


class Email(unittest.TestCase):
    def test_build(self):
        from ngx_reports.emailer import build, md_to_html
        html = md_to_html("# T\n\n| a | b |\n|---|---|\n| **1** | [x](x.md) |\n\n- one\n- two")
        self.assertIn("<table", html)
        self.assertIn("<b>1</b>", html)
        self.assertIn("<li>two</li>", html)
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "README.md").write_text("# Summary\n")
            (d / "MTNN.md").write_text("# MTNN\n")
            msg = build(d, ["MTNN", "NOPE"], date(2026, 12, 14), "https://github.com/o/r")
            names = [p.get_filename() for p in msg.iter_attachments()]
            self.assertEqual(names, ["MTNN.html"])
            self.assertIn("Mon 14 Dec 2026", msg["Subject"])


if __name__ == "__main__":
    unittest.main()
