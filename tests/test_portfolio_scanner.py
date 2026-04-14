"""Tests for portfolio scanner."""

import pytest
from unittest.mock import MagicMock
from wheelhouse_premium_seller.portfolio_scanner import PortfolioScanner


@pytest.fixture
def mock_api():
    return MagicMock()


class TestPortfolioScan:
    def test_identifies_stock_holdings(self, mock_api):
        mock_api.get_portfolio.return_value = {
            "buyingPower": {"optionsBuyingPower": "3000.00"},
            "positions": [
                {
                    "instrument": {"symbol": "SOFI", "type": "EQUITY"},
                    "quantity": "100.0",
                },
            ],
        }
        scanner = PortfolioScanner(mock_api)
        result = scanner.scan()
        assert result["stock_holdings"] == {"SOFI": 100}
        assert result["options_buying_power"] == 3000.0

    def test_ignores_less_than_100_shares(self, mock_api):
        mock_api.get_portfolio.return_value = {
            "buyingPower": {"optionsBuyingPower": "5000.00"},
            "positions": [
                {
                    "instrument": {"symbol": "SOFI", "type": "EQUITY"},
                    "quantity": "50.0",
                },
            ],
        }
        scanner = PortfolioScanner(mock_api)
        result = scanner.scan()
        assert result["stock_holdings"] == {}

    def test_identifies_short_puts(self, mock_api):
        mock_api.get_portfolio.return_value = {
            "buyingPower": {"optionsBuyingPower": "3000.00"},
            "positions": [
                {
                    "instrument": {"symbol": "SOFI260424P00016000", "type": "OPTION"},
                    "quantity": "-1.0",
                },
            ],
        }
        scanner = PortfolioScanner(mock_api)
        result = scanner.scan()
        assert "SOFI" in result["short_puts"]
        assert result["short_option_count"] == 1

    def test_identifies_short_calls(self, mock_api):
        mock_api.get_portfolio.return_value = {
            "buyingPower": {"optionsBuyingPower": "3000.00"},
            "positions": [
                {
                    "instrument": {"symbol": "SOFI260424C00018000", "type": "OPTION"},
                    "quantity": "-1.0",
                },
            ],
        }
        scanner = PortfolioScanner(mock_api)
        result = scanner.scan()
        assert "SOFI" in result["short_calls"]

    def test_mixed_portfolio(self, mock_api):
        mock_api.get_portfolio.return_value = {
            "buyingPower": {"optionsBuyingPower": "2000.00"},
            "positions": [
                {
                    "instrument": {"symbol": "SOFI", "type": "EQUITY"},
                    "quantity": "100.0",
                },
                {
                    "instrument": {"symbol": "SOFI260424C00018000", "type": "OPTION"},
                    "quantity": "-1.0",
                },
                {
                    "instrument": {"symbol": "F260424P00011000", "type": "OPTION"},
                    "quantity": "-1.0",
                },
            ],
        }
        scanner = PortfolioScanner(mock_api)
        result = scanner.scan()
        assert result["stock_holdings"] == {"SOFI": 100}
        assert "SOFI" in result["short_calls"]
        assert "F" in result["short_puts"]
        assert result["short_option_count"] == 2


class TestEvaluateWatchlist:
    def test_sell_put_when_no_position(self, mock_api, monkeypatch):
        monkeypatch.setattr("wheelhouse_premium_seller.portfolio_scanner.config.WATCHLIST", ["SOFI"])
        scanner = PortfolioScanner(mock_api)
        portfolio_data = {
            "stock_holdings": {},
            "short_puts": set(),
            "short_calls": set(),
        }
        result = scanner.evaluate_watchlist(portfolio_data)
        assert len(result) == 1
        assert result[0].action == "SELL_PUT"

    def test_sell_call_when_holding_shares(self, mock_api, monkeypatch):
        monkeypatch.setattr("wheelhouse_premium_seller.portfolio_scanner.config.WATCHLIST", ["SOFI"])
        scanner = PortfolioScanner(mock_api)
        portfolio_data = {
            "stock_holdings": {"SOFI": 100},
            "short_puts": set(),
            "short_calls": set(),
        }
        result = scanner.evaluate_watchlist(portfolio_data)
        assert result[0].action == "SELL_CALL"
        assert result[0].shares_held == 100

    def test_skip_when_short_put_exists(self, mock_api, monkeypatch):
        monkeypatch.setattr("wheelhouse_premium_seller.portfolio_scanner.config.WATCHLIST", ["SOFI"])
        scanner = PortfolioScanner(mock_api)
        portfolio_data = {
            "stock_holdings": {},
            "short_puts": {"SOFI"},
            "short_calls": set(),
        }
        result = scanner.evaluate_watchlist(portfolio_data)
        assert result[0].action == "SKIP"

    def test_skip_when_short_call_exists(self, mock_api, monkeypatch):
        monkeypatch.setattr("wheelhouse_premium_seller.portfolio_scanner.config.WATCHLIST", ["SOFI"])
        scanner = PortfolioScanner(mock_api)
        portfolio_data = {
            "stock_holdings": {"SOFI": 100},
            "short_puts": set(),
            "short_calls": {"SOFI"},
        }
        result = scanner.evaluate_watchlist(portfolio_data)
        assert result[0].action == "SKIP"
