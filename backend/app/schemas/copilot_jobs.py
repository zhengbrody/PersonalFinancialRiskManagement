"""Version-two execution records in the existing copilot_runs table."""

from typing import Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from .copilot_candidates import CandidateBatch, CandidateRequest
from .copilot_runs import CheckErrorCode, JobErrorCode, RunOut, RunSnapshot, RunState, RunStep
from .risk_check import RiskCheck


class SignedTaskToken(BaseModel):
    """Same wire shape as copilot_task_state.TaskStateToken (kept here to avoid
    an import cycle); verified server-side before use."""

    model_config = ConfigDict(extra="forbid")
    record: str = Field(min_length=2, max_length=8192)
    signature: str = Field(pattern=r"^[0-9a-f]{64}$")


class StartCandidateRun(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    task: CandidateRequest
    # Optional (additive): when present, the run must be exactly the task's
    # current confirmed version — same run id and same confirmed parameters.
    task_state: SignedTaskToken | None = None


class _Job(BaseModel):
    """What every background job reports, whatever it calculates."""

    model_config = ConfigDict(extra="forbid")
    id: UUID
    portfolio_id: UUID
    state: RunState
    created_at: AwareDatetime
    updated_at: AwareDatetime
    expires_at: AwareDatetime
    lease_until: AwareDatetime | None = None
    execution_deadline: AwareDatetime | None = None
    revision: int = Field(default=0, ge=0)
    attempts: int = Field(default=0, ge=0, le=2)
    step: RunStep = "queued"
    result: BaseModel | None = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if (self.state == "completed") != (self.result is not None):
            raise ValueError("Only complete runs carry results")
        if self.result and str(getattr(self.result, "portfolio_id", "")) != str(self.portfolio_id):
            raise ValueError("Result portfolio mismatch")
        if self.state == "running" and self.lease_until is None:
            raise ValueError("Running requires a lease")
        if (
            self.execution_deadline
            and self.lease_until
            and self.lease_until > self.execution_deadline
        ):
            raise ValueError("Lease cannot outlive the execution deadline")
        if self.state == "completed" and self.step != "done":
            raise ValueError("Complete requires a terminal step")
        return self


class CandidateRunOut(_Job):
    result: CandidateBatch | None = None
    error_code: JobErrorCode | None = None


class CandidateRunRecord(CandidateRunOut):
    version: Literal[2] = 2
    implementation: str | None = None
    user_id: UUID
    snapshot: RunSnapshot
    portfolio_revision: UUID
    task: CandidateRequest
    # Optional (additive): the decision task + confirmed version this run was
    # started for. Lets the server refuse a superseded version (older token)
    # after a newer confirmed version has been started. Legacy records: None.
    task_id: UUID | None = None
    task_version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def scope_matches(self) -> Self:
        if (
            self.snapshot.portfolio_id != self.portfolio_id
            or self.task.expected_portfolio_id != self.portfolio_id
        ):
            raise ValueError("Snapshot and task must match the portfolio")
        return self

    def public(self) -> CandidateRunOut:
        return CandidateRunOut.model_validate(
            self.model_dump(include=set(CandidateRunOut.model_fields))
        )


class CheckRunRecord(_Job):
    """A risk check the worker runs. ``kind`` is what tells it from a candidate
    run, which has none; both are version-two records to the database."""

    version: Literal[2] = 2
    kind: Literal["risk_check"] = "risk_check"
    user_id: UUID
    snapshot: RunSnapshot
    result: RiskCheck | None = None
    error_code: CheckErrorCode | None = None

    @model_validator(mode="after")
    def scope_matches(self) -> Self:
        if self.snapshot.portfolio_id != self.portfolio_id:
            raise ValueError("Snapshot must match the portfolio")
        return self

    def public(self) -> RunOut:
        return RunOut.model_validate(self.model_dump(include=set(RunOut.model_fields)))


class RecoverCandidateRuns(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_portfolio_id: UUID


class CandidateRunList(BaseModel):
    model_config = ConfigDict(extra="forbid")
    runs: list[CandidateRunOut] = Field(default_factory=list, max_length=20)
    untrusted_records: int = Field(default=0, ge=0)
    dispatched: int = Field(default=0, ge=0, le=4)
    removed: int = Field(default=0, ge=0, le=100)
