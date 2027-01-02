"""Schemas for ``POST /api/v1/risk/explain``.

The explain endpoint turns ALREADY-COMPUTED portfolio numbers into a
structured, plain-English diagnosis. The client passes back the metrics it
already fetched from the score / report endpoints (so there is no recompute).

Every word and number is rendered in Python (``services.risk_explain``). A model
runs only when the request sets ``use_ai``, and then it only picks from ids the
server issued; on any failure the output is the plain template.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from .confidence import DataConfidence
from .risk_alerts import AlertConcentration

Severity = Literal["low", "moderate", "elevated", "high"]


# ── input (client-supplied, already-computed numbers) ──────────────────


class ExplainDimension(BaseModel):
    name: str = ""
    score: Optional[float] = None
    status: str = ""


class ExplainMetrics(BaseModel):
    """Fractions of net equity. Signs depend on ``RiskExplainInput.source``:

    * ``max_drawdown``: either sign means the same fall (score 0.45, risk -0.45)
    * ``var_95_daily`` / ``cvar_95_daily``: ``score`` sends a loss size (0.05),
      ``risk`` sends a signed return (-0.05)
    """

    model_config = ConfigDict(extra="ignore")

    annual_return: Optional[float] = None
    annual_volatility: Optional[float] = None
    sharpe_ratio: Optional[float] = None
    max_drawdown: Optional[float] = None
    var_95_daily: Optional[float] = None
    cvar_95_daily: Optional[float] = None
    # Horizon of the two figures above. Anything but 1 is not a daily loss and
    # is ignored (the report's own ``var_95`` is a 21-day number).
    var_horizon_days: int = 1
    beta_to_benchmark: Optional[float] = None
    total_value: Optional[float] = None
    cash_weight: Optional[float] = None
    leverage: Optional[float] = None  # gross assets over own money; 1 = no loan


class ExplainContributor(BaseModel):
    ticker: str
    pct: float  # signed share of total portfolio VaR; negative lowers the risk


class ExplainLiquidity(BaseModel):
    ticker: str
    days_to_liquidate: Optional[float] = None


class ExplainSnapshotDelta(BaseModel):
    as_of: Optional[str] = None
    prev_overall_score: Optional[int] = None
    prev_annual_volatility: Optional[float] = None
    prev_sharpe_ratio: Optional[float] = None


class RiskExplainInput(BaseModel):
    """Compact deterministic summary the page already has. Every field is
    optional so the one endpoint serves both the Health Score page (score
    side) and the Risk Report page (report side)."""

    model_config = ConfigDict(extra="ignore")

    source: Literal["score", "risk"] = "score"
    overall_score: Optional[int] = Field(default=None, ge=0, le=1000)
    dimensions: dict[str, ExplainDimension] = Field(default_factory=dict)
    metrics: ExplainMetrics = Field(default_factory=ExplainMetrics)

    # The same block the alerts on the page are built from.
    concentration: Optional[AlertConcentration] = None

    # Risk-report-only context (left empty on the score page).
    top_component_var: list[ExplainContributor] = Field(default_factory=list)
    factor_betas: dict[str, float] = Field(default_factory=dict)
    stress_loss: Optional[float] = None  # signed return: negative is a loss
    stress_market_shock: Optional[float] = None
    liquidity_outliers: list[ExplainLiquidity] = Field(default_factory=list)

    snapshot_delta: Optional[ExplainSnapshotDelta] = None

    # The confidence block from the score / report response. It can only lower
    # the result; a request without it is treated as unknown.
    data_confidence: Optional[DataConfidence] = None

    # The report's ``approximations.low_readings_withheld``: part of the account is
    # not measured, so the result may not be "low".
    low_readings_withheld: bool = False

    # Set only by an explicit user action. Absent or false: no model runs.
    use_ai: bool = False
    # Which portfolio the numbers belong to; part of the cache key.
    portfolio_id: Optional[str] = Field(default=None, max_length=64)


# ── output (structured diagnosis) ──────────────────────────────────────


class SuggestedAction(BaseModel):
    reason: str
    evidence: str  # the metric(s) that justify the action — numbers from input
    next_step: str
    disclaimer: str = "Educational, not financial advice."


class RiskExplainOutput(BaseModel):
    severity: Severity
    headline: str
    summary_bullets: list[str] = Field(default_factory=list)
    primary_driver: str
    watch_items: list[str] = Field(default_factory=list)
    suggested_actions: list[SuggestedAction] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)
    # True when a model chose the order and phrasing. The text is always ours.
    ai_generated: bool = False
    # high | medium | low | unknown.
    confidence_label: Optional[str] = None
    # False: the data is too thin (or of unknown quality) to rank the risks, so
    # ``severity`` is not a rating to show.
    directional_allowed: bool = True
    data_gaps: list[str] = Field(default_factory=list)
    price_date: Optional[str] = None  # ISO date of the newest price used
