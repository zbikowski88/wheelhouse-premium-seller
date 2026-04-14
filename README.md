# Wheelhouse Premium Seller

Autonomous options premium selling bot that runs The Wheel strategy via the Public.com brokerage API. Sells covered calls and cash-secured puts on a manually curated watchlist.

## Setup

1. **Install dependencies:**
   ```bash
   cd wheelhouse_premium_seller
   pip install -r requirements.txt
   ```

2. **Configure environment variables:**
   ```bash
   cp .env.example .env
   ```
   Edit `.env` and add your Public.com API credentials:
   - `PUBLIC_ACCESS_TOKEN` — your API bearer token
   - `PUBLIC_ACCOUNT_ID` — your brokerage account ID

3. **Edit the watchlist** in `config.py` to include your target stocks.

## Usage

### Paper Trading (default)

Paper mode is enabled by default (`PAPER_TRADING = True` in `config.py`). It uses real market data but simulates all orders locally.

```bash
# Run once (good for testing)
python -m wheelhouse_premium_seller --once

# Run on schedule
python -m wheelhouse_premium_seller
```

### Live Trading

Set `PAPER_TRADING = False` in `config.py`. **Use at your own risk.**

```bash
python -m wheelhouse_premium_seller --once  # Test with a single run first
python -m wheelhouse_premium_seller          # Run on schedule
```

### Schedule

- **Main scan:** Runs at 09:45 ET on Monday, Wednesday, Friday
- **Order check:** Every 30 minutes during market hours
- **Expiration check:** Daily at 17:00 ET

## Configuration

All settings are in `config.py`:

| Setting | Default | Description |
|---------|---------|-------------|
| `PAPER_TRADING` | `True` | Paper mode (simulated orders) |
| `WATCHLIST` | See file | Stocks to trade |
| `MIN_STOCK_PRICE` | `$5` | Skip stocks below this price |
| `MAX_STOCK_PRICE` | `$50` | Skip stocks above this price |
| `MIN_DELTA` | `0.15` | Minimum absolute delta |
| `MAX_DELTA` | `0.30` | Maximum absolute delta |
| `MIN_DTE` | `7` | Minimum days to expiration |
| `MAX_DTE` | `30` | Maximum days to expiration |
| `MIN_PREMIUM_RETURN` | `0.01` | Minimum 1% premium return |
| `MAX_POSITIONS` | `2` | Max concurrent short options |

## Strategy

The Wheel:
1. **No shares held** → Sell a cash-secured put (collect premium, might get assigned shares)
2. **100+ shares held** → Sell a covered call (collect premium, might get shares called away)
3. All positions are held to expiration — no buying to close

## Dashboard

A web dashboard to monitor the bot's activity, positions, and performance.

```bash
# Seed demo data (optional, for testing the dashboard)
python -m wheelhouse_premium_seller.dashboard.seed_demo

# Launch the dashboard
python -m wheelhouse_premium_seller.dashboard.app

# Custom host/port
python -m wheelhouse_premium_seller.dashboard.app --port 8080 --debug
```

Open `http://127.0.0.1:5050` in your browser.

**Dashboard tabs:**
- **Overview** — KPI cards, cumulative premium chart, trade breakdown donut, expiring options, watchlist status
- **Positions** — Active short options and stock holdings with DTE countdown
- **Trade History** — Full log of every trade with delta, premium, return %, and status
- **Bot Logs** — Live view of the bot's log file
- **Settings** — Current strategy parameters and schedule

The dashboard reads from the same JSON files the bot writes to. It auto-refreshes every 30 seconds.

## Files

- `trade_log.json` — Live trade history
- `paper_trades.json` — Paper trade history
- `paper_portfolio.json` — Paper portfolio state
- `wheelhouse.log` — Application log

## Tests

```bash
pytest tests/ -v
```
