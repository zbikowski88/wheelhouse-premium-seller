"""Seed realistic demo data for the dashboard."""

import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT.parent))

from wheelhouse_premium_seller import config
from wheelhouse_premium_seller.trade_logger import _json_serializer

ET = ZoneInfo("America/New_York")


def seed():
    today = date.today()

    # Paper trades
    trades = [
        {
            "timestamp": (datetime.now(ET) - timedelta(days=21)).isoformat(),
            "order_id": "PAPER-demo-001",
            "symbol": "SOFI",
            "osi_symbol": "SOFI260328P00015000",
            "option_type": "PUT",
            "action": "SELL_PUT",
            "strike": 15.0,
            "expiration": (today - timedelta(days=14)).isoformat(),
            "premium_received": 22.0,
            "capital_at_risk": 1500.0,
            "premium_return_pct": 0.0147,
            "delta": -0.21,
            "status": "FILLED",
            "is_paper": True,
            "fill_price": 0.22,
        },
        {
            "timestamp": (datetime.now(ET) - timedelta(days=18)).isoformat(),
            "order_id": "PAPER-demo-002",
            "symbol": "F",
            "osi_symbol": "F260328P00010000",
            "option_type": "PUT",
            "action": "SELL_PUT",
            "strike": 10.0,
            "expiration": (today - timedelta(days=11)).isoformat(),
            "premium_received": 15.0,
            "capital_at_risk": 1000.0,
            "premium_return_pct": 0.015,
            "delta": -0.19,
            "status": "FILLED",
            "is_paper": True,
            "fill_price": 0.15,
        },
        {
            "timestamp": (datetime.now(ET) - timedelta(days=14)).isoformat(),
            "order_id": "PAPER-demo-003",
            "symbol": "RIVN",
            "osi_symbol": "RIVN260404P00013000",
            "option_type": "PUT",
            "action": "SELL_PUT",
            "strike": 13.0,
            "expiration": (today - timedelta(days=7)).isoformat(),
            "premium_received": 18.0,
            "capital_at_risk": 1300.0,
            "premium_return_pct": 0.0138,
            "delta": -0.24,
            "status": "FILLED",
            "is_paper": True,
            "fill_price": 0.18,
        },
        {
            "timestamp": (datetime.now(ET) - timedelta(days=10)).isoformat(),
            "order_id": "PAPER-demo-004",
            "symbol": "SOFI",
            "osi_symbol": "SOFI260411P00016000",
            "option_type": "PUT",
            "action": "SELL_PUT",
            "strike": 16.0,
            "expiration": (today - timedelta(days=2)).isoformat(),
            "premium_received": 25.0,
            "capital_at_risk": 1600.0,
            "premium_return_pct": 0.0156,
            "delta": -0.22,
            "status": "FILLED",
            "is_paper": True,
            "fill_price": 0.25,
        },
        {
            "timestamp": (datetime.now(ET) - timedelta(days=5)).isoformat(),
            "order_id": "PAPER-demo-005",
            "symbol": "F",
            "osi_symbol": "F260418P00011000",
            "option_type": "PUT",
            "action": "SELL_PUT",
            "strike": 11.0,
            "expiration": (today + timedelta(days=5)).isoformat(),
            "premium_received": 19.0,
            "capital_at_risk": 1100.0,
            "premium_return_pct": 0.0173,
            "delta": -0.25,
            "status": "FILLED",
            "is_paper": True,
            "fill_price": 0.19,
        },
        {
            "timestamp": (datetime.now(ET) - timedelta(days=3)).isoformat(),
            "order_id": "PAPER-demo-006",
            "symbol": "SOFI",
            "osi_symbol": "SOFI260425C00019000",
            "option_type": "CALL",
            "action": "SELL_CALL",
            "strike": 19.0,
            "expiration": (today + timedelta(days=12)).isoformat(),
            "premium_received": 28.0,
            "capital_at_risk": 1700.0,
            "premium_return_pct": 0.0165,
            "delta": 0.22,
            "status": "FILLED",
            "is_paper": True,
            "fill_price": 0.28,
        },
    ]

    # Paper portfolio (SOFI was assigned on trade 4, now selling calls)
    portfolio = {
        "cash_balance": 3527.0,
        # 5000 + 22 + 15 + 18 + 25 + 19 + 28 = 5127
        # - 1600 (SOFI put assigned) = 3527
        "positions": [
            {
                "symbol": "SOFI",
                "position_type": "EQUITY",
                "osi_symbol": None,
                "option_type": None,
                "quantity": 100,
                "strike": None,
                "expiration": None,
                "premium_received": None,
                "entry_price": 16.0,
            },
            {
                "symbol": "F",
                "position_type": "OPTION",
                "osi_symbol": "F260418P00011000",
                "option_type": "PUT",
                "quantity": -1.0,
                "strike": 11.0,
                "expiration": (today + timedelta(days=5)).isoformat(),
                "premium_received": 19.0,
                "entry_price": None,
            },
            {
                "symbol": "SOFI",
                "position_type": "OPTION",
                "osi_symbol": "SOFI260425C00019000",
                "option_type": "CALL",
                "quantity": -1.0,
                "strike": 19.0,
                "expiration": (today + timedelta(days=12)).isoformat(),
                "premium_received": 28.0,
                "entry_price": None,
            },
        ],
        "total_premium_collected": 127.0,
        "total_assignments": 1,
        "last_updated": datetime.now(ET).isoformat(),
    }

    # Write files
    def resolve(filepath):
        p = Path(filepath)
        if p.is_absolute():
            return p
        return PROJECT_ROOT / filepath

    with open(resolve(config.PAPER_TRADE_FILE), "w") as f:
        json.dump(trades, f, indent=2, default=_json_serializer)

    with open(resolve(config.PAPER_PORTFOLIO_FILE), "w") as f:
        json.dump(portfolio, f, indent=2, default=_json_serializer)

    # Write some sample log lines
    log_lines = [
        f"{(datetime.now(ET) - timedelta(hours=4)).strftime('%Y-%m-%d %H:%M:%S')} [INFO] wheelhouse: ========== MAIN SCAN STARTED ==========",
        f"{(datetime.now(ET) - timedelta(hours=4)).strftime('%Y-%m-%d %H:%M:%S')} [INFO] wheelhouse: Running in PAPER mode",
        f"{(datetime.now(ET) - timedelta(hours=4)).strftime('%Y-%m-%d %H:%M:%S')} [INFO] wheelhouse_premium_seller.paper_trader: Paper portfolio: cash=$3527.00, buying_power=$2427.00, stocks={{'SOFI': 100}}, short_puts={{'F'}}, short_calls={{'SOFI'}}",
        f"{(datetime.now(ET) - timedelta(hours=4)).strftime('%Y-%m-%d %H:%M:%S')} [INFO] wheelhouse_premium_seller.portfolio_scanner: Watchlist SOFI: shares=100, short_put=False, short_call=True -> SKIP (Already has open short option)",
        f"{(datetime.now(ET) - timedelta(hours=4)).strftime('%Y-%m-%d %H:%M:%S')} [INFO] wheelhouse_premium_seller.portfolio_scanner: Watchlist F: shares=0, short_put=True, short_call=False -> SKIP (Already has open short option)",
        f"{(datetime.now(ET) - timedelta(hours=4)).strftime('%Y-%m-%d %H:%M:%S')} [INFO] wheelhouse_premium_seller.portfolio_scanner: Watchlist RIVN: shares=0, short_put=False, short_call=False -> SELL_PUT",
        f"{(datetime.now(ET) - timedelta(hours=4)).strftime('%Y-%m-%d %H:%M:%S')} [INFO] wheelhouse_premium_seller.option_screener: Selected expiration for RIVN: 2026-04-24 (11 DTE)",
        f"{(datetime.now(ET) - timedelta(hours=4)).strftime('%Y-%m-%d %H:%M:%S')} [INFO] wheelhouse_premium_seller.option_screener: Chain scan for RIVN PUT exp 2026-04-24: 3/12 passed liquidity filters",
        f"{(datetime.now(ET) - timedelta(hours=4)).strftime('%Y-%m-%d %H:%M:%S')} [INFO] wheelhouse_premium_seller.option_screener: Greeks filter: 1/3 passed delta [0.15, 0.30]",
        f"{(datetime.now(ET) - timedelta(hours=4)).strftime('%Y-%m-%d %H:%M:%S')} [WARNING] wheelhouse_premium_seller.option_screener: No candidates passed premium filter for RIVN",
        f"{(datetime.now(ET) - timedelta(hours=4)).strftime('%Y-%m-%d %H:%M:%S')} [INFO] wheelhouse: Already at max positions (2/2), skipping scan",
        f"{(datetime.now(ET) - timedelta(hours=4)).strftime('%Y-%m-%d %H:%M:%S')} [INFO] wheelhouse: === DAILY SUMMARY ===",
        f"{(datetime.now(ET) - timedelta(hours=4)).strftime('%Y-%m-%d %H:%M:%S')} [INFO] wheelhouse: Options buying power: $2427.00",
        f"{(datetime.now(ET) - timedelta(hours=4)).strftime('%Y-%m-%d %H:%M:%S')} [INFO] wheelhouse: Total trades: 6 (filled: 6)",
        f"{(datetime.now(ET) - timedelta(hours=4)).strftime('%Y-%m-%d %H:%M:%S')} [INFO] wheelhouse: Total premium collected: $127.00",
        f"{(datetime.now(ET) - timedelta(hours=4)).strftime('%Y-%m-%d %H:%M:%S')} [INFO] wheelhouse: ========== MAIN SCAN COMPLETE ==========",
    ]

    with open(resolve(config.LOG_FILE), "w") as f:
        f.write("\n".join(log_lines) + "\n")

    print("Demo data seeded successfully!")
    print(f"  Paper trades: {resolve(config.PAPER_TRADE_FILE)}")
    print(f"  Paper portfolio: {resolve(config.PAPER_PORTFOLIO_FILE)}")
    print(f"  Log file: {resolve(config.LOG_FILE)}")


if __name__ == "__main__":
    seed()
