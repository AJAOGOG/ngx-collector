"""The 100-point score from the plan ("AGENT FOR STOCKS.txt").

Each of the ten dimensions is made of checks. A check is either MEASURED (worked out from
collected data) or RESEARCH (a judgement written down, with sources, in research/SYMBOL.yaml).
A check whose data is missing earns 0 points and counts against coverage; it is never
given points by default. Coverage = how many of the 100 points could actually be checked.
"""
from dataclasses import dataclass, field
from datetime import date

from . import banks as bk
from . import metrics as m


@dataclass
class Check:
    name: str
    max: float
    points: float = 0.0
    available: bool = False
    detail: str = ""
    kind: str = "measured"          # measured | research | reported
    sources: list = field(default_factory=list)


@dataclass
class Dimension:
    key: str
    title: str
    weight: int
    checks: list = field(default_factory=list)

    @property
    def points(self):
        return sum(c.points for c in self.checks)

    @property
    def covered(self):
        return sum(c.max for c in self.checks if c.available)


def band(value, table, higher_is_better=True):
    """table = [[threshold, points], ...] ordered from best to worst."""
    for threshold, pts in table:
        if (value >= threshold) if higher_is_better else (value <= threshold):
            return pts
    return 0


def pct(x, digits=1):
    return "n/a" if x is None else f"{x * 100:.{digits}f}%"


def naira(x, digits=2):
    if x is None:
        return "n/a"
    for div, suf in ((1e12, " trillion"), (1e9, " billion"), (1e6, " million")):
        if abs(x) >= div:
            return f"₦{x / div:,.2f}{suf}"
    return f"₦{x:,.{digits}f}"


def measured(name, mx, fact, scorer, fmt):
    """A check from one Fact. scorer(value) -> points, fmt(value) -> text."""
    if not fact.ok:
        return Check(name, mx, 0, False, f"missing: {fact.note or 'no data'}")
    pts = min(mx, scorer(fact.value))
    src = f" (source: {fact.source}, {fact.as_of})" if fact.source else ""
    note = f"; {fact.note}" if fact.note else ""
    return Check(name, mx, pts, True, f"{fmt(fact.value)}{note}{src}")


def research_check(name, mx, research, key, max_age_days, today):
    entry = (research.get("dimensions") or {}).get(key) if research else None
    if not entry:
        return Check(name, mx, 0, False, "missing: no research notes yet", "research")
    reviewed = str(research.get("reviewed", ""))
    try:
        age = (today - date.fromisoformat(reviewed)).days
    except ValueError:
        age = 10 ** 6
    if age > max_age_days:
        return Check(name, mx, 0, False, f"missing: research notes are {age} days old (limit {max_age_days})",
                     "research")
    scale = mx / float(entry.get("max", mx) or mx)
    pts = max(0.0, min(mx, float(entry.get("points", 0)) * scale))
    return Check(name, mx, round(pts, 1), True, entry.get("why", ""), "research", entry.get("sources") or [])


# ---------------------------------------------------------------- valuation

