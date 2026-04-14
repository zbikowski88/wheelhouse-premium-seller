"""Integration test: full scan cycle with mocked API responses."""

import pytest
from datetime import date
from unittest.mock import MagicMock, patch
from wheelhouse_premium_seller.public_api import PublicAPI
from wheelhouse_premium_seller.portfolio_scanner import PortfolioScanner
from wheelhouse_premium_seller.option_screener import OptionScreener
from wheelhouse_premium_seller.models import OptionType


MOCK_PORTFOLIO = {
    "buyingPower": {
        "cashOnlyBuyingPower": "5000.00",
        "buyingPower": "5000.00",
        "optionsBuyingPower": "5000.00",
    },
    "positions": [
        {
            "instrument": {"symbol": "SOFI", "name": "SoFi Technologies", "type": "EQUITY"},
            "quantity": "100.0",
            "currentValue": "1742.00",
            "costBasis": {"totalCost": "1600.00", "unitCost": "16.00"},
        },
    ],
}

MOCK_SOFI_QUOTE = {
    "quotes": [
        {
            "instrument": {"symbol": "SOFI", "type": "EQUITY"},
            "outcome": "SUCCESS",
            "last": "17.42",
            "bid": "17.40",
            "ask": "17.44",
        },
    ],
}

MOCK_F_QUOTE = {
    "quotes": [
        {
            "instrument": {"symbol": "F", "type": "EQUITY"},
            "outcome": "SUCCESS",
            "last": "11.50",
            "bid": "11.48",
            "ask": "11.52",
        },
    ],
}

MOCK_EXPIRATIONS = {
    "baseSymbol": "F",
    "expirations": ["2026-04-17", "2026-04-24", "2026-05-01", "2026-05-16"],
}

MOCK_F_PUT_CHAIN = {
    "baseSymbol": "F",
    "calls": [],
    "puts": [
        {
            "instrument": {"symbol": "F260424P00010000", "type": "OPTION"},
            "outcome": "SUCCESS",
            "last": "0.15",
            "bid": "0.12",
            "ask": "0.18",
            "volume": "50",
            "openInterest": "500",
        },
        {
            "instrument": {"symbol": "F260424P00011000", "type": "OPTION"},
            "outcome": "SUCCESS",
            "last": "0.30",
            "bid": "0.25",
            "ask": "0.35",
            "volume": "120",
            "openInterest": "1500",
        },
        {
            "instrument": {"symbol": "F260424P00012000", "type": "OPTION"},
            "outcome": "SUCCESS",
            "last": "0.75",
            "bid": "0.70",
            "ask": "0.80",
            "volume": "200",
            "openInterest": "2000",
        },
    ],
}

MOCK_SOFI_CALL_CHAIN = {
    "baseSymbol": "SOFI",
    "calls": [
        {
            "instrument": {"symbol": "SOFI260424C00018000", "type": "OPTION"},
            "outcome": "SUCCESS",
            "last": "0.35",
            "bid": "0.30",
            "ask": "0.40",
            "volume": "1200",
            "openInterest": "3500",
        },
        {
            "instrument": {"symbol": "SOFI260424C00019000", "type": "OPTION"},
            "outcome": "SUCCESS",
            "last": "0.15",
            "bid": "0.12",
            "ask": "0.18",
            "volume": "500",
            "openInterest": "2000",
        },
    ],
    "puts": [],
}

MOCK_GREEKS = {
    "greeks": [
        {
            "symbol": "F260424P00010000",
            "greeks": {
                "delta": "-0.12", "gamma": "0.03", "theta": "-0.02",
                "vega": "0.01", "impliedVolatility": "0.45",
            },
        },
        {
            "symbol": "F260424P00011000",
            "greeks": {
                "delta": "-0.22", "gamma": "0.045", "theta": "-0.03",
                "vega": "0.02", "impliedVolatility": "0.50",
            },
        },
        {
            "symbol": "F260424P00012000",
            "greeks": {
                "delta": "-0.38", "gamma": "0.05", "theta": "-0.04",
                "vega": "0.025", "impliedVolatility": "0.55",
            },
        },
        {
            "symbol": "SOFI260424C00018000",
            "greeks": {
                "delta": "0.25", "gamma": "0.04", "theta": "-0.028",
                "vega": "0.019", "impliedVolatility": "0.52",
            },
        },
        {
            "symbol": "SOFI260424C00019000",
            "greeks": {
                "delta": "0.15", "gamma": "0.03", "theta": "-0.02",
                "vega": "0.015", "impliedVolatility": "0.48",
            },
        },
    ],
}


