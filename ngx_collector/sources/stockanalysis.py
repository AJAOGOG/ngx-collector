"""stockanalysis.com public NGX pages (data from S&P Global Market Intelligence).

Free, no key. Reads the HTML tables on /quote/ngx/{SYMBOL}/history/ and /dividend/.
robots.txt allows /quote/. Pages are fetched slowly (polite_delay_seconds).
Their Terms of Use were not checked; keep this to personal use.
"""
import re
from datetime import datetime
from pathlib import Path

from bs4 import BeautifulSoup

from .base import NotSupported, Source, SourceError

BASE = "https://stockanalysis.com/quote/ngx"
KNOWN = ["Ex-Dividend Date", "Cash Amount", "Record Date", "Pay Date",
         "Date", "Open", "High", "Low", "Adj. Close", "Close", "Change", "Volume"]


def _date(text):
    text = (text or "").strip()
    for fmt in ("%b %d, %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def _num(text):
    text = (text or "").replace(",", "").replace("NGN", "").replace("%", "").strip()
    if text in ("", "-", "n/a"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _norm(text):
    return re.sub(r"[^a-z]", "", text.lower())


def _table(html, must_have):
    """Return (headers, rows) of the first table with a header like `must_have`."""
    soup = BeautifulSoup(html, "html.parser")
    for table in soup.find_all("table"):
        headers = [th.get_text(" ", strip=True) for th in table.find_all("th")]
        if any(_norm(must_have) in _norm(h) for h in headers):
            headers = [next((k for k in KNOWN if _norm(k) in _norm(h)), h) for h in headers]
            rows = []
            for tr in table.find_all("tr"):
                cells = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
                if cells:
                    rows.append(dict(zip(headers, cells)))
            return headers, rows
    raise SourceError(f"stockanalysis: no table with column '{must_have}' (page layout changed?)")


class StockAnalysis(Source):
    name = "stockanalysis"

    def _page(self, symbol, section):
        """Fetch a quote page, trying the symbol's old codes (aliases in config.yaml) on failure."""
        names = [symbol] + list((self.config.get("aliases") or {}).get(symbol, []))
        last = None
        for name in names:
            try:
                html = self.get(f"{BASE}/{name}/{section}/", polite=True).text
                self._last_html = html
                return html
            except SourceError as exc:
                last = exc
        if "HTTP 404" in str(last):
            raise NotSupported(f"stockanalysis: no {section} page for {symbol}")
        raise last

    def _snapshot(self, symbol, section):
        """Keep the page we could not read, so the layout change can be fixed."""
        html = getattr(self, "_last_html", None)
        if html:
            d = Path(self.config.get("debug_dir", "data/debug"))
            d.mkdir(parents=True, exist_ok=True)
            (d / f"stockanalysis-{symbol}-{section}.html").write_text(html)

    def _rows(self, symbol, section, must_have):
        self._last_html = None
        try:
            return _table(self._page(symbol, section), must_have)[1]
        except SourceError:
            self._snapshot(symbol, section)
            raise

    def price_history(self, symbol):
        rows = self._rows(symbol, "history", "Close")
        out = []
        for r in rows:
            d, close = _date(r.get("Date")), _num(r.get("Close"))
            if d and close is not None:
                out.append({"symbol": symbol, "date": d, "open": _num(r.get("Open")),
                            "high": _num(r.get("High")), "low": _num(r.get("Low")),
                            "close": close, "volume": _num(r.get("Volume"))})
        if not out:
            raise SourceError(f"stockanalysis: no price rows for {symbol}")
        return out

    def dividends(self, symbol):
        rows = self._rows(symbol, "dividend", "Ex-Dividend")
        return [{"symbol": symbol, "ex_date": _date(r.get("Ex-Dividend Date")),
                 "amount": _num(r.get("Cash Amount")), "record_date": _date(r.get("Record Date")),
                 "pay_date": _date(r.get("Pay Date")), "type": "Cash"}
                for r in rows if _date(r.get("Ex-Dividend Date"))]
