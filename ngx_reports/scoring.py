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

def required_return(cfg, tbill_rate):
    v = cfg["valuation"]
    if tbill_rate is not None and tbill_rate.ok:
        r = tbill_rate.value + v["equity_premium"]
        return r, (f"T-bill yield {pct(tbill_rate.value, 2)} ({tbill_rate.note}; source: {tbill_rate.source}, "
                   f"auction {tbill_rate.as_of}) + {pct(v['equity_premium'])} extra for stock risk (judgement)")
    r = v["required_return_fallback"]
    return r, f"{pct(r)} (GUESS: no live T-bill rate collected yet)"


def two_stage_ddm(d0, g1, g2, r, years):
    """Value of dividends growing g1 a year for `years`, then g2 for ever, discounted at r."""
    pv, d = 0.0, d0
    for t in range(1, years + 1):
        d *= 1 + g1
        pv += d / (1 + r) ** t
    terminal = d * (1 + g2) / (r - g2)
    return pv + terminal / (1 + r) ** years


def valuation(data, cfg, price, today, tbill_rate=None, bank=False, sym=None, fund_nav=None):
    """Bear/base/bull values per share. Returns dict with values and the assumptions used.

    Methods, averaged where they exist:
    * earnings: last-12-months EPS x the peer group's P/E (lower quartile / median / upper quartile);
    * dividends: a two-stage dividend discount model (DDM). The dividend used is capped at earnings,
      so a payout the company cannot afford is not valued;
    * banks: book value x the price/book their return on equity justifies;
    * funds and REITs: net asset value per unit (replaces the earnings method).
    A stock that paid no cash dividend in the last 12 months is valued on earnings alone, and the
    dividend checks and the no-dividend cap (classify) keep it from scoring as a dividend stock."""
    v = cfg["valuation"]
    r, r_note = required_return(cfg, tbill_rate)
    eps = m.fin_latest(data, "Earnings Per Share")
    dps = m.dividends_ttm(data, today)
    hist_g = m.dividend_growth(data, today)
    eps_g = m.fin_cagr(data, "Earnings Per Share")
    roe = stat(data, "Return on Equity (ROE)") if bank else m.MISSING
    bvps = m.fin_latest(data, "Book Value Per Share") if bank else m.MISSING
    group, peer = pe_peers(cfg, sym)
    out = {"required_return": r, "assumptions": [f"Required yearly return: {r_note}."], "justified_pb": {},
           "peer_group": group, "peer": peer}
    ddm = v.get("ddm") or {}
    years, cap = ddm.get("high_growth_years", 5), ddm.get("max_near_growth", 0.25)
    # Near-term dividend growth: the slower of the company's own dividend and EPS growth.
    near = [x.value for x in (hist_g, eps_g) if x.ok]
    g1_base = max(0.0, min(min(near), cap)) if near else v["long_run_growth"]["base"]
    g1 = {"bear": g1_base / 2, "base": g1_base, "bull": min(cap, g1_base * 1.5)}
    for case in ("bear", "base", "bull"):
        vals, how = [], []
        if fund_nav is not None and fund_nav.ok:
            vals.append(fund_nav.value)
            how.append(f"net asset value ₦{fund_nav.value:,.2f} per unit ({fund_nav.note}, {fund_nav.as_of})")
        elif eps.ok and eps.value > 0:
            if peer:
                mult = peer[case]
                mtxt = f"{mult:.1f} P/E ({case} of {pdesc(group, peer)})"
            else:
                mult = v["pe_multiple"][case]
                mtxt = f"{mult} P/E (GUESS: no peer data)"
            vals.append(eps.value * mult)
            how.append(f"earnings ₦{eps.value:,.2f} x {mtxt}")
        if dps.ok and dps.value > 0:
            d0 = min(dps.value, eps.value) if eps.ok and eps.value > 0 and fund_nav is None else dps.value
            g2 = min(v["long_run_growth"][case], r - 0.03)
            g = min(g1[case], r - 0.01)
            vals.append(two_stage_ddm(d0, g, g2, r, years))
            capped = " (capped at earnings per share)" if d0 < dps.value else ""
            how.append(f"dividend ₦{d0:,.2f}{capped} growing {pct(g)} a year for {years} years, then {pct(g2)}, "
                       f"discounted at {pct(r)}")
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
    if peer:
        out["assumptions"].append(
            f"P/E multiples bear/base/bull {peer['bear']:.1f}/{peer['base']:.1f}/{peer['bull']:.1f}: lower quartile, "
            f"median and upper quartile of the {pdesc(group, peer)} on the collected prices and earnings "
            f"(measured, changes daily).")
    else:
        out["assumptions"].append(
            f"P/E multiples bear/base/bull: {v['pe_multiple']['bear']}/{v['pe_multiple']['base']}/"
            f"{v['pe_multiple']['bull']} (GUESS: no peer group could be measured).")
    out["assumptions"] += [
        f"Dividend model: near-term growth {pct(g1['base'])} (base case) for {years} years = the slower of the "
        f"company's 3-year dividend and EPS growth, capped at {pct(cap)}; bear half that, bull 1.5 times. After that, "
        f"long-run growth {pct(v['long_run_growth']['bear'])}/{pct(v['long_run_growth']['base'])}/"
        f"{pct(v['long_run_growth']['bull'])} (judgement).",
        "A dividend bigger than earnings is valued only up to earnings per share.",
        "Values average the methods that have data. A full discounted-cash-flow model is not built.",
    ]
    if dps.ok and dps.value == 0:
        out["assumptions"].append("No cash dividend in the last 12 months, so no dividend value: earnings only.")
    if bank:
        out["assumptions"].append(
            "Bank model: a third method, book value x the price/book justified by return on equity "
            "((ROE - growth) / (required return - growth)), is averaged in. It is skipped when ROE is "
            "not above the growth rate.")
    if fund_nav is not None:
        out["assumptions"].append("Fund model: net asset value per unit replaces the earnings method.")
    if data.get("fx_note"):
        out["assumptions"].append("Currency: " + data["fx_note"])
    out["eps"], out["dps"] = eps, dps
    if out["base"] and price.ok:
        out["margin_of_safety"] = out["base"] / price.value - 1
    else:
        out["margin_of_safety"] = None
    return out


