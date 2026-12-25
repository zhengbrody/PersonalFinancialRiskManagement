"""Coins in the two comparison engines and the saved-plan review.

A stock-only book must come out exactly as before coins existed: the pinned
figures were produced by the code at the commit that added coins, before any
change to these engines, on the same fixture (holidays included)."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from backend.app.core.responses import APIError
from backend.app.schemas.account_compare import HoldingChange, UserPlan
from backend.app.schemas.copilot_compare import CompareChange
from backend.app.services import (
    account_compare,
    comparison_replay,
    copilot_compare,
    plan_metric_review,
)
from libs.auth.active_portfolio import ActivePortfolioContext
from libs.mindmarket_core.market_calendar import is_session

BOOK = "33333333-3333-4333-8333-333333333333"
NOW = datetime(2026, 12, 11, 22, 0, tzinfo=timezone.utc)  # Friday, 17:00 in New York


def _walk(seed: int, n: int, last: float, vol: float) -> np.ndarray:
    steps = np.cumsum(np.random.default_rng(seed).normal(0, vol, n))
    return last * np.exp(steps - steps[-1])


# ── a stock-only book is unchanged ─────────────────────────────────


@pytest.fixture
def stock_book():
    index = pd.bdate_range(end="2026-12-11", periods=260)  # holidays included
    prices = pd.DataFrame(
        {
            t: _walk(seed, len(index), last, 0.012)
            for seed, (t, last) in enumerate([("AAA", 100.0), ("BBB", 50.0), ("CCC", 25.0)])
        },
        index=index,
    )
    holdings = {"AAA": {"shares": 100}, "BBB": {"shares": 120.5}, "CCC": {"shares": 160}}
    return ActivePortfolioContext(BOOK, holdings, 2500.0, 4000.0, 9000.0), prices


def test_a_stock_only_change_comparison_is_unchanged(stock_book):
    context, prices = stock_book
    change = CompareChange(
        expected_portfolio_id=BOOK, ticker="BBB", amount=1234.56, proceeds="cash"
    )
    result = copilot_compare.compare_change(
        context, change, prices, {t: "fixture" for t in prices}, now=NOW
    )
    assert (result.observations, result.history_start, result.price_as_of) == (
        259,
        "2025-12-16",
        "2026-12-11",
    )
    # The digest hashes pandas' JSON of the prices, whose format differs between
    # pandas versions, so it is checked for stability, not pinned to a value.
    again = copilot_compare.compare_change(
        context, change, prices, {t: "fixture" for t in prices}, now=NOW
    )
    assert re.fullmatch(r"[0-9a-f]{64}", result.snapshot_digest)
    assert again.snapshot_digest == result.snapshot_digest
    before, after = result.baseline, result.candidate
    assert (before.var_1d_95_usd, before.cvar_1d_95_usd, before.annual_volatility) == (
        pytest.approx(244.87172816231566, rel=1e-12),
        pytest.approx(307.4709052344645, rel=1e-12),
        pytest.approx(0.12244105713421391, rel=1e-12),
    )
    assert (after.var_1d_95_usd, after.cvar_1d_95_usd, after.annual_volatility) == (
        pytest.approx(242.1485379615088, rel=1e-12),
        pytest.approx(296.6960952581906, rel=1e-12),
        pytest.approx(0.11823951902927987, rel=1e-12),
    )
    assert after.cash == 3734.56


def test_a_stock_only_plan_comparison_and_review_are_unchanged(stock_book):
    context, prices = stock_book
    capture = account_compare.Capture(
        context,
        account_compare.clean_prices(prices, sorted(prices)),
        {t: "yfinance" for t in prices},
        {t: "split_adjusted_price" for t in prices},
        NOW,
        3,
    )
    plans = [
        UserPlan(changes=[HoldingChange(ticker="AAA", amount_usd=-2000.0)], funding="cash"),
        UserPlan(
            changes=[
                HoldingChange(ticker="CCC", amount_usd=-500.0),
                HoldingChange(ticker="BBB", amount_usd=500.0),
            ],
            funding="margin",
        ),
    ]
    result = account_compare.compare(capture, plans, shock_pct=-0.1, loss_limit_usd=3000.0)
    base = result.baseline.historical
    assert (base.health_score, base.var_95_1d_usd) == (
        493,
        pytest.approx(244.87172816231566, rel=1e-12),
    )
    first, second = (p.side.historical for p in result.plans)
    assert (first.health_score, first.var_95_1d_usd, first.annual_volatility) == (
        470,
        pytest.approx(206.68132833849808, rel=1e-12),
        pytest.approx(0.10604269820096902, rel=1e-12),
    )
    assert second.var_95_1d_usd == pytest.approx(250.5141301702131, rel=1e-12)
    assert "every stock and fund by the same percentage" in " ".join(result.limitations)

    review = plan_metric_review.evaluate(context, prices, NOW)
    assert review.window.observations == 259
    assert review.values["cvar_1d_95_usd"] == pytest.approx(307.4709052344645, rel=1e-12)


# ── a book with coins ──────────────────────────────────────────────


@pytest.fixture
def coin_book():
    """AAA trades on sessions; BTC-USD every day, and its Friday bar is still
    running at NOW (it ends at midnight UTC)."""
    days = pd.date_range(end="2026-12-11", periods=420)
    aaa = pd.Series(_walk(1, len(days), 100.0, 0.012), index=days)
    aaa[[not is_session(d.date()) for d in days]] = np.nan
    prices = pd.DataFrame({"AAA": aaa, "BTC-USD": _walk(2, len(days), 60000.0, 0.03)}, index=days)
    holdings = {
        "AAA": {"shares": 100},
        "BTC-USD": {"shares": 0.12345678, "asset_type": "crypto"},
    }
    context = ActivePortfolioContext(BOOK, holdings, 1000.0, 0.0, 15000.0)
    sessions = [d for d in days if is_session(d.date()) and d < pd.Timestamp("2026-12-11")]
    gaps = np.busday_count(
        np.array([d.date() for d in sessions[:-1]], dtype="datetime64[D]"),
        np.array([d.date() for d in sessions[1:]], dtype="datetime64[D]"),
    )
    return context, prices, int((gaps == 1).sum())


def test_selling_part_of_a_coin_to_cash(coin_book):
    context, prices, one_day_returns = coin_book
    btc = prices["BTC-USD"].loc["2026-12-10"]
    change = CompareChange(
        expected_portfolio_id=BOOK, ticker="BTC-USD", amount=500, proceeds="cash"
    )
    result = copilot_compare.compare_change(
        context, change, prices, {"AAA": "yfinance", "BTC-USD": "yfinance"}, now=NOW
    )
    # Friday's coin bar is not a close yet, so Thursday is the common day.
    assert result.price_as_of == "2026-12-10"
    # One return per session, Friday to Monday included; no weekend row.
    assert result.observations == one_day_returns
    assert result.candidate.cash == result.baseline.cash + 500
    assert result.candidate.net_equity == result.baseline.net_equity
    assert result.baseline.gross_assets == pytest.approx(
        100 * prices["AAA"].loc["2026-12-10"] + 0.12345678 * btc + 1000, abs=0.01
    )
    assert result.candidate.annual_volatility < result.baseline.annual_volatility


def test_a_plan_selling_a_coin_moves_every_stock_fund_and_coin(coin_book):
    context, prices, one_day_returns = coin_book
    capture = account_compare.Capture(
        context,
        account_compare.clean_prices(prices, ["AAA", "BTC-USD"]),
        {"AAA": "yfinance", "BTC-USD": "yfinance"},
        {"AAA": "split_adjusted_price", "BTC-USD": "split_adjusted_price"},
        NOW,
        3,
    )
    plan = UserPlan(changes=[HoldingChange(ticker="BTC-USD", amount_usd=-1000.0)], funding="cash")
    result = account_compare.compare(capture, [plan], shock_pct=-0.1, loss_limit_usd=None)
    (side,) = result.plans
    assert side.comparable and side.side.cash == result.baseline.cash + 1000
    assert (result.snapshot.price_as_of, result.snapshot.observations) == (
        "2026-12-10",
        one_day_returns,
    )
    assert side.side.historical is not None
    assert "every stock, fund and coin by the same percentage" in " ".join(result.limitations)

    review = plan_metric_review.evaluate(context, prices, NOW)
    assert (review.window.price_as_of, review.window.observations) == (
        "2026-12-10",
        one_day_returns,
    )


def test_a_coin_that_is_not_listed_blocks_a_comparison_and_says_why(coin_book):
    context, prices, _ = coin_book
    context.holdings["FOO-USD"] = {"shares": 3, "asset_type": "crypto"}
    context.holdings["ETH-USD"] = {"shares": 1, "asset_type": "crypto", "currency": "EUR"}
    with pytest.raises(APIError) as caught:
        account_compare.require_complete(context, prices, NOW)
    gaps = {g["ticker"]: g for g in caught.value.details["gaps"]}
    assert gaps["FOO-USD"]["reason"] == "unsupported_asset"
    assert gaps["FOO-USD"]["fix"].startswith("This coin isn't supported yet. Supported: BTC, ETH")
    # A listed coin recorded in another currency is not "unsupported".
    assert "isn't supported yet" not in gaps["ETH-USD"]["fix"]
    del context.holdings["ETH-USD"]
    change = CompareChange(expected_portfolio_id=BOOK, ticker="AAA", amount=10, proceeds="cash")
    with pytest.raises(APIError, match="This coin isn't supported yet"):
        copilot_compare.validate_holdings(context, change)


def test_a_listed_coin_can_be_added_by_a_plan(coin_book):
    context, _, _ = coin_book
    plan = UserPlan(changes=[HoldingChange(ticker="ETH-USD", amount_usd=300.0)], funding="cash")
    assert account_compare.check_request(context, [plan]) == ["ETH-USD"]


@pytest.mark.parametrize(
    "module",
    [
        "libs.mindmarket_core.crypto_assets",
        "libs.mindmarket_core.market_calendar",
        # Decides which holdings are options and coins.
        "backend.app.services._common",
    ],
)
def test_a_signed_replay_detects_a_change_to_the_coin_rules(monkeypatch, tmp_path, module):
    comparison_replay.implementation_fingerprint.cache_clear()
    before = comparison_replay.implementation_fingerprint()
    other = tmp_path / "changed.py"
    other.write_text("# a changed rule\n")
    real = comparison_replay.import_module
    monkeypatch.setattr(
        comparison_replay,
        "import_module",
        lambda name: SimpleNamespace(__file__=str(other)) if name == module else real(name),
    )
    comparison_replay.implementation_fingerprint.cache_clear()
    try:
        assert comparison_replay.implementation_fingerprint() != before
    finally:
        comparison_replay.implementation_fingerprint.cache_clear()
