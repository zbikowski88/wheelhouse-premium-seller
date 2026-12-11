"""Historical backtest simulator for the Wheel strategy.

Uses real market data from Public.com API to simulate trading over a date range.
Since we can't get historical option chains, we simulate realistic option pricing
based on real stock price movements and standard Black-Scholes-like relationships.
"""

import json
import logging
import math
import random
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from wheelhouse_premium_seller import config
from wheelhouse_premium_seller.public_api import PublicAPI
from wheelhouse_premium_seller.trade_logger import _json_serializer

logger = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")

BACKTEST_FILE = str(Path(__file__).resolve().parent / "backtest_results.json")


def _estimate_option_premium(stock_price: float, strike: float, dte: int,
                              option_type: str, iv: float = 0.50) -> float:
    """Estimate option premium using a simplified model.

    Uses time value approximation: premium ~ stock_price * iv * sqrt(dte/365) * modifier
    where modifier adjusts for moneyness (delta targeting).
    """
    time_factor = math.sqrt(dte / 365.0)
    base_premium = stock_price * iv * time_factor

    # Adjust for moneyness
    if option_type == "PUT":
        moneyness = (stock_price - strike) / stock_price  # positive = OTM
    else:
        moneyness = (strike - stock_price) / stock_price  # positive = OTM

    # OTM options are cheaper; our target is ~0.15-0.30 delta (5-15% OTM)
    otm_discount = math.exp(-3.0 * max(moneyness, 0))
    premium = base_premium * otm_discount * 0.15  # scale to realistic bid prices

    return round(max(premium, 0.01), 2)


def _estimate_delta(stock_price: float, strike: float, dte: int,
                     option_type: str) -> float:
    """Estimate delta based on moneyness and time to expiry."""
    if dte <= 0:
        dte = 1
    time_factor = math.sqrt(dte / 365.0)

    if option_type == "PUT":
        moneyness = (stock_price - strike) / (stock_price * time_factor * 0.5)
        delta = -0.5 * math.exp(-0.5 * moneyness * moneyness)
        delta = max(min(delta, -0.01), -0.99)
    else:
        moneyness = (strike - stock_price) / (stock_price * time_factor * 0.5)
        delta = 0.5 * math.exp(-0.5 * moneyness * moneyness)
        delta = max(min(delta, 0.99), 0.01)

    return round(delta, 3)


def _simulate_price_path(start_price: float, days: int, daily_vol: float = 0.025,
                          drift: float = 0.0002, seed: int | None = None) -> list[float]:
    """Generate a realistic random walk price path."""
    if seed is not None:
        rng = random.Random(seed)
    else:
        rng = random.Random()

    prices = [start_price]
    for _ in range(days):
        shock = rng.gauss(drift, daily_vol)
        new_price = prices[-1] * (1 + shock)
        new_price = max(new_price, 0.50)  # floor
        prices.append(round(new_price, 2))
    return prices


def _get_fridays(start: date, end: date) -> list[date]:
    """Get all Fridays between two dates."""
    fridays = []
    d = start
    while d <= end:
        if d.weekday() == 4:
            fridays.append(d)
        d += timedelta(days=1)
    return fridays


def _get_trading_days(start: date, end: date, run_days: list[str]) -> list[date]:
    """Get the scan days within the range."""
    day_names = {0: "Monday", 1: "Tuesday", 2: "Wednesday", 3: "Thursday",
                 4: "Friday", 5: "Saturday", 6: "Sunday"}
    result = []
    d = start
    while d <= end:
        if day_names[d.weekday()] in run_days:
            result.append(d)
        d += timedelta(days=1)
    return result


