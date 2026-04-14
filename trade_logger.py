"""JSON-based trade logging."""

import json
import logging
from datetime import datetime, date
from pathlib import Path
from wheelhouse_premium_seller.models import TradeRecord

logger = logging.getLogger(__name__)


def _json_serializer(obj):
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    raise TypeError(f"Type {type(obj)} not serializable")


def load_trade_log(filepath: str) -> list[dict]:
    """Load trade records from a JSON file."""
    path = Path(filepath)
    if not path.exists():
        return []
    try:
        with open(path) as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        logger.warning("Could not read trade log %s, starting fresh", filepath)
        return []


def save_trade_record(record: TradeRecord, filepath: str) -> None:
    """Append a trade record to the JSON log file."""
    records = load_trade_log(filepath)
    records.append(record.model_dump())
    path = Path(filepath)
    with open(path, "w") as f:
        json.dump(records, f, indent=2, default=_json_serializer)
    logger.info("Saved trade record to %s: %s %s", filepath, record.action, record.osi_symbol)


def log_daily_summary(portfolio_data: dict, trade_log_path: str) -> None:
    """Log a summary of current positions and performance."""
    records = load_trade_log(trade_log_path)

    total_premium = sum(r.get("premium_received", 0) for r in records
                        if r.get("status") in ("FILLED", "PENDING"))
    filled_count = sum(1 for r in records if r.get("status") == "FILLED")

    logger.info("=== DAILY SUMMARY ===")
    logger.info("Options buying power: $%.2f", portfolio_data.get("options_buying_power", 0))
    logger.info("Stock holdings: %s", portfolio_data.get("stock_holdings", {}))
    logger.info("Short puts: %s", portfolio_data.get("short_puts", set()))
    logger.info("Short calls: %s", portfolio_data.get("short_calls", set()))
    logger.info("Total trades: %d (filled: %d)", len(records), filled_count)
    logger.info("Total premium collected: $%.2f", total_premium)
    logger.info("=====================")