def pe_peers(cfg, sym):
    from .peers import for_symbol
    return for_symbol(cfg.get("_peers"), sym)


def pdesc(group, peer):
    from .peers import describe
    return describe(group, peer)


def paid_dividend_recently(data, today, dps):
    """A cash dividend in the last 12 months, or one already announced."""
    return (dps.ok and dps.value > 0) or any((d["amount"] or 0) > 0 for d in m.next_dividend(data, today))


# ---------------------------------------------------------------- the score

def score(data, research, cfg, today, tbill_rate=None, bank=None, sym=None, fund=None):
    """bank: None for the generic model; a dict (research/bank notes, may be empty) for the bank model.
    fund: None, or a dict (research/fund notes, may be empty) for the fund and REIT model."""
    t = cfg["thresholds"]
    age = cfg.get("research_max_age_days", 120)
    price = m.price(data)
    fcfg = cfg.get("funds") or {}
    nav = nav_src = None
    if fund is not None:
        from . import funds as fd
        nav, nav_src, nav_kind = fd.nav_per_unit(fund, data, today, fcfg.get("figure_max_age_days", 200))
    val = valuation(data, cfg, price, today, tbill_rate, bank=bank is not None, sym=sym, fund_nav=nav)
    R = lambda name, mx, key: research_check(name, mx, research, key, age, today)  # noqa: E731

    eps, dps = val["eps"], val["dps"]
    pe = m.ratio(price, eps, "share price / earnings per share (last 12 months)") if eps.ok and eps.value > 0 else \
        Fact_none("company made a loss or earnings missing")
    peer = val.get("peer")
    pe_rel = m.Fact(pe.value / peer["base"], pe.source, pe.as_of,
                    f"P/E {pe.value:.1f} vs {peer['base']:.1f} median of the {pdesc(val['peer_group'], peer)}") \
        if pe.ok and peer and peer.get("base") else Fact_none(pe.note or "no peer P/E")
    bvps = m.fin_latest(data, "Book Value Per Share")
    pb = m.ratio(price, bvps, "share price / book value per share")
    dy = m.ratio(dps, price, "dividends paid in the last 12 months / share price")
    fcf = m.fin_latest(data, "Free Cash Flow")
    shares = m.shares_outstanding(data)
    mcap = m.Fact(price.value * shares.value, price.source, price.as_of) if price.ok and shares.ok else m.MISSING
    fcf_y = m.ratio(fcf, mcap, "free cash flow / market value")
    mos = m.Fact(val["margin_of_safety"], "this report's valuation", today.isoformat()) \
        if val["margin_of_safety"] is not None else Fact_none("no intrinsic value estimate")
    paid = paid_dividend_recently(data, today, dps)

    opm = m.fin_latest(data, "Operating Margin")
    roe = stat(data, "Return on Equity (ROE)")
    roic = stat(data, "Return on Invested Capital (ROIC)")
    wacc = stat(data, "Weighted Average Cost of Capital (WACC)")
    rev_g = m.fin_cagr(data, "Revenue")
    ni = m.fin_latest(data, "Net Income")
    ni_fy = list(m.fin_series(data, "Net Income").values())
    de = stat(data, "Debt / Equity")
    fcf_margin = m.fin_latest(data, "FCF Margin")
    payout = stat(data, "Payout Ratio")
    fcf_payout = stat(data, "FCF Payout Ratio")
    years_paid = m.dividend_years_paid(data, today)
    eps_g = m.fin_cagr(data, "Earnings Per Share")
    dps_g = m.dividend_growth(data, today)
    piotroski = stat(data, "Piotroski F-Score")
    altman = stat(data, "Altman Z-Score")
    ev_ebitda = stat(data, "EV / EBITDA")
    dilution = stat(data, "Shares Change (YoY)")
    float_sh, shares_st = stat(data, "Float"), stat(data, "Shares Outstanding")
    free_float = m.Fact(float_sh.value / shares_st.value, float_sh.source, float_sh.as_of,
                        "shares free to trade / all shares") \
        if float_sh.ok and shares_st.ok and shares_st.value else Fact_none("float or share count not collected")
    ocf = m.fin_latest(data, "Operating Cash Flow")
    quality = m.Fact(ocf.value / ni.value, ocf.source, ocf.as_of,
                     f"operating cash flow {naira(ocf.value)} / net income {naira(ni.value)} ({ni.note})") \
        if ocf.ok and ni.ok and ni.value > 0 else Fact_none("needs positive net income and operating cash flow")
    cover = m.Fact(eps.value / dps.value, eps.source, eps.as_of,
                   f"EPS ₦{eps.value:,.2f} / dividend ₦{dps.value:,.2f} (last 12 months)") \
        if eps.ok and dps.ok and dps.value > 0 else \
        (m.Fact(0.0, dps.source, dps.as_of, "no cash dividend in the last 12 months, so nothing to cover")
         if dps.ok else Fact_none("no dividend data"))
    roic_spread = m.Fact(roic.value - wacc.value, roic.source, roic.as_of,
                         f"ROIC {pct(roic.value)} minus cost of capital (WACC) {pct(wacc.value)}") \
        if roic.ok and wacc.ok else Fact_none("needs ROIC and WACC from stockanalysis.com statistics")
    ma50 = m.moving_average(data, 50)
    above = m.Fact(price.value / ma50.value - 1, ma50.source, ma50.as_of) if price.ok and ma50.ok else \
        m.Fact(None, note=ma50.note)
    rsi = m.rsi(data)
    r3 = m.period_return(data, 91)
    macd = m.macd(data)
    vt = m.volume_trend(data)
    vol = m.volatility(data)
    dd = m.max_drawdown(data)
    icover = stat(data, "Interest Coverage")
    adv = m.avg_daily_value(data)
    sector = ((data.get("latest") or {}).get("sector") or "").upper()
    financial_co = sector == "FINANCIAL SERVICES"

    def ni_check(mx=2):
        name = "Profitable and growing profit"
        if not ni.ok:
            return Check(name, mx, 0, False, "missing: no net income figure")
        pts = (2 if ni.value > 0 else 0) if mx >= 3 else (1 if ni.value > 0 else 0)
        prev = ni_fy[-1]["value"] if ni_fy else None
        if prev is not None and ni.value > prev:
            pts += 1
        return Check(name, mx, pts, True,
                     f"net income {naira(ni.value)} ({ni.note}); last full year {naira(prev)} (source: {ni.source})")

    def return_on_capital(mx=3):
        if roic.ok:
            return measured("Return on invested capital (ROIC)", mx, roic,
                            lambda x: band(x, [[0.20, 3], [0.12, 2], [0.0001, 1]]) * mx / 3, pct)
        c = measured("Return on invested capital (ROIC)", mx, roe,
                     lambda x: band(x, [[0.25, 3], [0.15, 2], [0.0001, 1]]) * mx / 3, pct)
        if c.available:
            c.detail = "ROIC not published, return on equity used: " + c.detail
        return c

    dims = [
        Dimension("business", "Business quality and competitive advantage", 15, [
            R("Business model and moat (research)", 9, "business"),
            measured("Operating margin", 3, opm, lambda x: band(x, [[0.25, 3], [0.15, 2], [0.0001, 1]]), pct),
            return_on_capital(3),
        ]),
        Dimension("financial", "Financial strength and earnings quality", 15, [
            measured("Revenue growth (3-year, yearly)", 2, rev_g,
                     lambda x: band(x, [[0.25, 2], [0.0001, 1]]), pct),
            ni_check(2),
            measured("Debt to equity", 2, de, lambda x: band(x, [[0.5, 2], [1.5, 1]], False),
                     lambda x: f"{x:.2f}x"),
            measured("Free cash flow margin", 2, fcf_margin, lambda x: band(x, [[0.10, 2], [0.0001, 1]]), pct),
            measured("Dividend covered by earnings (EPS / dividend)", 3, cover,
                     lambda x: band(x, t["dividend_cover_points"]), lambda x: f"{x:.2f}x"),
            measured("Earnings backed by cash (operating cash flow / net income)", 2, quality,
                     lambda x: band(x, [[1.0, 2], [0.7, 1]]), lambda x: f"{x:.2f}x"),
            measured("Piotroski F-score (9 accounting health tests)", 2, piotroski,
                     lambda x: band(x, [[7, 2], [5, 1]]), lambda x: f"{x:.0f} of 9"),
        ]),
        Dimension("valuation", "Valuation and margin of safety", 20, [
            measured("Price / earnings vs sector peers", 4, pe_rel,
                     lambda x: band(x, t["pe_vs_sector_points"], False), lambda x: f"{x:.2f}x the peer median"),
            measured("Price / book", 2, pb, lambda x: band(x, t["pb_points"], False) if x > 0 else 0,
                     lambda x: f"{x:.1f}x"),
            measured("Dividend yield", 4, dy, lambda x: band(x, t["yield_points"]), pct),
            measured("Free cash flow yield", 2, fcf_y, lambda x: band(x, t["fcf_yield_points"]), pct),
            measured("Enterprise value / EBITDA", 2, ev_ebitda,
                     lambda x: band(x, t["ev_ebitda_points"], False) if x > 0 else 0, lambda x: f"{x:.1f}x"),
            measured("Margin of safety vs base value", 6, mos, lambda x: band(x, t["safety_points"]), pct),
        ]),
        Dimension("management", "Management, governance and capital allocation", 10, [
            R("Management track record and governance (research)", 4, "management"),
            measured("Dividend paid in each of the last 5 years", 2, years_paid,
                     lambda x: band(x, [[5, 2], [4, 1]]), lambda x: f"{x} of 5 years"),
            measured("Return on capital above its cost (ROIC - WACC)", 2, roic_spread,
                     lambda x: band(x, [[0.05, 2], [0.0, 1]]), lambda x: f"{x * 100:+.1f} points"),
            measured("Dividends paid out of free cash flow (FCF payout ratio)", 1, fcf_payout,
                     lambda x: 1 if 0 < x <= 0.8 else 0, pct),
            measured("No big share dilution (share count change, 1 year)", 1, dilution,
                     lambda x: 1 if x <= 0.02 else 0, pct),
        ]),
        Dimension("industry", "Industry and competitive positioning", 10, [
            R("Industry outlook and market position (research)", 10, "industry"),
        ]),
        Dimension("growth", "Growth prospects and catalysts", 10, [
            measured("Earnings per share growth (3-year, yearly)", 4, eps_g,
                     lambda x: band(x, [[0.30, 4], [0.20, 3], [0.10, 2], [0.0001, 1]]), pct),
            dividend_growth_check(dps_g, paid),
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
            measured("Price volatility", 2 if financial_co else 1, vol,
                     (lambda x: band(x, [[0.30, 2], [0.50, 1]], False)) if financial_co else
                     (lambda x: 1 if x <= 0.40 else 0), pct),
            measured("Largest fall from a high", 1, dd, lambda x: 1 if x > -0.20 else 0, pct),
            measured("Interest cover", 1, icover, lambda x: 1 if x >= 3 else 0, lambda x: f"{x:.1f}x"),
            *([] if financial_co else [
                measured("Altman Z-score (distress test; above 3 is safe)", 1, altman,
                         lambda x: 1 if x >= 3 else 0, lambda x: f"{x:.2f}")]),
            R("Red flags: governance, legal, regulatory (research)", 1, "risk_flags"),
        ]),
        Dimension("liquidity", "Liquidity and ownership structure", 5, [
            measured("Average value traded per day", 3, adv, lambda x: band(x, t["liquidity_points"]), naira),
            measured("Free float at least 20% of shares", 1, free_float, lambda x: 1 if x >= 0.20 else 0, pct),
            R("Ownership and free float (research)", 1, "ownership"),
        ]),
    ]
    caps = []
    model = "generic"
    if bank is not None:
        model = "bank"
        dims, caps = bank_dimensions(dims, data, bank, cfg, today, val, pb, ni_check, payout, vol, dd, R)
    elif fund is not None:
        model = "fund"
        dims = fund_dimensions(sym, dims, data, fund, cfg, today, val, price, dy, dps_g, ni_check, vol, dd, R,
                               tbill_rate, nav, nav_src, nav_kind, eps, dps, years_paid, adv)
    if not paid and dps.ok:
        caps.append((cfg.get("no_dividend_cap", "Hold/Monitor (weak case)"),
                     "capped: no cash dividend in the last 12 months and none announced (dividend focus)"))
    total = sum(d.points for d in dims)
    coverage = sum(d.covered for d in dims)
    extras = {"pe": pe, "pb": pb, "dy": dy, "fcf_yield": fcf_y, "rsi": rsi, "ma50": ma50,
              "ma200": m.moving_average(data, 200), "r1m": m.period_return(data, 30), "r3m": r3,
              "r6m": m.period_return(data, 182), "r1y": m.period_return(data, 365), "vol": vol, "dd": dd,
              "adv": adv, "price": price, "mcap": mcap, "dps_g": dps_g, "years_paid": years_paid,
              "payout": payout, "target": stat(data, "Price Target"),
              "sr": m.support_resistance(data), "caps": caps, "model": model,
              "bank_flags": (bank or {}).get("flags") or [], "fund_flags": (fund or {}).get("flags") or [],
              "cover": cover, "pe_rel": pe_rel, "peer_group": val.get("peer_group"), "nav": nav,
              "fit": portfolio_fit(dy, dps_g, years_paid, adv, tbill_rate, cfg)}
    return dims, total, coverage, val, extras


