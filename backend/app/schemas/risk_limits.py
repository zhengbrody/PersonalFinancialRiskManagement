"""A loss limit the user asked us to check after each market close.

Units follow ``account_overview``: USD, percentages as fractions. ``loss_usd`` is
a size, never negative. ``None`` means unknown and is never shown as zero.
"""

from __future__ import annotations

from typing import Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    StrictBool,
    field_validator,
)

# ``at_limit``: the loss equals the limit to the cent. ``unknown`` is never a
# result, and never counts as a recovery.
CheckState = Literal["ok", "at_limit", "over", "unknown"]

# What a check changed, against the last one that had a result. ``limit_edited``
# and ``method_changed`` stay apart from moves of the account: after either, a
# different state is not called a breach or a recovery.
CheckChange = Literal[
    "first_check",
    "no_change",
    "reached_limit",
    "went_over",
    "still_over",
    "over_again",
    "back_under",
    "not_enough_data",
    "limit_edited",
    "method_changed",
]

NotWatching = Literal["off", "no_limit", "paused", "job_not_reporting", "not_checked_recently"]


class RiskLimitIn(BaseModel):
    """Everything the user agrees to, stated in full. Nothing is filled in."""

    model_config = ConfigDict(extra="forbid")
    confirmed: StrictBool
    # The version being changed; 0 when there is no limit yet.
    version: int = Field(ge=0, strict=True)
    shock_pct: FiniteFloat = Field(ge=-0.95, le=-0.01, strict=True)
    max_loss_usd: FiniteFloat = Field(gt=0, le=1_000_000_000, strict=True)
    currency: Literal["USD"]
    scope: Literal["whole_account"]
    frequency: Literal["each_close"]

    @field_validator("max_loss_usd")
    @classmethod
    def whole_cents(cls, value: float) -> float:
        if round(value, 2) != value:
            raise ValueError("Enter the amount in dollars and cents")
        return value

    @field_validator("shock_pct")
    @classmethod
    def storable_move(cls, value: float) -> float:
        if round(value, 4) != value:
            raise ValueError("Use at most two decimals of a percent")
        return value


class RiskLimit(BaseModel):
    status: Literal["active", "paused"]
    # Goes up by one when the move or the amount changes. Pausing keeps it.
    version: int
    shock_pct: FiniteFloat
    max_loss_usd: FiniteFloat
    currency: Literal["USD"] = "USD"
    scope: Literal["whole_account"] = "whole_account"
    frequency: Literal["each_close"] = "each_close"
    consented_at: AwareDatetime  # of this version
    updated_at: AwareDatetime  # last edited, paused or resumed


class LimitCheck(BaseModel):
    id: str
    state: CheckState
    change: CheckChange
    # The close the account was valued at. For ``unknown``: the close looked for.
    session: str
    loss_usd: FiniteFloat | None = None
    limit_usd: FiniteFloat  # as it was for this check
    # limit - loss. Negative: over the limit.
    remaining_usd: FiniteFloat | None = None
    shock_pct: FiniteFloat
    rule_version: int
    method_version: str
    is_notice: bool
    # The portfolio was saved since the result this one is compared with: what
    # changed may be the holdings, not prices. None: there was no earlier result.
    account_saved: bool | None = None
    # Only for ``unknown``: why, who stands in the way, and the same in a sentence.
    reason: str | None = None
    blocked_by: list[str] = Field(default_factory=list)
    message: str | None = None
    checked_at: AwareDatetime


class RiskLimitStatus(BaseModel):
    portfolio_id: str
    limit: RiskLimit | None = None
    # True only while checks really happen: switched on, active, and the job has
    # reported since the last close. Otherwise ``not_watching`` says why.
    watching: bool = False
    not_watching: NotWatching | None = None
    message: str | None = None
    job_reported_at: AwareDatetime | None = None
    # The newest check of the limit AS IT IS NOW. None until there is one, also
    # right after an edit; ``history`` keeps the earlier ones.
    last_check: LimitCheck | None = None
    # The portfolio was saved again after ``last_check``. Renaming it or making
    # it the selected one counts too, so this does not prove the holdings changed.
    account_saved_since: bool = False
    history: list[LimitCheck] = Field(default_factory=list)  # newest first
    unread: list[LimitCheck] = Field(default_factory=list)  # notices, newest first