def run_backtest(
    start_date: date | None = None,
    end_date: date | None = None,
    starting_cash: float = 5000.0,
    watchlist: list[str] | None = None,
    seed: int = 42,
) -> dict:
    """Run a full backtest simulation over a date range.

    Uses real current prices from Public.com as starting points, then simulates
    price movements and option chains over the backtest period.
    """
    if start_date is None:
        start_date = date.today() - timedelta(days=90)
    if end_date is None:
        end_date = date.today()
    if watchlist is None:
        watchlist = config.WATCHLIST

    total_days = (end_date - start_date).days
    logger.info("Running backtest from %s to %s (%d days)", start_date, end_date, total_days)

    # Get real current prices as anchors
    api = PublicAPI()
    real_prices = {}
    try:
        for sym in watchlist:
            instruments = [{"symbol": sym, "type": "EQUITY"}]
            data = api.get_quotes(instruments)
            quotes = data.get("quotes", [])
            if quotes and quotes[0].get("outcome") == "SUCCESS":
                real_prices[sym] = float(quotes[0]["last"])
                logger.info("Real price for %s: $%.2f", sym, real_prices[sym])
    finally:
        api.close()

    # Filter watchlist to stocks with valid prices in range
    active_watchlist = []
    for sym in watchlist:
        price = real_prices.get(sym, 0)
        if config.MIN_STOCK_PRICE <= price <= config.MAX_STOCK_PRICE:
            active_watchlist.append(sym)
        else:
            logger.info("Excluding %s from backtest (price $%.2f outside range)", sym, price)

    if not active_watchlist:
        logger.warning("No stocks in price range for backtest")
        return {"error": "No eligible stocks"}

    # Simulate price paths for each stock
    rng = random.Random(seed)
    price_paths = {}
    for sym in active_watchlist:
        anchor = real_prices[sym]
        # Walk backwards: start_price is anchor adjusted randomly for historical sim
        historical_start = anchor * (1 + rng.gauss(0, 0.10))
        historical_start = max(historical_start, 2.0)
        path = _simulate_price_path(historical_start, total_days,
                                     daily_vol=0.028, drift=0.0001,
                                     seed=rng.randint(0, 999999))
        price_paths[sym] = path

    # Get all Fridays for expirations
    all_fridays = _get_fridays(start_date, end_date + timedelta(days=45))

    # Get scan days
    scan_days = _get_trading_days(start_date, end_date, config.RUN_DAYS)

    # State
    cash = starting_cash
    positions = {}       # sym -> {"type": "equity", "shares": int, "entry_price": float}
    short_options = {}   # sym -> {"option_type": str, "strike": float, "expiration": date,
                         #         "premium": float, "osi_symbol": str}
    trades = []
    daily_snapshots = []
    total_premium = 0.0
    total_assignments = 0
    wins = 0
    losses = 0

    for day_idx, current_date in enumerate(
        (start_date + timedelta(days=i) for i in range(total_days + 1))
    ):
        day_num = (current_date - start_date).days

        # Skip weekends
        if current_date.weekday() >= 5:
            continue

        # Get today's prices
        today_prices = {}
        for sym in active_watchlist:
            if day_num < len(price_paths[sym]):
                today_prices[sym] = price_paths[sym][day_num]

        # Check for expired options
        expired_syms = []
        for sym, opt in list(short_options.items()):
            if opt["expiration"] <= current_date:
                price = today_prices.get(sym, 0)
                itm = False

                if opt["option_type"] == "PUT":
                    itm = price < opt["strike"]
                else:
                    itm = price > opt["strike"]

                if itm:
                    # Assignment
                    total_assignments += 1
                    losses += 1
                    if opt["option_type"] == "PUT":
                        # Buy shares at strike
                        cost = opt["strike"] * 100
                        cash -= cost
                        positions[sym] = {
                            "type": "equity",
                            "shares": 100,
                            "entry_price": opt["strike"],
                        }
                        trades.append({
                            "date": current_date.isoformat(),
                            "symbol": sym,
                            "event": "PUT_ASSIGNED",
                            "strike": opt["strike"],
                            "price_at_expiry": price,
                            "shares_acquired": 100,
                            "cost": cost,
                        })
                    else:
                        # Sell shares at strike
                        proceeds = opt["strike"] * 100
                        cash += proceeds
                        entry = positions.get(sym, {}).get("entry_price", opt["strike"])
                        pnl = (opt["strike"] - entry) * 100
                        if sym in positions:
                            del positions[sym]
                        trades.append({
                            "date": current_date.isoformat(),
                            "symbol": sym,
                            "event": "CALL_ASSIGNED",
                            "strike": opt["strike"],
                            "price_at_expiry": price,
                            "shares_sold": 100,
                            "proceeds": proceeds,
                            "stock_pnl": round(pnl, 2),
                        })
                else:
                    # Expired OTM — premium kept
                    wins += 1
                    trades.append({
                        "date": current_date.isoformat(),
                        "symbol": sym,
                        "event": "EXPIRED_OTM",
                        "option_type": opt["option_type"],
                        "strike": opt["strike"],
                        "price_at_expiry": price,
                        "premium_kept": opt["premium"],
                    })

                expired_syms.append(sym)

        for sym in expired_syms:
            del short_options[sym]

        # Scan for new trades on scan days
        if current_date in scan_days:
            short_count = len(short_options)
            if short_count >= config.MAX_POSITIONS:
                continue

            for sym in active_watchlist:
                if short_count >= config.MAX_POSITIONS:
                    break
                if sym in short_options:
                    continue

                price = today_prices.get(sym, 0)
                if price < config.MIN_STOCK_PRICE or price > config.MAX_STOCK_PRICE:
                    continue

                # Determine action
                has_shares = sym in positions and positions[sym]["shares"] >= 100
                if has_shares:
                    option_type = "CALL"
                else:
                    option_type = "PUT"
                    # Check buying power
                    collateral = sum(o["strike"] * 100 for o in short_options.values()
                                     if o["option_type"] == "PUT")
                    available_bp = cash - collateral
                    if price * 0.9 * 100 > available_bp:
                        continue

                # Find expiration (nearest Friday 7-30 DTE)
                target_exp = None
                for friday in all_fridays:
                    dte = (friday - current_date).days
                    if config.MIN_DTE <= dte <= config.MAX_DTE:
                        target_exp = friday
                        break

                if not target_exp:
                    continue

                dte = (target_exp - current_date).days

                # Find strike with target delta
                best_strike = None
                best_premium = 0
                best_delta = 0
                best_return = 0

                # Try strikes at various levels
                if option_type == "PUT":
                    strikes = [round(price * (1 - x * 0.01), 0) for x in range(3, 20)]
                else:
                    strikes = [round(price * (1 + x * 0.01), 0) for x in range(3, 20)]

                for strike in strikes:
                    if strike <= 0:
                        continue

                    delta = _estimate_delta(price, strike, dte, option_type)
                    abs_delta = abs(delta)

                    if abs_delta < config.MIN_DELTA or abs_delta > config.MAX_DELTA:
                        continue

                    # Add some randomness to IV (0.35 - 0.70)
                    iv = 0.45 + rng.gauss(0, 0.08)
                    iv = max(0.30, min(0.80, iv))

                    premium_per_share = _estimate_option_premium(price, strike, dte, option_type, iv)

                    if option_type == "PUT":
                        capital = strike * 100
                    else:
                        capital = price * 100

                    premium_return = (premium_per_share * 100) / capital if capital > 0 else 0

                    if premium_return < config.MIN_PREMIUM_RETURN:
                        continue

                    if premium_return > best_return:
                        best_strike = strike
                        best_premium = premium_per_share
                        best_delta = delta
                        best_return = premium_return

                if best_strike is None:
                    continue

                # Place the trade
                total_premium_received = best_premium * 100
                cash += total_premium_received
                total_premium += total_premium_received

                action = "SELL_CALL" if option_type == "CALL" else "SELL_PUT"
                if option_type == "PUT":
                    capital_at_risk = best_strike * 100
                else:
                    capital_at_risk = price * 100

                from wheelhouse_premium_seller.utils import build_osi_symbol
                from wheelhouse_premium_seller.models import OptionType as OT
                osi = build_osi_symbol(sym, target_exp,
                                       OT.CALL if option_type == "CALL" else OT.PUT,
                                       best_strike)

                short_options[sym] = {
                    "option_type": option_type,
                    "strike": best_strike,
                    "expiration": target_exp,
                    "premium": total_premium_received,
                    "osi_symbol": osi,
                }
                short_count += 1

                trade_record = {
                    "timestamp": datetime(current_date.year, current_date.month,
                                          current_date.day, 9, 45, tzinfo=ET).isoformat(),
                    "order_id": f"BT-{len(trades):04d}",
                    "symbol": sym,
                    "osi_symbol": osi,
                    "option_type": option_type,
                    "action": action,
                    "strike": best_strike,
                    "expiration": target_exp.isoformat(),
                    "premium_received": total_premium_received,
                    "capital_at_risk": capital_at_risk,
                    "premium_return_pct": best_return,
                    "delta": best_delta,
                    "stock_price": price,
                    "dte": dte,
                    "status": "FILLED",
                    "is_paper": True,
                    "is_backtest": True,
                    "fill_price": best_premium,
                }
                trades.append(trade_record)

                logger.info("[BT %s] %s %s $%.0f exp %s | premium $%.2f (%.1f%%) delta %.3f",
                             current_date, action, sym, best_strike, target_exp,
                             total_premium_received, best_return * 100, best_delta)

        # Daily snapshot
        equity_value = sum(
            today_prices.get(sym, 0) * pos["shares"]
            for sym, pos in positions.items()
        )
        portfolio_value = cash + equity_value
        daily_snapshots.append({
            "date": current_date.isoformat(),
            "cash": round(cash, 2),
            "equity_value": round(equity_value, 2),
            "portfolio_value": round(portfolio_value, 2),
            "open_options": len(short_options),
            "stock_positions": len(positions),
        })

    # Final results
    final_equity_value = sum(
        price_paths[sym][-1] * pos["shares"]
        for sym, pos in positions.items()
        if sym in price_paths
    )
    final_portfolio_value = cash + final_equity_value

    total_return = final_portfolio_value - starting_cash
    total_return_pct = (total_return / starting_cash) * 100

    option_trades = [t for t in trades if "action" in t]
    events = [t for t in trades if "event" in t]

    results = {
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "days": total_days,
        "starting_cash": starting_cash,
        "ending_cash": round(cash, 2),
        "ending_equity_value": round(final_equity_value, 2),
        "ending_portfolio_value": round(final_portfolio_value, 2),
        "total_return": round(total_return, 2),
        "total_return_pct": round(total_return_pct, 2),
        "total_premium_collected": round(total_premium, 2),
        "total_trades": len(option_trades),
        "wins": wins,
        "losses": losses,
        "win_rate": round(wins / (wins + losses) * 100, 1) if (wins + losses) > 0 else 0,
        "total_assignments": total_assignments,
        "avg_premium_per_trade": round(total_premium / len(option_trades), 2) if option_trades else 0,
        "avg_return_per_trade": round(
            sum(t.get("premium_return_pct", 0) for t in option_trades) / len(option_trades) * 100, 2
        ) if option_trades else 0,
        "trades": trades,
        "daily_snapshots": daily_snapshots,
        "price_paths": {sym: path for sym, path in price_paths.items()},
        "watchlist_used": active_watchlist,
        "final_positions": {
            "stocks": {sym: pos for sym, pos in positions.items()},
            "short_options": {sym: {k: v.isoformat() if isinstance(v, date) else v
                                     for k, v in opt.items()}
                              for sym, opt in short_options.items()},
        },
        "config": {
            "min_delta": config.MIN_DELTA,
            "max_delta": config.MAX_DELTA,
            "min_dte": config.MIN_DTE,
            "max_dte": config.MAX_DTE,
            "min_premium_return": config.MIN_PREMIUM_RETURN,
            "max_positions": config.MAX_POSITIONS,
            "price_range": f"${config.MIN_STOCK_PRICE}-${config.MAX_STOCK_PRICE}",
        },
    }

    # Save results
    with open(BACKTEST_FILE, "w") as f:
        json.dump(results, f, indent=2, default=_json_serializer)

    logger.info("Backtest complete: %d trades, $%.2f premium, %.1f%% return, %.1f%% win rate",
                 len(option_trades), total_premium, total_return_pct,
                 results["win_rate"])

    return results


