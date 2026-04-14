"""Preflight, place, and monitor orders."""

import logging
import time
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo
from wheelhouse_premium_seller.public_api import PublicAPI
from wheelhouse_premium_seller.models import (
    OptionCandidate, TradeRecord, OptionType, OrderStatus,
)
from wheelhouse_premium_seller.trade_logger import save_trade_record
from wheelhouse_premium_seller import config

logger = logging.getLogger(__name__)

ET = ZoneInfo("America/New_York")


class OrderManager:
    def __init__(self, api: PublicAPI):
        self.api = api

    def preflight_and_place(self, candidate: OptionCandidate, current_price: float,
                            options_buying_power: float) -> str | None:
        """Run preflight check and place order if it passes.

        Returns the order ID if placed, None otherwise.
        """
        limit_price = f"{candidate.bid:.2f}"

        # Preflight
        logger.info("Preflighting %s at $%s", candidate.osi_symbol, limit_price)
        try:
            preflight = self.api.preflight_single_leg(
                instrument_symbol=candidate.osi_symbol,
                limit_price=limit_price,
                quantity=str(config.CONTRACTS_PER_POSITION),
            )
        except Exception:
            logger.exception("Preflight failed for %s", candidate.osi_symbol)
            return None

        bp_required = float(preflight.get("buyingPowerRequirement", "999999"))
        if bp_required > options_buying_power:
            logger.warning("Insufficient buying power for %s: need $%.2f, have $%.2f",
                           candidate.osi_symbol, bp_required, options_buying_power)
            return None

        logger.info("Preflight passed for %s: BP required=$%.2f, available=$%.2f",
                     candidate.osi_symbol, bp_required, options_buying_power)

        # Place order
        order_id = str(uuid4())
        action = "SELL_CALL" if candidate.option_type == OptionType.CALL else "SELL_PUT"

        try:
            result = self.api.place_order(
                order_id=order_id,
                instrument_symbol=candidate.osi_symbol,
                limit_price=limit_price,
                quantity=str(config.CONTRACTS_PER_POSITION),
            )
            logger.info("Order placed: %s %s %s strike=$%.2f exp=%s premium=$%.2f",
                         order_id, action, candidate.osi_symbol,
                         candidate.strike, candidate.expiration, candidate.bid * 100)
        except Exception:
            logger.exception("Order placement failed for %s", candidate.osi_symbol)
            return None

        # Log the trade
        if candidate.option_type == OptionType.PUT:
            capital_at_risk = candidate.strike * 100
        else:
            capital_at_risk = current_price * 100

        record = TradeRecord(
            timestamp=datetime.now(ET),
            order_id=order_id,
            symbol=candidate.base_symbol,
            osi_symbol=candidate.osi_symbol,
            option_type=candidate.option_type,
            action=action,
            strike=candidate.strike,
            expiration=candidate.expiration,
            premium_received=candidate.bid * 100,
            capital_at_risk=capital_at_risk,
            premium_return_pct=candidate.premium_return,
            delta=candidate.delta,
            status=OrderStatus.PENDING,
            is_paper=False,
        )
        save_trade_record(record, config.TRADE_LOG_FILE)

        return order_id

    def check_order_status(self, order_id: str) -> dict | None:
        """Check the status of a placed order."""
        try:
            status_data = self.api.get_order_status(order_id)
            status = status_data.get("status", "UNKNOWN")
            logger.info("Order %s status: %s", order_id, status)
            return status_data
        except Exception:
            logger.exception("Failed to check order status for %s", order_id)
            return None

    def buy_to_close(self, osi_symbol: str, limit_price: str, quantity: str = "1") -> str | None:
        """Buy to close a short option position.

        Returns order ID if placed, None otherwise.
        """
        order_id = str(uuid4())
        try:
            response = self.api._request(
                "POST",
                f"/userapigateway/trading/{self.api.account_id}/order",
                json={
                    "orderId": order_id,
                    "instrument": {"symbol": osi_symbol, "type": "OPTION"},
                    "orderSide": "BUY",
                    "orderType": "LIMIT",
                    "expiration": {"timeInForce": "GTC"},
                    "quantity": quantity,
                    "limitPrice": limit_price,
                    "openCloseIndicator": "CLOSE",
                },
            )
            logger.info("Buy-to-close order placed: %s %s at $%s", order_id, osi_symbol, limit_price)
            return order_id
        except Exception:
            logger.exception("Buy-to-close failed for %s", osi_symbol)
            return None

    def monitor_orders(self, order_ids: list[str], wait_seconds: int = 60) -> None:
        """Wait and check status of recently placed orders."""
        if not order_ids:
            return

        logger.info("Waiting %ds before checking %d order(s)...", wait_seconds, len(order_ids))
        time.sleep(wait_seconds)

        for order_id in order_ids:
            status_data = self.check_order_status(order_id)
            if status_data:
                status = status_data.get("status", "UNKNOWN")
                if status == "FILLED":
                    fill_price = status_data.get("averagePrice", "0")
                    logger.info("Order %s FILLED at $%s", order_id, fill_price)
                elif status == "REJECTED":
                    logger.warning("Order %s REJECTED", order_id)
                else:
                    logger.info("Order %s still %s (GTC, will remain open)", order_id, status)
