"""Central Bank of Nigeria: Nigerian Treasury Bill (NTB) primary auction results.

Free, no key. The CBN "Government Securities" page (cbn.gov.ng/rates/GovtSecurities.html)
loads its table from this JSON feed, which holds every NTB auction since 2001.
`rate` is the stop rate as quoted by the CBN (a discount rate, in percent).
"""
import re
from datetime import datetime

from .base import Source, SourceError

URL = "https://www.cbn.gov.ng/api/GetAllSecuritiesNTB"


def _date(text):
    try:
        return datetime.strptime((text or "").strip(), "%B-%d-%Y").date().isoformat()
    except ValueError:
        return None


def parse_ntb(items):
    rows = {}
    for it in items:
        if (it.get("securityType") or "").upper() != "NTB":
            continue
        if "primary" not in (it.get("auction") or "primary").lower():
            continue
        d = _date(it.get("auctionDate"))
        m = re.search(r"\d+", it.get("tenor") or "")
        try:
            rate = float(it.get("rate") or "")
        except ValueError:
            continue
        if not d or not m or rate <= 0:
            continue
        rows[(d, int(m.group()))] = {"auction_date": d, "tenor_days": int(m.group()), "stop_rate": rate}
    return list(rows.values())


class Cbn(Source):
    name = "cbn"

    def tbill_rates(self):
        resp = self.get(URL, headers={"User-Agent": "Mozilla/5.0 (ngx-collector)"}, timeout=90)
        try:
            items = resp.json()
        except ValueError as exc:
            raise SourceError(f"cbn: feed is not JSON: {resp.text[:200]}") from exc
        if not isinstance(items, list):
            raise SourceError("cbn: unexpected feed shape (expected a list)")
        rows = parse_ntb(items)
        if not rows:
            raise SourceError("cbn: no NTB primary auction rows in the feed")
        return rows
