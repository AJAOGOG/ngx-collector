"""stockanalysis.com public NGX pages (data from S&P Global Market Intelligence).

Free, no key. Reads the HTML tables on /quote/ngx/{SYMBOL}/history/ and /dividend/.
robots.txt allows /quote/. Pages are fetched slowly (polite_delay_seconds).
Their Terms of Use were not checked; keep this to personal use.
"""
from datetime import datetime

from bs4 import BeautifulSoup

from .base import Source, SourceError

BASE = "https://stockanalysis.com/quote/ngx"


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


def _table(html, must_have):
    """Return (headers, rows) of the first table whose headers include `must_have`."""
    soup = BeautifulSoup(html, "html.parser")
    for table in soup.find_all("table"):
        headers = [th.get_text(" ", strip=True) for th in table.find_all("th")]
        if must_have in headers:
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
        return self.get(f"{BASE}/{symbol}/{section}/", polite=True).text

    def price_history(self, symbol):
        _, rows = _table(self._page(symbol, "history"), "Close")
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
        _, rows = _table(self._page(symbol, "dividend"), "Ex-Dividend Date")
        return [{"symbol": symbol, "ex_date": _date(r.get("Ex-Dividend Date")),
                 "amount": _num(r.get("Cash Amount")), "record_date": _date(r.get("Record Date")),
                 "pay_date": _date(r.get("Pay Date")), "type": "Cash"}
                for r in rows if _date(r.get("Ex-Dividend Date"))]
