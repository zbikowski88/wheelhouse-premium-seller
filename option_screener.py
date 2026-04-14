"""Finds the best option contracts to sell based on chain data, greeks, and premium criteria."""

import logging
from datetime import date
from wheelhouse_premium_seller.public_api import PublicAPI
from wheelhouse_premium_seller.models import OptionCandidate, OptionType, WatchlistStock
from wheelhouse_premium_seller.utils import (
    find_best_expiration, find_multiple_expirations, parse_osi_symbol, calculate_premium_return,
)
from wheelhouse_premium_seller.earnings import would_span_earnings
from wheelhouse_premium_seller.iv_tracker import record_iv, get_iv_rank, has_sufficient_history
from wheelhouse_premium_seller import config

logger = logging.getLogger(__name__)


class OptionScreener:
    def __init__(self, api: PublicAPI):
        self.api = api

    def get_stock_price(self, symbol: str) -> float | None:
        """Fetch current stock price. Returns None if quote fails."""
        try:
            data = self.api.get_quotes([{"symbol": symbol, "type": "EQUITY"}])
            quotes = data.get("quotes", [])
            if quotes and quotes[0].get("outcome") == "SUCCESS":
                return float(quotes[0]["last"])
        except Exception:
            logger.exception("Failed to get quote for %s", symbol)
        return None

    def find_expiration(self, symbol: str, today: date | None = None) -> date | None:
        """Find the best expiration date for a stock."""
        try:
            data = self.api.get_option_expirations(symbol)
            expirations = data.get("expirations", [])
            if not expirations:
                logger.warning("No expirations found for %s", symbol)
                return None
            return find_best_expiration(
                expirations, config.MIN_DTE, config.MAX_DTE, today
            )
        except Exception:
            logger.exception("Failed to get expirations for %s", symbol)
            return None

    def find_multiple_expirations(self, symbol: str, today: date | None = None,
                                   max_count: int = 3) -> list[date]:
        """Find up to max_count valid expiration dates."""
        try:
            data = self.api.get_option_expirations(symbol)
            expirations = data.get("expirations", [])
            if not expirations:
                return []
            return find_multiple_expirations(
                expirations, config.MIN_DTE, config.MAX_DTE, today, max_count
            )
        except Exception:
            logger.exception("Failed to get expirations for %s", symbol)
            return []

    def scan_chain(self, symbol: str, expiration: date,
                   option_type: OptionType) -> list[dict]:
        """Scan the option chain for candidates that pass basic liquidity filters.

        Returns list of dicts with: osi_symbol, bid, ask, volume, open_interest
        """
        try:
            data = self.api.get_option_chain(symbol, expiration.isoformat())
        except Exception:
            logger.exception("Failed to get option chain for %s %s", symbol, expiration)
            return []

        if option_type == OptionType.PUT:
            contracts = data.get("puts", [])
        else:
            contracts = data.get("calls", [])

        if not contracts:
            logger.info("No %s contracts found for %s exp %s", option_type.value, symbol, expiration)
            return []

        candidates = []
        for contract in contracts:
            outcome = contract.get("outcome")
            if outcome != "SUCCESS":
                continue

            bid = float(contract.get("bid", "0") or "0")
            ask = float(contract.get("ask", "0") or "0")
            volume = int(contract.get("volume", "0") or "0")
            open_interest = int(contract.get("openInterest", "0") or "0")
            osi_symbol = contract.get("instrument", {}).get("symbol", "")

            if bid <= 0:
                logger.debug("Skipping %s: bid=0", osi_symbol)
                continue
            if open_interest < config.MIN_OPEN_INTEREST:
                logger.debug("Skipping %s: OI=%d < %d", osi_symbol, open_interest, config.MIN_OPEN_INTEREST)
                continue
            if volume < config.MIN_VOLUME:
                logger.debug("Skipping %s: vol=%d < %d", osi_symbol, volume, config.MIN_VOLUME)
                continue

            # Bid-ask spread filter
            # For cheap options (bid < $1), use absolute spread; otherwise percentage
            spread_pct = (ask - bid) / bid if bid > 0 else 999
            spread_abs = ask - bid
            if bid >= 1.00 and spread_pct > config.MAX_BID_ASK_SPREAD:
                logger.debug("Skipping %s: spread=%.0f%% > %.0f%%", osi_symbol, spread_pct * 100, config.MAX_BID_ASK_SPREAD * 100)
                continue
            if bid < 1.00 and spread_abs > 0.15:
                logger.debug("Skipping %s: absolute spread=$%.2f > $0.15 (cheap option)", osi_symbol, spread_abs)
                continue

            candidates.append({
                "osi_symbol": osi_symbol,
                "bid": bid,
                "ask": ask,
                "volume": volume,
                "open_interest": open_interest,
                "spread": round(spread_pct, 4),
            })

        logger.info("Chain scan for %s %s exp %s: %d/%d passed liquidity+spread filters",
                     symbol, option_type.value, expiration, len(candidates), len(contracts))
        return candidates

    def filter_by_greeks(self, candidates: list[dict], option_type: OptionType,
                         symbol: str | None = None) -> list[dict]:
        """Filter candidates by delta range using the greeks endpoint.

        Also records IV data for IV rank tracking.
        """
        if not candidates:
            return []

        symbols = [c["osi_symbol"] for c in candidates]

        # Batch in groups of 250
        all_greeks = {}
        for i in range(0, len(symbols), 250):
            batch = symbols[i:i + 250]
            try:
                data = self.api.get_option_greeks(batch)
                for entry in data.get("greeks", []):
                    sym = entry.get("symbol", "")
                    greeks = entry.get("greeks", {})
                    all_greeks[sym] = greeks
            except Exception:
                logger.exception("Failed to get greeks for batch starting at %d", i)

        filtered = []
        iv_values = []
        for candidate in candidates:
            osi = candidate["osi_symbol"]
            greeks = all_greeks.get(osi)
            if not greeks:
                logger.debug("No greeks data for %s, skipping", osi)
                continue

            delta = float(greeks.get("delta", "0"))
            abs_delta = abs(delta)

            if abs_delta < config.MIN_DELTA or abs_delta > config.MAX_DELTA:
                logger.debug("Skipping %s: |delta|=%.3f outside [%.2f, %.2f]",
                             osi, abs_delta, config.MIN_DELTA, config.MAX_DELTA)
                continue

            # Validate delta sign matches option type
            if option_type == OptionType.PUT and delta > 0:
                logger.debug("Skipping %s: put with positive delta %.3f", osi, delta)
                continue
            if option_type == OptionType.CALL and delta < 0:
                logger.debug("Skipping %s: call with negative delta %.3f", osi, delta)
                continue

            iv = float(greeks.get("impliedVolatility", "0"))
            candidate["delta"] = delta
            candidate["gamma"] = float(greeks.get("gamma", "0"))
            candidate["theta"] = float(greeks.get("theta", "0"))
            candidate["implied_volatility"] = iv
            filtered.append(candidate)
            if iv > 0:
                iv_values.append(iv)

        # Record average IV for this symbol (for IV rank tracking)
        if symbol and iv_values:
            avg_iv = sum(iv_values) / len(iv_values)
            record_iv(symbol, avg_iv)

        logger.info("Greeks filter: %d/%d passed delta [%.2f, %.2f]",
                     len(filtered), len(candidates), config.MIN_DELTA, config.MAX_DELTA)
        return filtered

    def check_iv_rank(self, symbol: str) -> tuple[bool, float | None]:
        """Check if IV rank is high enough to sell premium.

        Returns (should_trade, iv_rank).
        """
        if not config.IV_RANK_ENABLED:
            return True, None

        if not has_sufficient_history(symbol):
            logger.info("IV rank: insufficient history for %s, allowing trade", symbol)
            return True, None

        iv_rank = get_iv_rank(symbol)
        if iv_rank is None:
            return True, None

        if iv_rank < config.MIN_IV_RANK:
            logger.info("Skipping %s: IV rank %.1f%% < minimum %.1f%%",
                         symbol, iv_rank, config.MIN_IV_RANK)
            return False, iv_rank

        logger.info("IV rank for %s: %.1f%% (above minimum %.1f%%)",
                     symbol, iv_rank, config.MIN_IV_RANK)
        return True, iv_rank

    def select_best_contract(self, stock: WatchlistStock, current_price: float,
                             today: date | None = None) -> OptionCandidate | None:
        """Run the full screening pipeline for a single stock.

        Scans multiple expirations and returns the best OptionCandidate.
        """
        option_type = OptionType.CALL if stock.action == "SELL_CALL" else OptionType.PUT

        # IV Rank check
        should_trade, iv_rank = self.check_iv_rank(stock.symbol)
        if not should_trade:
            return None

        # Find multiple expirations for broader search
        expirations = self.find_multiple_expirations(stock.symbol, today, max_count=3)
        if not expirations:
            logger.info("No valid expirations for %s, skipping", stock.symbol)
            return None

        best = None
        best_return = 0.0

        for expiration in expirations:
            dte = (expiration - (today or date.today())).days
            logger.info("Scanning %s exp %s (%d DTE)", stock.symbol, expiration, dte)

            # Earnings avoidance check
            if would_span_earnings(stock.symbol, expiration):
                logger.info("Skipping %s exp %s: spans earnings", stock.symbol, expiration)
                continue

            # Scan chain
            candidates = self.scan_chain(stock.symbol, expiration, option_type)
            if not candidates:
                continue

            # Filter by greeks (also records IV data)
            candidates = self.filter_by_greeks(candidates, option_type, stock.symbol)
            if not candidates:
                continue

            # Calculate premium return and filter
            for c in candidates:
                parsed = parse_osi_symbol(c["osi_symbol"])
                strike = parsed["strike"]
                premium_return = calculate_premium_return(
                    c["bid"], strike, current_price, option_type
                )

                if premium_return < config.MIN_PREMIUM_RETURN:
                    logger.debug("Skipping %s: premium_return=%.4f < %.4f",
                                 c["osi_symbol"], premium_return, config.MIN_PREMIUM_RETURN)
                    continue

                logger.debug("Candidate %s: strike=%.2f, bid=%.2f, delta=%.3f, return=%.4f, spread=%.2f%%",
                             c["osi_symbol"], strike, c["bid"], c["delta"], premium_return, c.get("spread", 0) * 100)

                if premium_return > best_return:
                    best_return = premium_return
                    best = OptionCandidate(
                        osi_symbol=c["osi_symbol"],
                        base_symbol=stock.symbol,
                        option_type=option_type,
                        strike=strike,
                        expiration=expiration,
                        dte=dte,
                        bid=c["bid"],
                        ask=c["ask"],
                        volume=c["volume"],
                        open_interest=c["open_interest"],
                        delta=c["delta"],
                        gamma=c["gamma"],
                        theta=c["theta"],
                        implied_volatility=c["implied_volatility"],
                        premium_return=premium_return,
                    )

        if best:
            iv_str = f", IV rank={iv_rank:.1f}%" if iv_rank else ""
            logger.info("Best contract for %s: %s strike=%.2f bid=%.2f return=%.2f%%%s",
                         stock.symbol, best.osi_symbol, best.strike, best.bid,
                         best.premium_return * 100, iv_str)
        else:
            logger.info("No candidates passed all filters for %s", stock.symbol)

        return best
