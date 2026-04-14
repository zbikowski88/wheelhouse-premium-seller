"""Tests for paper trading simulation."""

import json
import pytest
from datetime import date, datetime
from pathlib import Path
from wheelhouse_premium_seller.paper_trader import PaperTrader
from wheelhouse_premium_seller.models import (
    OptionCandidate, OptionType, PaperPortfolio, PaperPosition, PositionType,
)


@pytest.fixture
def paper_trader(tmp_path, monkeypatch):
    portfolio_file = str(tmp_path / "paper_portfolio.json")
    trade_file = str(tmp_path / "paper_trades.json")
    monkeypatch.setattr("wheelhouse_premium_seller.paper_trader.config.PAPER_PORTFOLIO_FILE", portfolio_file)
    monkeypatch.setattr("wheelhouse_premium_seller.paper_trader.config.PAPER_TRADE_FILE", trade_file)
    return PaperTrader()


@pytest.fixture
def sample_put_candidate():
    return OptionCandidate(
        osi_symbol="SOFI260424P00016000",
        base_symbol="SOFI",
        option_type=OptionType.PUT,
        strike=16.0,
        expiration=date(2026, 4, 24),
        dte=11,
        bid=0.20,
        ask=0.30,
        volume=800,
        open_interest=2200,
        delta=-0.22,
        gamma=0.045,
        theta=-0.03,
        implied_volatility=0.55,
        premium_return=0.0125,
    )


@pytest.fixture
def sample_call_candidate():
    return OptionCandidate(
        osi_symbol="SOFI260424C00018000",
        base_symbol="SOFI",
        option_type=OptionType.CALL,
        strike=18.0,
        expiration=date(2026, 4, 24),
        dte=11,
        bid=0.30,
        ask=0.40,
        volume=1200,
        open_interest=3500,
        delta=0.25,
        gamma=0.04,
        theta=-0.028,
        implied_volatility=0.52,
        premium_return=0.0176,
    )


class TestPaperPortfolio:
    def test_initial_state(self, paper_trader):
        data = paper_trader.get_portfolio_data()
        assert data["options_buying_power"] == 5000.0
        assert data["stock_holdings"] == {}
        assert data["short_puts"] == set()
        assert data["short_calls"] == set()

    def test_simulate_put_order(self, paper_trader, sample_put_candidate):
        order_id = paper_trader.simulate_order(sample_put_candidate, 17.0, 5000.0)
        assert order_id is not None
        assert order_id.startswith("PAPER-")

        # Check portfolio state
        assert paper_trader.portfolio.cash_balance == 5020.0  # 5000 + 20 premium
        assert paper_trader.portfolio.total_premium_collected == 20.0
        assert len(paper_trader.portfolio.positions) == 1

        pos = paper_trader.portfolio.positions[0]
        assert pos.symbol == "SOFI"
        assert pos.option_type == OptionType.PUT
        assert pos.quantity == -1.0

    def test_simulate_call_order(self, paper_trader, sample_call_candidate):
        # First add shares
        paper_trader.portfolio.positions.append(PaperPosition(
            symbol="SOFI", position_type=PositionType.EQUITY,
            quantity=100, entry_price=17.0,
        ))
        paper_trader._save_portfolio()

        order_id = paper_trader.simulate_order(sample_call_candidate, 17.0, 5000.0)
        assert order_id is not None
        assert paper_trader.portfolio.cash_balance == 5030.0  # 5000 + 30 premium

    def test_insufficient_buying_power(self, paper_trader, sample_put_candidate):
        order_id = paper_trader.simulate_order(sample_put_candidate, 17.0, 100.0)
        assert order_id is None

    def test_portfolio_data_with_positions(self, paper_trader, sample_put_candidate):
        paper_trader.simulate_order(sample_put_candidate, 17.0, 5000.0)
        data = paper_trader.get_portfolio_data()
        assert "SOFI" in data["short_puts"]
        assert data["short_option_count"] == 1
        # Buying power reduced by collateral
        assert data["options_buying_power"] == 5020.0 - 1600.0  # cash - strike*100


class TestExpirationProcessing:
    def test_otm_put_expires(self, paper_trader, sample_put_candidate):
        paper_trader.simulate_order(sample_put_candidate, 17.0, 5000.0)

        # Process expiration with stock above strike (OTM)
        paper_trader.process_expirations(
            today=date(2026, 4, 25),
            get_price_fn=lambda sym: 18.0,
        )

        # Option should be removed, premium kept
        assert len(paper_trader.portfolio.positions) == 0
        assert paper_trader.portfolio.cash_balance == 5020.0  # premium stays

    def test_itm_put_assigned(self, paper_trader, sample_put_candidate):
        paper_trader.simulate_order(sample_put_candidate, 17.0, 5000.0)

        # Process expiration with stock below strike (ITM)
        paper_trader.process_expirations(
            today=date(2026, 4, 25),
            get_price_fn=lambda sym: 15.0,
        )

        # Should now hold 100 shares, option removed
        equity_positions = [p for p in paper_trader.portfolio.positions
                            if p.position_type == PositionType.EQUITY]
        option_positions = [p for p in paper_trader.portfolio.positions
                            if p.position_type == PositionType.OPTION]

        assert len(equity_positions) == 1
        assert len(option_positions) == 0
        assert equity_positions[0].quantity == 100
        assert equity_positions[0].entry_price == 16.0  # assigned at strike
        # Cash: 5000 + 20 (premium) - 1600 (shares) = 3420
        assert paper_trader.portfolio.cash_balance == 3420.0
        assert paper_trader.portfolio.total_assignments == 1

    def test_itm_call_assigned(self, paper_trader, sample_call_candidate):
        # Start with shares
        paper_trader.portfolio.positions.append(PaperPosition(
            symbol="SOFI", position_type=PositionType.EQUITY,
            quantity=100, entry_price=16.0,
        ))
        paper_trader._save_portfolio()

        paper_trader.simulate_order(sample_call_candidate, 17.0, 5000.0)

        # Process expiration with stock above call strike (ITM)
        paper_trader.process_expirations(
            today=date(2026, 4, 25),
            get_price_fn=lambda sym: 19.0,
        )

        # Shares should be sold at strike, option removed
        equity_positions = [p for p in paper_trader.portfolio.positions
                            if p.position_type == PositionType.EQUITY]
        assert len(equity_positions) == 0
        # Cash: 5000 + 30 (premium) + 1800 (shares sold at strike) = 6830
        assert paper_trader.portfolio.cash_balance == 6830.0

    def test_not_yet_expired(self, paper_trader, sample_put_candidate):
        paper_trader.simulate_order(sample_put_candidate, 17.0, 5000.0)

        # Check before expiration date
        paper_trader.process_expirations(
            today=date(2026, 4, 20),
            get_price_fn=lambda sym: 18.0,
        )

        # Option should still be there
        assert len(paper_trader.portfolio.positions) == 1
