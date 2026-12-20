"""Deterministic portfolio scans: fund fees, unrealized losses, risk levers and
reference bands. Every figure is computed here, and nothing in this module
calls a model.
"""

from __future__ import annotations

from typing import Iterable

from libs.mindmarket_core.portfolio_scoring import AssetPosition, PortfolioScore


def _money(value: float) -> str:
    return f"${value:,.0f}"


def _pct(value: float) -> str:
    return f"{value:.1%}"


def scan_hidden_fees(positions: Iterable[AssetPosition]) -> list[dict]:
    fee_rows = []
    for p in positions:
        if not p.enabled or p.market_value <= 0 or p.expense_ratio <= 0:
            continue
        annual_fee = float(p.market_value * p.expense_ratio)
        if annual_fee >= 10 or p.expense_ratio >= 0.0020:
            fee_rows.append(
                {
                    "ticker": p.ticker,
                    "expense_ratio": p.expense_ratio,
                    "annual_fee_usd": annual_fee,
                    "severity": "review" if p.expense_ratio < 0.004 else "high",
                    "note": f"Estimated annual fund fee: {_money(annual_fee)}.",
                }
            )
    return sorted(fee_rows, key=lambda row: row["annual_fee_usd"], reverse=True)


def scan_unrealized_losses(
    positions: Iterable[AssetPosition],
    *,
    min_loss_pct: float = 0.05,
    min_loss_usd: float = 500.0,
) -> list[dict]:
    """Positions carrying material unrealized losses — factual P&L the user
    already sees on the holdings page, surfaced here as a TAX-AWARENESS
    dimension. Deliberately carries no swap/replacement suggestion: whether
    to realize a loss is an individual tax decision (wash-sale, lot
    selection) this platform does not make."""
    rows = []
    for p in positions:
        if not p.enabled or p.market_value <= 0 or p.asset_type == "cash":
            continue
        # Unknown cost basis → the loss can't be sized → not reportable.
        if p.unrealized_pnl is None or p.unrealized_pnl_pct is None:
            continue
        if p.unrealized_pnl <= -min_loss_usd and p.unrealized_pnl_pct <= -min_loss_pct:
            rows.append(
                {
                    "ticker": p.ticker,
                    "loss_usd": float(abs(p.unrealized_pnl)),
                    "loss_pct": float(abs(p.unrealized_pnl_pct)),
                    "note": (
                        f"{p.ticker} has an unrealized loss of {_money(abs(p.unrealized_pnl))} "
                        f"({_pct(abs(p.unrealized_pnl_pct))}). Whether to realize it is a tax "
                        "decision — wash-sale and lot-selection rules apply."
                    ),
                }
            )
    return sorted(rows, key=lambda row: row["loss_usd"], reverse=True)


def generate_risk_levers(score: PortfolioScore, positions: Iterable[AssetPosition]) -> list[dict]:
    """Deterministic, NON-TRANSACTIONAL risk-management levers.

    COMPLIANCE BOUNDARY: each lever names a risk dimension, quantifies where
    the book stands against a neutral reference band, and says how to
    EVALUATE it on the platform (What-if lab, Scenarios, Risk Report). A
    lever NEVER instructs the user to buy or sell a specific security, never
    names a replacement security, and never gives a dollar amount to trade —
    this is risk analytics, not investment advice."""
    active = [p for p in positions if p.enabled and p.market_value > 0]
    total_value = sum(p.market_value for p in active)
    if total_value <= 0:
        return []

    m = score.metrics
    levers: list[dict] = []

    def _lever(
        lever: str, dimension: str, headline: str, current: str, reference: str, evaluate: str
    ) -> None:
        levers.append(
            {
                "lever": lever,
                "risk_dimension": dimension,
                "headline": headline,
                "current": current,
                "reference": reference,
                "evaluate": evaluate,
            }
        )

    invested = [p for p in active if p.asset_type != "cash"]
    invested_total = sum(p.market_value for p in invested)
    if invested and invested_total > 0:
        top_weight = max(p.market_value for p in invested) / invested_total
        if top_weight > 0.25:
            _lever(
                "reduce_single_name_concentration",
                "concentration",
                "Reduce single-name concentration",
                f"the largest holding is {_pct(top_weight)} of invested value",
                "diversified reference band: no single position above ~10-25%",
                "compare downside in the What-if lab with the largest position scaled down",
            )

    leverage = float(getattr(m, "leverage", 1.0) or 1.0)
    if leverage > 1.05:
        _lever(
            "review_leverage",
            "leverage",
            "Review margin leverage",
            f"gross exposure is {leverage:.2f}× net equity",
            "an unlevered book is 1.00×; leverage scales drawdowns and VaR proportionally",
            "check the margin section of the Risk Report and stress a -20% move in Scenarios",
        )

    risk_target_vol = float(score.risk_target["annual_volatility"])
    if m.annual_volatility > risk_target_vol * 1.15 or m.max_drawdown > 0.25:
        _lever(
            "compare_lower_beta_downside",
            "market_risk",
            "Compare downside under a lower-beta allocation",
            (
                f"annual volatility is {_pct(m.annual_volatility)} vs your selected "
                f"target of {_pct(risk_target_vol)}"
            ),
            "your own risk preference sets the band; beta near 1.0 moves one-for-one with the index",
            "run a lower-beta allocation in the What-if lab and compare VaR and max drawdown",
        )

    cash_weight = float(getattr(m, "cash_weight", 0.0) or 0.0)
    if cash_weight < 0.02:
        _lever(
            "increase_liquidity_buffer",
            "liquidity",
            "Review the liquidity buffer",
            f"cash is {_pct(cash_weight)} of the book",
            "a 2-5% cash buffer is a common reference for absorbing drawdowns without forced selling",
            "review upcoming cash needs against the liquidity section of the Risk Report",
        )
    elif cash_weight > 0.20:
        _lever(
            "review_cash_allocation",
            "allocation",
            "Review the cash allocation",
            f"cash is {_pct(cash_weight)} of the book",
            "cash dampens both drawdown and expected return; the right level is a plan decision",
            "compare score and downside with a different cash weight in the What-if lab",
        )

    losses = scan_unrealized_losses(active)
    if losses:
        _lever(
            "review_unrealized_losses",
            "tax",
            "Review unrealized losses with a tax professional",
            (
                f"{len(losses)} position(s) carry unrealized losses beyond "
                f"{_pct(0.05)} / {_money(500)}; the largest is {_pct(losses[0]['loss_pct'])} "
                "of that position"
            ),
            "realizing a loss is a tax decision — wash-sale and lot-selection rules apply",
            "this platform does not recommend trades; discuss any harvesting with a tax professional",
        )

    return levers