@pytest.fixture(autouse=True)
def _patch_external(monkeypatch):
    """Disable earnings HTTP calls and IV file writes during tests."""
    # Patch where they are imported/used in option_screener
    monkeypatch.setattr(
        "wheelhouse_premium_seller.option_screener.would_span_earnings", lambda *a, **kw: False,
    )
    monkeypatch.setattr(
        "wheelhouse_premium_seller.option_screener.record_iv", lambda *a, **kw: None,
    )
    monkeypatch.setattr(
        "wheelhouse_premium_seller.option_screener.get_iv_rank", lambda *a, **kw: None,
    )
    monkeypatch.setattr(
        "wheelhouse_premium_seller.option_screener.has_sufficient_history", lambda *a, **kw: False,
    )


@pytest.fixture
def mock_api():
    api = MagicMock(spec=PublicAPI)
    api.get_portfolio.return_value = MOCK_PORTFOLIO

    def get_quotes(instruments):
        symbol = instruments[0]["symbol"]
        if symbol == "SOFI":
            return MOCK_SOFI_QUOTE
        elif symbol == "F":
            return MOCK_F_QUOTE
        return {"quotes": []}

    api.get_quotes.side_effect = get_quotes

    def get_expirations(symbol):
        return {
            "baseSymbol": symbol,
            "expirations": ["2026-04-17", "2026-04-24", "2026-05-01"],
        }

    api.get_option_expirations.side_effect = get_expirations

    def get_chain(symbol, exp_date):
        if symbol == "F":
            return MOCK_F_PUT_CHAIN
        elif symbol == "SOFI":
            return MOCK_SOFI_CALL_CHAIN
        return {"calls": [], "puts": []}

    api.get_option_chain.side_effect = get_chain
    api.get_option_greeks.return_value = MOCK_GREEKS

    return api


class TestFullScanCycle:
    def test_portfolio_categorization(self, mock_api):
        scanner = PortfolioScanner(mock_api)
        data = scanner.scan()

        assert data["stock_holdings"] == {"SOFI": 100}
        assert data["short_puts"] == set()
        assert data["short_calls"] == set()
        assert data["options_buying_power"] == 5000.0

    def test_watchlist_evaluation(self, mock_api, monkeypatch):
        monkeypatch.setattr(
            "wheelhouse_premium_seller.portfolio_scanner.config.WATCHLIST",
            ["SOFI", "F"],
        )
        scanner = PortfolioScanner(mock_api)
        data = scanner.scan()
        watchlist = scanner.evaluate_watchlist(data)

        sofi = next(s for s in watchlist if s.symbol == "SOFI")
        ford = next(s for s in watchlist if s.symbol == "F")

        assert sofi.action == "SELL_CALL"
        assert sofi.shares_held == 100
        assert ford.action == "SELL_PUT"

    def test_covered_call_screening(self, mock_api):
        screener = OptionScreener(mock_api)
        from wheelhouse_premium_seller.models import WatchlistStock
        stock = WatchlistStock(symbol="SOFI", current_price=17.42, shares_held=100, action="SELL_CALL")

        candidate = screener.select_best_contract(stock, 17.42, date(2026, 4, 13))

        assert candidate is not None
        assert candidate.option_type == OptionType.CALL
        assert candidate.base_symbol == "SOFI"
        assert 0.15 <= abs(candidate.delta) <= 0.30

    def test_csp_screening(self, mock_api):
        screener = OptionScreener(mock_api)
        from wheelhouse_premium_seller.models import WatchlistStock
        stock = WatchlistStock(symbol="F", current_price=11.50, action="SELL_PUT")

        candidate = screener.select_best_contract(stock, 11.50, date(2026, 4, 13))

        # F260424P00011000 has delta -0.22 (in range) and bid 0.25
        # premium_return = 25/1100 = 2.27% (passes 1% filter)
        # F260424P00010000 has delta -0.12 (out of range, filtered)
        # F260424P00012000 has delta -0.38 (out of range, filtered)
        assert candidate is not None
        assert candidate.option_type == OptionType.PUT
        assert candidate.osi_symbol == "F260424P00011000"
        assert candidate.strike == 11.0
        assert candidate.bid == 0.25

    def test_filters_out_bad_delta(self, mock_api):
        """F $10 put has delta -0.12 which is outside [0.15, 0.30] range."""
        screener = OptionScreener(mock_api)

        # Override chain to only return the low-delta contract
        mock_api.get_option_chain.side_effect = lambda sym, exp: {
            "puts": [MOCK_F_PUT_CHAIN["puts"][0]],  # F260424P00010000 delta=-0.12
            "calls": [],
        }

        from wheelhouse_premium_seller.models import WatchlistStock
        stock = WatchlistStock(symbol="F", current_price=11.50, action="SELL_PUT")
        candidate = screener.select_best_contract(stock, 11.50, date(2026, 4, 13))

        assert candidate is None  # Should be filtered out
