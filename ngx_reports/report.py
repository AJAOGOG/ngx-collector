"""Writes the reports: one page per stock plus a ranked summary with alerts."""
import csv
from datetime import date
from pathlib import Path

from . import metrics as m
from .opportunities import opportunities_section
from .scoring import classify, naira, pct, score

DISCLAIMER = ("_Research aid, not financial advice. Figures come from free public sources and can be "
              "wrong or late; check the company's own filings on ngxgroup.com before acting._")


def _fact(f, fmt):
    if not f.ok:
        return f"n/a ({f.note})" if f.note else "n/a"
    return fmt(f.value)


def stock_report(sym, data, research, cfg, today, tbill_rate, bank=None, fund=None):
    """bank / fund: research/bank or research/fund notes (a dict, may be empty) to score with the
    bank or the fund model, else None."""
    dims, total, coverage, val, x = score(data, research, cfg, today, tbill_rate, bank, sym, fund)
    label, why = classify(total, coverage, val["margin_of_safety"], cfg, x["caps"])
    price = x["price"]
    research = research or {}
    notes = research.get("notes") or {}
    first, last, n_days = m.history_span(data)
    L = []
    add = L.append
    add(f"# {sym}: {research.get('name', sym)}")
    add("")
    add(f"Report date: **{today.isoformat()}**. Price data up to {price.as_of or 'n/a'}; "
        f"price history {first} to {last} ({n_days} trading days). Sector: {(data['latest'] or {}).get('sector', 'n/a')}.")
    add("")
    if x["model"] == "bank":
        add("Scored with the **bank model**: capital adequacy, bad loans (NPL ratio), cost of risk, "
            "cost-to-income, return on equity and freedom to pay dividends replace the debt, cash-flow "
            "and margin checks used for other companies.")
        add("")
        for f in x["bank_flags"]:
            add(f"> **Regulatory flag:** {f.get('issue', '')}")
            for s_ in f.get("sources") or []:
                add(f"> Source: [{s_.get('title', s_.get('url'))}]({s_.get('url', '')}) ({s_.get('date', 'date n/a')})")
            add("")
    if x["model"] == "fund":
        add("Scored with the **fund and REIT model**: price against net asset value (NAV), distribution "
            "yield and its spread over T-bills, distribution cover, borrowing and NAV growth replace the "
            "earnings multiples and cash-flow checks used for companies.")
        add("")
        for f in x["fund_flags"]:
            add(f"> **Flag:** {f.get('issue', '')}")
            for s_ in f.get("sources") or []:
                add(f"> Source: [{s_.get('title', s_.get('url'))}]({s_.get('url', '')}) ({s_.get('date', 'date n/a')})")
            add("")
    if data.get("fx_note"):
        add(f"_Currency: {data['fx_note']}_")
        add("")
    add("| | |\n|---|---|")
    add(f"| **Investment score** | **{total:.0f} / 100** |")
    add(f"| Points that could be checked | {coverage:.0f} / 100 (confidence: {confidence(coverage)}) |")
    add(f"| Classification | **{label}** ({why}) |")
    add(f"| Current share price | {_fact(price, lambda v: f'₦{v:,.2f}')} (source: {price.source}, {price.as_of}) |")
    add(f"| Estimated value (base case) | {naira(val['base'])} |")
    add(f"| Margin of safety | {pct(val['margin_of_safety'])} "
        f"({'price below value' if (val['margin_of_safety'] or 0) > 0 else 'price above value'}) |")
    add(f"| Dividends, last 12 months | {_fact(val['dps'], lambda v: f'₦{v:,.2f} per share')} "
        f"(yield {_fact(x['dy'], pct)}) |")
    add(f"| Portfolio fit (dividend + growth goal) | {x['fit']['points']} / 10: {x['fit']['why']} |")
    if x.get("peer_group") and val.get("peer"):
        pe_txt = _fact(x["pe"], lambda v: f"{v:.1f}")
        add(f"| P/E vs peers | {pe_txt} vs {val['peer']['base']:.1f} median of the {x['peer_group']} group |")
    if tbill_rate is not None:
        add(f"| One-year T-bill yield (risk-free) | {pct(tbill_rate.value)} (auction {tbill_rate.as_of}, "
            f"source: {tbill_rate.source}) |")
    add("")
    if val["base"]:
        add("## Valuation scenarios")
        add("")
        add("| Scenario | Value per share | vs today's price | How it was worked out |\n|---|---|---|---|")
        for c in ("bear", "base", "bull"):
            v = val[c]
            vs = pct(v / price.value - 1) if v and price.ok else "n/a"
            add(f"| {c.title()} | {naira(v)} | {vs} | {val[c + '_how']} |")
        add("")
        add(f"**Entry price range (guide):** buy below {naira(val['base'] * 0.85)} "
            f"(15% under base value); strong value below {naira(val['base'] * 0.70)} (30% under).  ")
        add("**Expected holding period:** 3 to 5 years, collecting dividends (set by your dividend focus, "
            "not by the data).")
        add("")
    add("## Score by dimension")
    add("")
    add("| Dimension | Points | Checked |\n|---|---|---|")
    for d in dims:
        add(f"| {d.title} | {d.points:.1f} / {d.weight} | {d.covered:.0f} of {d.weight} |")
    add(f"| **Total** | **{total:.1f} / 100** | **{coverage:.0f} of 100** |")
    add("")
    add("### Why each score")
    for d in dims:
        add("")
        add(f"**{d.title}** ({d.points:.1f}/{d.weight})")
        add("")
        for c in d.checks:
            tag = {"research": "research", "reported": "reported figure"}.get(c.kind, "measured")
            add(f"- {c.name}: {c.points:g}/{c.max:g} [{tag}] {c.detail}")
            for s in c.sources:
                add(f"  - Source: [{s.get('title', s.get('url'))}]({s.get('url', '')}) ({s.get('date', 'date n/a')})")
    add("")
    add("## Market behaviour")
    add("")
    add("| Measure | Value |\n|---|---|")
    for lbl, key, fmt in [("1-month return", "r1m", pct), ("3-month return", "r3m", pct),
                          ("6-month return", "r6m", pct), ("1-year return", "r1y", pct),
                          ("50-day average price", "ma50", lambda v: f"₦{v:,.2f}"),
                          ("200-day average price", "ma200", lambda v: f"₦{v:,.2f}"),
                          ("RSI (14 days; above 70 hot, below 30 oversold)", "rsi", lambda v: f"{v:.0f}"),
                          ("Volatility (yearly)", "vol", pct), ("Largest fall from a high", "dd", pct),
                          ("Average value traded per day", "adv", naira)]:
        add(f"| {lbl} | {_fact(x[key], fmt)} |")
    s, r = x["sr"]
    add(f"| Support / resistance (recent low / high) | {_fact(s, lambda v: f'₦{v:,.2f}')} / "
        f"{_fact(r, lambda v: f'₦{v:,.2f}')} |")
    add("")
    add("## Dividends")
    add("")
    by = m.dividends_by_year(data)
    if by:
        add("| Year | Total per share |\n|---|---|")
        for y in sorted(by, reverse=True)[:8]:
            add(f"| {y} | ₦{by[y]:,.2f} |")
        add("")
        add(f"Source: {', '.join(sorted({d['source'] for d in data['dividends']}))}. "
            f"3-year dividend growth: {_fact(x['dps_g'], pct)}. Payout ratio: {_fact(x['payout'], pct)}.")
        up = m.next_dividend(data, today)
        for d in up:
            add(f"\n**Upcoming:** ₦{d['amount']:,.2f} per share. Qualification (ex) date {d['ex_date']}, "
                f"record date {d['record_date'] or 'n/a'}, payment {d['pay_date'] or 'n/a'}. "
                f"To qualify you must own the shares before the ex date.")
    else:
        add("No dividend history collected.")
    add("")
    for title, key in [("Investment thesis", "thesis"), ("Key concerns", "concerns"),
                       ("Catalysts to watch", "catalysts"), ("What would break the thesis", "invalidation")]:
        items = notes.get(key) or []
        add(f"## {title}")
        add("")
        if items:
            for it in items:
                add(f"- {it}")
        else:
            add("_Not researched yet. This needs research notes (research/" + sym + ".yaml)._")
        add("")
    if x["target"].ok:
        add(f"_Analyst price target published by stockanalysis.com: ₦{x['target'].value:,.2f} "
            f"(third-party estimate, not this report's view)._")
        add("")
    add("## Assumptions")
    add("")
    for a in val["assumptions"]:
        add(f"- {a}")
    add("")
    add("## Missing information")
    add("")
    missing = [f"- {d.title}: {c.name} ({c.detail.replace('missing: ', '')})"
               for d in dims for c in d.checks if not c.available]
    L += missing or ["- Nothing missing."]
    if research.get("reviewed"):
        L.append(f"\nResearch notes last reviewed {research['reviewed']} by {research.get('by', 'n/a')}.")
    add("")
    add(DISCLAIMER)
    summary = {"symbol": sym, "name": research.get("name", ""), "score": round(total, 1),
               "coverage": round(coverage), "label": label, "price": price.value,
               "base_value": val["base"], "mos": val["margin_of_safety"],
               "yield": x["dy"].value, "dps_growth": x["dps_g"].value, "sector": (data["latest"] or {}).get("sector"),
               "model": x["model"], "fit": x["fit"]["points"],
               "nav": x["nav"].value if x.get("nav") is not None and x["nav"].ok else None,
               "r1m": x["r1m"].value, "upcoming": m.next_dividend(data, today)}
    return "\n".join(L) + "\n", summary