def valuation(data, cfg, price, today, tbill_rate=None, bank=False):
    """Bear/base/bull values per share. Returns dict with values and the assumptions used.

    For banks a third method is averaged in: book value per share x the price/book the bank's
    return on equity justifies, (ROE - growth) / (required return - growth)."""
    v = cfg["valuation"]
    if tbill_rate is not None and tbill_rate.ok:
        r = tbill_rate.value + v["equity_premium"]
        r_note = (f"T-bill yield {pct(tbill_rate.value, 2)} ({tbill_rate.note}; source: {tbill_rate.source}, "
                  f"auction {tbill_rate.as_of}) + {pct(v['equity_premium'])} extra for stock risk (judgement)")
    else:
        r = v["required_return_fallback"]
        r_note = f"{pct(r)} (GUESS: no live T-bill rate collected yet)"
    eps = m.fin_latest(data, "Earnings Per Share")
    dps = m.dividends_ttm(data, today)
    hist_g = m.dividend_growth(data, today)
    roe = stat(data, "Return on Equity (ROE)") if bank else m.MISSING
    bvps = m.fin_latest(data, "Book Value Per Share") if bank else m.MISSING
    out = {"required_return": r, "assumptions": [f"Required yearly return: {r_note}."], "justified_pb": {}}
    for case in ("bear", "base", "bull"):
        vals, how = [], []
        if eps.ok and eps.value > 0:
            mult = v["pe_multiple"][case]
            vals.append(eps.value * mult)
            how.append(f"earnings ₦{eps.value:,.2f} x {mult} P/E")
        if dps.ok and dps.value > 0:
            g = v["long_run_growth"][case]
            if hist_g.ok:
                g = min(g, max(hist_g.value, 0.0))
            g = min(g, r - 0.03)                    # keep the model stable
            vals.append(dps.value * (1 + g) / (r - g))
            how.append(f"dividend ₦{dps.value:,.2f} growing {pct(g)} a year, discounted at {pct(r)}")
        if bank and roe.ok and bvps.ok and bvps.value > 0:
            g = min(v["long_run_growth"][case], r - 0.03)
            jpb = bk.justified_pb(roe.value, r, g)
            out["justified_pb"][case] = jpb
            if jpb:
                vals.append(bvps.value * jpb)
                how.append(f"book value ₦{bvps.value:,.2f} x {jpb:.2f} P/B justified by {pct(roe.value)} ROE "
                           f"({pct(g)} growth)")
        out[case] = sum(vals) / len(vals) if vals else None
        out[f"{case}_how"] = " averaged with ".join(how) if how else "not enough data"
    out["assumptions"] += [
        f"P/E multiples bear/base/bull: {v['pe_multiple']['bear']}/{v['pe_multiple']['base']}/"
        f"{v['pe_multiple']['bull']} (GUESS, not a measured sector average).",
        "Dividend growth per case is capped at the company's own 3-year dividend growth.",
        "Values average an earnings method and a dividend method where both exist. "
        "A full discounted-cash-flow model is not built yet.",
    ]
    if bank:
        out["assumptions"].append(
            "Bank model: a third method, book value x the price/book justified by return on equity "
            "((ROE - growth) / (required return - growth)), is averaged in. It is skipped when ROE is "
            "not above the growth rate.")
    out["eps"], out["dps"] = eps, dps
    if out["base"] and price.ok:
        out["margin_of_safety"] = out["base"] / price.value - 1
    else:
        out["margin_of_safety"] = None
    return out


# ---------------------------------------------------------------- the score

