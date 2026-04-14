"""Tests for utility functions."""

import pytest
from datetime import date
from wheelhouse_premium_seller.utils import (
    build_osi_symbol, parse_osi_symbol, find_best_expiration, calculate_premium_return,
)
from wheelhouse_premium_seller.models import OptionType


class TestBuildOsiSymbol:
    def test_sofi_put(self):
        result = build_osi_symbol("SOFI", date(2026, 4, 24), OptionType.PUT, 16.0)
        assert result == "SOFI260424P00016000"

    def test_sofi_call(self):
        result = build_osi_symbol("SOFI", date(2026, 4, 24), OptionType.CALL, 18.0)
        assert result == "SOFI260424C00018000"

    def test_ford_put(self):
        result = build_osi_symbol("F", date(2026, 4, 24), OptionType.PUT, 11.0)
        assert result == "F260424P00011000"

    def test_hood_call(self):
        result = build_osi_symbol("HOOD", date(2026, 5, 16), OptionType.CALL, 55.0)
        assert result == "HOOD260516C00055000"

    def test_fractional_strike(self):
        result = build_osi_symbol("SOFI", date(2026, 4, 24), OptionType.PUT, 16.5)
        assert result == "SOFI260424P00016500"

    def test_high_strike(self):
        result = build_osi_symbol("SPY", date(2026, 12, 18), OptionType.CALL, 500.0)
        assert result == "SPY261218C00500000"


class TestParseOsiSymbol:
    def test_sofi_put(self):
        result = parse_osi_symbol("SOFI260424P00016000")
        assert result["ticker"] == "SOFI"
        assert result["expiration"] == date(2026, 4, 24)
        assert result["option_type"] == OptionType.PUT
        assert result["strike"] == 16.0

    def test_sofi_call(self):
        result = parse_osi_symbol("SOFI260424C00018000")
        assert result["ticker"] == "SOFI"
        assert result["option_type"] == OptionType.CALL
        assert result["strike"] == 18.0

    def test_single_letter_ticker(self):
        result = parse_osi_symbol("F260424P00011000")
        assert result["ticker"] == "F"
        assert result["strike"] == 11.0

    def test_fractional_strike(self):
        result = parse_osi_symbol("SOFI260424P00016500")
        assert result["strike"] == 16.5

    def test_roundtrip(self):
        original = "HOOD260516C00055000"
        parsed = parse_osi_symbol(original)
        rebuilt = build_osi_symbol(
            parsed["ticker"], parsed["expiration"],
            parsed["option_type"], parsed["strike"],
        )
        assert rebuilt == original

    def test_invalid_symbol(self):
        with pytest.raises(ValueError):
            parse_osi_symbol("INVALID")


class TestFindBestExpiration:
    def test_prefers_friday(self):
        today = date(2026, 4, 13)  # Monday
        expirations = ["2026-04-17", "2026-04-20", "2026-04-24"]
        # April 17 = Friday, April 20 = Monday, April 24 = Friday
        result = find_best_expiration(expirations, 7, 30, today)
        # 4/17 is 4 DTE (< 7 min), 4/24 is 11 DTE (valid Friday)
        assert result == date(2026, 4, 24)

    def test_nearest_friday_in_window(self):
        today = date(2026, 4, 13)
        expirations = ["2026-04-24", "2026-05-01"]
        result = find_best_expiration(expirations, 7, 30, today)
        assert result == date(2026, 4, 24)

    def test_no_friday_uses_nearest(self):
        today = date(2026, 4, 13)
        expirations = ["2026-04-22"]  # Wednesday, 9 DTE
        result = find_best_expiration(expirations, 7, 30, today)
        assert result == date(2026, 4, 22)

    def test_none_in_window(self):
        today = date(2026, 4, 13)
        expirations = ["2026-04-14", "2026-05-20"]  # 1 DTE and 37 DTE
        result = find_best_expiration(expirations, 7, 30, today)
        assert result is None

    def test_empty_list(self):
        result = find_best_expiration([], 7, 30, date(2026, 4, 13))
        assert result is None


class TestCalculatePremiumReturn:
    def test_put_premium_return(self):
        # bid=0.20, strike=16, premium = 20, capital_at_risk = 1600
        result = calculate_premium_return(0.20, 16.0, 17.0, OptionType.PUT)
        assert abs(result - 0.0125) < 0.0001  # 1.25%

    def test_call_premium_return(self):
        # bid=0.30, strike=18, current_price=17.0, premium=30, capital=1700
        result = calculate_premium_return(0.30, 18.0, 17.0, OptionType.CALL)
        assert abs(result - (30 / 1700)) < 0.0001

    def test_zero_capital(self):
        result = calculate_premium_return(0.20, 0.0, 0.0, OptionType.PUT)
        assert result == 0.0

    def test_high_premium(self):
        # 2% return
        result = calculate_premium_return(0.32, 16.0, 17.0, OptionType.PUT)
        assert result >= 0.01  # passes 1% filter
