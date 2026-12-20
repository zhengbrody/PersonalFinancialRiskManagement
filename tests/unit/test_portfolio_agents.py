from __future__ import annotations

import json
import re

import numpy as np
import pandas as pd

from libs.ai_agents.portfolio_agents import (
    generate_risk_levers,
    scan_hidden_fees,
    scan_unrealized_losses,
)
from libs.mindmarket_core.portfolio_scoring import demo_asset_positions, score_portfolio


def _returns(periods: int = 252) -> pd.DataFrame:
    rng = np.random.default_rng(11)
    index = pd.bdate_range("2024-01-01", periods=periods)
    spy = rng.normal(0.0002, 0.011, periods)
    return pd.DataFrame(
        {
            "SPY": spy,
            "QQQ": spy * 1.4 + rng.normal(0.0, 0.010, periods),
            "VXUS": spy * 0.9 + rng.normal(0.0, 0.009, periods),
            "BND": rng.normal(0.0001, 0.003, periods),
        },
        index=index,
    )


def test_optimizer_tools_detect_fees_and_tax_loss_candidates():
    positions = demo_asset_positions(100_000)

    fees = scan_hidden_fees(positions)
    losses = scan_unrealized_losses(positions)

    assert any(row["ticker"] == "QQQ" for row in fees)
    assert {row["ticker"] for row in losses} >= {"QQQ", "VXUS"}


def test_generate_risk_levers_returns_non_transactional_levers():
    positions = demo_asset_positions(100_000)
    returns = _returns()
    score = score_portfolio(
        positions,
        returns,
        benchmark_returns=returns["SPY"],
        risk_preference=1,
    )

    levers = generate_risk_levers(score, positions)

    assert levers
    for lever in levers:
        assert {"lever", "risk_dimension", "headline", "current", "reference", "evaluate"} <= set(
            lever
        )
    _assert_no_trade_instructions(json.dumps(levers))


# ── reply-language detection ─────────────────────────────────────────


def test_detect_reply_language_chinese():
    from libs.ai_agents.portfolio_agents import detect_reply_language

    assert detect_reply_language("我的组合风险高吗？") == "Simplified Chinese (简体中文)"
    assert detect_reply_language("NVDA 怎么样") == "Simplified Chinese (简体中文)"
    # English / near-English stays None.
    assert detect_reply_language("How risky is my portfolio?") is None
    assert detect_reply_language("buy NVDA 吗") is None  # 1 CJK char = noise
    assert detect_reply_language("") is None


# ── risk reference comparison ─────────────────────────────────────────


def test_risk_reference_rows_are_deterministic():
    from libs.ai_agents.portfolio_agents import build_risk_reference_comparison

    positions = demo_asset_positions(100_000)
    returns = _returns()
    score = score_portfolio(
        positions,
        returns,
        benchmark_returns=returns["SPY"],
        risk_preference=3,
    )

    rows = build_risk_reference_comparison(score, positions)
    by_metric = {r["metric"]: r for r in rows}

    sharpe_row = by_metric["Sharpe ratio"]
    assert sharpe_row["yours"] == round(score.metrics.sharpe_ratio, 2)
    expected = "meets the reference bar" if score.metrics.sharpe_ratio >= 1.0 else "below it"
    assert sharpe_row["assessment"] == expected

    # Largest-position row: weight over the non-cash book.
    active = [p for p in positions if p.asset_type != "cash" and p.market_value > 0]
    total = sum(p.market_value for p in active)
    top = max(active, key=lambda p: p.market_value)
    top_row = next(r for r in rows if r["metric"].startswith("Largest position"))
    assert top.ticker in top_row["metric"]
    assert top_row["yours"] == round(top.market_value / total, 4)

    # Every row has the four keys and a non-empty reference string.
    for r in rows:
        assert set(r) == {"metric", "yours", "reference_band", "assessment"}
        assert r["reference_band"]


# ── advice-boundary compliance (action-plan scenarios) ────────────────
# Acceptance: the optimizer's user-visible output and tool_results must never
# contain a BUY/SELL instruction, a tax-loss swap, a replacement security, or
# a (trade-verb + ticker) pairing — only non-transactional risk levers.