def score(data, research, cfg, today, tbill_rate=None, bank=None):
    """bank: None for the generic model; a dict (research/bank notes, may be empty) for the bank model."""
    t = cfg["thresholds"]
    age = cfg.get("research_max_age_days", 120)
    price = m.price(data)
    val = valuation(data, cfg, price, today, tbill_rate, bank=bank is not None)
    R = lambda name, mx, key: research_check(name, mx, research, key, age, today)  # noqa: E731

    eps, dps = val["eps"], val["dps"]
    pe = m.ratio(price, eps, "share price / earnings per share (last 12 months)") if eps.ok and eps.value > 0 else \
        Fact_none("company made a loss or earnings missing")
    bvps = m.fin_latest(data, "Book Value Per Share")
    pb = m.ratio(price, bvps, "share price / book value per share")
    dy = m.ratio(dps, price, "dividends paid in the last 12 months / share price")
    fcf = m.fin_latest(data, "Free Cash Flow")
    shares = m.shares_outstanding(data)
    mcap = m.Fact(price.value * shares.value, price.source, price.as_of) if price.ok and shares.ok else m.MISSING
    fcf_y = m.ratio(fcf, mcap, "free cash flow / market value")
    mos = m.Fact(val["margin_of_safety"], "this report's valuation", today.isoformat()) \
        if val["margin_of_safety"] is not None else Fact_none("no intrinsic value estimate")

    opm = m.fin_latest(data, "Operating Margin")
    roe = stat(data, "Return on Equity (ROE)")
    rev_g = m.fin_cagr(data, "Revenue")
    ni = m.fin_latest(data, "Net Income")
    ni_fy = list(m.fin_series(data, "Net Income").values())
    de = stat(data, "Debt / Equity")
    fcf_margin = m.fin_latest(data, "FCF Margin")
    payout = stat(data, "Payout Ratio")
    years_paid = m.dividend_years_paid(data, today)
    eps_g = m.fin_cagr(data, "Earnings Per Share")
    dps_g = m.dividend_growth(data, today)
    ma50 = m.moving_average(data, 50)
    above = m.Fact(price.value / ma50.value - 1, ma50.source, ma50.as_of) if price.ok and ma50.ok else \
        m.Fact(None, note=ma50.note)
    rsi = m.rsi(data)
    r3 = m.period_return(data, 91)
    macd = m.macd(data)
    vt = m.volume_trend(data)
    vol = m.volatility(data)
    dd = m.max_drawdown(data)
    cover = stat(data, "Interest Coverage")
    adv = m.avg_daily_value(data)

    def ni_check():
        if not ni.ok:
            return Check("Profitable and growing profit", 3, 0, False, "missing: no net income figure")
        pts = 2 if ni.value > 0 else 0
        prev = ni_fy[-1]["value"] if ni_fy else None
        if prev is not None and ni.value > prev:
            pts += 1
        return Check("Profitable and growing profit", 3, pts, True,
                     f"net income {naira(ni.value)} ({ni.note}); last full year {naira(prev)} (source: {ni.source})")

    dims = [
        Dimension("business", "Business quality and competitive advantage", 15, [
            R("Business model and moat (research)", 10, "business"),
            measured("Operating margin", 3, opm, lambda x: band(x, [[0.25, 3], [0.15, 2], [0.0001, 1]]), pct),
            measured("Return on equity", 2, roe, lambda x: band(x, [[0.20, 2], [0.10, 1]]), pct),
        ]),
        Dimension("financial", "Financial strength and earnings quality", 15, [
            measured("Revenue growth (3-year, yearly)", 3, rev_g,
                     lambda x: band(x, [[0.30, 3], [0.15, 2], [0.0001, 1]]), pct),
            ni_check(),
            measured("Debt to equity", 3, de, lambda x: band(x, [[0.5, 3], [1.0, 2], [2.0, 1]], False),
                     lambda x: f"{x:.2f}x"),
            measured("Free cash flow margin", 3, fcf_margin, lambda x: band(x, [[0.10, 3], [0.0001, 2]]), pct),
            measured("Dividend covered by earnings (payout ratio)", 3, payout,
                     lambda x: band(x, [[0.60, 3], [0.90, 2], [1.20, 1]], False) if x > 0 else 0, pct),
        ]),
        Dimension("valuation", "Valuation and margin of safety", 20, [
            measured("Price / earnings", 5, pe, lambda x: band(x, t["pe_points"], False), lambda x: f"{x:.1f}x"),
            measured("Price / book", 3, pb, lambda x: band(x, t["pb_points"], False) if x > 0 else 0,
                     lambda x: f"{x:.1f}x"),
            measured("Dividend yield", 4, dy, lambda x: band(x, t["yield_points"]), pct),
            measured("Free cash flow yield", 3, fcf_y, lambda x: band(x, t["fcf_yield_points"]), pct),
            measured("Margin of safety vs base value", 5, mos, lambda x: band(x, t["safety_points"]), pct),
        ]),
        Dimension("management", "Management and corporate governance", 10, [
            R("Management track record and governance (research)", 7, "management"),
            measured("Dividend paid in each of the last 5 years", 3, years_paid,
                     lambda x: band(x, [[5, 3], [4, 2], [3, 1]]), lambda x: f"{x} of 5 years"),
        ]),
        Dimension("industry", "Industry and competitive positioning", 10, [
            R("Industry outlook and market position (research)", 10, "industry"),
        ]),
        Dimension("growth", "Growth prospects and catalysts", 10, [
            measured("Earnings per share growth (3-year, yearly)", 4, eps_g,
                     lambda x: band(x, [[0.30, 4], [0.20, 3], [0.10, 2], [0.0001, 1]]), pct),
            measured("Dividend per share growth (3-year, yearly)", 3, dps_g,
                     lambda x: band(x, [[0.20, 3], [0.10, 2], [0.0001, 1]]), pct),
            R("Upcoming catalysts (research)", 3, "growth_catalysts"),
        ]),
        Dimension("macro", "Macroeconomic exposure", 5, [
            R("Exposure to naira, inflation, rates and policy (research)", 5, "macro"),
        ]),
        Dimension("technical", "Market sentiment and technical analysis", 5, [
            measured("Price above 50-day average", 1, above, lambda x: 1 if x > 0 else 0, pct),
            measured("RSI not overbought or collapsing (35-70)", 1, rsi, lambda x: 1 if 35 <= x <= 70 else 0,
                     lambda x: f"{x:.0f}"),
            measured("3-month price trend positive", 1, r3, lambda x: 1 if x > 0 else 0, pct),
            measured("MACD momentum positive", 1, macd, lambda x: 1 if x > 0 else 0, lambda x: f"{x:+.2f}"),
            measured("Trading volume rising", 1, vt, lambda x: 1 if x > 0 else 0, pct),
        ]),
        Dimension("risk", "Risk assessment", 5, [
            measured("Price volatility", 2, vol, lambda x: band(x, [[0.30, 2], [0.50, 1]], False), pct),
            measured("Largest fall from a high", 1, dd, lambda x: 1 if x > -0.20 else 0, pct),
            measured("Interest cover", 1, cover, lambda x: 1 if x >= 3 else 0, lambda x: f"{x:.1f}x"),
            R("Red flags: governance, legal, regulatory (research)", 1, "risk_flags"),
        ]),
        Dimension("liquidity", "Liquidity and ownership structure", 5, [
            measured("Average value traded per day", 3, adv, lambda x: band(x, t["liquidity_points"]), naira),
            R("Ownership and free float (research)", 2, "ownership"),
        ]),
    ]
    caps = []
    if bank is not None:
        dims, caps = bank_dimensions(dims, data, bank, cfg, today, val, pb, ni_check, payout, vol, dd, R)
    total = sum(d.points for d in dims)
    coverage = sum(d.covered for d in dims)
    extras = {"pe": pe, "pb": pb, "dy": dy, "fcf_yield": fcf_y, "rsi": rsi, "ma50": ma50,
              "ma200": m.moving_average(data, 200), "r1m": m.period_return(data, 30), "r3m": r3,
              "r6m": m.period_return(data, 182), "r1y": m.period_return(data, 365), "vol": vol, "dd": dd,
              "adv": adv, "price": price, "mcap": mcap, "dps_g": dps_g, "years_paid": years_paid,
              "payout": payout, "target": stat(data, "Price Target"),
              "sr": m.support_resistance(data), "caps": caps,
              "model": "bank" if bank is not None else "generic",
              "bank_flags": (bank or {}).get("flags") or []}
    return dims, total, coverage, val, extras


