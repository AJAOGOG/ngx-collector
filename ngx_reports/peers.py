"""Sector price/earnings multiples measured from the stocks this agent already follows.

The plan asks for sector-specific valuation. Instead of one guessed P/E for every stock, each
stock is compared with its peer group: the P/E of every watchlist stock in the same NGX sector
(price / last-12-months earnings per share, both collected). The bear, base and bull multiples
are the group's lower quartile, median and upper quartile.

Peer groups are the NGX sector names, except that commercial banks (report_config.yaml
`banks:`) form their own group and the rest of "FINANCIAL SERVICES" becomes "Insurance and other
financials". Funds and REITs are valued on net asset value, not earnings, so they are left out.
A group with fewer than `min_peers` usable P/Es borrows the whole market's figures.
"""
from . import metrics as m


def group_of(sym, sector, cfg):
    if sym in ((cfg.get("banks") or {}).get("symbols") or []):
        return "Banks"
    if sym in ((cfg.get("funds") or {}).get("symbols") or {}):
        return None
    if (sector or "").upper() == "FINANCIAL SERVICES":
        return "Insurance and other financials"
    return (sector or "Other").title().replace("Ict", "ICT")


def pe_of(data):
    price = m.price(data)
    eps = m.fin_latest(data, "Earnings Per Share")
    if price.ok and eps.ok and eps.value > 0:
        return price.value / eps.value
    return None


def quantile(vals, q):
    v = sorted(vals)
    if not v:
        return None
    k = (len(v) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def _stats(pairs):
    vals = [pe for _, pe in pairs]
    return {"n": len(vals), "bear": quantile(vals, 0.25), "base": quantile(vals, 0.5),
            "bull": quantile(vals, 0.75), "members": sorted(s for s, _ in pairs)}


def build(data_by_sym, cfg):
    """{"groups": {name: stats}, "market": stats, "by_symbol": {sym: name}}."""
    p = (cfg.get("valuation") or {}).get("sector_pe") or {}
    lo, hi, need = p.get("min_pe", 1), p.get("max_pe", 60), p.get("min_peers", 5)
    by_symbol, pairs = {}, {}
    for sym, data in data_by_sym.items():
        g = group_of(sym, (data.get("latest") or {}).get("sector"), cfg)
        by_symbol[sym] = g
        pe = pe_of(data)
        if g and pe is not None and lo <= pe <= hi:      # drop near-zero earnings and one-offs
            pairs.setdefault(g, []).append((sym, pe))
    everyone = [x for v in pairs.values() for x in v]
    groups = {g: _stats(v) for g, v in pairs.items()}
    for g in set(by_symbol.values()) - {None}:
        st = groups.get(g)
        if not st or st["n"] < need:
            groups[g] = dict(_stats(everyone), borrowed=True, own=st["n"] if st else 0)
    return {"groups": groups, "market": _stats(everyone), "by_symbol": by_symbol,
            "limits": (lo, hi, need)}


def for_symbol(peers, sym):
    if not peers:
        return None, None
    g = peers["by_symbol"].get(sym)
    return g, peers["groups"].get(g) if g else None


def describe(name, st):
    if st.get("borrowed"):
        return (f"whole-market P/E (only {st['own']} usable P/E in {name}, fewer than needed), "
                f"{st['n']} stocks")
    return f"{name} peer group, {st['n']} stocks"
