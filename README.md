# naira-watch

Daily tracker and next-day forecast for USD/NGN: the **CBN official rate** and the
**parallel market**, with the news, global drivers, holidays and volume behind them.

Dashboard: https://aloba419.github.io/naira-watch/ (GitHub Pages, republished on every hourly run).

Every run: collect → score yesterday's calls → forecast → rebuild `docs/index.html`
(dashboard) → send a Telegram digest.

## Sources
| What | Where | Notes |
|---|---|---|
| Official rate | CBN API `cbn.gov.ng/api/GetAllExchangeRates` | full history, central/buy/sell |
| Parallel rate | Binance P2P, Bybit P2P, Quidax USDT/NGN, headline quotes | exchanges preferred; headlines only fill gaps. Some Nigerian ISPs block the exchanges' DNS; they work from GitHub's runners |
| Volume | Binance + Bybit P2P liquidity on offer, Quidax 24h volume, headline count | there is no free NFEM turnover feed |
| Global drivers | FRED: broad dollar index, Brent, US 10y | |
| News | Google News RSS (naira, parallel, CBN, reserves, oil, Fed, inflation) + Nairametrics | tagged by driver, keyword-scored |
| Calendar | `naira/calendar.py` + `data/events.json` | NG/US holidays, FOMC, US jobs report, month-end. **Add CBN MPC dates to `data/events.json`** |

## How the forecast works
- **Official:** three methods compete every day over the last 120 fixings, each using
  only data before the day it predicts: trend-following, mean-reversion, and a logistic
  model on momentum/volatility/dollar index/oil/yields/calendar. The best one makes the
  call. News sentiment and the parallel premium then tilt it. USD/NGN switches regimes
  (2023-24 mostly reversed, 2025-26 mostly continued), which is why it is chosen afresh daily.
- **Parallel:** leans on the official call, its own last move and news until 60 days of
  parallel history exist, then trains its own model.
- **Range:** 90% band from recent volatility, widened near holidays/big events.
- Every call is scored against the real rate (track record on the dashboard).

Honest expectation: one-day FX direction is hard. ~55–60% right is a good result; the
range and the "what's pushing it" breakdown are often more useful than the arrow.

## Run
    python3 run.py --no-telegram   # local run, prints the digest
    python3 run.py --dashboard     # rebuild dashboard from stored data
    python3 run.py --test-telegram
    python3 -m unittest

Telegram: set `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` (env or `~/.naira-watch.env`).
GitHub Actions (`.github/workflows/daily.yml`) runs at 09:15 and 15:15 Lagos and
commits `data/` and `docs/` back. Set repo secrets for Telegram and optionally the repo
variable `DASHBOARD_URL`. Stdlib only, Python 3.10+.