# ---------------------------------------------------------------- the bank model

def reported(name, mx, fact_sources, scorer, fmt):
    fact, sources = fact_sources
    c = measured(name, mx, fact, scorer, fmt)
    c.kind, c.sources = "reported", sources
    return c


def bank_dimensions(dims, data, notes, cfg, today, val, pb, ni_check, payout, vol, dd, R):
    """Swap the generic checks that do not fit a bank for bank checks. Dimension weights stay the same.
    Returns (dims, caps): caps are (highest label allowed, reason) pairs for classify()."""
    b = cfg.get("banks") or {}
    bt = b.get("thresholds") or {}
    max_age = b.get("figure_max_age_days", 400)
    car = bk.figure(notes, "capital_adequacy_ratio", today, max_age)
    npl = bk.figure(notes, "npl_ratio", today, max_age)
    cti = bk.figure(notes, "cost_to_income", today, max_age)
    cor = bk.cost_of_risk(data)
    roe = stat(data, "Return on Equity (ROE)")
    free, free_src, free_kind = bk.dividend_freedom(notes, data, today, max_age)
    jpb = val.get("justified_pb", {}).get("base")
    pb_vs = m.Fact(pb.value / jpb, pb.source, pb.as_of, f"price/book {pb.value:.2f} vs {jpb:.2f} justified by ROE") \
        if pb.ok and jpb else Fact_none("needs price/book, return on equity above growth, and a required return")

    def divcheck():
        c = Check("Free to pay dividends (no CBN or legal hold)", 2, 0, False, f"missing: {free.note}")
        if free.ok:
            c = Check(c.name, 2, 2 if free.value else 0, True,
                      ("yes: " if free.value else "NO: ") + free.note
                      + (f" (source: {free.source}, {free.as_of})" if free.source else ""))
        c.kind, c.sources = free_kind, free_src
        return c

    by = {d.key: d for d in dims}
    payout_check = next(c for c in by["financial"].checks if c.name.startswith("Dividend covered"))
    dps = val.get("dps")
    if dps is not None and dps.ok and dps.value == 0:
        # A low payout ratio from no dividend at all is not "well covered" for a dividend investor.
        payout_check = Check(payout_check.name, payout_check.max, 0, True,
                             "no cash dividend paid in the last 12 months, so nothing to cover")
    by["business"].checks = [
        by["business"].checks[0],
        reported("Cost-to-income ratio", 3, cti, lambda x: band(x, bt["cost_to_income_points"], False), pct),
        measured("Return on equity", 2, roe, lambda x: band(x, bt["roe_points"]), pct),
    ]
    by["financial"].checks = [
        reported("Capital adequacy ratio", 4, car, lambda x: band(x, bt["car_points"]), pct),
        reported("Non-performing loan ratio", 3, npl, lambda x: band(x, bt["npl_points"], False), pct),
        measured("Cost of risk (loan-loss provisions / loans)", 2, cor,
                 lambda x: band(x, bt["cost_of_risk_points"], False), pct),
        ni_check(),
        payout_check,
    ]
    v = by["valuation"].checks
    by["valuation"].checks = [c if not c.name.startswith("Free cash flow yield") else
                              measured("Price/book vs what its return on equity justifies", 3, pb_vs,
                                       lambda x: band(x, bt["pb_vs_justified_points"], False) if x > 0 else 0,
                                       lambda x: f"{x:.2f}x") for c in v]
    by["risk"].checks = [
        measured("Price volatility", 1, vol, lambda x: 1 if x <= 0.30 else 0, pct),
        measured("Largest fall from a high", 1, dd, lambda x: 1 if x > -0.20 else 0, pct),
        divcheck(),
        R("Red flags: governance, legal, regulatory (research)", 1, "risk_flags"),
    ]
    caps = []
    if free.ok and not free.value:
        caps.append(("Hold/Monitor", "capped at Hold: the bank may not pay dividends for now"))
    if car[0].ok and car[0].value < b.get("min_car", 0.15):
        caps.append(("Hold/Monitor (weak case)",
                     f"capped: capital adequacy {pct(car[0].value)} is below the {pct(b.get('min_car', 0.15))} minimum"))
    return dims, caps


