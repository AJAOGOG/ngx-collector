# NGX data collector

Collects Nigerian Exchange data every weekday into one database file (`data/ngx.db`),
using free sources only. Paid sources are already wired in but switched off, so if a
free source stops working you can switch one on without changing the code.

## What it collects

| Data | Free source (used now) | Paid backup (off) |
|---|---|---|
| Today's price for every NGX stock | NGN Market API, free key (1 call a day) | NGX official API, EODHD |
| Price history (watchlist) | stockanalysis.com pages | NGN Market Hobby plan, NGX official, EODHD |
| Dividend history (watchlist) | stockanalysis.com pages | NGN Market Starter plan, NGX official, EODHD |
| Naira exchange rates | NGN Market API, free key | EODHD |
| T-bill stop rates (91/182/364 days) | CBN website data feed (every auction since 2001) | DMO page (stale since Feb 2021, off) |

Each dataset tries its sources top to bottom (see `datasets:` in `config.yaml`); the first one
that works is saved. Every attempt is written to the `fetch_log` table, and every saved row
records its source and time, so the research agent can cite where each number came from.

## Setup (about 10 minutes)

1. Get a free NGN Market API key: sign up at ngnmarket.com, then Dashboard > Developer >
   Generate API key. Copy it straight away; it is shown once.
2. Put this folder in a private GitHub repository.
3. In the repository, go to Settings > Secrets and variables > Actions, and add a secret
   named `NGNMARKET_API_KEY` with your key.
4. Go to the Actions tab and run "Collect NGX data" once by hand. After that it runs by
   itself every weekday at 4 PM Lagos time. GitHub's free allowance covers this easily.

To run it on your own computer instead: install Python 3.10+, then
`pip install -r requirements.txt`, set `NGNMARKET_API_KEY`, and run `python -m ngx_collector run`.

## Changing what it watches

The watchlist is your named stocks (`watchlist:` in `config.yaml`) plus, automatically, every
stock that paid a cash dividend in the last 2 years (`auto_watchlist:`). On the 1st of each
month it scans all listed stocks for dividends, so new payers join and lapsed ones drop off.
To scan now, run the workflow by hand with "Also scan all stocks" ticked. Each watched stock
costs two page reads a day on stockanalysis.com, done 3 seconds apart.

## Checking for problems

`python -m ngx_collector status` lists every failed pull in the last 7 days.

## If a free source stops working: switching to paid

- **NGN Market paid plan:** upgrade on their site, then change `plan: free` to `hobby`
  (adds price history) or `starter` (adds dividends) in `config.yaml`. Nothing else changes.
- **EODHD:** subscribe, add the secret `EODHD_API_KEY`, set `eodhd: enabled: true`.
- **NGX official API:** email marketdata@ngxgroup.com and sign the data agreement. NGX sends the
  endpoint details; those go into `ngx_collector/sources/ngx_official.py` (the only file to
  change), plus the secret `NGX_API_KEY` and `base_url` in `config.yaml`.

## Known limits

- The free NGN Market key allows 3,000 calls a month and 30 a minute. A daily run uses about 2.
- NGN Market's terms allow personal use only and forbid sharing your key or reselling the data.
- stockanalysis.com's terms of use were not checked. Its robots.txt allows these pages. Keep
  the watchlist modest and the data for personal use.
- T-bill rates come from the JSON feed behind the CBN "Government Securities" page
  (cbn.gov.ng/api/GetAllSecuritiesNTB). It is undocumented, so it could change without notice.
- The NGN Market price list field names follow their documentation; the first live run confirms them.

## How stocks are scored

`python -m ngx_reports` scores every watched stock out of 100 (the plan in "AGENT FOR STOCKS.txt").
Settings and every judgement threshold are in `report_config.yaml`. Three models:

- **Companies:** quality (operating margin, return on invested capital), financial health (dividend
  cover, cash-backed earnings, Piotroski F-score, debt), valuation (P/E against the stock's sector
  peers, P/B, dividend yield, free-cash-flow yield, EV/EBITDA, margin of safety), capital allocation
  (return on capital vs its cost, dividends paid from free cash flow, share dilution), Altman Z
  distress test, free float, plus research notes (`research/SYMBOL.yaml`).
- **Banks:** capital adequacy, bad loans, cost of risk, cost-to-income, ROE vs required return
  (`research/bank/SYMBOL.yaml` holds the reported figures).
- **Funds and REITs:** price vs net asset value, distribution yield and its spread over T-bills,
  distribution cover, borrowing, NAV growth, occupancy (`research/fund/SYMBOL.yaml`).

Values average a sector-P/E earnings value with a two-stage dividend discount model (and book value
for banks, NAV for funds). A stock with no cash dividend in the last 12 months is capped at
"Hold/Monitor (weak case)". Each stock also gets a "portfolio fit" out of 10 for a dividend-plus-growth
goal, kept separate from the score. Companies reporting in dollars are converted to naira at the
latest collected rate.

## Tests

`python -m unittest discover -s tests` runs offline tests against sample responses.
