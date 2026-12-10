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
<tr><td>Operating Cash Flow</td><td>2,500,000</td><td>2,200,000</td><td>-</td><td>-</td><td>-</td></tr>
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
        ("Owned by Insiders (%)", "0.03%"), ("Lynch Fair Value", "Upgrade"),
        ("Return on Invested Capital (ROIC)", "45.2%"), ("Weighted Average Cost of Capital (WACC)", "18.1%"),
        ("Piotroski F-Score", "7"), ("Altman Z-Score", "2.1"), ("EV / EBITDA", "5.6"),
        ("FCF Payout Ratio", "35.5%"), ("Shares Change (YoY)", "-0.06%"), ("Shares Outstanding", "20.96B")]) + "</table>"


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
        self.assertIn("Dividend covered by earnings (EPS / dividend): 0/3", md)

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


class UpgradeChecks(ReportAgent):
    """Sector P/E, dividend model, currency conversion, fund model and portfolio fit."""

    def test_page_currency_is_read(self):
        html = "<p>Financials in millions USD. Fiscal year is January - December.</p>" + INCOME_HTML
        rows = parse_statement(html, "SEPLAT", "income")
        rev = next(r for r in rows if r["item"] == "Revenue" and r["period"] == "FY2025")
        eps = next(r for r in rows if r["item"] == "Earnings Per Share" and r["period"] == "TTM")
        self.assertEqual((rev["unit"], rev["value"]), ("USD", 5_204_436e6))
        self.assertEqual(eps["unit"], "USD per share")
        self.assertEqual(parse_statement(INCOME_HTML, "MTNN", "income")[0]["unit"], "NGN")

    def test_other_listing_is_used_for_statements(self):
        from ngx_collector.sources.stockanalysis_fin import StockAnalysisFinancials
        src = StockAnalysisFinancials({"statement_listing": {"SEPLAT": "lon/SEPL"}}, {})
        urls = []

        class R:
            text = "<p>Financials in millions USD.</p>" + INCOME_HTML

        src.get = lambda url, polite=False: (urls.append(url), R())[1]
        src._statement_page("SEPLAT", "financials")
        self.assertEqual(urls, ["https://stockanalysis.com/quote/lon/SEPL/financials/"])

    def test_dollar_statements_become_naira(self):
        self.db.execute("INSERT INTO fx_rates VALUES ('2026-11-30', 'USD', 1500.0, 'ngnmarket', 'x')")
        rows = [{"statement": "income", "item": "Earnings Per Share", "value": 0.02, "unit": "USD per share",
                 "source": "s"},
                {"statement": "income", "item": "Revenue", "value": 2e9, "unit": "NGN", "source": "s"},
                {"statement": "statistics", "item": "Market Cap", "value": 1e12, "unit": "NGN", "source": "s"}]
        note = m.to_naira(self.db, rows, "ETI", override="USD")
        self.assertAlmostEqual(rows[0]["value"], 30.0)            # USD row converted
        self.assertEqual(rows[1]["value"], 3e12)                  # old row wrongly labelled NGN, override applies
        self.assertEqual(rows[2]["value"], 1e12)                  # statistics page is already in naira
        self.assertIn("USD", note)
        rows = [{"statement": "income", "item": "Revenue", "value": 2e9, "unit": "GHS", "source": "s"}]
        m.to_naira(self.db, rows, "X")
        self.assertIsNone(rows[0]["value"])                       # no rate: never mix currencies

    def test_sector_pe_quartiles(self):
        from ngx_reports import peers
        mk = lambda eps, sector: {"latest": {"close": 100, "source": "s", "date": "d", "sector": sector},  # noqa: E731
                                  "financials": [{"item": "Earnings Per Share", "period": "TTM", "value": eps,
                                                  "source": "s", "period_end": "d"}]}
        data = {f"C{i}": mk(100 / pe, "CONSUMER GOODS") for i, pe in enumerate([4, 6, 8, 10, 12])}
        data["U1"] = mk(10, "UTILITIES")
        data["L1"] = mk(-1, "CONSUMER GOODS")                     # loss-makers are left out
        p = peers.build(data, self.cfg)
        cg = p["groups"]["Consumer Goods"]
        self.assertEqual((cg["n"], cg["base"], cg["bear"], cg["bull"]), (5, 8, 6, 10))
        self.assertTrue(p["groups"]["Utilities"]["borrowed"])     # one stock: uses the whole market

    def test_dividend_model(self):
        from ngx_reports.scoring import two_stage_ddm
        # With no near-term premium it is the Gordon model: 10 x 1.1 / (0.2 - 0.1) = 110.
        self.assertAlmostEqual(two_stage_ddm(10, 0.10, 0.10, 0.20, 5), 110, places=6)
        self.assertGreater(two_stage_ddm(10, 0.20, 0.10, 0.20, 5), 110)

    def test_no_dividend_caps_the_label_and_growth(self):
        from ngx_reports.scoring import score
        data = m.load(self.db, "MTNN")
        data["dividends"] = [d for d in data["dividends"] if d["ex_date"] < "2025-06-01"]
        dims, *_, x = score(data, None, self.cfg, self.today)
        self.assertIn("Hold/Monitor (weak case)", [c[0] for c in x["caps"]])
        g = next(c for d in dims for c in d.checks if c.name.startswith("Dividend per share growth"))
        self.assertEqual(g.points, 0)

    def fund_notes(self):
        src = [{"title": "t", "url": "u", "date": "2026-11-01"}]
        return {"kind": "reit", "figures": {
            "nav_per_unit": {"value": 950.0, "period": "Q3", "period_end": "2026-09-30", "sources": src},
            "occupancy": {"value": 0.96, "period": "Q3", "period_end": "2026-09-30", "sources": src}}}

    def test_fund_model(self):
        from ngx_reports.scoring import score
        data = m.load(self.db, "MTNN")
        dims, total, cov, val, x = score(data, None, self.cfg, self.today, None, None, "MTNN", self.fund_notes())
        self.assertEqual(x["model"], "fund")
        for d in dims:
            self.assertEqual(sum(c.max for c in d.checks), d.weight, d.key)
        pnav = next(c for d in dims for c in d.checks if c.name.startswith("Price / net asset value"))
        self.assertIn("0.80x", pnav.detail)                       # 760 / 950
        self.assertEqual(pnav.points, 6)
        self.assertIn("net asset value", val["base_how"])

    def test_portfolio_fit(self):
        _, row = stock_report("MTNN", m.load(self.db, "MTNN"), None, self.cfg, self.today, None)
        self.assertTrue(0 <= row["fit"] <= 10)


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


