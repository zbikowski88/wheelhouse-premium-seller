# Wheelhouse Premium Seller

Autonomous options trading bot that runs **The Wheel** strategy on [Public.com](https://public.com). Sells cash-secured puts and covered calls on a curated watchlist, manages positions through expiration or early close, and handles assignments automatically.

Built by [Wheelhouse Capital](https://x.com/WheelieInvestor).

---

## How It Works

```
No shares held ──► Sell cash-secured PUT ──► Collect premium
                                                │
                                    Assigned? ──┤
                                    No: repeat   │
                                    Yes: ────────▼
100+ shares held ─► Sell covered CALL ──────► Collect premium
                                                │
                                    Called away? ┤
                                    No: repeat   │
                                    Yes: ────────► Back to selling puts
```

The bot scans your watchlist during market hours, finds the highest-returning option contracts that pass all filters, places limit orders at the bid, and manages positions automatically. Premium income compounds over time.

---

## Features

- **Fully autonomous** — scans, screens, trades, and manages positions without intervention
- **Paper & live trading** — paper mode by default with real market data, simulated execution
- **Smart scheduling** — 15-min scans when capital is idle, 60-min when deployed
- **Multi-stage option screening** — delta, DTE, premium return, liquidity, bid-ask spread, IV rank, earnings avoidance
- **Early profit-taking** — buys back positions at 75% profit
- **Risk controls** — max positions, sector concentration limits, drawdown pause
- **IV rank filtering** — only sells when implied volatility is elevated (>30th percentile)
- **Earnings avoidance** — skips options expiring near earnings announcements
- **Web dashboard** — dark-mode UI with TradingView charts, live option chains, real-time P&L
- **Voice assistant** — Jarvis integration for hands-free trading control and briefings
- **Backtesting** — simulated historical performance with equity curves
- **Discord alerts** — trade notifications via webhook

---

## Dashboard

8-tab web dashboard built with Flask, Chart.js, and embedded TradingView widgets.

| Tab | What It Shows |
|-----|---------------|
| **Overview** | Portfolio value, total premium, open positions, win rate, expiring options, watchlist |
| **Charts** | TradingView stock charts with ticker switching for all positions and watchlist |
| **Options** | Live option chain from Public.com — split view with ITM/OTM coloring, ATM highlighting |
| **Positions** | Short options and stock holdings with live P&L refresh |
| **Trade History** | Full trade log with premium, delta, return %, status |
| **Backtest** | Equity curve, trade list, events, summary statistics |
| **Bot Logs** | Real-time color-coded log viewer |
| **Settings** | Watchlist management, strategy params, bot control (pause/resume/scan) |

---

## Quick Start

### 1. Clone & install

```bash
gh repo clone wheelieinvestor/wheelhouse-premium-seller
cd wheelhouse-premium-seller
pip install -r requirements.txt
```

### 2. Configure credentials

```bash
cp .env.example .env
```

Edit `.env` with your Public.com API credentials:

```env
PUBLIC_API_SECRET=your_api_secret_here
PUBLIC_ACCOUNT_ID=your_account_id_here
DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...  # optional
```

### 3. Launch (3 terminals)

```bash
# Terminal 1 — Dashboard
python wheelhouse_premium_seller/dashboard/app.py

# Terminal 2 — Bot
python -m wheelhouse_premium_seller

# Terminal 3 — Voice Assistant (optional, requires wheelhouse-agent)
wheelhouse jarvis
```

Dashboard runs at **http://localhost:5050**

---

## Configuration

All settings live in `config.py`. Key parameters:

### Stock Filters
| Setting | Default | Description |
|---------|---------|-------------|
| `MIN_STOCK_PRICE` | `$12` | Skip stocks below this price |
| `MAX_STOCK_PRICE` | `$40` | Skip stocks above this price |

### Option Selection
| Setting | Default | Description |
|---------|---------|-------------|
| `MIN_DELTA` | `0.15` | Minimum absolute delta |
| `MAX_DELTA` | `0.30` | Maximum absolute delta |
| `MIN_DTE` | `7` | Minimum days to expiration |
| `MAX_DTE` | `30` | Maximum days to expiration |
| `MIN_PREMIUM_RETURN` | `1%` | Minimum return on capital at risk |
| `MIN_OPEN_INTEREST` | `100` | Minimum open interest |
| `MIN_VOLUME` | `10` | Minimum daily volume |
| `MAX_BID_ASK_SPREAD` | `30%` | Max spread for contracts >= $1 |

### Risk Management
| Setting | Default | Description |
|---------|---------|-------------|
| `MAX_POSITIONS` | `4` | Max concurrent short options |
| `MAX_POSITIONS_PER_SECTOR` | `2` | Sector concentration limit |
| `DRAWDOWN_PAUSE_PCT` | `20%` | Pause trading if portfolio drops this much |
| `STARTING_BALANCE` | `$5,000` | Baseline for drawdown calculation |

### Early Close
| Setting | Default | Description |
|---------|---------|-------------|
| `EARLY_CLOSE_ENABLED` | `True` | Buy back profitable positions early |
| `EARLY_CLOSE_PROFIT_PCT` | `75%` | Profit threshold to trigger close |
| `EARLY_CLOSE_MIN_DTE` | `4` | Only close if > 4 DTE remaining |

### IV & Earnings
| Setting | Default | Description |
|---------|---------|-------------|
| `IV_RANK_ENABLED` | `True` | Filter by IV rank |
| `MIN_IV_RANK` | `30` | Minimum IV rank percentile |
| `EARNINGS_AVOIDANCE_ENABLED` | `True` | Skip options near earnings |
| `EARNINGS_BUFFER_DAYS` | `2` | Days after earnings to avoid |

### Scheduling
| Setting | Default | Description |
|---------|---------|-------------|
| `AGGRESSIVE_SCAN_INTERVAL` | `15 min` | Scan interval when capital is idle |
| `CHILL_SCAN_INTERVAL` | `60 min` | Scan interval when capital is deployed |
| `COLLATERAL_THRESHOLD` | `$4,000` | Threshold between aggressive/chill mode |

---

## Architecture

```
wheelhouse_premium_seller/  # Python package (all bot code lives here)
├── scheduler.py           # Main loop — orchestrates everything
├── config.py              # All settings and thresholds
├── public_api.py          # Public.com API wrapper (auth, orders, quotes)
├── portfolio_scanner.py   # Reads positions, determines actions
├── option_screener.py     # Multi-stage option filtering pipeline
├── order_manager.py       # Places and monitors orders
├── paper_trader.py        # Paper trading simulation engine
├── backtester.py          # Historical backtesting
├── earnings.py            # Earnings date detection
├── iv_tracker.py          # IV rank calculation
├── trade_logger.py        # JSON trade logging
├── notifications.py       # Discord webhook alerts
├── models.py              # Pydantic data models
├── utils.py               # OSI parsing, market calendar, helpers
├── dashboard/
│   ├── app.py             # Flask server + API endpoints
│   ├── static/style.css   # Dark mode stylesheet
│   └── templates/
│       └── index.html     # Dashboard UI
└── watchlist.json         # Active watchlist

tests/                     # At repo root, next to the package
├── test_utils.py
├── test_portfolio_scanner.py
├── test_paper_trader.py
└── test_integration.py
```

### Data Flow

```
Scheduler
    │
    ├── PortfolioScanner ──► Public.com API (positions, buying power)
    │       │
    │       ▼
    ├── OptionScreener ────► Public.com API (chains, greeks, quotes)
    │   │   │
    │   │   ├── IVTracker (rank check)
    │   │   └── Earnings (avoidance check)
    │   │
    │   ▼
    ├── OrderManager ──────► Public.com API (preflight, place, monitor)
    │   or PaperTrader ────► paper_portfolio.json (simulate locally)
    │       │
    │       ▼
    ├── TradeLogger ───────► paper_trades.json / trade_log.json
    │
    └── Notifications ─────► Discord webhook
```

---

## Dashboard API

The dashboard exposes REST endpoints that the voice assistant and external tools can use:

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/api/metrics` | GET | Portfolio KPIs and stats |
| `/api/live-pnl` | GET | Real-time P&L with greeks |
| `/api/logs` | GET | Last 200 log lines |
| `/api/backtest` | GET | Backtest results |
| `/api/watchlist` | GET/POST | View or modify watchlist |
| `/api/bot/pause` | POST | Pause the bot |
| `/api/bot/resume` | POST | Resume the bot |
| `/api/bot/scan` | POST | Trigger immediate scan |
| `/api/bot/status` | GET | Check if bot is paused |
| `/api/option-chain/<symbol>` | GET | Full option chain with greeks |

---

## Voice Assistant

Jarvis (via the [wheelhouse-agent](https://github.com/wheelieinvestor/wheelhouse-agent) repo) provides voice control:

- "What's my trading status?" — portfolio overview
- "What's my P&L?" — live position P&L
- "Give me the morning briefing" — composite summary
- "Pause trading" / "Resume trading" — bot control
- "Run a scan" — trigger immediate scan
- "Open the dashboard" — launches browser

Uses Claude Haiku for speed, ElevenLabs for TTS, sentence-level streaming for low latency.

---

## Tests

```bash
pytest tests/ -v
```

---

## Going Live

1. Run paper mode through at least one full market session
2. Verify scans find contracts and place paper trades
3. Confirm API credentials work (dashboard loads metrics)
4. Review watchlist — be comfortable holding 100 shares of each stock
5. Set `PAPER_TRADING = False` in `config.py`
6. Monitor the first live session closely

**Use at your own risk.** This bot places real trades with real money. Options involve significant risk of loss.

---

## Tech Stack

- **Python 3.11+** — core bot logic
- **Flask** — web dashboard
- **Chart.js** — data visualization
- **TradingView** — embedded stock charts (free widget, no API key)
- **Public.com API** — brokerage integration
- **Pydantic** — data validation
- **httpx** — async HTTP client

---

## License

Private. All rights reserved. Wheelhouse Capital LLC.
