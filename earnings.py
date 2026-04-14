"""Earnings date detection — avoids selling options through earnings announcements."""

import json
import logging
from datetime import date, timedelta
from pathlib import Path
from wheelhouse_premium_seller import config

logger = logging.getLogger(__name__)

# Cache file for earnings dates (updated periodically)
EARNINGS_CACHE_FILE = str(Path(config._project_dir) / "earnings_cache.json")


def _load_cache() -> dict:
    path = Path(EARNINGS_CACHE_FILE)
    if not path.exists():
        return {}
    try:
        with open(path) as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return {}


def _save_cache(data: dict) -> None:
    path = Path(EARNINGS_CACHE_FILE)
    with open(path, "w") as f:
        json.dump(data, f, indent=2)


def fetch_earnings_date(symbol: str) -> date | None:
    """Fetch next earnings date for a symbol using a free API.

    Uses the SEC EDGAR / Yahoo Finance approach via a simple web request.
    Falls back gracefully if unavailable.
    """
    import httpx

    # Try Yahoo Finance v8 API (no key needed, public endpoint)
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
        params = {"range": "1d", "interval": "1d", "includePrePost": "false"}
        headers = {"User-Agent": "Mozilla/5.0"}
        resp = httpx.get(url, params=params, headers=headers, timeout=10.0)
        if resp.status_code == 200:
            data = resp.json()
            events = data.get("chart", {}).get("result", [{}])[0].get("events", {})
            earnings = events.get("earnings", {})
            if earnings:
                # earnings is a dict of timestamps
                today_ts = int(date.today().strftime("%s"))
                future = [int(ts) for ts in earnings.keys() if int(ts) >= today_ts]
                if future:
                    from datetime import datetime
                    nearest = min(future)
                    return datetime.fromtimestamp(nearest).date()
    except Exception:
        logger.debug("Yahoo Finance earnings fetch failed for %s", symbol)

    # Fallback: try the SEC EDGAR submissions endpoint
    try:
        url = f"https://efts.sec.gov/LATEST/search-index?q=%22{symbol}%22&dateRange=custom&startdt={date.today().isoformat()}&forms=10-Q,10-K"
        resp = httpx.get(url, timeout=10.0, headers={"User-Agent": "Wheelhouse Bot"})
        if resp.status_code == 200:
            # SEC results aren't directly earnings dates, skip for now
            pass
    except Exception:
        pass

    return None


def get_next_earnings(symbol: str) -> date | None:
    """Get next earnings date, using cache if fresh."""
    cache = _load_cache()
    today = date.today()

    entry = cache.get(symbol)
    if entry:
        cached_date = date.fromisoformat(entry["date"])
        fetched_on = date.fromisoformat(entry["fetched_on"])
        # Use cache if fetched within last 7 days and date is still in the future
        if (today - fetched_on).days < 7 and cached_date >= today:
            return cached_date

    # Fetch fresh
    earnings_date = fetch_earnings_date(symbol)
    if earnings_date:
        cache[symbol] = {
            "date": earnings_date.isoformat(),
            "fetched_on": today.isoformat(),
        }
        _save_cache(cache)
        logger.info("Earnings date for %s: %s", symbol, earnings_date)
        return earnings_date

    # If fetch failed, mark as unknown so we don't retry every scan
    cache[symbol] = {
        "date": (today + timedelta(days=90)).isoformat(),  # assume far out
        "fetched_on": today.isoformat(),
    }
    _save_cache(cache)
    return None


def would_span_earnings(symbol: str, expiration: date) -> bool:
    """Check if an option expiration would span an earnings date.

    Returns True if earnings fall between now and expiration + buffer days.
    """
    if not config.EARNINGS_AVOIDANCE_ENABLED:
        return False

    earnings_date = get_next_earnings(symbol)
    if earnings_date is None:
        return False  # unknown = allow trade

    today = date.today()
    buffer = timedelta(days=config.EARNINGS_BUFFER_DAYS)

    # Earnings is between today and expiration + buffer
    if today <= earnings_date <= expiration + buffer:
        logger.info("Skipping %s: earnings on %s falls within expiration %s + %dd buffer",
                     symbol, earnings_date, expiration, config.EARNINGS_BUFFER_DAYS)
        return True

    return False