class Opportunities(unittest.TestCase):
    def test_find(self):
        from ngx_reports.opportunities import find, opportunities_section
        today = date(2026, 12, 14)
        tb = m.Fact(0.20, "cbn", "2026-12-09")
        rows = [
            {"symbol": "CHEAP", "price": 80, "base_value": 100, "mos": 0.25, "score": 66, "coverage": 90,
             "label": "Hold/Monitor", "yield": 0.05, "upcoming": []},
            {"symbol": "NEAR", "price": 92, "base_value": 100, "mos": 0.087, "score": 55, "coverage": 90,
             "label": "Hold/Monitor", "upcoming": []},
            {"symbol": "DIV", "price": 100, "base_value": 50, "mos": -0.5, "score": 61, "coverage": 90,
             "label": "Hold/Monitor", "yield": 0.22,
             "upcoming": [{"ex_date": "2026-12-21", "amount": 5.0, "pay_date": "2027-01-05"},
                          {"ex_date": "2026-12-14", "amount": 1.0, "pay_date": "2027-01-05"}]},
            {"symbol": "REIT", "price": 70, "base_value": None, "mos": None, "score": 50, "coverage": 65,
             "label": "Hold/Monitor (weak case)", "nav": 100, "upcoming": []},
            {"symbol": "BAD", "price": 10, "base_value": 50, "mos": 4.0, "score": 50, "coverage": 70,
             "label": "Hold/Monitor", "upcoming": []},
            {"symbol": "DROP", "price": 85, "base_value": 60, "mos": -0.3, "score": 62, "coverage": 90,
             "label": "Hold/Monitor", "upcoming": []},
        ]
        history = [{"date": "2026-12-07", "symbol": "DROP", "score": "62", "label": "Hold/Monitor", "price": "100"},
                   {"date": "2026-12-07", "symbol": "CHEAP", "score": "55", "label": "Hold/Monitor (weak case)",
                    "price": "80"}]
        items, odd = find(rows, history, today, tb)
        cats = {(o[1], o[2]) for o in items}
        self.assertIn(("CHEAP", "Buy zone"), cats)
        self.assertIn(("NEAR", "Close to the buy zone"), cats)
        self.assertIn(("REIT", "Below net asset value"), cats)
        self.assertIn(("DROP", "Sharp fall in a good stock"), cats)
        self.assertIn(("CHEAP", "Upgraded"), cats)
        divs = [o for o in items if o[1] == "DIV" and o[2] == "Dividend to catch"]
        self.assertEqual(len(divs), 1)                       # the ex-date today has passed its buy-by day
        self.assertIn("Buy by Fri 18 Dec", divs[0][4])
        self.assertIn("above the T-bill yield", divs[0][4])
        self.assertEqual(odd, ["BAD"])
        md = "\n".join(opportunities_section(rows, history, today, tb, {}))
        self.assertTrue(md.index("Buy zone") < md.index("Dividend to catch"))


class Alerts(unittest.TestCase):
    def test_new_items_and_email(self):
        from ngx_reports.alerts import build, new_items
        items = [{"priority": 1, "symbol": "A", "category": "Buy zone", "key": "A|buy", "text": "**A**: cheap"},
                 {"priority": 2, "symbol": "B", "category": "Dividend to catch", "key": "B|div|2026-12-21",
                  "text": "**B**: dividend"},
                 {"priority": 7, "symbol": "C", "category": "High dividend yield", "key": "C|yield", "text": "c"}]
        fresh = new_items(items, {"A|buy": "2026-12-01"}, {"Buy zone", "Dividend to catch"})
        self.assertEqual([i["key"] for i in fresh], ["B|div|2026-12-21"])
        msg = build(fresh, "2026-12-10", date(2026, 12, 10), "https://github.com/o/r")
        self.assertIn("1 new opportunity", msg["Subject"])
        body = msg.get_body(("plain",)).get_content()
        self.assertIn("dividend", body)
        self.assertIn("reports/latest/README.md", body)


if __name__ == "__main__":
    unittest.main()