def confidence(coverage):
    return "high" if coverage >= 85 else "medium" if coverage >= 70 else "low"


def summary_report(rows, previous, today, tbill_rate, data_by_sym, failures, peers=None, cfg=None,
                   history=None):
    L = [f"# NGX watchlist report, {today.isoformat()}", "",
         "Ranked by investment score (out of 100). \"Checked\" is how many of the 100 points had data "
         "behind them; a stock only gets a Buy/Avoid label when at least 70 could be checked. \"Fit\" "
         "(out of 10) is how well the stock serves a dividend-plus-growth portfolio: yield against "
         "T-bills, dividend growth, payment record and ease of trading. It is not part of the score.", "",
         "| # | Stock | Score | Checked | Fit | Classification | Price | Base value | Margin of safety | "
         "Dividend yield | Dividend growth (3y) |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    ranked = sorted(rows, key=lambda r: (-r["score"], r["symbol"]))
    L[2:2] = opportunities_section(rows, history or [], today, tbill_rate, cfg or {})
    for i, r in enumerate(ranked, 1):
        L.append(f"| {i} | [{r['symbol']}]({r['symbol']}.md) {r['name']} | {r['score']:.0f} | {r['coverage']} | "
                 f"{r.get('fit', '')} | {r['label']} | {naira(r['price'])} | {naira(r['base_value'])} | "
                 f"{pct(r['mos'])} | {pct(r['yield'])} | {pct(r['dps_growth'])} |")
    L += portfolio_section(rows, cfg or {})
    L += peer_section(peers)
    L += ["", "## Alerts since the last report", ""]
    alerts = []
    for r in ranked:
        p = previous.get(r["symbol"])
        if not p:
            continue
        if p["label"] != r["label"]:
            alerts.append(f"- **{r['symbol']}** classification changed: {p['label']} to {r['label']}.")
        if abs(r["score"] - float(p["score"])) >= 5:
            alerts.append(f"- **{r['symbol']}** score moved {float(p['score']):.0f} to {r['score']:.0f}.")
        if r["price"] and p.get("price") and abs(r["price"] / float(p["price"]) - 1) >= 0.10:
            alerts.append(f"- **{r['symbol']}** price moved {pct(r['price'] / float(p['price']) - 1)} "
                          f"(₦{float(p['price']):,.2f} to ₦{r['price']:,.2f}).")
    L += alerts or ["- No major changes."]
    L += ["", "## Dividend calendar (upcoming)", ""]
    cal = []
    for sym, data in data_by_sym.items():
        for d in m.next_dividend(data, today):
            cal.append((d["ex_date"], sym, d))
    if cal:
        L += ["| Stock | Amount | Qualification (ex) date | Payment date |", "|---|---|---|---|"]
        for ex, sym, d in sorted(cal):
            L.append(f"| {sym} | ₦{d['amount']:,.2f} | {ex} | {d['pay_date'] or 'n/a'} |")
    else:
        L.append("- No announced dividends with future dates in the data.")
    L += ["", "## Benchmark", "",
          (f"- One-year T-bill: {tbill_rate.note}, auction of {tbill_rate.as_of}, "
           f"source {tbill_rate.source}. This is the risk-free return a stock has to beat; valuations use it "
           f"plus a 5% extra for stock risk."
           if tbill_rate is not None else
           "- T-bill rate: not available (valuations use a guessed 22% required return; see report_config.yaml).")]
    L += ["", "## Data problems in the last 7 days", ""]
    L += [f"- {f[1]} / {f[2]} via {f[3]}: {f[4][:160]}" for f in failures[:15]] or ["- None."]
    L += ["", DISCLAIMER]
    return "\n".join(L) + "\n"


def portfolio_section(rows, cfg):
    p = cfg.get("portfolio") or {}
    held = [s.upper() for s in p.get("holdings") or []]
    if not held:
        return []
    by = {r["symbol"]: r for r in rows}
    sectors = {}
    for s in held:
        sectors.setdefault((by.get(s) or {}).get("sector") or "unknown", []).append(s)
    lim = p.get("max_sector_share", 0.35)
    L = ["", "## Your holdings by sector", "", "| Sector | Holdings | Share |", "|---|---|---|"]
    for sec, syms in sorted(sectors.items(), key=lambda kv: -len(kv[1])):
        share = len(syms) / len(held)
        flag = " (concentrated)" if share > lim else ""
        L.append(f"| {sec.title()} | {', '.join(syms)} | {pct(share, 0)}{flag} |")
    L.append("")
    L.append(f"_Counts holdings equally (the report does not know how much you own of each). "
             f"A sector above {pct(lim, 0)} is flagged; set holdings in report_config.yaml._")
    return L


def peer_section(peers):
    if not peers:
        return []
    L = ["", "## Sector P/E used for valuations", "",
         "Each stock's earnings value uses its peer group's P/E: lower quartile (bear), median (base) and upper "
         "quartile (bull), measured from the collected prices and earnings of the stocks in this report.", "",
         "| Peer group | Stocks with a usable P/E | Bear | Base | Bull |", "|---|---|---|---|---|"]
    for g, st in sorted(peers["groups"].items()):
        if st.get("borrowed"):
            L.append(f"| {g} | {st['own']} (too few: whole market used) | {st['bear']:.1f} | {st['base']:.1f} | "
                     f"{st['bull']:.1f} |")
        else:
            L.append(f"| {g} | {st['n']} | {st['bear']:.1f} | {st['base']:.1f} | {st['bull']:.1f} |")
    mk = peers["market"]
    if mk["n"]:
        L.append(f"| Whole market | {mk['n']} | {mk['bear']:.1f} | {mk['base']:.1f} | {mk['bull']:.1f} |")
    return L


def read_history(path):
    return list(csv.DictReader(path.open())) if path.exists() else []


def read_previous(path):
    if not path.exists():
        return {}
    rows = list(csv.DictReader(path.open()))
    if not rows:
        return {}
    before = [r for r in rows if r["date"] < date.today().isoformat()] or rows
    last = max(r["date"] for r in before)
    return {r["symbol"]: r for r in before if r["date"] == last}


def append_history(path, rows, today):
    new = not path.exists()
    keep = []
    if not new:
        keep = [r for r in csv.DictReader(path.open()) if r["date"] != today.isoformat()]
    fields = ["date", "symbol", "score", "coverage", "label", "price", "base_value", "mos", "fit"]
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for r in keep:
            w.writerow({k: r.get(k) for k in fields})
        for r in rows:
            w.writerow({"date": today.isoformat(), **{k: r.get(k) for k in fields if k != "date"}})


def write_all(out_dir: Path, today, pages, summary_md):
    for folder in (out_dir / "latest", out_dir / today.isoformat()):
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob("*.md"):
            old.unlink()
        (folder / "README.md").write_text(summary_md)
        for sym, md in pages.items():
            (folder / f"{sym}.md").write_text(md)
