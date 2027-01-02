"""Saved risk checks. No prompts, credentials or orders."""

from typing import Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    JsonValue,
    model_validator,
)

from .risk_check import RiskCheck

RunState = Literal["queued", "running", "completed", "failed", "cancelled", "interrupted"]
RunStep = Literal["queued", "capturing", "evaluating", "done"]
JobErrorCode = Literal[
    "analysis_failed",
    "reauthentication_required",
    "execution_expired",
    "portfolio_changed",
    "execution_version_changed",
]
# The last two name what the user can act on: no prices came, or nothing has one.
CheckErrorCode = Literal[JobErrorCode, "run_expired", "no_market_data", "no_priced_holdings"]


class StartRun(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    expected_portfolio_id: UUID
    # Answer at once and let the worker calculate. Off: the request waits.
    background: bool = False


class RunSnapshot(BaseModel):
    """Server-resolved account inputs; not a replayable market-data snapshot."""

    model_config = ConfigDict(extra="forbid")
    portfolio_id: UUID
    holdings: dict[str, dict[str, JsonValue]]
    cash_balance: FiniteFloat
    margin_loan: FiniteFloat
    contributed_capital: FiniteFloat
    risk_preference: int = Field(ge=1, le=5)
    preference_source: Literal["confirmed", "neutral_baseline", "request_override"]
    preference_confirmed_at: str | None = None
    history_days: int = Field(default=365, ge=180, le=2520)
    risk_free_rate: FiniteFloat = Field(default=0.045, ge=0, le=0.20)
    market_shock: FiniteFloat = Field(default=-0.10, ge=-0.50, le=0)


class _Run(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    portfolio_id: UUID
    state: RunState
    created_at: AwareDatetime
    expires_at: AwareDatetime
    updated_at: AwareDatetime
    result: RiskCheck | None = None
    error_code: CheckErrorCode | None = None

    @model_validator(mode="after")
    def consistent_result(self) -> Self:
        if (self.state == "completed") != (self.result is not None):
            raise ValueError("Only completed runs carry a result")
        if self.result and self.result.portfolio_id != str(self.portfolio_id):
            raise ValueError("Result portfolio mismatch")
        return self


class RunOut(_Run):
    # How far a background check has got, and which version of its record this
    # is. A check that ran inside the request reports neither.
    step: RunStep | None = None
    revision: int | None = Field(default=None, ge=0)


class RunRecord(_Run):
    """What a check that runs inside the request stores. It is signed, so its
    fields stay as they are: an earlier release must still be able to read it."""

    version: Literal[1] = 1
    state: Literal["running", "completed", "failed", "cancelled", "interrupted"]
    user_id: UUID
    snapshot: RunSnapshot

    @model_validator(mode="after")
    def consistent_snapshot(self) -> Self:
        if self.snapshot.portfolio_id != self.portfolio_id:
            raise ValueError("Snapshot portfolio mismatch")
        return self

    def public(self) -> RunOut:
        return RunOut.model_validate(self.model_dump(include=set(_Run.model_fields)))
