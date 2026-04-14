import os
import json
from pathlib import Path
from dotenv import load_dotenv

# Load .env from the project directory regardless of where we run from
_project_dir = Path(__file__).resolve().parent
load_dotenv(_project_dir / ".env")

# API
PUBLIC_API_BASE_URL = "https://api.public.com"
API_SECRET = os.getenv("PUBLIC_API_SECRET")
ACCOUNT_ID = os.getenv("PUBLIC_ACCOUNT_ID")

# Mode
PAPER_TRADING = True  # Set to False for live trading

# Watchlist — loaded from watchlist.json if it exists, otherwise defaults
WATCHLIST_FILE = str(_project_dir / "watchlist.json")

def _load_watchlist() -> list[str]:
    path = Path(WATCHLIST_FILE)
    if path.exists():
        try:
            with open(path) as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError):
            pass
    return [
        "SOFI",   # SoFi Technologies
        "RIVN",   # Rivian
        "F",      # Ford Motor
    ]

def save_watchlist(symbols: list[str]) -> None:
    """Save the watchlist to watchlist.json."""
    with open(WATCHLIST_FILE, "w") as f:
        json.dump(symbols, f, indent=2)

WATCHLIST = _load_watchlist()

# Stock price filters
MIN_STOCK_PRICE = 12.00
MAX_STOCK_PRICE = 40.00

# Option selection criteria
MIN_DELTA = 0.15          # Minimum absolute delta
MAX_DELTA = 0.30          # Maximum absolute delta
MIN_DTE = 7               # Minimum days to expiration
MAX_DTE = 30              # Maximum days to expiration
MIN_PREMIUM_RETURN = 0.01 # Minimum 1% return on capital at risk
MIN_OPEN_INTEREST = 100   # Minimum open interest for liquidity
MIN_VOLUME = 10           # Minimum daily volume
MAX_BID_ASK_SPREAD = 0.30 # Max (ask-bid)/bid spread — rejects illiquid contracts

# Early close: buy to close if option is up >75% profit AND >4 DTE remaining
EARLY_CLOSE_ENABLED = True
EARLY_CLOSE_PROFIT_PCT = 0.75  # Close when 75% of premium has decayed
EARLY_CLOSE_MIN_DTE = 4        # Only close early if more than 4 DTE left

# Position sizing
CONTRACTS_PER_POSITION = 1
MAX_POSITIONS = 4         # Max concurrent short option positions

# Risk management
MAX_POSITIONS_PER_SECTOR = 2   # Max positions in same sector
DRAWDOWN_PAUSE_PCT = 0.20      # Pause trading if portfolio drops 20% from starting balance
STARTING_BALANCE = 5000.00     # Used for drawdown calculation

# Sector mapping for correlation limits (add tickers as needed)
SECTOR_MAP = {
    "SOFI": "Financials", "RIVN": "Auto", "F": "Auto", "FORD": "Auto",
    "NIO": "Auto", "LCID": "Auto", "GM": "Auto",
    "PLTR": "Tech", "AAPL": "Tech", "MSFT": "Tech", "AMD": "Tech",
    "NVDA": "Tech", "INTC": "Tech", "GOOG": "Tech", "META": "Tech",
    "SNAP": "Tech", "PINS": "Tech", "U": "Tech", "RBLX": "Tech",
    "T": "Telecom", "VZ": "Telecom", "TMUS": "Telecom",
    "BAC": "Financials", "C": "Financials", "WFC": "Financials",
    "COIN": "Financials", "HOOD": "Financials",
    "CCL": "Travel", "DAL": "Travel", "UAL": "Travel", "AAL": "Travel",
    "PFE": "Healthcare", "MRNA": "Healthcare", "JNJ": "Healthcare",
    "XOM": "Energy", "CVX": "Energy", "OXY": "Energy",
    "KO": "Consumer", "PEP": "Consumer", "WMT": "Consumer",
    "DIS": "Media", "NFLX": "Media", "PARA": "Media",
}

# IV Rank settings
IV_RANK_ENABLED = True
MIN_IV_RANK = 30           # Only sell premium when IV rank > 30%
IV_HISTORY_FILE = str(_project_dir / "iv_history.json")
IV_LOOKBACK_DAYS = 252     # ~1 year of trading days for IV percentile

# Earnings avoidance
EARNINGS_AVOIDANCE_ENABLED = True
EARNINGS_BUFFER_DAYS = 2   # Don't sell options expiring within 2 days after earnings

# Notifications
NOTIFICATIONS_ENABLED = False  # Set True + add webhook URL to enable
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL", "")

# Scheduling
AGGRESSIVE_SCAN_INTERVAL_MINUTES = 15  # Scan every 15 min when capital is idle
CHILL_SCAN_INTERVAL_MINUTES = 60       # Scan every 60 min when capital is deployed
COLLATERAL_THRESHOLD = 4000.0          # Above this = "chill mode"
RUN_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]

# Logging — all paths relative to the project directory
LOG_FILE = str(_project_dir / "wheelhouse.log")
TRADE_LOG_FILE = str(_project_dir / "trade_log.json")
PAPER_TRADE_FILE = str(_project_dir / "paper_trades.json")
PAPER_PORTFOLIO_FILE = str(_project_dir / "paper_portfolio.json")
