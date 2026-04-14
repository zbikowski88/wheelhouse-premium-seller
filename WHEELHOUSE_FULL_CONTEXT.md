# Wheelhouse Premium Seller — Full System Context

## What This Is

An autonomous options trading bot that runs The Wheel strategy on Public.com. It sells cash-secured puts and covered calls on a curated watchlist of stocks, manages positions through expiration or early close, and handles assignments automatically. It includes a full web dashboard, backtesting engine, and integrates with a voice assistant (Jarvis).

**Owner:** Wheelhouse Capital LLC (@WheelieInvestor)
**Repo:** github.com/wheelieinvestor/wheelhouse-premium-seller (private)
**Stack:** Python, Flask, Chart.js, TradingView (embedded), Public.com API

---

## The Wheel Strategy

1. **No shares held** → Sell a cash-secured PUT (collect premium, risk assignment)
2. **100+ shares held** → Sell a covered CALL (collect premium, risk shares being called away)
3. **Hold to expiration** — unless 75%+ profit is reached, then buy-to-close early
4. **If assigned on a put** → Now hold 100 shares, switch to selling calls
5. **If called away on a call** → Shares sold, back to selling puts
6. Repeat forever. Income = premiums collected.

---

## Configuration & Rules

### Stock Filters
- Minimum price: $12.00
- Maximum price: $40.00
- Only trades stocks on the watchlist

### Option Selection Criteria (ALL must pass)
| Rule | Value |
|------|-------|
| Delta range | 0.15 – 0.30 (absolute) |
| Days to expiration | 7 – 30 |
| Minimum premium return | 1% of capital at risk |
| Minimum open interest | 100 contracts |
| Minimum daily volume | 10 contracts |
| Max bid-ask spread | 30% for contracts ≥$1, or $0.15 absolute for cheaper |
| IV rank minimum | 30% (vs 252-day history) |
| Earnings avoidance | Won't sell options expiring within 2 days after earnings |
| Best contract selection | Highest premium return % wins |
| Expiration preference | Fridays preferred, scans up to 3 expirations |

### Position Sizing & Risk Management
| Rule | Value |
|------|-------|
| Contracts per position | 1 |
| Max concurrent positions | 4 |
| Max positions per sector | 2 |
| Drawdown pause threshold | 20% from starting balance |
| Starting balance | $5,000 |