def Fact_none(note):
    return m.Fact(None, note=note)


def stat(data, item):
    rows = [r for r in data["financials"] if r["statement"] == "statistics" and r["item"] == item]
    if not rows:
        return m.Fact(None, note=f"'{item}' not collected")
    r = rows[-1]
    return m.Fact(r["value"], r["source"], r["fetched_at"][:10], "as published by the source")


LABELS = [(85, "Strong Buy Candidate"), (75, "Buy Candidate"), (65, "Hold/Monitor"),
          (50, "Hold/Monitor (weak case)"), (0, "Avoid")]
ASSESS = [(85, "Exceptional investment candidate"), (75, "Strong investment candidate"),
          (65, "Worth monitoring"), (50, "Weak investment case"), (0, "Avoid pending material improvement")]


def classify(total, coverage, mos, cfg, caps=()):
    need = cfg.get("min_coverage_for_label", 70)
    if coverage < need:
        return "Not enough data to classify", f"only {coverage:.0f} of 100 points could be checked (need {need})"
    label = next(lbl for cut, lbl in LABELS if total >= cut)
    why = next(a for cut, a in ASSESS if total >= cut)
    if mos is not None and mos < -0.15 and label in ("Strong Buy Candidate", "Buy Candidate"):
        label, why = "Hold/Monitor", why + "; downgraded because the price is well above estimated value"
    rank = [lbl for _, lbl in LABELS]
    for cap, reason in caps:
        if rank.index(label) < rank.index(cap):
            label, why = cap, why + "; " + reason
    return label, why
