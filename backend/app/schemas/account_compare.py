"""Keep the account as it is, or try a change: both sides from ONE capture.

Units follow ``account_overview``. Historical metrics are positive loss
magnitudes with the horizon in the name, and say what they divide by.
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    StrictBool,
    model_validator,
)

from .copilot_compare import ComparisonReceipt

Funding = Literal["cash", "margin", "external"]


class HoldingChange(BaseModel):
    """Positive buys, negative sells. Dollars at the captured close."""

    model_config = ConfigDict(extra="forbid")
    ticker: str = Field(pattern=r"^[A-Z][A-Z0-9.\-]{0,11}$")
    amount_usd: FiniteFloat = Field(ge=-100_000_000, le=100_000_000, strict=True)

    @model_validator(mode="after")
    def nonzero(self) -> "HoldingChange":
        if self.amount_usd == 0:
            raise ValueError("A change must be a nonzero amount")
        return self


class UserPlan(BaseModel):
    """One option the USER typed. ``funding`` says where the difference goes or
    comes from:
      cash      sells add to cash, buys spend it (cannot go below zero);
      margin    sells repay the loan (not past zero), buys add to it;
      external  money enters or leaves the account, so the sides hold different
                amounts and no improvement is claimed."""

    model_config = ConfigDict(extra="forbid")
    changes: list[HoldingChange] = Field(default_factory=list, max_length=100)
    funding: Funding = "cash"

    @model_validator(mode="after")
    def unique(self) -> "UserPlan":
        names = [c.ticker for c in self.changes]
        if len(names) != len(set(names)):
            raise ValueError("List each ticker once")
        return self


class AccountCompareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_portfolio_id: UUID
    plans: list[UserPlan] = Field(min_length=1, max_length=2)
    shock_pct: FiniteFloat = Field(default=-0.10, ge=-0.95, le=1.0, strict=True)
    # The user's own number for this scenario. Never suggested or inferred.
    loss_limit_usd: FiniteFloat | None = Field(default=None, gt=0, strict=True)
    # Only for the plan side; the baseline always uses the account's own.
    risk_preference: int | None = Field(default=None, ge=1, le=5, strict=True)


class ComparePosition(BaseModel):
    ticker: str
    market_value: FiniteFloat
    scenario_pnl_usd: FiniteFloat


class HistoricalRisk(BaseModel):
    """Over the shared window in ``CompareSnapshot``. Loss magnitudes, on net equity."""

    annual_volatility: FiniteFloat
    var_95_1d_pct: FiniteFloat
    var_95_1d_usd: FiniteFloat
    cvar_95_1d_pct: FiniteFloat
    cvar_95_1d_usd: FiniteFloat
    health_score: int


class CompareSide(BaseModel):
    net_equity: FiniteFloat
    gross_assets: FiniteFloat
    cash: FiniteFloat
    margin_loan: FiniteFloat
    leverage: FiniteFloat
    # Largest stock or fund divided by all stocks and funds (cash excluded).
    largest_position: str | None
    largest_position_weight: FiniteFloat | None
    positions: list[ComparePosition]
    scenario_pnl_usd: FiniteFloat
    scenario_pct_of_net_equity: FiniteFloat
    net_equity_after_scenario: FiniteFloat
    # The same-sized move the other way: what the change gives up (or adds).
    opposite_pnl_usd: FiniteFloat
    # limit - loss. Negative: over the user's limit. None: no limit was set.
    limit_remaining_usd: FiniteFloat | None = None
    historical: HistoricalRisk | None = None


CompareKind = Literal["no_change", "same_account", "hypothetical_mix", "preference_only"]


class PlanResult(BaseModel):
    result_id: UUID
    plan: UserPlan
    kind: CompareKind
    # False: show both sides, but no differences, verdict colours or saving.
    comparable: bool
    not_comparable_reason: str | None = None
    side: CompareSide
    receipt: ComparisonReceipt | None = None


class CompareSnapshot(BaseModel):
    captured_at: AwareDatetime
    input_digest: str
    methodology_version: str
    price_as_of: str
    history_start: str
    observations: int
    # Tickers listed after the others. The rest of the account stands in on the days
    # before the ones in ``stood_in_for``; every side starts after the others' listing.
    window_limited_by: list[str] = Field(default_factory=list)
    stood_in_for: list[str] = Field(default_factory=list)
    price_basis: Literal["split_adjusted_price", "adjusted_close", "mixed"]
    sources: dict[str, str]
    risk_preference: int
    plan_risk_preference: int
    # Account rates are not known here, so interest differences are not shown.
    borrowing_rate_known: bool = False


class AccountComparison(BaseModel):
    model_config = ConfigDict(extra="forbid")
    portfolio_id: UUID
    snapshot: CompareSnapshot
    shock_pct: FiniteFloat
    loss_limit_usd: FiniteFloat | None
    baseline: CompareSide
    plans: list[PlanResult]
    limitations: list[str]
    save_available: bool = False


class SaveAccountPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_portfolio_id: UUID
    receipt: ComparisonReceipt
    confirmed: StrictBool
    title: str | None = Field(default=None, max_length=120)
    watch_metric: Literal["scenario_loss", "largest_position", "leverage", "volatility"] = (
        "scenario_loss"
    )
    review_at: AwareDatetime | None = None


class SavedAccountPlan(BaseModel):
    """The evidence as signed when it was saved."""

    plan_id: UUID
    portfolio_id: UUID
    title: str
    confirmed_at: AwareDatetime
    review_at: AwareDatetime | None = None
    watch_metric: str
    snapshot: CompareSnapshot
    shock_pct: FiniteFloat
    loss_limit_usd: FiniteFloat | None
    baseline: CompareSide
    plan: PlanResult


class ReviewChange(BaseModel):
    """Baseline-then to account-now, split without inventing precision."""

    price_effect_usd: FiniteFloat | None = None
    holdings_effect_usd: FiniteFloat | None = None
    cash_and_loan_effect_usd: FiniteFloat | None = None
    unexplained_usd: FiniteFloat | None = None


class AccountPlanReview(BaseModel):
    saved: SavedAccountPlan
    reviewed_at: AwareDatetime
    status: Literal["comparable", "version_changed", "account_incomplete"]
    status_detail: str | None = None
    # Same definitions as the saved side, recomputed on the account today.
    now: CompareSide | None = None
    now_price_as_of: str | None = None
    net_equity_change: ReviewChange | None = None
    # Holdings changes do not prove the plan was carried out; nothing here says so.
    execution_evidence: Literal["none", "ledger_matches_direction"] = "none"
    stale_assumptions: list[str] = Field(default_factory=list)
    material_change: bool | None = None
