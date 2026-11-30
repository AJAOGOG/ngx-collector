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
PAGE_NEWEST = PAGE + "?direction=desc&sort=created_on&limit=20"
ITEM_RE = re.compile(r"/(\d+)-nigerian-treasury-bills?-auction-results?-for-[a-z0-9-]+", re.I)
MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july",
                                       "august", "september", "october", "november", "december"], 1)}


def _date_from_link(link):
    m = re.search(r"for-(\d{1,2})(?:st|nd|rd|th)?-([a-z]+)-(\d{4})", link, re.I)
    if m and m.group(2).lower() in MONTHS:
        return f"{m.group(3)}-{MONTHS[m.group(2).lower()]:02d}-{int(m.group(1)):02d}"
    return None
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

    def _debug(self, name, content):
        d = Path(self.config.get("debug_dir", "data/debug"))
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(content)

    def tbill_rates(self):
        html = self.get(PAGE_NEWEST, polite=True).text
        soup = BeautifulSoup(html, "html.parser")
        seen, items = set(), []
        for a in soup.find_all("a", href=True):
            m = ITEM_RE.search(a["href"])
            if m and m.group(1) not in seen:
                seen.add(m.group(1))
                items.append((int(m.group(1)), urljoin(PAGE, m.group(0))))
        if not items:
            self._debug("dmo-tbills.html", html)
            raise SourceError("dmo: no auction result links found (page layout changed?)")
        items.sort(reverse=True)  # highest document number = newest upload
        import pdfplumber  # imported here so the rest works without it
        for _, link in items[:3]:
            resp = self.get(link + "/file", polite=True)
            if not resp.content.startswith(b"%PDF"):
                continue
            with pdfplumber.open(io.BytesIO(resp.content)) as pdf:
                text = "\n".join(p.extract_text() or "" for p in pdf.pages)
            rows = parse_auction_text(text, fallback_date=_date_from_link(link))
            if rows:
                return rows
            self._debug("dmo-latest-pdf.txt", text)
        raise SourceError("dmo: could not read stop rates from the newest auction results")