def main():
    import argparse
    import sys

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s",
                        stream=sys.stdout)

    parser = argparse.ArgumentParser(description="Wheelhouse Backtester")
    parser.add_argument("--days", type=int, default=90, help="Number of days to backtest")
    parser.add_argument("--cash", type=float, default=5000.0, help="Starting cash")
    parser.add_argument("--seed", type=int, default=42, help="Random seed for reproducibility")
    args = parser.parse_args()

    end = date.today()
    start = end - timedelta(days=args.days)

    results = run_backtest(start_date=start, end_date=end,
                           starting_cash=args.cash, seed=args.seed)

    if "error" in results:
        print(f"Backtest failed: {results['error']}")
        return

    print("\n" + "=" * 60)
    print("  BACKTEST RESULTS")
    print("=" * 60)
    print(f"  Period:          {results['start_date']} to {results['end_date']} ({results['days']} days)")
    print(f"  Starting Cash:   ${results['starting_cash']:,.2f}")
    print(f"  Ending Value:    ${results['ending_portfolio_value']:,.2f}")
    print(f"  Total Return:    ${results['total_return']:,.2f} ({results['total_return_pct']:+.1f}%)")
    print(f"  Premium Earned:  ${results['total_premium_collected']:,.2f}")
    print(f"  Total Trades:    {results['total_trades']}")
    print(f"  Win Rate:        {results['win_rate']}%")
    print(f"  Assignments:     {results['total_assignments']}")
    print(f"  Avg Premium:     ${results['avg_premium_per_trade']:,.2f}/trade")
    print(f"  Avg Return:      {results['avg_return_per_trade']}%/trade")
    print("=" * 60)
    print(f"\nResults saved to: {BACKTEST_FILE}")


if __name__ == "__main__":
    main()
