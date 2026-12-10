"""Company financial statements and key statistics from stockanalysis.com (S&P Global data).

Reads four public pages per stock: income statement, balance sheet, cash flow and statistics.
Statements are usually "in millions NGN", but some companies report in another currency (Ecobank,
Seplat and Airtel Africa use US dollars). The page says which ("Financials in millions USD"), so the
currency is read from the page and saved in the unit column ("NGN", "USD", "USD per share"); amounts
are saved in whole units of that currency. The report converts them to naira.

Seplat and Airtel Africa have no statement pages under their NGX code. Their statements are read
from their London listing instead (`statement_listing:` in config.yaml); the statistics page still
comes from the NGX listing, so its prices and ratios stay in naira. Percentages are saved as
fractions (12.5% -> 0.125). Financial figures only change each quarter, so the collector
fetches them at most once every `financials_refresh_days` (config.yaml).
"""
import re

from bs4 import BeautifulSoup

from .base import NotSupported, SourceError
from .stockanalysis import StockAnalysis

PAGES = {
    "income": "financials",
    "balance": "financials/balance-sheet",
    "cashflow": "financials/cash-flow-statement",
}
UNITS_RE = re.compile(r"in (thousands|millions|billions) ([A-Z]{3})\b")
SCALE = {"thousands": 1e3, "millions": 1e6, "billions": 1e9}
DATE_RE = re.compile(r"[A-Z][a-z]{2} \d{1,2}, \d{4}")
SUFFIX = {"T": 1e12, "B": 1e9, "M": 1e6, "K": 1e3}
PER_SHARE = ("per share", "earnings per share", "eps")
MULTIPLES = ("ratio", " pe", "pe ")


def _label(td):
    """The row label. Some cells repeat a tooltip after the label, so take the first text."""
    for s in td.stripped_strings:
        return s
    return ""


def _value(text):
    """Return (number, kind) where kind is pct, raw or None."""
    t = (text or "").replace(",", "").replace("NGN", "").strip()
    if t in ("", "-", "n/a", "Upgrade"):
        return None, None
    if t.endswith("%"):
        try:
            return float(t[:-1].replace("+", "")) / 100, "pct"
        except ValueError:
            return None, None
    m = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)([TBMK]?)", t)
    if not m:
        return None, None
    num = float(m.group(1)) * SUFFIX.get(m.group(2), 1)
    return num, ("ngn" if m.group(2) else "raw")


def _to_date(text):
    from datetime import datetime
    m = DATE_RE.search(text or "")
    if not m:
        return None
    return datetime.strptime(m.group(0), "%b %d, %Y").date().isoformat()


def page_units(soup):
    """(currency, scale) the statement page reports in, e.g. ("USD", 1e6). Default: NGN millions."""
    m = UNITS_RE.search(soup.get_text(" ", strip=True))
    if not m:
        return "NGN", 1e6
    return m.group(2), SCALE[m.group(1)]


def parse_statement(html, symbol, statement):
    soup = BeautifulSoup(html, "html.parser")
    cur, scale = page_units(soup)
    out = []
    for table in soup.find_all("table"):
        heads = [th.get_text(" ", strip=True) for th in table.find_all("th")]
        if not heads or "fiscal" not in heads[0].lower():
            continue
        periods = heads[1:]
        ends = {}
        for tr in table.find_all("tr"):
            cells = tr.find_all(["td", "th"])
            if len(cells) < 2:
                continue
            label = _label(cells[0])
            vals = [c.get_text(" ", strip=True) for c in cells[1:]]
            if label.lower().startswith("period ending"):
                ends = {p: _to_date(v) for p, v in zip(periods, vals)}
                continue
            if label.lower().startswith("fiscal"):
                continue
            low = label.lower()
            for p, v in zip(periods, vals):
                num, kind = _value(v)
                if num is None:
                    continue
                if kind == "pct":
                    unit = "fraction"
                elif any(k in low for k in PER_SHARE):
                    unit = f"{cur} per share"
                elif any(k in f" {low} " for k in MULTIPLES):
                    unit = "x"
                elif "shares outstanding" in low:
                    num, unit = num * scale, "shares"
                else:
                    num, unit = num * scale, cur
                period = p.replace(" ", "") if p.upper().startswith("FY") else p.upper()
                out.append({"symbol": symbol, "period": period, "period_end": ends.get(p),
                            "statement": statement, "item": label, "value": num, "unit": unit})
    if not out:
        raise SourceError(f"stockanalysis: no '{statement}' table for {symbol} (layout changed?)")
    return out


def parse_statistics(html, symbol):
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for tr in soup.find_all("tr"):
        cells = tr.find_all(["td", "th"])
        if len(cells) != 2:
            continue
        label = _label(cells[0])
        num, kind = _value(cells[1].get_text(" ", strip=True))
        if not label or num is None:
            continue
        unit = {"pct": "fraction", "ngn": "NGN"}.get(kind, "number")
        out.append({"symbol": symbol, "period": "CURRENT", "period_end": None,
                    "statement": "statistics", "item": label, "value": num, "unit": unit})
    if len(out) < 10:
        raise SourceError(f"stockanalysis: statistics page for {symbol} had {len(out)} values (layout changed?)")
    return out


class StockAnalysisFinancials(StockAnalysis):
    name = "stockanalysis_fin"

    def _statement_page(self, symbol, section):
        """Statement pages come from another listing when config.yaml names one (e.g. lon/SEPL)."""
        listing = (self.settings.get("statement_listing") or {}).get(symbol)
        if not listing:
            return self._page(symbol, section)
        html = self.get(f"https://stockanalysis.com/quote/{listing}/{section}/", polite=True).text
        self._last_html = html
        return html

    def financials(self, symbol):
        rows, errors = [], []
        for statement, section in PAGES.items():
            try:
                self._last_html = None
                rows += parse_statement(self._statement_page(symbol, section), symbol, statement)
            except (SourceError, NotSupported) as exc:
                self._snapshot(symbol, section.replace("/", "-"))
                errors.append(str(exc))
        try:
            self._last_html = None
            rows += parse_statistics(self._page(symbol, "statistics"), symbol)
        except (SourceError, NotSupported) as exc:
            self._snapshot(symbol, "statistics")
            errors.append(str(exc))
        if not rows:
            if all(" no " in e and " page for " in e for e in errors):
                raise NotSupported("; ".join(errors))
            raise SourceError("; ".join(errors))
        return rows