### Early Close Rules
- Enabled by default
- Triggers when profit ≥ 75% of premium received
- Only if > 4 DTE remaining (don't close right before expiration)
- Buys back at current ask price

### Scheduling
| Mode | Interval | Trigger |
|------|----------|---------|
| Aggressive | Every 15 min | When deployed collateral < $4,000 (idle capital) |
| Chill | Every 60 min | When deployed collateral ≥ $4,000 (fully deployed) |
| Expiration check | Daily at 5:00 PM ET | Processes expirations and assignments |
| Order status check | Every 30 min | Monitors pending orders |
| Market hours only | 9:30 AM – 4:00 PM ET | Mon–Fri, skips US market holidays |

### Sector Mapping
The bot maps 50+ tickers to sectors (Tech, Financials, Auto, Travel, Healthcare, Energy, Consumer, Media, Telecom) to enforce the 2-per-sector concentration limit.

---

## Current Watchlist
```json
["ZETA", "SOFI", "HIMS"]
```

---

## Architecture — Module by Module

### scheduler.py — Main Bot Loop
The brain of the operation. Runs the scheduling loop that orchestrates everything:
1. Checks for `.scan_now` flag (IPC from dashboard/Jarvis) — triggers immediate scan
2. Checks for `.pause` flag — skips all scans if paused
3. On scan interval: runs `_execute_scan()`
4. `_execute_scan()` flow:
   - Early close check (buy back profitable positions)
   - Portfolio scan (get current positions, buying power)
   - Drawdown check (pause if down 20%)
   - Max positions check
   - Evaluate watchlist (determine SELL_PUT / SELL_CALL / SKIP per symbol)
   - For each actionable symbol: validate price range → check buying power → screen options → place order
   - Monitor pending orders after 60s
   - Log summary

### public_api.py — Public.com API Wrapper
Handles all communication with the brokerage:
- **Auth:** POST to get JWT access token, auto-refreshes 5 min before expiry, retries on 401
- **Rate limits:** Handles 429 responses with 5s backoff
- **Retries:** 3 attempts with exponential backoff (1s, 2s, 4s)
- **Endpoints:** get_accounts, get_quotes, get_option_expirations, get_option_chain, get_option_greeks (batched by 250), preflight_single_leg, place_order, get_order_status, cancel_order, get_portfolio

### portfolio_scanner.py — Position Categorization
Reads the current portfolio and determines what action to take:
- Extracts options buying power, stock holdings (≥100 shares), short puts/calls
- For each watchlist symbol:
  - Has open short option? → SKIP
  - Holds ≥100 shares? → SELL_CALL
  - Otherwise → SELL_PUT

### option_screener.py — Multi-Stage Filtering Pipeline
The most complex module. Finds the best contract to sell:
1. **IV Rank Check** — skip if IV rank < 30% (or allow if insufficient history)
2. **Find Expirations** — up to 3 within DTE window, preferring Fridays
3. **Earnings Check** — skip expirations that span earnings dates
4. **Scan Chain** — fetch option chain, filter by bid > 0, OI ≥ 100, volume ≥ 10, bid-ask spread
5. **Filter by Greeks** — fetch greeks in batches of 250, filter by delta 0.15–0.30, record IV data
6. **Calculate Premium Return** — premium / capital_at_risk, filter by ≥ 1%
7. **Select Best** — highest premium return wins

### order_manager.py — Order Placement & Monitoring
- **preflight_and_place():** Checks buying power via preflight API, then places SELL limit order at bid price, GTC
- **buy_to_close():** Creates BUY order with CLOSE indicator at current ask
- **monitor_orders():** Waits 60s then polls order status (FILLED / REJECTED / still open)

### paper_trader.py — Paper Trading Simulation
Mirrors live trading logic but executes locally:
- Maintains `paper_portfolio.json` with cash, positions, premium collected, assignments
- `simulate_order()`: Validates buying power, generates PAPER-{uuid} order ID, adds position
- `check_early_close()`: Monitors positions for 75% profit target
- `process_expirations()`: Handles ITM assignments (buy shares for puts, sell shares for calls) and OTM expiry

### backtester.py — Historical Simulation
Runs a 90-day backtest using simulated price paths:
- Generates random walks with geometric Brownian motion (2.8% daily vol, 0.01% drift)
- Estimates option premiums: `stock_price * iv * sqrt(dte/365) * otm_discount * 0.15`
- Approximates delta using simplified normal CDF
- Tracks daily snapshots: cash, equity value, portfolio value, open options
- Outputs: win rate, total premium, return %, assignment count, all trades

### earnings.py — Earnings Date Detection
- Fetches from Yahoo Finance v8 API, falls back to SEC EDGAR
- Caches results in `earnings_cache.json` (reuse if < 7 days old and future)
- `would_span_earnings()`: Returns True if option expiration + 2-day buffer includes earnings

### iv_tracker.py — IV Rank Calculation
- Records daily average IV per symbol in `iv_history.json`
- **IV Rank formula:** `(current_iv - 52w_low) / (52w_high - 52w_low) * 100`
- Requires ≥ 20 data points; returns None if insufficient
- Also calculates IV percentile (% of days where IV was lower)

### notifications.py — Discord Webhook Alerts
- Sends trade alerts, drawdown warnings, daily summaries to Discord
- Configurable webhook URL in config

### models.py — Pydantic Data Models
- **WatchlistStock:** symbol, price, holdings, action (SELL_PUT/SELL_CALL/SKIP)
- **OptionCandidate:** full contract details + greeks + premium_return
- **TradeRecord:** complete trade log entry with status tracking
- **PaperPosition / PaperPortfolio:** simulation state

### utils.py — Helpers
- **OSI symbol parsing:** `SOFI260424P00016000` → ticker=SOFI, exp=2026-04-24, type=PUT, strike=16.00
- **Expiration selection:** finds best expirations within DTE window, prefers Fridays
- **Premium return calc:** premium / (strike*100) for puts, premium / (price*100) for calls
- **Market hours:** 9:30–4:00 ET, Mon–Fri, full US holiday calendar through 2027

### config.py — Centralized Configuration
All thresholds, filters, and settings in one place. Loads `.env` for API credentials. Manages watchlist persistence via `watchlist.json`.

---

## Web Dashboard

### Launch
```bash
python dashboard/app.py
# Runs on http://localhost:5050
```

### Design
- Dark mode (#0A0A0A background, #141414 surfaces)
- Claude orange accent (#D97757) on title, borders, active states
- Inter font, SF Mono for data
- Chart.js for data visualization, TradingView for stock charts

### Tabs

**Overview**
- 4 metric cards: Portfolio Value, Total Premium, Open Positions, Win Rate
- Expiring Soon table (options within 7 days)
- Watchlist chips with color-coded dots (green = has position, amber = pending, gray = watching)

**Charts**
- Embedded TradingView Advanced Chart widget (free, no API key)
- Ticker buttons for all positions + watchlist stocks
- Dark theme, auto-loads on tab switch

**Options**
- Live option chain from Public.com API
- Unified split view: CALLS (left) | Strike (center) | PUTS (right)
- Columns: OI, Vol, IV, Delta, Bid, Ask | **Strike** | Bid, Ask, Delta, IV, Vol, OI
- ITM rows: green tint, OTM rows: red tint (mirrored for calls vs puts)
- ATM strike highlighted in orange
- Sticky column headers
- Ticker buttons with position status dots
- Expiration dropdown

**Positions**
- Short Options table: symbol, type (PUT/CALL pill), strike, expiration, premium, status
- Stock Holdings table: symbol, shares, avg cost, current price, P&L
- Live P&L refresh button (fetches real-time quotes + greeks)

**Trade History**
- Full trade log table: date, symbol, action, strike, premium, return %, status

**Backtest**
- Summary cards: total return, win rate, premium collected, assignments
- Portfolio Value Over Time chart (equity curve + cash line)
- Backtest Trades table
- Events table (expirations & assignments)

**Bot Logs**
- Live log viewer (last 200 lines)
- Color-coded: info (gray), warn (amber), error (red)

**Settings**
- Watchlist management (add/remove symbols)
- Strategy parameters display (all config values)
- Risk management parameters display
- Bot control: Pause / Resume / Trigger Scan buttons

### API Endpoints

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/` | GET | Dashboard HTML |
| `/api/metrics` | GET | Portfolio KPIs |
| `/api/live-pnl` | GET | Real-time P&L with greeks |
| `/api/logs` | GET | Last 200 log lines |
| `/api/backtest` | GET | Backtest results |
| `/api/watchlist` | GET/POST | View/modify watchlist |
| `/api/bot/pause` | POST | Pause bot via .pause flag |
| `/api/bot/resume` | POST | Resume bot |
| `/api/bot/scan` | POST | Trigger immediate scan via .scan_now flag |
| `/api/bot/status` | GET | Check paused state |
| `/api/option-chain/<symbol>` | GET | Full chain with greeks |

---

## Jarvis Voice Assistant Integration

Jarvis (separate repo: wheelhouse-agent) connects to the dashboard API to provide voice control:

### Voice Tools
| Tool | What It Does |
|------|-------------|
| trading_status | Fetches portfolio metrics from /api/metrics |
| trading_pnl | Gets live P&L from /api/live-pnl |
| trading_logs | Reads recent bot logs from /api/logs |
| open_trading_dashboard | Opens localhost:5050 in browser |
| morning_briefing | Composite briefing: metrics + P&L + recent logs |
| pause_trading | POSTs to /api/bot/pause |
| resume_trading | POSTs to /api/bot/resume |
| trigger_scan | POSTs to /api/bot/scan |

### Voice Config
- Model: Claude Haiku (claude-haiku-4-5-20251001) — fast, cheap
- Max tokens: 300
- Timeout: 12s
- TTS: ElevenLabs (eleven_turbo_v2_5) with macOS `say` fallback
- Streaming: sentence-level TTS (speaks each sentence as it arrives)

---

## File-Based IPC

The dashboard, Jarvis, and scheduler communicate via flag files:
- `.pause` — if exists, scheduler skips all scans
- `.scan_now` — if exists, scheduler triggers immediate scan (consumed after use)

This avoids complex IPC and works across processes.

---

## Data Files

| File | Purpose | Gitignored? |
|------|---------|-------------|
| `.env` | API credentials | Yes |
| `paper_portfolio.json` | Current paper positions & cash | Yes |
| `paper_trades.json` | Paper trade history | Yes |
| `earnings_cache.json` | Cached earnings dates | Yes |
| `iv_history.json` | Historical IV data | Yes |
| `backtest_results.json` | Backtest output | Yes |
| `watchlist.json` | Active watchlist | No (in repo) |
| `wheelhouse.log` | Application logs | Yes |

---

## Launch Sequence (3 Terminals)

```bash
# Tab 1 — Dashboard
cd wheelhouse_premium_seller
python dashboard/app.py

# Tab 2 — Bot Scheduler
cd wheelhouse_premium_seller
python scheduler.py

# Tab 3 — Jarvis Voice Assistant
cd wheelhouse-agent
wheelhouse jarvis
```

---

## Going Live Checklist

1. Run paper mode through one full market session (9:30 AM – 4:00 PM ET)
2. Verify the bot scans, finds contracts, and places paper trades
3. Confirm Public.com API credentials work (check dashboard metrics load)
4. Review the watchlist — make sure you're comfortable holding 100 shares of each stock
5. Set `PAPER_TRADING = False` in config.py
6. Monitor the first live session closely
7. Set up Discord webhook for trade alerts (optional but recommended)

---

## Key Decision Flowchart

```
Market Open?
├── No → Sleep until next check
└── Yes
    ├── Paused? → Skip
    ├── Drawdown ≥ 20%? → Pause + Alert
    ├── At max positions (4)? → Skip
    └── For each watchlist symbol:
        ├── Has open short option? → Skip
        ├── Stock price outside $12-$40? → Skip
        ├── IV Rank < 30%? → Skip
        ├── Sector at limit (2)? → Skip
        ├── Hold ≥100 shares? → SELL CALL
        └── No shares? → SELL PUT
            ├── Check buying power
            ├── Find best expiration (prefer Fridays, 7-30 DTE)
            ├── Skip if earnings within buffer
            ├── Scan chain (liquidity filters)
            ├── Filter by greeks (delta 0.15-0.30)
            ├── Calculate premium return
            ├── Require ≥ 1% return
            └── Place order at bid (GTC limit)
```
