"""Paper trading simulation engine."""

import json
import logging
from datetime import date, datetime
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo
from wheelhouse_premium_seller.models import (
    OptionCandidate, OptionType, OrderStatus, TradeRecord,
    PaperPortfolio, PaperPosition, PositionType,
)
from wheelhouse_premium_seller.trade_logger import save_trade_record, _json_serializer
from wheelhouse_premium_seller.utils import parse_osi_symbol
from wheelhouse_premium_seller import config
from wheelhouse_premium_seller.notifications import (
    notify_early_close, notify_expiration, notify_assignment,
)

logger = logging.getLogger(__name__)

ET = ZoneInfo("America/New_York")


class PaperTrader:
    def __init__(self):
        self.portfolio = self._load_portfolio()

    def _load_portfolio(self) -> PaperPortfolio:
        path = Path(config.PAPER_PORTFOLIO_FILE)
        if not path.exists():
            portfolio = PaperPortfolio()
            self._save_portfolio(portfolio)
            return portfolio
        try:
            with open(path) as f:
                data = json.load(f)
            return PaperPortfolio.model_validate(data)
        except (json.JSONDecodeError, IOError, Exception):
            logger.warning("Could not load paper portfolio, starting fresh")
            return PaperPortfolio()

    def _save_portfolio(self, portfolio: PaperPortfolio | None = None) -> None:
        if portfolio is None:
            portfolio = self.portfolio
        portfolio.last_updated = datetime.now(ET)
        path = Path(config.PAPER_PORTFOLIO_FILE)
        with open(path, "w") as f:
            json.dump(portfolio.model_dump(), f, indent=2, default=_json_serializer)

    def get_portfolio_data(self) -> dict:
        """Return portfolio data in the same format as PortfolioScanner.scan()."""
        stock_holdings: dict[str, int] = {}
        short_puts: set[str] = set()
        short_calls: set[str] = set()

        for pos in self.portfolio.positions:
            if pos.position_type == PositionType.EQUITY and pos.quantity >= 100:
                stock_holdings[pos.symbol] = int(pos.quantity)
            elif pos.position_type == PositionType.OPTION and pos.quantity < 0:
                if pos.option_type == OptionType.PUT:
                    short_puts.add(pos.symbol)
                elif pos.option_type == OptionType.CALL:
                    short_calls.add(pos.symbol)

        short_option_count = len(short_puts) + len(short_calls)

        # Calculate options buying power: cash minus collateral for existing short puts
        collateral = 0.0
        for pos in self.portfolio.positions:
            if (pos.position_type == PositionType.OPTION and
                    pos.quantity < 0 and pos.option_type == OptionType.PUT and pos.strike):
                collateral += pos.strike * 100

        options_buying_power = self.portfolio.cash_balance - collateral

        logger.info("Paper portfolio: cash=$%.2f, buying_power=$%.2f, stocks=%s, short_puts=%s, short_calls=%s",
                     self.portfolio.cash_balance, options_buying_power, stock_holdings, short_puts, short_calls)

        return {
            "options_buying_power": options_buying_power,
            "stock_holdings": stock_holdings,
            "short_puts": short_puts,
            "short_calls": short_calls,
            "short_option_count": short_option_count,
        }

    def simulate_order(self, candidate: OptionCandidate, current_price: float,
                       options_buying_power: float) -> str | None:
        """Simulate placing an order (no API call). Returns simulated order ID."""
        action = "SELL_CALL" if candidate.option_type == OptionType.CALL else "SELL_PUT"

        # Check buying power
        if candidate.option_type == OptionType.PUT:
            bp_required = candidate.strike * 100
            capital_at_risk = bp_required
        else:
            bp_required = 0  # Covered call, shares are the collateral
            capital_at_risk = current_price * 100

        if bp_required > options_buying_power:
            logger.warning("[PAPER] Insufficient buying power for %s: need $%.2f, have $%.2f",
                           candidate.osi_symbol, bp_required, options_buying_power)
            return None

        order_id = f"PAPER-{uuid4()}"
        premium = candidate.bid * 100

        logger.info("[PAPER] Simulated order: %s %s %s strike=$%.2f exp=%s premium=$%.2f",
                     order_id, action, candidate.osi_symbol,
                     candidate.strike, candidate.expiration, premium)

        # Add to paper portfolio
        option_pos = PaperPosition(
            symbol=candidate.base_symbol,
            position_type=PositionType.OPTION,
            osi_symbol=candidate.osi_symbol,
            option_type=candidate.option_type,
            quantity=-1.0,
            strike=candidate.strike,
            expiration=candidate.expiration,
            premium_received=premium,
        )
        self.portfolio.positions.append(option_pos)
        self.portfolio.cash_balance += premium
        self.portfolio.total_premium_collected += premium
        self._save_portfolio()

        # Log the trade
        record = TradeRecord(
            timestamp=datetime.now(ET),
            order_id=order_id,
            symbol=candidate.base_symbol,
            osi_symbol=candidate.osi_symbol,
            option_type=candidate.option_type,
            action=action,
            strike=candidate.strike,
            expiration=candidate.expiration,
            premium_received=premium,
            capital_at_risk=capital_at_risk,
            premium_return_pct=candidate.premium_return,
            delta=candidate.delta,
            status=OrderStatus.FILLED,
            is_paper=True,
            fill_price=candidate.bid,
        )
        save_trade_record(record, config.PAPER_TRADE_FILE)

        return order_id

    def check_early_close(self, get_option_price_fn=None, today: date | None = None) -> list[str]:
        """Check short options for early close opportunity.

        If an option has decayed by more than EARLY_CLOSE_PROFIT_PCT and has more
        than EARLY_CLOSE_MIN_DTE remaining, simulate buying it back.

        Args:
            get_option_price_fn: Callable(osi_symbol) -> float, returns current ask price
            today: Override date for testing

        Returns list of symbols that were closed (freed up for new trades).
        """
        if not config.EARLY_CLOSE_ENABLED:
            return []

        if today is None:
            today = date.today()

        closed_symbols = []
        positions_to_remove = []

        for pos in self.portfolio.positions:
            if (pos.position_type != PositionType.OPTION or
                    pos.quantity >= 0 or
                    pos.expiration is None or
                    pos.premium_received is None):
                continue

            exp_date = pos.expiration if isinstance(pos.expiration, date) else date.fromisoformat(str(pos.expiration))
            dte = (exp_date - today).days

            # Only close early if more than MIN_DTE remaining
            if dte <= config.EARLY_CLOSE_MIN_DTE:
                continue

            # Get current option price
            current_ask = None
            if get_option_price_fn:
                current_ask = get_option_price_fn(pos.osi_symbol)

            if current_ask is None:
                continue

            # Calculate profit percentage
            # We sold for premium_received, current cost to buy back is current_ask * 100
            cost_to_close = current_ask * 100
            profit = pos.premium_received - cost_to_close
            profit_pct = profit / pos.premium_received if pos.premium_received > 0 else 0

            if profit_pct >= config.EARLY_CLOSE_PROFIT_PCT:
                logger.info("[PAPER] Early close: %s profit=%.1f%% (sold $%.2f, buy back $%.2f) %d DTE remaining",
                             pos.osi_symbol, profit_pct * 100, pos.premium_received, cost_to_close, dte)

                # Buy to close: subtract the cost from cash
                self.portfolio.cash_balance -= cost_to_close
                positions_to_remove.append(pos)
                closed_symbols.append(pos.symbol)
                notify_early_close(pos.symbol, profit_pct * 100, cost_to_close)

                # Log the close trade
                record = TradeRecord(
                    timestamp=datetime.now(ET),
                    order_id=f"PAPER-CLOSE-{len(closed_symbols):03d}",
                    symbol=pos.symbol,
                    osi_symbol=pos.osi_symbol,
                    option_type=pos.option_type,
                    action="SELL_PUT" if pos.option_type == OptionType.PUT else "SELL_CALL",
                    strike=pos.strike or 0,
                    expiration=exp_date,
                    premium_received=-cost_to_close,  # negative = cost to close
                    capital_at_risk=0,
                    premium_return_pct=profit_pct,
                    delta=0,
                    status=OrderStatus.FILLED,
                    is_paper=True,
                    fill_price=current_ask,
                )
                save_trade_record(record, config.PAPER_TRADE_FILE)

        for pos in positions_to_remove:
            if pos in self.portfolio.positions:
                self.portfolio.positions.remove(pos)

        if closed_symbols:
            self._save_portfolio()
            logger.info("[PAPER] Early closed %d position(s): %s", len(closed_symbols), closed_symbols)

        return closed_symbols

    def process_expirations(self, today: date | None = None, get_price_fn=None) -> None:
        """Check for expired options and simulate assignment if ITM.

        Args:
            today: Override date for testing
            get_price_fn: Callable(symbol) -> float, for getting current price to check ITM
        """
        if today is None:
            today = date.today()

        expired_positions = []
        for pos in self.portfolio.positions:
            if (pos.position_type != PositionType.OPTION or
                    pos.expiration is None or
                    pos.quantity >= 0):
                continue

            exp_date = pos.expiration if isinstance(pos.expiration, date) else date.fromisoformat(str(pos.expiration))
            if exp_date > today:
                continue

            # This option has expired
            logger.info("[PAPER] Option expired: %s (strike=$%.2f, type=%s)",
                         pos.osi_symbol, pos.strike, pos.option_type)

            # Determine if ITM
            current_price = None
            if get_price_fn:
                current_price = get_price_fn(pos.symbol)

            itm = False
            if current_price is not None and pos.strike is not None:
                if pos.option_type == OptionType.PUT:
                    itm = current_price < pos.strike
                else:  # CALL
                    itm = current_price > pos.strike

            if itm:
                logger.info("[PAPER] Option %s expired ITM (price=$%.2f vs strike=$%.2f), simulating assignment",
                             pos.osi_symbol, current_price, pos.strike)
                self._simulate_assignment(pos, current_price)
                notify_assignment(pos.symbol, pos.option_type.value if pos.option_type else "OPTION",
                                  pos.strike or 0)
            else:
                price_str = f"${ current_price:.2f}" if current_price else "unknown"
                logger.info("[PAPER] Option %s expired OTM (price=%s vs strike=$%.2f), premium kept",
                             pos.osi_symbol, price_str, pos.strike)
                notify_expiration(pos.symbol, "EXPIRED OTM",
                                  pos.strike or 0, current_price or 0)

            expired_positions.append(pos)

        # Remove expired options
        for pos in expired_positions:
            if pos in self.portfolio.positions:
                self.portfolio.positions.remove(pos)

        if expired_positions:
            self._save_portfolio()
            logger.info("[PAPER] Processed %d expired option(s)", len(expired_positions))

    def _simulate_assignment(self, option_pos: PaperPosition, current_price: float) -> None:
        """Simulate option assignment."""
        self.portfolio.total_assignments += 1

        if option_pos.option_type == OptionType.PUT:
            # Put assigned: buy 100 shares at strike price
            cost = option_pos.strike * 100
            self.portfolio.cash_balance -= cost

            # Check if we already hold shares
            existing = None
            for pos in self.portfolio.positions:
                if pos.symbol == option_pos.symbol and pos.position_type == PositionType.EQUITY:
                    existing = pos
                    break

            if existing:
                existing.quantity += 100
                # Average the entry price
                old_cost = existing.entry_price * (existing.quantity - 100)
                existing.entry_price = (old_cost + cost) / existing.quantity
            else:
                self.portfolio.positions.append(PaperPosition(
                    symbol=option_pos.symbol,
                    position_type=PositionType.EQUITY,
                    quantity=100,
                    entry_price=option_pos.strike,
                ))

            logger.info("[PAPER] Put assigned: bought 100 %s at $%.2f, cash now $%.2f",
                         option_pos.symbol, option_pos.strike, self.portfolio.cash_balance)

        elif option_pos.option_type == OptionType.CALL:
            # Call assigned: sell 100 shares at strike price
            proceeds = option_pos.strike * 100
            self.portfolio.cash_balance += proceeds

            # Remove or reduce shares
            for pos in self.portfolio.positions:
                if pos.symbol == option_pos.symbol and pos.position_type == PositionType.EQUITY:
                    pos.quantity -= 100
                    if pos.quantity <= 0:
                        self.portfolio.positions.remove(pos)
                    break

            logger.info("[PAPER] Call assigned: sold 100 %s at $%.2f, cash now $%.2f",
                         option_pos.symbol, option_pos.strike, self.portfolio.cash_balance)
