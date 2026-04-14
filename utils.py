"""Utility functions: OSI symbol construction/parsing, date helpers, market calendar."""

import re
from datetime import date, timedelta
from wheelhouse_premium_seller.models import OptionType


def build_osi_symbol(ticker: str, expiration: date, option_type: OptionType, strike: float) -> str:
    """Build an OSI option symbol.

    Format: SYMBOL + YYMMDD + C/P + 00000000 (strike * 1000, zero-padded to 8 digits)
    Example: SOFI260424P00016000
    """
    date_str = expiration.strftime("%y%m%d")
    type_char = "C" if option_type == OptionType.CALL else "P"
    strike_int = int(strike * 1000)
    strike_str = f"{strike_int:08d}"
    return f"{ticker}{date_str}{type_char}{strike_str}"


def parse_osi_symbol(osi_symbol: str) -> dict:
    """Parse an OSI option symbol into its components.

    Returns dict with: ticker, expiration (date), option_type (OptionType), strike (float)
    """
    pattern = r'^([A-Z]+)(\d{6})([CP])(\d{8})$'
    match = re.match(pattern, osi_symbol)
    if not match:
        raise ValueError(f"Invalid OSI symbol: {osi_symbol}")

    ticker = match.group(1)
    date_str = match.group(2)
    type_char = match.group(3)
    strike_str = match.group(4)

    exp_year = 2000 + int(date_str[0:2])
    exp_month = int(date_str[2:4])
    exp_day = int(date_str[4:6])
    expiration = date(exp_year, exp_month, exp_day)

    option_type = OptionType.CALL if type_char == "C" else OptionType.PUT
    strike = int(strike_str) / 1000.0

    return {
        "ticker": ticker,
        "expiration": expiration,
        "option_type": option_type,
        "strike": strike,
    }


def find_best_expiration(expirations: list[str], min_dte: int, max_dte: int, today: date | None = None) -> date | None:
    """Find the best expiration date within the DTE window.

    Prefers the nearest Friday. If no Friday exists, takes the nearest expiration.
    """
    if today is None:
        today = date.today()

    valid = []
    for exp_str in expirations:
        exp_date = date.fromisoformat(exp_str)
        dte = (exp_date - today).days
        if min_dte <= dte <= max_dte:
            valid.append(exp_date)

    if not valid:
        return None

    # Sort by date
    valid.sort()

    # Prefer nearest Friday (weekday 4)
    fridays = [d for d in valid if d.weekday() == 4]
    if fridays:
        return fridays[0]

    # No Friday found, return nearest expiration
    return valid[0]


def find_multiple_expirations(expirations: list[str], min_dte: int, max_dte: int,
                               today: date | None = None, max_count: int = 3) -> list[date]:
    """Find up to max_count valid expiration dates within the DTE window.

    Prioritizes Fridays, then fills with non-Fridays. Returns sorted by date.
    """
    if today is None:
        today = date.today()

    valid = []
    for exp_str in expirations:
        exp_date = date.fromisoformat(exp_str)
        dte = (exp_date - today).days
        if min_dte <= dte <= max_dte:
            valid.append(exp_date)

    if not valid:
        return []

    valid.sort()

    # Prioritize Fridays
    fridays = [d for d in valid if d.weekday() == 4]
    others = [d for d in valid if d.weekday() != 4]

    result = fridays[:max_count]
    remaining = max_count - len(result)
    if remaining > 0:
        result.extend(others[:remaining])

    result.sort()
    return result


def calculate_premium_return(bid: float, strike: float, current_price: float, option_type: OptionType) -> float:
    """Calculate premium return as a percentage of capital at risk.

    For puts: premium / (strike * 100) — capital at risk is the strike price
    For calls: premium / (current_price * 100) — capital at risk is the stock value
    """
    premium = bid * 100  # 1 contract = 100 shares
    if option_type == OptionType.PUT:
        capital_at_risk = strike * 100
    else:
        capital_at_risk = current_price * 100

    if capital_at_risk <= 0:
        return 0.0

    return premium / capital_at_risk


# US market holidays (NYSE/NASDAQ). Covers 2025-2028.
# Updated annually — add new years as needed.
_MARKET_HOLIDAYS = {
    # 2025
    date(2025, 1, 1), date(2025, 1, 20), date(2025, 2, 17),
    date(2025, 4, 18), date(2025, 5, 26), date(2025, 6, 19),
    date(2025, 7, 4), date(2025, 9, 1), date(2025, 11, 27),
    date(2025, 12, 25),
    # 2026
    date(2026, 1, 1), date(2026, 1, 19), date(2026, 2, 16),
    date(2026, 4, 3), date(2026, 5, 25), date(2026, 6, 19),
    date(2026, 7, 3), date(2026, 9, 7), date(2026, 11, 26),
    date(2026, 12, 25),
    # 2027
    date(2027, 1, 1), date(2027, 1, 18), date(2027, 2, 15),
    date(2027, 3, 26), date(2027, 5, 31), date(2027, 6, 18),
    date(2027, 7, 5), date(2027, 9, 6), date(2027, 11, 25),
    date(2027, 12, 24),
    # 2028
    date(2028, 1, 17), date(2028, 2, 21), date(2028, 4, 14),
    date(2028, 5, 29), date(2028, 6, 19), date(2028, 7, 4),
    date(2028, 9, 4), date(2028, 11, 23), date(2028, 12, 25),
}


def is_market_holiday(check_date: date | None = None) -> bool:
    """Check if a date is a US market holiday."""
    if check_date is None:
        check_date = date.today()
    return check_date in _MARKET_HOLIDAYS


def is_market_hours(now_et=None) -> bool:
    """Check if current time is during market hours (9:30 AM - 4:00 PM ET, non-holiday)."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    if now_et is None:
        now_et = datetime.now(ZoneInfo("America/New_York"))

    # Weekend check
    if now_et.weekday() >= 5:
        return False

    # Holiday check
    if is_market_holiday(now_et.date()):
        return False

    market_open = now_et.replace(hour=9, minute=30, second=0, microsecond=0)
    market_close = now_et.replace(hour=16, minute=0, second=0, microsecond=0)

    return market_open <= now_et <= market_close