def detect_reply_language(text: str) -> str | None:
    """Detect a clearly non-English message, so the answer can be written in
    the language of the question.

    Currently detects Chinese: ≥2 CJK ideographs that make up ≥20% of the
    non-space characters (so "buy NVDA?" with one stray character doesn't
    flip the answer). Returns the language name, or None."""
    if not text:
        return None
    cjk = sum(1 for ch in text if "一" <= ch <= "鿿")
    dense = len([c for c in text if not c.isspace()])
    if cjk >= 2 and dense > 0 and cjk / dense >= 0.2:
        return "Simplified Chinese (简体中文)"
    return None


# ── risk reference comparison ─────────────────────────────────────────
# Static, neutral risk-management reference bands (long-run rules of thumb,
# not any firm's practice). These are CONSTANTS in code, and every "yours"
# value comes from the deterministic score engine. They quantify risk
# dimensions; they are not targets to trade toward and carry no buy/sell
# implication.


def _assess(value: float, good_below: float | None = None, good_above: float | None = None) -> str:
    if good_below is not None:
        return "within the reference band" if value <= good_below else "above it"
    if good_above is not None:
        return "meets the reference bar" if value >= good_above else "below it"
    return ""


def build_risk_reference_comparison(
    score: PortfolioScore, positions: Iterable[AssetPosition]
) -> list[dict]:
    """Deterministic rows comparing the investor's metrics to neutral
    risk-management reference bands. Skips metrics that are missing/NaN
    rather than guessing."""
    import math

    m = score.metrics
    rows: list[dict] = []

    def _row(metric: str, yours, reference: str, assessment: str) -> None:
        rows.append(
            {
                "metric": metric,
                "yours": yours,
                "reference_band": reference,
                "assessment": assessment,
            }
        )

    if math.isfinite(m.sharpe_ratio):
        _row(
            "Sharpe ratio",
            round(m.sharpe_ratio, 2),
            "≥ 1.0 is strong; broad equity indexes have run roughly 0.4-0.6 long-run",
            _assess(m.sharpe_ratio, good_above=1.0),
        )
    if math.isfinite(m.annual_volatility):
        _row(
            "Annual volatility",
            round(m.annual_volatility, 4),
            "6-12% annualized is a common moderate-risk reference band",
            _assess(m.annual_volatility, good_below=0.12),
        )
    if math.isfinite(m.max_drawdown):
        _row(
            "Max drawdown",
            round(m.max_drawdown, 4),
            "a 20% drawdown is a common trigger for a de-risking review",
            _assess(m.max_drawdown, good_below=0.20),
        )
    if math.isfinite(m.var_95_daily):
        _row(
            "Daily VaR (95%)",
            round(m.var_95_daily, 4),
            "1-2% of portfolio value per day is a common daily risk-budget reference",
            _assess(m.var_95_daily, good_below=0.02),
        )
    if math.isfinite(m.beta_to_benchmark):
        _row(
            "Beta to market",
            round(m.beta_to_benchmark, 2),
            "|β| < 0.3 reads as market-neutral; a broad index fund is 1.0",
            "market-neutral profile" if abs(m.beta_to_benchmark) < 0.3 else "directional book",
        )

    active = [p for p in positions if p.asset_type != "cash" and p.market_value > 0]
    total = sum(p.market_value for p in active)
    if active and total > 0:
        top = max(active, key=lambda p: p.market_value)
        top_w = top.market_value / total
        _row(
            f"Largest position ({top.ticker})",
            round(top_w, 4),
            "common diversification references keep single names near 5-10%",
            _assess(top_w, good_below=0.10),
        )
    return rows


class StrategyOptimizerAgent:
    """The fee, loss and lever scans for one portfolio."""

    def prepare(self, score: PortfolioScore, positions: Iterable[AssetPosition]) -> dict:
        positions = list(positions)
        return {
            "tool_results": {
                "hidden_fees": scan_hidden_fees(positions),
                "unrealized_losses": scan_unrealized_losses(positions),
            },
            "risk_levers": generate_risk_levers(score, positions),
        }
