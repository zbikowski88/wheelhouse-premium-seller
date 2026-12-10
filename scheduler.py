"""Main entry point and scheduling for the Wheelhouse Premium Seller bot."""

import argparse
import logging
import logging.handlers
import sys
import time
import traceback
from datetime import datetime, date
from pathlib import Path
from zoneinfo import ZoneInfo

# Ensure the parent directory is on sys.path so we can import as a package
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import schedule

from wheelhouse_premium_seller import config
from wheelhouse_premium_seller.public_api import PublicAPI
from wheelhouse_premium_seller.portfolio_scanner import PortfolioScanner
from wheelhouse_premium_seller.option_screener import OptionScreener
from wheelhouse_premium_seller.order_manager import OrderManager
from wheelhouse_premium_seller.paper_trader import PaperTrader
from wheelhouse_premium_seller.trade_logger import log_daily_summary
from wheelhouse_premium_seller.utils import is_market_hours, is_market_holiday
from wheelhouse_premium_seller.notifications import (
    notify, notify_trade, notify_early_close, notify_drawdown_pause, GREEN, RED,
)

ET = ZoneInfo("America/New_York")

logger = logging.getLogger("wheelhouse")


def setup_logging():
    """Configure logging to stdout and rotating file."""
    logger.setLevel(logging.DEBUG)

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # Stdout handler (INFO level)
    stdout_handler = logging.StreamHandler(sys.stdout)
    stdout_handler.setLevel(logging.INFO)
    stdout_handler.setFormatter(formatter)
    logger.addHandler(stdout_handler)

    # Rotating file handler (DEBUG level)
    file_handler = logging.handlers.TimedRotatingFileHandler(
        config.LOG_FILE, when="midnight", backupCount=30,
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    # Also configure the submodule loggers to propagate to root
    for module in [
        "wheelhouse_premium_seller.public_api",
        "wheelhouse_premium_seller.portfolio_scanner",
        "wheelhouse_premium_seller.option_screener",
        "wheelhouse_premium_seller.order_manager",
        "wheelhouse_premium_seller.paper_trader",
        "wheelhouse_premium_seller.trade_logger",
        "wheelhouse_premium_seller.iv_tracker",
        "wheelhouse_premium_seller.earnings",
        "wheelhouse_premium_seller.notifications",
    ]:
        logging.getLogger(module).setLevel(logging.DEBUG)


def _check_drawdown(portfolio_value: float) -> bool:
    """Check if portfolio has hit the drawdown pause limit.

    Returns True if trading should be paused.
    """
    starting = config.STARTING_BALANCE
    drawdown = (starting - portfolio_value) / starting

    if drawdown >= config.DRAWDOWN_PAUSE_PCT:
        logger.warning("DRAWDOWN LIMIT: portfolio=$%.2f, down %.1f%% from $%.2f — pausing trades",
                         portfolio_value, drawdown * 100, starting)
        notify_drawdown_pause(portfolio_value, drawdown * 100)
        return True
    return False


def _get_sector_counts(portfolio_data: dict) -> dict[str, int]:
    """Count open positions per sector."""
    sector_counts: dict[str, int] = {}

    for symbol in portfolio_data.get("short_puts", set()):
        sector = config.SECTOR_MAP.get(symbol, "Other")
        sector_counts[sector] = sector_counts.get(sector, 0) + 1

    for symbol in portfolio_data.get("short_calls", set()):
        sector = config.SECTOR_MAP.get(symbol, "Other")
        sector_counts[sector] = sector_counts.get(sector, 0) + 1

    return sector_counts


def _can_add_to_sector(symbol: str, sector_counts: dict[str, int]) -> bool:
    """Check if adding a position in this symbol's sector would exceed the limit."""
    sector = config.SECTOR_MAP.get(symbol, "Other")
    current = sector_counts.get(sector, 0)
    if current >= config.MAX_POSITIONS_PER_SECTOR:
        logger.info("Sector limit: %s (%s) already has %d/%d positions",
                     symbol, sector, current, config.MAX_POSITIONS_PER_SECTOR)
        return False
    return True


def run_main_scan():
    """Main scan: evaluate watchlist and place trades."""
    # Holiday check
    if is_market_holiday():
        logger.info("Market holiday today, skipping scan")
        return

    logger.info("========== MAIN SCAN STARTED ==========")

    api = PublicAPI()
    try:
        _execute_scan(api)
    except Exception:
        logger.error("Unhandled exception in main scan:\n%s", traceback.format_exc())
    finally:
        api.close()

    logger.info("========== MAIN SCAN COMPLETE ==========")


def _run_early_close(api: PublicAPI, is_paper: bool):
    """Check all short options for early close opportunities."""
    logger.info("Checking for early close opportunities (>%.0f%% profit, >%d DTE)...",
                 config.EARLY_CLOSE_PROFIT_PCT * 100, config.EARLY_CLOSE_MIN_DTE)

    screener = OptionScreener(api)

    if is_paper:
        paper_trader = PaperTrader()

        def get_option_price(osi_symbol: str) -> float | None:
            """Get current ask price for an option."""
            try:
                data = api.get_quotes([{"symbol": osi_symbol, "type": "OPTION"}])
                quotes = data.get("quotes", [])
                if quotes and quotes[0].get("outcome") == "SUCCESS":
                    ask = quotes[0].get("ask")
                    if ask:
                        return float(ask)
            except Exception:
                logger.debug("Could not get quote for %s", osi_symbol)
            return None

        closed = paper_trader.check_early_close(get_option_price_fn=get_option_price)
        if closed:
            logger.info("Early closed %d position(s): %s — slots freed for new trades", len(closed), closed)
        else:
            logger.info("No early close opportunities found")
    else:
        # Live mode: check portfolio for early close candidates
        scanner = PortfolioScanner(api)
        portfolio = api.get_portfolio()
        positions = portfolio.get("positions", [])
        order_mgr = OrderManager(api)

        for pos in positions:
            instrument = pos.get("instrument", {})
            if instrument.get("type") != "OPTION":
                continue
            quantity = float(pos.get("quantity", "0"))
            if quantity >= 0:
                continue  # not short

            osi = instrument.get("symbol", "")
            cost_basis = pos.get("costBasis", {})
            # costBasis.totalCost is negative for short options (premium received)
            premium_received = abs(float(cost_basis.get("totalCost", "0")))
            current_value = abs(float(pos.get("currentValue", "0")))

            if premium_received <= 0:
                continue

            from wheelhouse_premium_seller.utils import parse_osi_symbol
            try:
                parsed = parse_osi_symbol(osi)
                dte = (parsed["expiration"] - date.today()).days
            except ValueError:
                continue

            if dte <= config.EARLY_CLOSE_MIN_DTE:
                continue

            profit_pct = (premium_received - current_value) / premium_received
            if profit_pct >= config.EARLY_CLOSE_PROFIT_PCT:
                # Get ask price for buy-to-close
                try:
                    data = api.get_quotes([{"symbol": osi, "type": "OPTION"}])
                    quotes = data.get("quotes", [])
                    if quotes and quotes[0].get("outcome") == "SUCCESS":
                        ask = quotes[0].get("ask", "0")
                        logger.info("Early close candidate: %s profit=%.1f%%, %d DTE, ask=$%s",
                                     osi, profit_pct * 100, dte, ask)
                        order_mgr.buy_to_close(osi, ask)
                        notify_early_close(parsed["ticker"], profit_pct * 100, float(ask) * 100)
                except Exception:
                    logger.exception("Failed early close for %s", osi)


def _execute_scan(api: PublicAPI):
    is_paper = config.PAPER_TRADING
    mode_str = "PAPER" if is_paper else "LIVE"
    logger.info("Running in %s mode", mode_str)

    # Step 0: Early close check — buy back options that are >75% profit with >4 DTE
    if config.EARLY_CLOSE_ENABLED:
        _run_early_close(api, is_paper)

    # Step 1: Portfolio scan
    if is_paper:
        paper_trader = PaperTrader()
        portfolio_data = paper_trader.get_portfolio_data()
    else:
        scanner = PortfolioScanner(api)
        portfolio_data = scanner.scan()

    options_bp = portfolio_data["options_buying_power"]
    short_option_count = portfolio_data["short_option_count"]

    # Drawdown check
    if is_paper:
        portfolio_value = paper_trader.portfolio.cash_balance
        # Add equity value estimate
        for pos in paper_trader.portfolio.positions:
            if pos.position_type.value == "EQUITY" and pos.entry_price:
                portfolio_value += pos.quantity * pos.entry_price
        if _check_drawdown(portfolio_value):
            return

    # Check max positions
    if short_option_count >= config.MAX_POSITIONS:
        logger.info("Already at max positions (%d/%d), skipping scan",
                     short_option_count, config.MAX_POSITIONS)
        return

    # Sector concentration tracking
    sector_counts = _get_sector_counts(portfolio_data)
    if sector_counts:
        logger.info("Sector exposure: %s", sector_counts)

    # Evaluate watchlist
    if is_paper:
        scanner = PortfolioScanner(api)  # Still need scanner for evaluate_watchlist logic
    else:
        scanner = PortfolioScanner(api)

    watchlist = scanner.evaluate_watchlist(portfolio_data)

    screener = OptionScreener(api)
    order_mgr = OrderManager(api) if not is_paper else None
    placed_order_ids = []

    today = date.today()

    for stock in watchlist:
        if stock.action == "SKIP":
            continue

        # Check if we've hit max positions
        if short_option_count >= config.MAX_POSITIONS:
            logger.info("Reached max positions (%d), stopping", config.MAX_POSITIONS)
            break

        # Sector limit check
        if not _can_add_to_sector(stock.symbol, sector_counts):
            continue

        # Get current price
        price = screener.get_stock_price(stock.symbol)
        if price is None:
            logger.warning("Could not get price for %s, skipping", stock.symbol)
            continue

        stock.current_price = price

        # Price range check
        if price < config.MIN_STOCK_PRICE or price > config.MAX_STOCK_PRICE:
            logger.info("Skipping %s: price $%.2f outside range [$%.2f, $%.2f]",
                         stock.symbol, price, config.MIN_STOCK_PRICE, config.MAX_STOCK_PRICE)
            continue

        # Buying power check for puts
        if stock.action == "SELL_PUT":
            # Rough estimate: cheapest strike * 100
            min_collateral = price * 0.85 * 100  # ~15% OTM put
            if min_collateral > options_bp:
                logger.info("Skipping %s: estimated collateral $%.2f > buying power $%.2f",
                             stock.symbol, min_collateral, options_bp)
                continue

        # Screen for best contract (now checks IV rank, earnings, multiple expirations, bid-ask spread)
        candidate = screener.select_best_contract(stock, price, today)
        if candidate is None:
            continue

        # Place or simulate order
        if is_paper:
            order_id = paper_trader.simulate_order(candidate, price, options_bp)
        else:
            order_id = order_mgr.preflight_and_place(candidate, price, options_bp)

        if order_id:
            placed_order_ids.append(order_id)
            short_option_count += 1

            # Update sector count
            sector = config.SECTOR_MAP.get(stock.symbol, "Other")
            sector_counts[sector] = sector_counts.get(sector, 0) + 1

            # Reduce available buying power
            if candidate.option_type.value == "PUT":
                options_bp -= candidate.strike * 100

            # Send notification
            notify_trade(
                stock.action, stock.symbol, candidate.strike,
                candidate.expiration.isoformat(), candidate.bid * 100, candidate.delta,
            )

    # Monitor orders (live mode only)
    if not is_paper and placed_order_ids:
        order_mgr.monitor_orders(placed_order_ids)

    # Log summary
    log_daily_summary(portfolio_data,
                      config.PAPER_TRADE_FILE if is_paper else config.TRADE_LOG_FILE)

    # Scan summary notification
    if placed_order_ids:
        notify(f"Scan Complete: {len(placed_order_ids)} Trades",
               f"Placed {len(placed_order_ids)} order(s) in {mode_str} mode\n"
               f"Open positions: {short_option_count}/{config.MAX_POSITIONS}",
               GREEN)


def run_order_check():
    """Check status of pending orders during market hours."""
    now_et = datetime.now(ET)
    if not is_market_hours(now_et):
        return

    logger.info("Running order status check")
    # Load recent order IDs from trade log and check them
    from wheelhouse_premium_seller.trade_logger import load_trade_log

    log_file = config.PAPER_TRADE_FILE if config.PAPER_TRADING else config.TRADE_LOG_FILE
    records = load_trade_log(log_file)

    if config.PAPER_TRADING:
        return  # No orders to check in paper mode

    api = PublicAPI()
    try:
        pending = [r for r in records if r.get("status") == "PENDING"]
        for record in pending:
            order_id = record.get("order_id")
            if order_id:
                try:
                    status_data = api.get_order_status(order_id)
                    status = status_data.get("status", "UNKNOWN")
                    logger.info("Order %s: %s", order_id, status)
                except Exception:
                    logger.exception("Failed checking order %s", order_id)
    finally:
        api.close()


def run_expiration_check():
    """Check for expired options and update portfolio."""
    logger.info("Running expiration check")

    if config.PAPER_TRADING:
        api = PublicAPI()
        try:
            screener = OptionScreener(api)
            paper_trader = PaperTrader()
            paper_trader.process_expirations(
                get_price_fn=lambda sym: screener.get_stock_price(sym),
            )
        finally:
            api.close()
    else:
        logger.info("Live expiration processing is handled by the broker")


EXPIRATION_CHECK_TIME_ET = (17, 0)  # 5:00 PM America/New_York


def _expiration_check_due(now_et: datetime, last_run_date: date | None) -> bool:
    """True once per ET calendar day, at or after EXPIRATION_CHECK_TIME_ET.

    Evaluated against ET explicitly so the check doesn't depend on the host's
    local timezone (schedule's .at() uses local time, e.g. UTC in containers).
    """
    if last_run_date == now_et.date():
        return False
    return (now_et.hour, now_et.minute) >= EXPIRATION_CHECK_TIME_ET


def _get_collateral_deployed() -> float:
    """Quick check: how much capital is tied up in collateral + equity."""
    if config.PAPER_TRADING:
        paper_trader = PaperTrader()
        collateral = 0.0
        equity_value = 0.0
        for pos in paper_trader.portfolio.positions:
            if pos.position_type.value == "OPTION" and pos.quantity < 0:
                if pos.option_type and pos.option_type.value == "PUT" and pos.strike:
                    collateral += pos.strike * 100
            elif pos.position_type.value == "EQUITY" and pos.entry_price:
                equity_value += pos.quantity * pos.entry_price
        return collateral + equity_value
    # Live mode: would need API call, default to aggressive
    return 0.0


def _should_scan_aggressive() -> bool:
    """Returns True if capital is idle and we should scan every 15 min."""
    deployed = _get_collateral_deployed()
    if deployed >= config.COLLATERAL_THRESHOLD:
        return False
    return True


# File-based IPC flags for external control (Jarvis, dashboard)
_PAUSE_FLAG = Path(config.LOG_FILE).parent / ".pause"
_SCAN_NOW_FLAG = Path(config.LOG_FILE).parent / ".scan_now"


def is_paused() -> bool:
    return _PAUSE_FLAG.exists()


def _check_scan_now() -> bool:
    """Check and consume the scan-now flag."""
    if _SCAN_NOW_FLAG.exists():
        try:
            _SCAN_NOW_FLAG.unlink()
        except OSError:
            pass
        return True
    return False


def main():
    parser = argparse.ArgumentParser(description="Wheelhouse Premium Seller")
    parser.add_argument("--once", action="store_true", help="Run once and exit")
    args = parser.parse_args()

    setup_logging()

    mode = "PAPER" if config.PAPER_TRADING else "LIVE"
    banner = f"""
╔══════════════════════════════════════════════════╗
║         WHEELHOUSE PREMIUM SELLER                ║
╠══════════════════════════════════════════════════╣
║  Mode:        {mode:<35}║
║  Watchlist:   {', '.join(config.WATCHLIST):<35}║
║  Positions:   {config.MAX_POSITIONS} max ({config.MAX_POSITIONS_PER_SECTOR} per sector){' ' * 17}║
║  Delta:       {config.MIN_DELTA:.2f} – {config.MAX_DELTA:.2f}{' ' * 24}║
║  DTE:         {config.MIN_DTE} – {config.MAX_DTE} days{' ' * 22}║
║  Min Return:  {config.MIN_PREMIUM_RETURN:.0%}{' ' * 32}║
║  IV Rank:     {'≥ ' + str(config.MIN_IV_RANK) + '%' if config.IV_RANK_ENABLED else 'disabled':<35}║
║  Early Close: {'≥ ' + str(int(config.EARLY_CLOSE_PROFIT_PCT * 100)) + '% profit' if config.EARLY_CLOSE_ENABLED else 'disabled':<35}║
║  Scan:        {config.AGGRESSIVE_SCAN_INTERVAL_MINUTES}min idle / {config.CHILL_SCAN_INTERVAL_MINUTES}min deployed{' ' * 14}║
╚══════════════════════════════════════════════════╝"""
    logger.info(banner)
    logger.info("Mode: %s", mode)
    logger.info("Watchlist: %s", config.WATCHLIST)

    if not config.API_SECRET or not config.ACCOUNT_ID:
        logger.error("Missing PUBLIC_API_SECRET or PUBLIC_ACCOUNT_ID in environment")
        sys.exit(1)

    if args.once:
        logger.info("Running single scan (--once mode)")
        run_main_scan()
        return

    # Expiration check: daily at 5 PM ET — driven from the main loop against ET
    # rather than schedule's .at(), which uses the host's local timezone.
    logger.info("Scheduled expiration check: daily at %02d:%02d ET", *EXPIRATION_CHECK_TIME_ET)

    # Order check: every 30 min
    schedule.every(30).minutes.do(run_order_check)
    logger.info("Scheduled order check: every 30 minutes")

    logger.info("Scheduler running. Press Ctrl+C to stop.")

    last_scan_time = 0.0  # epoch — force immediate first scan
    last_expiration_check: date | None = None

    try:
        while True:
            schedule.run_pending()

            now_et = datetime.now(ET)

            if _expiration_check_due(now_et, last_expiration_check):
                last_expiration_check = now_et.date()
                try:
                    run_expiration_check()
                except Exception:
                    logger.error("Expiration check failed:\n%s", traceback.format_exc())

            # Check for manual scan trigger (works even when paused)
            if _check_scan_now() and is_market_hours(now_et):
                logger.info("Manual scan triggered via flag")
                run_main_scan()
                last_scan_time = time.time()

            # Only scan during market hours on trading days
            elif is_market_hours(now_et) and not is_paused():
                aggressive = _should_scan_aggressive()
                interval = (config.AGGRESSIVE_SCAN_INTERVAL_MINUTES if aggressive
                            else config.CHILL_SCAN_INTERVAL_MINUTES)
                elapsed = time.time() - last_scan_time

                if elapsed >= interval * 60:
                    mode = "AGGRESSIVE" if aggressive else "CHILL"
                    deployed = _get_collateral_deployed()
                    logger.info("Scan trigger [%s mode]: $%.0f deployed, interval=%dmin",
                                 mode, deployed, interval)
                    run_main_scan()
                    last_scan_time = time.time()

            time.sleep(30)
    except KeyboardInterrupt:
        logger.info("Shutting down")


if __name__ == "__main__":
    main()
