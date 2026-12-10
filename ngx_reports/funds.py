"""Inputs for the fund and REIT model.

Real estate investment trusts (REITs) and listed infrastructure funds own a pool of assets and
pass most of the income on. Research houses value them on net asset value (NAV) per unit, the
distribution yield and how safe that distribution is, not on a price/earnings multiple. So the
fund model swaps the generic checks for:

* price / NAV per unit (a discount to NAV is the margin of safety);
* distribution yield, and its spread over the one-year T-bill yield;
* distribution covered by earnings, gearing (debt / total assets), NAV per unit growth;
* occupancy (REITs) or portfolio quality, from the manager's reports.

NAV per unit comes from the collected balance sheet (book value per share, which for a REIT is
its property at fair value less debts) when stockanalysis.com has statements, or from the
manager's published NAV, copied with sources into research/fund/SYMBOL.yaml:

    name: Nigeria Infrastructure Debt Fund
    kind: infrastructure_fund           # reit | infrastructure_fund
    reviewed: 2026-12-10
    by: Claude (web research)
    figures:
      nav_per_unit:
        value: 157.3                    # naira per unit
        period: week to 2026-12-05
        period_end: 2026-12-05
        sources: [{title: ..., url: ..., date: ...}]
      occupancy: {value: 0.91, period: ..., period_end: ..., sources: [...]}   # fraction, REITs
      gearing: {value: 0.05, ...}       # debt / total assets, when not in the statements
"""
from datetime import date
from pathlib import Path

import yaml

from . import metrics as m

LABELS = {"nav_per_unit": "net asset value per unit", "occupancy": "occupancy rate", "gearing": "gearing"}


def is_fund(sym, cfg):
    return sym in ((cfg.get("funds") or {}).get("symbols") or {})


def kind(sym, cfg, notes):
    return (notes or {}).get("kind") or ((cfg.get("funds") or {}).get("symbols") or {}).get(sym) or "fund"


def load_notes(sym, folder="research/fund"):
    p = Path(folder) / f"{sym}.yaml"
    return (yaml.safe_load(p.read_text()) or {}) if p.exists() else {}


def figure(notes, key, today, max_age_days):
    f = ((notes or {}).get("figures") or {}).get(key)
    label = LABELS[key]
    if not f or f.get("value") is None:
        return m.Fact(None, note=f"no reported {label} in research/fund notes"), []
    try:
        age = (today - date.fromisoformat(str(f.get("period_end")))).days
    except ValueError:
        return m.Fact(None, note=f"{label} has no valid period_end"), []
    if age > max_age_days:
        return m.Fact(None, note=f"reported {label} is for {f.get('period')} ({age} days old, limit {max_age_days})"), []
    return m.Fact(float(f["value"]), "reported by the fund manager", str(f["period_end"]),
                  f.get("period", "")), f.get("sources") or []


def nav_per_unit(notes, data, today, max_age_days):
    """(Fact, sources, kind). The fresher of the reported NAV and the collected book value per share."""
    rep, src = figure(notes, "nav_per_unit", today, max_age_days)
    bv = m.fin_latest(data, "Book Value Per Share")
    if bv.ok and bv.value > 0:
        bv = m.Fact(bv.value, bv.source, bv.as_of, f"book value per share ({bv.note}) from the collected balance sheet")
    if rep.ok and (not bv.ok or str(rep.as_of) >= str(bv.as_of)):
        return rep, src, "reported"
    if bv.ok and bv.value > 0:
        return bv, [], "measured"
    return m.Fact(None, note=f"{rep.note}; no book value per share collected"), [], "measured"


def gearing(notes, data, today, max_age_days):
    debt, assets = m.fin_latest(data, "Total Debt"), m.fin_latest(data, "Total Assets")
    if debt.ok and assets.ok and assets.value > 0:
        return m.Fact(debt.value / assets.value, assets.source, assets.as_of,
                      f"total debt / total assets ({assets.note})"), [], "measured"
    rep, src = figure(notes, "gearing", today, max_age_days)
    return rep, src, "reported"


def nav_growth(data, years=3):
    return m.fin_cagr(data, "Book Value Per Share", years)
