"""'Opportunities this week': the top of the summary and the email.

Lists every case in the collected data where there may be money to make, ranked, each with a
one-line reason and the figures behind it. It finds nothing that the report itself doesn't measure:
- Buy zone: price at least 15% below the base value (the report's buy-below price).
- Dividends to catch: a cash dividend whose qualification (ex) date is in the next 30 days.
- Funds and REITs trading below their net asset value.
- Upgrades: classification improved, or score up 5+ points, against the report about a week ago,
  for stocks now scoring 60 or more.
- Sharp falls in good stocks: down 10%+ in a week or 15%+ in a month while scoring 55 or more.
- Close to the buy zone: 5-15% below base value.
At most `opportunities_per_category` (report_config.yaml, default 8) are listed per kind, best scores first.
- Dividend yield above the T-bill yield (or 10%+), from a stock scoring 50 or more.
Stocks with fewer than 60 checked points are marked "low confidence"; a margin of safety above
100% is flagged as "check the figures" rather than counted, because it usually means bad data.
"""
from datetime import date, timedelta

from .scoring import naira, pct

LABEL_ORDER = ["Avoid", "Not enough data to classify", "Hold/Monitor (weak case)", "Hold/Monitor",
               "Buy Candidate", "Strong Buy Candidate"]


def _conf(r):
    return "" if (r.get("coverage") or 0) >= 70 else (
        " _(medium confidence)_" if (r.get("coverage") or 0) >= 60 else " _(low confidence: little data checked)_")