def dividend_growth_check(dps_g, paid):
    name = "Dividend per share growth (3-year, yearly)"
    c = measured(name, 3, dps_g, lambda x: band(x, [[0.20, 3], [0.10, 2], [0.0001, 1]]), pct)
    if c.available and not paid:
        c.points, c.detail = 0, "past growth does not count: no cash dividend in the last 12 months; " + c.detail
    return c


# ---------------------------------------------------------------- portfolio fit

def portfolio_fit(dy, dps_g, years_paid, adv, tbill_rate, cfg):
    """How well a stock suits a dividend-plus-growth portfolio, 0-10. Kept outside the 100 points:
    the score says how good the company and price are; fit says how well it serves YOUR goal.
    Income 4 (yield vs the T-bill), income growth 2, reliability 2, can be bought and sold 2."""
    parts, pts = [], 0
    tb = tbill_rate.value if tbill_rate is not None and tbill_rate.ok else \
        cfg["valuation"]["required_return_fallback"] - cfg["valuation"]["equity_premium"]
    if dy.ok:
        rel = dy.value / tb if tb else 0
        p = band(rel, [[1.0, 4], [0.75, 3], [0.5, 2], [0.25, 1]])
        pts += p
        parts.append(f"income {p}/4 (yield {pct(dy.value)} is {rel:.2f}x the T-bill yield {pct(tb)})")
    else:
        parts.append("income 0/4 (no yield data)")
    p = band(dps_g.value, [[0.10, 2], [0.0001, 1]]) if dps_g.ok else 0
    pts += p
    parts.append(f"income growth {p}/2 (3-year dividend growth {pct(dps_g.value) if dps_g.ok else 'n/a'})")
    p = band(years_paid.value, [[5, 2], [4, 1]]) if years_paid.ok else 0
    pts += p
    parts.append(f"reliability {p}/2 ({years_paid.value if years_paid.ok else 'n/a'} of 5 years paid)")
    p = band(adv.value, [[50_000_000, 2], [5_000_000, 1]]) if adv.ok else 0
    pts += p
    parts.append(f"tradeable {p}/2 (average {naira(adv.value) if adv.ok else 'n/a'} a day)")
    return {"points": pts, "why": "; ".join(parts)}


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
    r = val["required_return"]
    roe_spread = m.Fact(roe.value - r, roe.source, roe.as_of,
                        f"ROE {pct(roe.value)} minus required return {pct(r)} (T-bill + premium)") \
        if roe.ok else Fact_none("return on equity not collected")
    by["business"].checks = [
        by["business"].checks[0],
        reported("Cost-to-income ratio", 3, cti, lambda x: band(x, bt["cost_to_income_points"], False), pct),
        measured("Return on equity", 3, roe, lambda x: band(x, bt["roe_points"]), pct),
    ]
    by["financial"].checks = [
        reported("Capital adequacy ratio", 4, car, lambda x: band(x, bt["car_points"]), pct),
        reported("Non-performing loan ratio", 3, npl, lambda x: band(x, bt["npl_points"], False), pct),
        measured("Cost of risk (loan-loss provisions / loans)", 2, cor,
                 lambda x: band(x, bt["cost_of_risk_points"], False), pct),
        ni_check(3),
        payout_check,
    ]
    v = by["valuation"].checks
    by["valuation"].checks = [c if not c.name.startswith("Free cash flow yield") else
                              measured("Price/book vs what its return on equity justifies", 4, pb_vs,
                                       lambda x: band(x, bt["pb_vs_justified_points"], False) if x > 0 else 0,
                                       lambda x: f"{x:.2f}x") for c in v
                              if not c.name.startswith("Enterprise value")]
    mg = by["management"].checks
    by["management"].checks = [
        mg[0], mg[1],
        measured("Return on equity above the required return", 2, roe_spread,
                 lambda x: band(x, [[0.05, 2], [0.0, 1]]), lambda x: f"{x * 100:+.1f} points"),
        measured("Keeps enough profit to grow capital (payout ratio at most 60%)", 1, payout,
                 lambda x: 1 if 0 < x <= 0.60 else 0, pct),
        mg[4],
    ]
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


