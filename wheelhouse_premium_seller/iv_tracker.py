"""IV Rank tracker — stores historical IV and computes IV percentile/rank."""

import json
import logging
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from wheelhouse_premium_seller import config

logger = logging.getLogger(__name__)

ET = ZoneInfo("America/New_York")


def _load_history() -> dict:
    path = Path(config.IV_HISTORY_FILE)
    if not path.exists():
        return {}
    try:
        with open(path) as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return {}


def _save_history(data: dict) -> None:
    path = Path(config.IV_HISTORY_FILE)
    with open(path, "w") as f:
        json.dump(data, f, indent=2)


def record_iv(symbol: str, iv: float, today: date | None = None) -> None:
    """Record today's IV for a symbol."""
    if today is None:
        today = date.today()
    key = today.isoformat()

    history = _load_history()
    if symbol not in history:
        history[symbol] = {}
    history[symbol][key] = round(iv, 4)

    # Trim to lookback window
    entries = history[symbol]
    if len(entries) > config.IV_LOOKBACK_DAYS * 2:
        sorted_dates = sorted(entries.keys())
        trim_count = len(sorted_dates) - config.IV_LOOKBACK_DAYS
        for d in sorted_dates[:trim_count]:
            del entries[d]

    _save_history(history)


def get_iv_rank(symbol: str) -> float | None:
    """Compute IV rank (percentile) for a symbol.

    IV Rank = (current IV - 52w low) / (52w high - 52w low) * 100

    Returns None if insufficient history (< 20 data points).
    """
    history = _load_history()
    entries = history.get(symbol, {})
    if len(entries) < 20:
        return None

    values = list(entries.values())
    current = values[-1]
    low = min(values)
    high = max(values)

    if high == low:
        return 50.0  # flat IV

    rank = (current - low) / (high - low) * 100
    return round(rank, 1)


def get_iv_percentile(symbol: str) -> float | None:
    """Compute IV percentile: % of days in history where IV was lower than current.

    Returns None if insufficient history.
    """
    history = _load_history()
    entries = history.get(symbol, {})
    if len(entries) < 20:
        return None

    values = list(entries.values())
    current = values[-1]
    below = sum(1 for v in values if v < current)
    return round(below / len(values) * 100, 1)


def has_sufficient_history(symbol: str, min_points: int = 20) -> bool:
    history = _load_history()
    return len(history.get(symbol, {})) >= min_points
