"""Notification system — sends alerts via Discord webhook."""

import json
import logging
import httpx
from wheelhouse_premium_seller import config

logger = logging.getLogger(__name__)


def notify(title: str, message: str, color: int = 0xC9A94E) -> None:
    """Send a notification if enabled. Fails silently."""
    if not config.NOTIFICATIONS_ENABLED or not config.DISCORD_WEBHOOK_URL:
        return

    try:
        payload = {
            "embeds": [{
                "title": f"Wheelhouse | {title}",
                "description": message,
                "color": color,
                "footer": {"text": "PAPER" if config.PAPER_TRADING else "LIVE"},
            }]
        }
        resp = httpx.post(
            config.DISCORD_WEBHOOK_URL, json=payload, timeout=10.0,
        )
        if resp.status_code >= 400:
            logger.warning("Discord webhook returned %d", resp.status_code)
    except Exception:
        logger.debug("Notification failed (non-critical)", exc_info=True)


# Convenience colors
GREEN = 0x3FB950
RED = 0xDA3633
GOLD = 0xC9A94E
AMBER = 0xD29922


def notify_trade(action: str, symbol: str, strike: float, expiration: str,
                 premium: float, delta: float) -> None:
    notify(
        f"Trade Placed: {symbol}",
        f"**{action}** {symbol} ${strike:.2f} strike\n"
        f"Exp: {expiration} | Delta: {delta:.3f}\n"
        f"Premium: **${premium:.2f}**",
        GREEN,
    )


def notify_early_close(symbol: str, profit_pct: float, cost: float) -> None:
    notify(
        f"Early Close: {symbol}",
        f"Bought back {symbol} at **{profit_pct:.0f}% profit**\n"
        f"Cost to close: ${cost:.2f}",
        GOLD,
    )


def notify_expiration(symbol: str, event: str, strike: float, price: float) -> None:
    color = GREEN if "OTM" in event else AMBER
    notify(
        f"Expiration: {symbol}",
        f"**{event}** — strike ${strike:.2f}, price ${price:.2f}",
        color,
    )


def notify_assignment(symbol: str, option_type: str, strike: float) -> None:
    notify(
        f"Assignment: {symbol}",
        f"**{option_type} assigned** at ${strike:.2f}\n"
        f"{'Bought' if option_type == 'PUT' else 'Sold'} 100 shares",
        RED,
    )


def notify_drawdown_pause(portfolio_value: float, drawdown_pct: float) -> None:
    notify(
        "Trading Paused — Drawdown Limit",
        f"Portfolio value: **${portfolio_value:.2f}**\n"
        f"Drawdown: **{drawdown_pct:.1f}%** from starting balance\n"
        f"New trades paused until manual re-enable.",
        RED,
    )
