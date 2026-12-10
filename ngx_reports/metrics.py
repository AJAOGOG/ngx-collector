"""Numbers worked out from the collector's database. Every figure is returned as a
Fact, which keeps its value together with where it came from and how old it is, so the
report can cite it. A Fact with value None means the data was not available."""
import math
from dataclasses import dataclass
from datetime import date, timedelta


@dataclass
class Fact:
    value: object
    source: str = ""
    as_of: str = ""
    note: str = ""

    @property
    def ok(self):
        return self.value is not None and not (isinstance(self.value, float) and math.isnan(self.value))


MISSING = Fact(None)


def _src(rows, key="source"):
    return ", ".join(sorted({r[key] for r in rows if r.get(key)}))


# ---------------------------------------------------------------- loading

def fx_rate(db, currency):
    """Latest naira per unit of `currency` as a Fact (collected FX rates)."""
    try:
        row = db.execute("SELECT date, ngn_per_unit, source FROM fx_rates WHERE currency=? "
                         "ORDER BY date DESC LIMIT 1", (currency,)).fetchone()
    except Exception:
        row = None
    if not row:
        return Fact(None, note=f"no {currency}/NGN rate collected")
    return Fact(row[1], row[2], row[0], f"₦{row[1]:,.2f} per {currency}")


def to_naira(db, rows, symbol, override=None):
    """Convert statement rows reported in another currency into naira, in place.

    Rows saved before the collector read the page's currency are all labelled NGN; `override`
    (report_config.yaml `statement_currency:`) says which stocks really report in another currency.
    One rate (the latest collected) is used for every period, so growth rates stay those of the
    reporting currency and only the level is translated. Returns a note for the report, or None."""
    rates, note = {}, None
    for r in rows:
        if r["statement"] == "statistics" or not r.get("unit"):
            continue
        unit = r["unit"]
        cur = unit.split(" ")[0]
        if len(cur) != 3 or not cur.isupper():
            continue
        if cur == "NGN" and override:
            cur = override
        if cur == "NGN":
            continue
        if cur not in rates:
            rates[cur] = fx_rate(db, cur)
        fx = rates[cur]
        if not fx.ok:
            r["value"] = None            # unusable: never mix dollars into naira figures
            note = f"statements are in {cur} and {fx.note}, so they were not used"
            continue
        r["value"] = r["value"] * fx.value
        r["unit"] = unit.replace(unit.split(" ")[0], "NGN", 1)
        r["source"] = f"{r['source']} (converted from {cur} at {fx.note}, {fx.source} {fx.as_of})"
        note = (f"financial statements are reported in {cur}; converted to naira at the latest collected rate, "
                f"{fx.note} ({fx.source}, {fx.as_of}). Growth rates are those of the {cur} figures.")
    return note


def load(db, symbol, aliases=(), statement_currency=None):
    """Everything the report needs for one stock, straight from the database."""
    names = [symbol, *aliases]
    q = ",".join("?" * len(names))

    def rows(sql, args):
        cur = db.execute(sql, args)
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

    latest = rows("SELECT * FROM daily_prices WHERE symbol=? ORDER BY date DESC LIMIT 1", (symbol,))
    hist = rows(f"SELECT * FROM price_history WHERE symbol IN ({q}) ORDER BY date", names)
    # Merge aliases: keep one row per date, preferring the current code.
    by_date = {}
    for r in hist:
        if r["date"] not in by_date or r["symbol"] == symbol:
            by_date[r["date"]] = r
    # Add the daily snapshot closes too (they extend history on days the page lags).
    for r in rows("SELECT * FROM daily_prices WHERE symbol=? ORDER BY date", (symbol,)):
        by_date.setdefault(r["date"], {"date": r["date"], "close": r["close"], "volume": r["volume"],
                                       "source": r["source"], "fetched_at": r["fetched_at"]})
    divs = rows(f"SELECT * FROM dividends WHERE symbol IN ({q}) ORDER BY ex_date", names)
    seen, uniq = set(), []
    for d in divs:
        if d["ex_date"] not in seen and d["amount"] is not None:
            seen.add(d["ex_date"])
            uniq.append(d)
    fin = []
    if db.execute("SELECT name FROM sqlite_master WHERE name='financials'").fetchone():
        fin = rows("SELECT * FROM financials WHERE symbol=? ORDER BY period", (symbol,))
    fx_note = to_naira(db, fin, symbol, (statement_currency or {}).get(symbol))
    tb = []
    if db.execute("SELECT 1 FROM tbill_rates LIMIT 1").fetchone():
        tb = rows("SELECT * FROM tbill_rates ORDER BY auction_date DESC, tenor_days DESC LIMIT 3", ())
    return {"latest": latest[0] if latest else None,
            "history": [by_date[k] for k in sorted(by_date)],
            "dividends": uniq, "financials": fin, "tbills": tb, "fx_note": fx_note}


