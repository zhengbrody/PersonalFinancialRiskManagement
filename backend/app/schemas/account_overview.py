"""What the account is worth and what one plain price move would do to it.

Conventions shared with ``account_compare``:
  * money is USD and signed: a gain is positive, a loss is negative;
  * percentages are fractions (-0.08 is an 8% loss) and say what they divide by;
  * ``None`` means unknown. It is never replaced by zero, and any total that
    would silently skip an unknown part is ``None`` too.
"""

from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, FiniteFloat

GapReason = Literal[
    "no_price", "stale_price", "option_unpriced", "invalid_quantity", "unsupported_asset"
]


class ValuationGap(BaseModel):
    """One holding the totals cannot include, and what the user can do about it."""

    ticker: str
    reason: GapReason
    last_price_date: str | None = None
    fix: str


class AccountValuation(BaseModel):
    """``complete``: every holding is valued. ``partial``: some are not, so every
    whole-account figure is ``None`` and only ``known_value`` is shown."""

    status: Literal["complete", "partial", "unavailable"]
    net_equity: FiniteFloat | None = None
    gross_assets: FiniteFloat | None = None
    # Valued holdings plus recorded cash, before the loan. Never "net equity".
    known_value: FiniteFloat
    cash: FiniteFloat
    margin_loan: FiniteFloat
    option_value: FiniteFloat | None = None
    # The oldest price date among the valued holdings: the figure is only as
    # recent as its oldest input.
    as_of: str | None = None
    price_basis: Literal["close", "intraday"] = "close"
    quote_time: AwareDatetime | None = None
    holdings_count: int
    valued_count: int
    gaps: list[ValuationGap] = Field(default_factory=list)


class HoldingsPriceChange(BaseModel):
    """Price move of the holdings as they are NOW since the previous completed
    close. Not account profit: trades, deposits and fees are not in it."""

    amount_usd: FiniteFloat | None = None
    # Divides by the same holdings' value at ``from_date``.
    pct: FiniteFloat | None = None
    from_date: str | None = None
    to_date: str | None = None
    covered_count: int = 0
    total_count: int = 0
    excluded: list[str] = Field(default_factory=list)
    unavailable_reason: Literal["no_prior_close", "dates_differ", "incomplete"] | None = None


class OverviewPosition(BaseModel):
    ticker: str
    kind: Literal["equity", "option"]
    # A coin is held and priced under its dollar pair (``ticker`` "BTC-USD");
    # ``display_symbol`` "BTC" and ``display_name`` "Bitcoin" are for showing it.
    # Both are None for a security and for a coin that is not supported.
    asset_class: Literal["security", "crypto"] = "security"
    display_name: str | None = None
    display_symbol: str | None = None
    quantity: FiniteFloat | None = None
    price: FiniteFloat | None = None
    price_as_of: str | None = None
    source: str | None = None
    market_value: FiniteFloat | None = None
    # Share of gross assets; None unless the valuation is complete.
    weight: FiniteFloat | None = None
    price_change_usd: FiniteFloat | None = None
    price_change_pct: FiniteFloat | None = None
    scenario_pnl_usd: FiniteFloat | None = None
    gap: GapReason | None = None


class ScenarioContribution(BaseModel):
    ticker: str
    pnl_usd: FiniteFloat


class ParallelShock(BaseModel):
    """Every stock, fund and coin moves by ``shock_pct`` at once. NOT a
    market-index move: no beta is involved. Cash and the loan do not move."""

    shock_pct: FiniteFloat
    covers_whole_account: bool
    pnl_usd: FiniteFloat
    # None unless the whole account is covered and net equity is positive.
    pct_of_net_equity: FiniteFloat | None = None
    net_equity_after: FiniteFloat | None = None
    # Most negative first. Sums with other/cash/debt to ``pnl_usd``.
    contributions: list[ScenarioContribution] = Field(default_factory=list)
    other_usd: FiniteFloat = 0
    cash_usd: FiniteFloat = 0
    debt_usd: FiniteFloat = 0
    excluded: list[str] = Field(default_factory=list)


class AccountOverview(BaseModel):
    portfolio_id: str
    currency: Literal["USD"] = "USD"
    generated_at: AwareDatetime
    valuation: AccountValuation
    price_change: HoldingsPriceChange
    positions: list[OverviewPosition] = Field(default_factory=list)
    scenario: ParallelShock | None = None
    notes: list[str] = Field(default_factory=list)


class ValuePoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    at: AwareDatetime
    net_equity: FiniteFloat
    # Change in recorded contributions since the previous point. None: unknown.
    net_flow_usd: FiniteFloat | None = None


class AccountValueHistory(BaseModel):
    """Account values recorded on past visits. A value series, not a return series."""

    portfolio_id: str
    points: list[ValuePoint] = Field(default_factory=list)
    # Recorded points left out because part of the account was not valued.
    omitted_incomplete: int = 0
