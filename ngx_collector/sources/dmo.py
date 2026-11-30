"""Debt Management Office: Nigerian Treasury Bill auction results (free PDFs).

Finds the newest auction-result PDF on the DMO treasury bills page and reads the
stop rates for 91, 182 and 364 days. UNVERIFIED: the page could not be opened
from the build machine, so the link and text patterns are a best guess. A failure
here is logged and the rest of the run carries on.
"""
import io
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from .base import Source, SourceError

PAGE = "https://www.dmo.gov.ng/fgn-bonds/nigerian-treasury-bills"
TENOR_RE = re.compile(r"^\s*(91|182|364)[- ]?(?:day|days)?\b", re.I)
PCT_RE = re.compile(r"(\d{1,2}\.\d{1,4})\s*%")
NUM_RE = re.compile(r"\d{1,2}\.\d{1,4}")
DATE_RE = re.compile(r"(\d{1,2})[-./ ](\d{1,2})[-./ ](\d{4})")


def parse_auction_text(text, fallback_date=None):
    """Pull tenor -> stop rate from the text of an auction-result PDF."""
    rates = {}
    for line in text.splitlines():
        m = TENOR_RE.search(line)
        if not m or int(m.group(1)) in rates:
            continue
        rest = line[m.end():]
        # Stop rate: a figure marked with %, else the last small decimal on the line.
        found = PCT_RE.findall(rest) or NUM_RE.findall(rest)
        if found and 0 < float(found[-1]) < 60:
            rates[int(m.group(1))] = float(found[-1])
    d = fallback_date
    m = DATE_RE.search(text)
    if m:
        try:
            d = datetime(int(m.group(3)), int(m.group(2)), int(m.group(1))).date().isoformat()
        except ValueError:
            pass
    return [{"auction_date": d, "tenor_days": t, "stop_rate": r} for t, r in sorted(rates.items())]


class Dmo(Source):
    name = "dmo"

    def tbill_rates(self):
        html = self.get(PAGE, polite=True).text
        soup = BeautifulSoup(html, "html.parser")
        links = [urljoin(PAGE, a["href"]) for a in soup.find_all("a", href=True)
                 if re.search(r"ntb|treasury|auction", a.get_text(" ") + a["href"], re.I)
                 and "fgn-bonds/nigerian-treasury-bills/" in urljoin(PAGE, a["href"])]
        if not links:
            d = Path(self.config.get("debug_dir", "data/debug"))
            d.mkdir(parents=True, exist_ok=True)
            (d / "dmo-tbills.html").write_text(html)
            raise SourceError("dmo: no auction result links found (page layout changed?)")
        import pdfplumber  # imported here so the rest works without it
        for link in links[:3]:
            resp = self.get(link, polite=True)
            if "pdf" not in resp.headers.get("Content-Type", "") and not resp.content.startswith(b"%PDF"):
                pdf_links = [urljoin(link, a["href"]) for a in
                             BeautifulSoup(resp.text, "html.parser").find_all("a", href=True)
                             if ".pdf" in a["href"].lower() or "download" in a["href"].lower()]
                if not pdf_links:
                    continue
                resp = self.get(pdf_links[0], polite=True)
            with pdfplumber.open(io.BytesIO(resp.content)) as pdf:
                text = "\n".join(p.extract_text() or "" for p in pdf.pages)
            rows = parse_auction_text(text)
            if rows:
                return rows
        raise SourceError("dmo: could not read stop rates from the newest auction results")