# ---------------------------------------------------------------- price and shares

def price(data):
    r = data["latest"]
    if not r:
        return MISSING
    return Fact(r["close"], r["source"], r["date"])


def shares_outstanding(data):
    r = data["latest"]
    if not r or not r.get("market_cap") or not r.get("close"):
        return MISSING
    return Fact(r["market_cap"] / r["close"], r["source"], r["date"], "market cap / price")


# ---------------------------------------------------------------- technicals

def _closes(data):
    return [(r["date"], r["close"]) for r in data["history"] if r.get("close")]


def history_span(data):
    c = _closes(data)
    return (c[0][0], c[-1][0], len(c)) if c else (None, None, 0)


def period_return(data, days):
    c = _closes(data)
    if len(c) < 2:
        return MISSING
    end_d = date.fromisoformat(c[-1][0])
    start = end_d - timedelta(days=days)
    if date.fromisoformat(c[0][0]) > start + timedelta(days=5):
        return Fact(None, note=f"needs {days} days of history")
    base = next(v for d, v in c if date.fromisoformat(d) >= start)
    return Fact(c[-1][1] / base - 1, _src(data["history"]), c[-1][0])


def moving_average(data, n):
    c = [v for _, v in _closes(data)]
    if len(c) < n:
        return Fact(None, note=f"needs {n} trading days, have {len(c)}")
    return Fact(sum(c[-n:]) / n, _src(data["history"]), _closes(data)[-1][0])


def rsi(data, n=14):
    c = [v for _, v in _closes(data)]
    if len(c) <= n:
        return Fact(None, note=f"needs {n + 1} trading days")
    gains = losses = 0.0
    for a, b in zip(c[-n - 1:-1], c[-n:]):
        gains += max(b - a, 0)
        losses += max(a - b, 0)
    if losses == 0:
        return Fact(100.0, _src(data["history"]), _closes(data)[-1][0])
    rs = gains / losses
    return Fact(100 - 100 / (1 + rs), _src(data["history"]), _closes(data)[-1][0])