# ---------------------------------------------------------------- the fund and REIT model

def fund_dimensions(sym, dims, data, notes, cfg, today, val, price, dy, dps_g, ni_check, vol, dd, R,
                    tbill_rate, nav, nav_src, nav_kind, eps, dps, years_paid, adv):
    """Swap the checks that do not fit a REIT or a fund (P/E, EV/EBITDA, ROIC, Piotroski...) for
    net-asset-value and distribution checks. Dimension weights stay the same."""
    from . import funds as fd
    f = cfg.get("funds") or {}
    ft = f.get("thresholds") or {}
    max_age = f.get("figure_max_age_days", 200)
    by = {d.key: d for d in dims}
    p_nav = m.Fact(price.value / nav.value, price.source, price.as_of,
                   f"price ₦{price.value:,.2f} / NAV ₦{nav.value:,.2f} per unit ({nav.note}, {nav.as_of})") \
        if price.ok and nav is not None and nav.ok and nav.value > 0 else Fact_none(nav.note if nav else "no NAV")
    tb = tbill_rate.value if tbill_rate is not None and tbill_rate.ok else None
    spread = m.Fact(dy.value - tb, dy.source, dy.as_of,
                    f"distribution yield {pct(dy.value)} minus one-year T-bill yield {pct(tb)}") \
        if dy.ok and tb is not None else Fact_none("needs the distribution yield and a T-bill rate")
    occ, occ_src = fd.figure(notes, "occupancy", today, max_age)
    gear, gear_src, gear_kind = fd.gearing(notes, data, today, max_age)
    navg = fd.nav_growth(data)
    cover = m.Fact(eps.value / dps.value, eps.source, eps.as_of,
                   f"earnings ₦{eps.value:,.2f} / distribution ₦{dps.value:,.2f} per unit (last 12 months)") \
        if eps.ok and dps.ok and dps.value > 0 else \
        (m.Fact(0.0, dps.source, dps.as_of, "no distribution in the last 12 months") if dps.ok and not dps.value
         else Fact_none("needs earnings per unit (statements) and distributions"))
    rev_g = m.fin_cagr(data, "Revenue")

    def tag(c, kind, sources):
        c.kind, c.sources = kind, sources
        return c

    is_reit = fd.kind(sym, cfg, notes) == "reit"
    occ_check = tag(measured("Occupancy (share of space let)", 3, occ,
                             lambda x: band(x, ft["occupancy_points"]), pct), "reported", occ_src) if is_reit else \
        R("Portfolio quality: borrowers, projects, concentration (research)", 3, "portfolio")
    by["business"].checks = [
        R("Quality of the assets and the manager's strategy (research)", 9, "business"),
        occ_check,
        measured("Rental or investment income growth (3-year, yearly)", 3, rev_g,
                 lambda x: band(x, [[0.15, 3], [0.05, 2], [0.0001, 1]]), pct),
    ]
    by["financial"].checks = [
        tag(measured("Low borrowing (debt / total assets)", 4, gear,
                     lambda x: band(x, ft["gearing_points"], False), pct), gear_kind, gear_src),
        measured("Distribution covered by earnings", 4, cover,
                 lambda x: band(x, ft["distribution_cover_points"]), lambda x: f"{x:.2f}x"),
        measured("NAV per unit growth (3-year, yearly)", 4, navg,
                 lambda x: band(x, [[0.10, 4], [0.05, 3], [0.0001, 2]]), pct),
        ni_check(3),
    ]
    by["valuation"].checks = [
        tag(measured("Price / net asset value (discount = margin of safety)", 8, p_nav,
                     lambda x: band(x, ft["price_to_nav_points"], False), lambda x: f"{x:.2f}x"),
            nav_kind, nav_src or []),
        measured("Distribution yield", 6, dy, lambda x: band(x, ft["yield_points"]), pct),
        measured("Distribution yield vs one-year T-bill", 6, spread,
                 lambda x: band(x, ft["spread_points"]), lambda x: f"{x * 100:+.1f} points"),
    ]
    by["management"].checks = [
        R("Manager track record, fees and governance (research)", 7, "management"),
        measured("Distribution paid in each of the last 5 years", 3, years_paid,
                 lambda x: band(x, [[5, 3], [4, 2], [3, 1]]), lambda x: f"{x} of 5 years"),
    ]
    by["risk"].checks = [
        measured("Price volatility", 2, vol, lambda x: band(x, [[0.20, 2], [0.35, 1]], False), pct),
        measured("Largest fall from a high", 2, dd, lambda x: band(x, [[-0.10, 2], [-0.20, 1]]), pct),
        R("Red flags: governance, legal, regulatory (research)", 1, "risk_flags"),
    ]
    by["liquidity"].checks = [
        measured("Average value traded per day", 3, adv, lambda x: band(x, cfg["thresholds"]["liquidity_points"]),
                 naira),
        R("Ownership and free float (research)", 2, "ownership"),
    ]
    return dims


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
