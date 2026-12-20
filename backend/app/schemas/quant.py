"""Request / response schemas for the Quant Lab backtesting endpoint
(``POST /api/v1/quant/backtest``).

The endpoint backtests the caller's ACTIVE portfolio using the existing
``backtest_engine`` (static-weight / equal-weight / momentum). We don't
duplicate any math here — these models only describe the wire contract.

The heavy ``BacktestResult`` dataclass (pandas Series fields, covariance
matrices, etc.) is projected down to JSON-safe scalars + ``{date, value}``
point lists by ``services.quant_backtest``; the frontend never sees the
dataclass.
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

Strategy = Literal["static", "equal_weight", "momentum"]
RebalanceFreq = Literal["D", "W", "M", "Q"]


class BacktestRequest(BaseModel):
    """Inbound body. The active portfolio supplies the tickers; the body
    only chooses the strategy + window + tuning knobs.

    ``lookback`` / ``top_n`` are momentum-only and ignored by the other
    two strategies (kept on the shared body so the frontend posts one
    shape regardless of strategy)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    strategy: Strategy = "static"
    # 1..10y lookback window; end = today, start = today − years.
    years: int = Field(default=3, ge=1, le=10)
    rebalance_freq: RebalanceFreq = "M"
    benchmark: str = Field(default="SPY", min_length=1, max_length=20)
    # Momentum-only knobs. Sensible bounds: lookback in trading days,
    # top_n is how many names to hold each rebalance.
    lookback: int = Field(default=252, ge=20, le=756)
    top_n: int = Field(default=5, ge=1, le=50)


class BacktestStats(BaseModel):
    """Scalar performance metrics. Every field is nullable: a non-finite
    engine output (NaN/Inf) is serialised as ``null`` rather than crashing
    the JSON renderer."""

    total_return: Optional[float] = None
    annual_return: Optional[float] = None
    annual_volatility: Optional[float] = None
    sharpe_ratio: Optional[float] = None
    sortino_ratio: Optional[float] = None
    calmar_ratio: Optional[float] = None
    max_drawdown: Optional[float] = None
    win_rate: Optional[float] = None
    alpha: Optional[float] = None
    beta: Optional[float] = None


class CurvePoint(BaseModel):
    """One point on a time series (equity curve / drawdown). ``date`` is an
    ISO ``YYYY-MM-DD`` string; ``value`` is a finite float."""

    date: str
    value: float


class BacktestResponse(BaseModel):
    """The success payload placed inside the ``data`` envelope key."""

    strategy: Strategy
    # The days replayed: those on which every holding and the benchmark have a
    # price. Can be shorter than the period asked for.
    start_date: str
    end_date: str
    benchmark: str
    stats: BacktestStats
    equity_curve: List[CurvePoint] = Field(default_factory=list)
    drawdown_series: List[CurvePoint] = Field(default_factory=list)
    benchmark_total_return: Optional[float] = None
    # Holdings whose prices begin last, when that is what moved the start.
    start_limited_by: List[str] = Field(default_factory=list)
    # Plain sentences about the period and the holdings left out, to show as is.
    notes: List[str] = Field(default_factory=list)


# ── /api/v1/quant/attribution ──────────────────────────────────────


class SectorEffectRow(BaseModel):
    sector: str
    weight_diff: Optional[float] = None
    allocation_effect: Optional[float] = None
    selection_effect: Optional[float] = None
    total_effect: Optional[float] = None


class BrinsonOut(BaseModel):
    total_active_return: Optional[float] = None
    allocation_effect: Optional[float] = None
    selection_effect: Optional[float] = None
    interaction_effect: Optional[float] = None
    sector_detail: List[SectorEffectRow] = Field(default_factory=list)


class FactorOut(BaseModel):
    alpha: Optional[float] = None
    r_squared: Optional[float] = None
    residual_return: Optional[float] = None
    factor_betas: dict[str, Optional[float]] = Field(default_factory=dict)
    factor_contributions: dict[str, Optional[float]] = Field(default_factory=dict)


class AttributionResponse(BaseModel):
    """The success payload for ``POST /api/v1/quant/attribution``."""

    tracking_error: Optional[float] = None
    information_ratio: Optional[float] = None
    hit_ratio: Optional[float] = None
    active_return_annual: Optional[float] = None
    brinson: Optional[BrinsonOut] = None
    factor: Optional[FactorOut] = None
    # The days measured: those on which every holding and the benchmark have a
    # price, and how many one-day returns they give.
    start_date: Optional[str] = None
    as_of: Optional[str] = None
    observations: Optional[int] = None
    # Holdings whose prices begin last, when that is what moved the start.
    start_limited_by: List[str] = Field(default_factory=list)
    # Plain sentences about the period and the holdings left out, to show as is.
    notes: List[str] = Field(default_factory=list)