def _ema(vals, n):
    k, out = 2 / (n + 1), [vals[0]]
    for v in vals[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def macd(data):
    c = [v for _, v in _closes(data)]
    if len(c) < 35:
        return Fact(None, note="needs 35 trading days")
    line = [a - b for a, b in zip(_ema(c, 12), _ema(c, 26))]
    signal = _ema(line, 9)
    return Fact(line[-1] - signal[-1], _src(data["history"]), _closes(data)[-1][0],
                "MACD line minus signal line (positive = upward momentum)")


def volatility(data):
    c = [v for _, v in _closes(data)]
    if len(c) < 20:
        return Fact(None, note="needs 20 trading days")
    rets = [math.log(b / a) for a, b in zip(c[:-1], c[1:]) if a and b]
    m = sum(rets) / len(rets)
    sd = math.sqrt(sum((r - m) ** 2 for r in rets) / (len(rets) - 1))
    return Fact(sd * math.sqrt(250), _src(data["history"]), _closes(data)[-1][0],
                f"annualised, from {len(c)} trading days")


def max_drawdown(data):
    c = [v for _, v in _closes(data)]
    if len(c) < 20:
        return Fact(None, note="needs 20 trading days")
    peak, worst = c[0], 0.0
    for v in c:
        peak = max(peak, v)
        worst = min(worst, v / peak - 1)
    return Fact(worst, _src(data["history"]), _closes(data)[-1][0], f"over {len(c)} trading days")


def support_resistance(data):
    c = [v for _, v in _closes(data)]
    if len(c) < 20:
        return MISSING, MISSING
    window = c[-60:]
    s = _src(data["history"])
    d = _closes(data)[-1][0]
    return (Fact(min(window), s, d, f"lowest close, last {len(window)} days"),
            Fact(max(window), s, d, f"highest close, last {len(window)} days"))


def avg_daily_value(data, n=20):
    rows = [r for r in data["history"] if r.get("close") and r.get("volume") is not None][-n:]
    if len(rows) < 10:
        return Fact(None, note="needs 10 days of volume")
    val = sum(r["close"] * r["volume"] for r in rows) / len(rows)
    return Fact(val, _src(rows), rows[-1]["date"], f"average over {len(rows)} trading days")


def volume_trend(data):
    rows = [r for r in data["history"] if r.get("volume") is not None]
    if len(rows) < 40:
        return Fact(None, note="needs 40 days of volume")
    recent = sum(r["volume"] for r in rows[-20:]) / 20
    before = sum(r["volume"] for r in rows[-40:-20]) / 20
    return Fact(recent / before - 1 if before else None, _src(rows), rows[-1]["date"],
                "last 20 days vs the 20 before")


# ---------------------------------------------------------------- dividends

def dividends_ttm(data, today):
    start = (today - timedelta(days=365)).isoformat()
    rows = [d for d in data["dividends"] if d["ex_date"] > start]
    if not data["dividends"]:
        return MISSING
    return Fact(sum(d["amount"] for d in rows), _src(data["dividends"]), today.isoformat(),
                f"{len(rows)} payment(s) with ex-dates in the last 12 months")


def dividends_by_year(data):
    out = {}
    for d in data["dividends"]:
        y = int(d["ex_date"][:4])
        out[y] = out.get(y, 0) + d["amount"]
    return out


def dividend_years_paid(data, today, years=5):
    by = dividends_by_year(data)
    if not data["dividends"]:
        return MISSING
    recent = [y for y in range(today.year - years, today.year) if by.get(y)]
    return Fact(len(recent), _src(data["dividends"]), today.isoformat(),
                f"calendar years {today.year - years}-{today.year - 1} with a dividend")


def dividend_growth(data, today, years=3):
    """Compound growth of dividends per share over full calendar years."""
    by = dividends_by_year(data)
    end_y, start_y = today.year - 1, today.year - 1 - years
    # Use this year's total if it already beats last year (payments are done for most stocks).
    if by.get(today.year, 0) > by.get(end_y, 0):
        end_y, start_y = today.year, today.year - years
    a, b = by.get(start_y), by.get(end_y)
    if not a or not b:
        return Fact(None, note=f"no dividend in {start_y} or {end_y}")
    return Fact((b / a) ** (1 / years) - 1, _src(data["dividends"]), str(end_y),
                f"{start_y} total ₦{a:,.2f} to {end_y} total ₦{b:,.2f} per share")


def next_dividend(data, today):
    up = [d for d in data["dividends"] if d["ex_date"] >= today.isoformat()
          or (d.get("pay_date") and d["pay_date"] >= today.isoformat())]
    return up


# ---------------------------------------------------------------- financial statements

def fin_series(data, item):
    """{period: value} for one line item, annual periods only, oldest first."""
    out = {}
    for r in data["financials"]:
        if r["item"] == item and r["period"].startswith("FY") and r["value"] is not None:
            out[r["period"]] = r
    return dict(sorted(out.items()))


def fin_latest(data, item, ttm_first=True):
    rows = [r for r in data["financials"] if r["item"] == item and r["value"] is not None]
    if ttm_first:
        t = [r for r in rows if r["period"] == "TTM"]
        if t:
            r = t[-1]
            return Fact(r["value"], r["source"], r["period_end"] or r["period"], r["period"])
    fy = fin_series(data, item)
    if not fy:
        return Fact(None, note=f"no '{item}' in financial statements")
    r = list(fy.values())[-1]
    return Fact(r["value"], r["source"], r["period_end"] or r["period"], r["period"])


def fin_cagr(data, item, years=3):
    fy = list(fin_series(data, item).values())
    if len(fy) < years + 1:
        return Fact(None, note=f"needs {years + 1} years of '{item}'")
    a, b = fy[-years - 1]["value"], fy[-1]["value"]
    if a is None or b is None or a <= 0 or b <= 0:
        return Fact(None, note=f"'{item}' was zero or negative, growth rate not meaningful")
    return Fact((b / a) ** (1 / years) - 1, fy[-1]["source"], fy[-1]["period"],
                f"{fy[-years - 1]['period']} to {fy[-1]['period']}")


def ratio(a, b, note=""):
    if not (a.ok and b.ok) or not b.value:
        return Fact(None, note=note or "inputs missing")
    return Fact(a.value / b.value, ", ".join(sorted({a.source, b.source} - {""})),
                max(a.as_of, b.as_of), note)


# ---------------------------------------------------------------- risk-free benchmark

def tbill_benchmark(db, tenor=364):
    """Latest T-bill auction for the tenor, as a Fact holding the yearly yield (fraction).

    The CBN quotes stop rates as discount rates; the yield you actually earn is higher:
    yield = d / (1 - d * days / 364)."""
    try:
        row = db.execute("SELECT auction_date, tenor_days, stop_rate, source FROM tbill_rates "
                         "WHERE tenor_days BETWEEN ? AND ? ORDER BY auction_date DESC LIMIT 1",
                         (tenor - 5, tenor + 7)).fetchone()
    except Exception:
        row = None
    if not row:
        return None
    d_, days, stop, src = row
    d = stop / 100 if stop > 1 else stop
    y = d / (1 - d * days / 364)
    return Fact(y, src, d_, f"{days}-day bill, stop rate {stop:.2f}% (discount) = {y * 100:.2f}% yield")