def _assert_no_trade_instructions(payload: str) -> None:
    assert not re.search(r"\b(BUY|SELL)\b", payload), payload
    assert "TAX_LOSS_SWAP" not in payload, payload
    assert '"replacement"' not in payload, payload
    # trade verb followed by a ticker-like token ("buy NVDA", "Sell QQQ")
    assert not re.search(r"(?i)\b(buy|sell|swap into|rotate into)\s+[A-Z]{2,5}\b", payload), payload


def _demo_score(positions, *, risk_preference=3, leverage=1.0):
    returns = _returns()
    return score_portfolio(
        positions,
        returns,
        benchmark_returns=returns["SPY"],
        risk_preference=risk_preference,
        leverage=leverage,
    )


def _security(ticker, mv, cost=None):
    from libs.mindmarket_core.portfolio_scoring import AssetPosition

    return AssetPosition(
        ticker=ticker,
        name=ticker,
        asset_type="public_security",
        market_value=mv,
        cost_basis=cost,
    )


def test_levers_high_concentration_book():
    positions = [
        _security("QQQ", 60_000, 55_000),
        _security("SPY", 25_000, 24_000),
        _security("BND", 15_000, 15_000),
    ]
    score = _demo_score(positions)
    levers = generate_risk_levers(score, positions)
    assert "reduce_single_name_concentration" in {lv["lever"] for lv in levers}
    _assert_no_trade_instructions(json.dumps(levers))


def test_levers_margin_book():
    positions = demo_asset_positions(100_000)
    score = _demo_score(positions, leverage=1.4)
    levers = generate_risk_levers(score, positions)
    assert "review_leverage" in {lv["lever"] for lv in levers}
    _assert_no_trade_instructions(json.dumps(levers))


def test_levers_cash_heavy_book():
    from libs.mindmarket_core.portfolio_scoring import AssetPosition

    positions = [
        _security("SPY", 40_000, 38_000),
        _security("BND", 25_000, 25_000),
        AssetPosition(
            ticker="CASH",
            name="Cash",
            asset_type="cash",
            market_value=35_000,
            cost_basis=35_000,
        ),
    ]
    score = _demo_score(positions)
    levers = generate_risk_levers(score, positions)
    assert "review_cash_allocation" in {lv["lever"] for lv in levers}
    _assert_no_trade_instructions(json.dumps(levers))


def test_levers_unrealized_loss_book_never_names_a_swap():
    positions = [
        _security("SPY", 50_000, 48_000),
        _security("QQQ", 10_000, 16_000),  # -37.5% / -$6,000 unrealized loss
        _security("BND", 40_000, 40_000),
    ]
    score = _demo_score(positions)
    levers = generate_risk_levers(score, positions)
    tax = next(lv for lv in levers if lv["lever"] == "review_unrealized_losses")
    # The lever quantifies the dimension but names no security to trade.
    assert "QQQ" not in json.dumps(tax)
    assert "tax professional" in tax["evaluate"]
    _assert_no_trade_instructions(json.dumps(levers))


def test_optimizer_prepare_end_to_end_is_trade_instruction_free():
    """Everything the optimizer returns for a book that trips concentration,
    leverage, cash, AND unrealized-loss levers at once — nothing user-visible
    may contain a trade instruction."""
    from libs.mindmarket_core.portfolio_scoring import AssetPosition

    positions = [
        _security("QQQ", 55_000, 65_000),  # concentrated AND at a loss
        _security("SPY", 12_000, 11_000),
        AssetPosition(
            ticker="CASH",
            name="Cash",
            asset_type="cash",
            market_value=25_000,
            cost_basis=25_000,
        ),
    ]
    score = _demo_score(positions, risk_preference=1, leverage=1.5)
    from libs.ai_agents.portfolio_agents import StrategyOptimizerAgent

    plan = StrategyOptimizerAgent().prepare(score, positions)
    lever_ids = {lv["lever"] for lv in plan["risk_levers"]}
    assert {"reduce_single_name_concentration", "review_leverage"} <= lever_ids
    assert [row["ticker"] for row in plan["tool_results"]["unrealized_losses"]] == ["QQQ"]
    _assert_no_trade_instructions(json.dumps(plan))
