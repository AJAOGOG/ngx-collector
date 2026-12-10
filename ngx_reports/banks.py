"""Bank-specific inputs for the bank scoring model.

The plan ("AGENT FOR STOCKS.txt") asks for sector-specific models, with banks as the example.
A bank's debt is mostly customer deposits and its "free cash flow" moves with deposits and
loans, so the generic debt/equity, free-cash-flow and operating-margin checks say little
about a bank. The bank model swaps them for the measures a bank analyst uses:

* capital adequacy ratio (CAR), non-performing loan (NPL) ratio and cost-to-income ratio:
  REPORTED figures, copied with sources into research/bank/SYMBOL.yaml, because the free
  financial data does not carry them;
* cost of risk: MEASURED from the collected statements (loan-loss provisions / gross loans);
* whether the bank is free to pay dividends: REPORTED (research/bank/SYMBOL.yaml), or, when
  the notes do not say, MEASURED as "paid a cash dividend in the last 12 months".

research/bank/SYMBOL.yaml looks like this (values are fractions, 25.1% -> 0.251):

    name: Zenith Bank Plc
    reviewed: 2026-12-10
    by: Claude (web research)
    figures:
      capital_adequacy_ratio:
        value: 0.251
        period: 9M 2026            # what the figure describes
        period_end: 2026-09-30     # used to check the figure is not too old
        scope: group               # group or the main bank subsidiary
        sources: [{title: ..., url: ..., date: ...}]
      npl_ratio: {...}
      cost_to_income: {...}        # set calculated: true if worked out from reported opex/income
    dividend_restriction:
      restricted: false
      why: ...
      sources: [...]
    flags:                          # optional regulatory issues, shown in the report
      - {issue: ..., sources: [...]}
"""
from datetime import date, timedelta
from pathlib import Path

import yaml

from . import metrics as m

FIGURES = {
    "capital_adequacy_ratio": "capital adequacy ratio",
    "npl_ratio": "non-performing loan ratio",
    "cost_to_income": "cost-to-income ratio",
}


def is_bank(sym, cfg):
    return sym in ((cfg.get("banks") or {}).get("symbols") or [])


def load_notes(sym, folder="research/bank"):
    p = Path(folder) / f"{sym}.yaml"
    return (yaml.safe_load(p.read_text()) or {}) if p.exists() else {}


def _age_days(text, today):
    try:
        return (today - date.fromisoformat(str(text))).days
    except ValueError:
        return None


def figure(notes, key, today, max_age_days):
    """A reported figure as (Fact, sources). Missing or too old -> Fact(None, note)."""
    f = ((notes or {}).get("figures") or {}).get(key)
    label = FIGURES[key]
    if not f or f.get("value") is None:
        return m.Fact(None, note=f"no reported {label} in research/bank notes"), []
    age = _age_days(f.get("period_end"), today)
    if age is None:
        return m.Fact(None, note=f"{label} has no valid period_end"), []
    if age > max_age_days:
        return m.Fact(None, note=f"reported {label} is for {f.get('period')} ({age} days old, "
                                 f"limit {max_age_days})"), []
    bits = [f"{f.get('period', '')}", f.get("scope", "")]
    if f.get("calculated"):
        bits.append("calculated from the reported figures in the source")
    note = ", ".join(b for b in bits if b)
    return m.Fact(float(f["value"]), "reported by the bank, via press coverage", str(f["period_end"]), note), \
        f.get("sources") or []


def cost_of_risk(data):
    """Loan-loss provisions in the last 12 months / average gross loans (start and end)."""
    prov = m.fin_latest(data, "Provision for Credit Losses")
    loans_now = m.fin_latest(data, "Gross Loans")
    fy = list(m.fin_series(data, "Gross Loans").values())
    if not (prov.ok and loans_now.ok):
        return m.Fact(None, note="needs 'Provision for Credit Losses' and 'Gross Loans' from the statements")
    # The loan book a year before the latest figure: the previous full year when the latest is TTM.
    prev = None
    if loans_now.note == "TTM" and fy:
        prev = fy[-1]["value"]
    elif len(fy) >= 2:
        prev = fy[-2]["value"]
    avg = (loans_now.value + prev) / 2 if prev else loans_now.value
    if not avg or avg <= 0:
        return m.Fact(None, note="gross loans zero or missing")
    return m.Fact(prov.value / avg, prov.source, prov.as_of,
                  f"{prov.note} provisions {m_fmt(prov.value)} / average gross loans {m_fmt(avg)}")


def m_fmt(x):
    from .scoring import naira
    return naira(x)


def dividend_freedom(notes, data, today, max_age_days):
    """(Fact with True = free to pay, sources, kind). Notes win; else the collected dividends."""
    d = (notes or {}).get("dividend_restriction")
    if d and d.get("restricted") is not None:
        age = _age_days(notes.get("reviewed"), today)
        if age is not None and age <= max_age_days:
            ok = not d["restricted"]
            return m.Fact(ok, "research/bank notes", str(notes.get("reviewed")), d.get("why", "")), \
                d.get("sources") or [], "reported"
    start = (today - timedelta(days=365)).isoformat()
    paid = [x for x in data["dividends"] if x["ex_date"] > start and (x["amount"] or 0) > 0]
    if paid:
        last = paid[-1]
        return m.Fact(True, last.get("source", ""), last["ex_date"],
                      f"paid ₦{last['amount']:,.2f} per share (ex-date {last['ex_date']}); "
                      "no restriction recorded in research notes"), [], "measured"
    return m.Fact(None, note="no cash dividend in the last 12 months and no research note on why"), [], "measured"


def justified_pb(roe, r, g):
    """Price/book a bank earning `roe` deserves, if it grows `g` a year and you want `r`."""
    if roe is None or r <= g or roe <= g:
        return None
    return (roe - g) / (r - g)
