"""Tests for the engine/ public facade.

These guarantee that:
1. The public re-export path exposes the same callable as the private impl, so
   a future move of the impl can't silently break
   `from engine import score_portfolio` callers.
2. The validated entrypoint (score_portfolio_from_input) threads input through
   Pydantic correctly.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from domain.models import AssetPositionInput, PortfolioInput
from engine.quant import (
    score_portfolio,
    score_portfolio_from_input,
)
from libs.mindmarket_core.portfolio_scoring import score_portfolio as _internal_score


def _sample_returns(periods: int = 252) -> pd.DataFrame:
    rng = np.random.default_rng(3)
    idx = pd.bdate_range("2024-01-01", periods=periods)
    spy = rng.normal(0.00035, 0.010, periods)
    return pd.DataFrame(
        {
            "SPY": spy,
            "QQQ": spy * 1.2 + rng.normal(0.0, 0.006, periods),
            "BND": rng.normal(0.00012, 0.003, periods),
        },
        index=idx,
    )


def _sample_input() -> PortfolioInput:
    return PortfolioInput(
        positions=[
            AssetPositionInput(
                ticker="SPY",
                name="SPDR S&P 500",
                asset_type="public_security",
                market_value=60_000,
                cost_basis=50_000,
            ),
            AssetPositionInput(
                ticker="QQQ",
                name="Invesco QQQ",
                asset_type="public_security",
                market_value=30_000,
                cost_basis=25_000,
            ),
            AssetPositionInput(
                ticker="BND",
                name="Vanguard Bond",
                asset_type="public_security",
                market_value=10_000,
                cost_basis=10_500,
            ),
        ],
        risk_preference=3,
        risk_free_rate=0.04,
    )


# ── engine.quant ─────────────────────────────────────────────────────


def test_engine_score_portfolio_is_same_object_as_internal():
    """The facade re-exports the same callable; no double-wrapping."""
    assert score_portfolio is _internal_score


def test_score_portfolio_from_input_matches_direct_call():
    """Threading through Pydantic must produce the same numeric result
    as calling the math layer directly with equivalent positions."""
    portfolio = _sample_input()
    returns = _sample_returns()

    via_input = score_portfolio_from_input(portfolio, returns, benchmark_returns=returns["SPY"])
    direct = score_portfolio(
        portfolio.to_positions(),
        returns,
        benchmark_returns=returns["SPY"],
        risk_preference=3,
        risk_free_rate=0.04,
    )
    assert via_input.overall_score == direct.overall_score
    assert via_input.metrics.sharpe_ratio == direct.metrics.sharpe_ratio
    assert via_input.metrics.annual_volatility == direct.metrics.annual_volatility