def _week_ago(history, today):
    """Rows of the last report at least 5 days before today, by symbol."""
    cutoff = (today - timedelta(days=5)).isoformat()
    dates = sorted({h["date"] for h in history if h["date"] <= cutoff})
    if not dates:
        return {}, None
    d = dates[-1]
    return {h["symbol"]: h for h in history if h["date"] == d}, d


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def find(rows, history, today, tbill_rate):
    """Return a list of (priority, symbol, category, text) opportunities."""
    out, odd = [], []
    tb = tbill_rate.value if tbill_rate is not None and getattr(tbill_rate, "ok", False) else None
    before, before_date = _week_ago(history, today)
    soon = (today + timedelta(days=30)).isoformat()
    for r in rows:
        sym, price, mos, score = r["symbol"], r.get("price"), r.get("mos"), r.get("score") or 0
        name = f"**{sym}**"
        if mos is not None and mos > 1.0:
            odd.append(sym)
        elif r.get("base_value") and price and price <= r["base_value"] * 0.85:
            out.append((1, sym, "Buy zone", f"{sym}|buy",
                        f"{name}: price {naira(price)} is {pct(1 - price / r['base_value'], 0)} below its "
                        f"estimated value of "
                        f"{naira(r['base_value'])} (buy-below price {naira(r['base_value'] * 0.85)}). "
                        f"Score {score:.0f}, {r['label']}.{_conf(r)}"))
        elif r.get("base_value") and price and price <= r["base_value"] * 0.95:
            out.append((6, sym, "Close to the buy zone", f"{sym}|near",
                        f"{name}: {naira(price)}, {pct(1 - price / r['base_value'], 0)} below estimated value "
                        f"{naira(r['base_value'])}; enters the buy zone "
                        f"below {naira(r['base_value'] * 0.85)}.{_conf(r)}"))
        for d in r.get("upcoming") or []:
            if not (today.isoformat() <= d["ex_date"] <= soon) or not price:
                continue
            one = d["amount"] / price
            ann = r.get("yield")
            beats = f", above the T-bill yield of {pct(tb)}" if tb and ann and ann > tb else ""
            last_day = date.fromisoformat(d["ex_date"]) - timedelta(days=1)
            while last_day.weekday() >= 5:
                last_day -= timedelta(days=1)
            if last_day < today:
                continue
            out.append((2, sym, "Dividend to catch", f"{sym}|div|{d['ex_date']}",
                        f"{name}: ₦{d['amount']:,.2f} a share ({pct(one)} of today's price), paid "
                        f"{d.get('pay_date') or 'date n/a'}. Buy by {last_day:%a %d %b} to qualify "
                        f"(qualification date {d['ex_date']}). Yearly dividend yield {pct(ann)}{beats}."
                        f"{_conf(r)}"))
        nav = r.get("nav")
        if nav and price and price / nav <= 0.90:
            out.append((3, sym, "Below net asset value", f"{sym}|nav",
                        f"{name}: units at {naira(price)} against net asset value {naira(nav)} "
                        f"({pct(1 - price / nav, 0)} discount); dividend yield {pct(r.get('yield'))}.{_conf(r)}"))
        p, fell = before.get(sym), False
        if p:
            old_label, old_score, old_price = p.get("label"), _f(p.get("score")), _f(p.get("price"))
            if score >= 60 and old_label in LABEL_ORDER and r["label"] in LABEL_ORDER and \
                    LABEL_ORDER.index(r["label"]) > LABEL_ORDER.index(old_label) and \
                    r["label"] != "Not enough data to classify":
                out.append((4, sym, "Upgraded", f"{sym}|up|{r['label']}|{score:.0f}",
                            f"{name}: upgraded from {old_label} to {r['label']} since {before_date} "
                            f"(score {old_score:.0f} to {score:.0f})."))
            elif old_score is not None and score >= 60 and score - old_score >= 5:
                out.append((4, sym, "Upgraded", f"{sym}|up|{r['label']}|{score:.0f}",
                            f"{name}: score up {old_score:.0f} to {score:.0f} since {before_date}.{_conf(r)}"))
            if old_price and price and score >= 55 and price / old_price - 1 <= -0.10:
                out.append((5, sym, "Sharp fall in a good stock", f"{sym}|fall",
                            f"{name}: down {pct(1 - price / old_price, 0)} since {before_date} "
                            f"(₦{old_price:,.2f} to ₦{price:,.2f}) while scoring {score:.0f}. Check the news "
                            f"before buying the dip."))
                fell = True
        r1m = r.get("r1m")
        if not fell and r1m is not None and r1m <= -0.15 and score >= 55:
            out.append((5, sym, "Sharp fall in a good stock", f"{sym}|fall",
                        f"{name}: down {pct(-r1m, 0)} in a month while scoring {score:.0f}. Check the news "
                        f"before buying the dip."))
        y = r.get("yield")
        if y and score >= 50 and ((tb and y > tb) or y >= 0.10) and not any(
                o[1] == sym and o[0] == 2 for o in out):
            vs = f"above the T-bill yield of {pct(tb)}" if tb and y > tb else "10% or more"
            out.append((7, sym, "High dividend yield", f"{sym}|yield",
                        f"{name}: yearly dividend yield {pct(y)}, {vs}. Score {score:.0f}.{_conf(r)}"))
    return sorted(out, key=lambda o: (o[0], o[1])), odd


def opportunities_section(rows, history, today, tbill_rate, cfg):
    by_score = {r["symbol"]: r.get("score") or 0 for r in rows}
    items, odd = find(rows, history, today, tbill_rate)
    items.sort(key=lambda o: (o[0], -by_score.get(o[1], 0), o[1]))
    L = ["## Opportunities this week", ""]
    if not items:
        L += ["- None found today: no stock is in its buy zone, no dividend qualifies in the next 30 days, "
              "and nothing was upgraded or fell sharply.", ""]
    cat, shown, per = None, {}, int(cfg.get("opportunities_per_category", 8))
    for _, _, c, _, text in items:
        shown[c] = shown.get(c, 0) + 1
        if shown[c] > per:
            continue
        if c != cat:
            L += ["", f"**{c}**", ""] if cat else [f"**{c}**", ""]
            cat = c
        L.append(f"- {text}")
    more = {c: n - per for c, n in shown.items() if n > per}
    if more:
        L += ["", "_Also: " + "; ".join(f"{n} more under {c}" for c, n in more.items())
              + " (lower scores; see the full table)._"]
    if odd:
        L += ["", f"_Not listed, the figures look wrong (estimated value more than double the price): "
              f"{', '.join(sorted(odd))}._"]
    L += ["", "_These come from the agent's own data and scores; they are leads to check, not advice. "
              "A cheap price can be cheap for a reason. Read the stock's page before you buy._", ""]
    return L
