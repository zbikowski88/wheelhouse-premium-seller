"""Reads portfolio, categorizes positions, determines actions for watchlist stocks."""

import logging
from wheelhouse_premium_seller.public_api import PublicAPI
from wheelhouse_premium_seller.models import WatchlistStock, PositionType
from wheelhouse_premium_seller.utils import parse_osi_symbol
from wheelhouse_premium_seller import config

logger = logging.getLogger(__name__)


class PortfolioScanner:
    def __init__(self, api: PublicAPI):
        self.api = api

    def scan(self) -> dict:
        """Scan the portfolio and return categorized position data.

        Returns dict with keys:
            - options_buying_power: float
            - stock_holdings: dict[str, int]  (symbol -> shares held)
            - short_puts: set[str]  (base symbols with open short puts)
            - short_calls: set[str]  (base symbols with open short calls)
            - short_option_count: int  (total short option positions)
        """
        portfolio = self.api.get_portfolio()

        buying_power_data = portfolio.get("buyingPower", {})
        options_buying_power = float(buying_power_data.get("optionsBuyingPower", "0"))

        positions = portfolio.get("positions", [])

        stock_holdings: dict[str, int] = {}
        short_puts: set[str] = set()
        short_calls: set[str] = set()

        for pos in positions:
            instrument = pos.get("instrument", {})
            pos_type = instrument.get("type")
            symbol = instrument.get("symbol", "")
            quantity = float(pos.get("quantity", "0"))

            if pos_type == PositionType.EQUITY:
                if quantity >= 100:
                    stock_holdings[symbol] = int(quantity)
                    logger.info("Stock holding: %s x%d shares", symbol, int(quantity))

            elif pos_type == PositionType.OPTION and quantity < 0:
                # Short option position
                try:
                    parsed = parse_osi_symbol(symbol)
                    base = parsed["ticker"]
                    if parsed["option_type"].value == "PUT":
                        short_puts.add(base)
                        logger.info("Short put: %s (%s)", symbol, base)
                    else:
                        short_calls.add(base)
                        logger.info("Short call: %s (%s)", symbol, base)
                except ValueError:
                    logger.warning("Could not parse option symbol: %s", symbol)

        short_option_count = len(short_puts) + len(short_calls)

        logger.info("Portfolio scan: buying_power=$%.2f, stocks=%d, short_puts=%d, short_calls=%d",
                     options_buying_power, len(stock_holdings), len(short_puts), len(short_calls))

        return {
            "options_buying_power": options_buying_power,
            "stock_holdings": stock_holdings,
            "short_puts": short_puts,
            "short_calls": short_calls,
            "short_option_count": short_option_count,
        }

    def evaluate_watchlist(self, portfolio_data: dict) -> list[WatchlistStock]:
        """Determine action for each watchlist stock based on portfolio state."""
        results = []

        for symbol in config.WATCHLIST:
            stock = WatchlistStock(symbol=symbol, current_price=0.0)

            shares = portfolio_data["stock_holdings"].get(symbol, 0)
            stock.shares_held = shares

            if symbol in portfolio_data["short_puts"]:
                stock.has_short_put = True
            if symbol in portfolio_data["short_calls"]:
                stock.has_short_call = True

            # Determine action
            if stock.has_short_put or stock.has_short_call:
                stock.action = "SKIP"
                stock.skip_reason = "Already has open short option"
            elif shares >= 100:
                stock.action = "SELL_CALL"
            else:
                stock.action = "SELL_PUT"

            results.append(stock)
            logger.info("Watchlist %s: shares=%d, short_put=%s, short_call=%s -> %s%s",
                         symbol, shares, stock.has_short_put, stock.has_short_call,
                         stock.action, f" ({stock.skip_reason})" if stock.skip_reason else "")

        return results
