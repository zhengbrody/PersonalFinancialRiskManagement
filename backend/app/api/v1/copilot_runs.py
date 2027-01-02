"""Saved risk checks: inside the request, or in the background with live status."""

import logging
import time
from dataclasses import asdict
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError

from ...core.deps_auth import AuthedUser, require_user
from ...core.responses import APIError, ok
from ...schemas.copilot_jobs import CheckRunRecord
from ...schemas.copilot_runs import RunOut, RunSnapshot, StartRun
from ...schemas.envelope import Envelope
from ...schemas.risk import ReportFromActiveRequest
from ...services import copilot_check_job, risk_profile, run_events
from ...services import copilot_jobs as jobs
from ...services import copilot_runs as runs
from . import risk

router = APIRouter(prefix="/api/v1/copilot/runs", tags=["copilot"])
_log = logging.getLogger(__name__)


def _journal(user: AuthedUser) -> runs.RunJournal:
    key = runs.signing_key()  # Fail before any storage IO if not provisioned.
    return runs.RunJournal(runs.RunStore(user.access_token, user.id), key, user.id)


def _checks(user: AuthedUser, request: Request) -> jobs.JobJournal:
    """The background checks' journal; watching pages hear of what it commits."""
    log = jobs.journal(user).only(CheckRunRecord)
    log.notify = request.app.state.run_watchers.publish
    return log


def _in_background(journal: runs.RunJournal, run_id: str) -> tuple[dict | None, bool]:
    """The stored row and whether the worker ran it, from one read."""
    row = journal.store.get(run_id)
    return row, row is not None and jobs.stored_kind(row) is CheckRunRecord


def _same_portfolio(record, portfolio_id: UUID):
    if record.portfolio_id != portfolio_id:
        raise APIError(409, "run_conflict", "This run ID belongs to a different portfolio.")


def _snapshot(user: AuthedUser, portfolio_id: UUID) -> RunSnapshot:
    """The account and the settings a check is calculated from."""
    context = risk._resolve_active_context_or_raise(user)
    if context.portfolio_id != str(portfolio_id):
        raise APIError(
            409,
            "portfolio_changed",
            "The active portfolio changed. Start a new check for the selected portfolio.",
        )
    profile = risk_profile.resolve_risk_preference(user)
    parameters = ReportFromActiveRequest()
    try:
        return RunSnapshot(
            **asdict(context),
            risk_preference=profile.value,
            preference_source=profile.source,
            preference_confirmed_at=profile.confirmed_at,
            history_days=parameters.history_days,
            risk_free_rate=parameters.risk_free_rate,
            market_shock=parameters.market_shock,
        )
    except ValidationError:
        raise APIError(
            422,
            "invalid_run_inputs",
            "Portfolio inputs could not be validated for a saved check.",
        ) from None


@router.post(
    "",
    response_model=Envelope[RunOut],
    responses={202: {"model": Envelope[RunOut], "description": "Queued or running"}},
)
def start_run(body: StartRun, request: Request, user: AuthedUser = Depends(require_user)):
    started = time.perf_counter()
    if body.background:
        return _accepted(_start_in_background(body, request, user), request, started)
    journal = _journal(user)
    run_id = str(body.id)
    try:
        existing = journal.get(run_id)
    except APIError as exc:
        if exc.status != 404:
            raise
    else:
        _same_portfolio(existing, body.expected_portfolio_id)
        return ok(existing.public().model_dump(mode="json"), request=request, started_at=started)

    # Same bounded lane as the direct foreground check, never an unbounded queue.
    if not risk._check_capacity.acquire(blocking=False):
        raise APIError(
            429, "analysis_busy", "A risk check is already running. Please try again shortly."
        )
    try:
        snapshot = _snapshot(user, body.expected_portfolio_id)
        record, inserted = journal.reserve(run_id, snapshot)
        if inserted:
            try:
                # From the signed copy of the inputs, not mutable live holdings.
                report = copilot_check_job.report(record.snapshot, user)
            except Exception as exc:
                # Preserve the failed state without persisting provider responses,
                # exception text, prompts, tokens or user holdings in telemetry.
                _log.warning("copilot_runs.analysis_failed type=%s", type(exc).__name__)
                record = journal.finish(run_id, None)
            else:
                record = journal.finish(run_id, report.copilot_check)
        return ok(record.public().model_dump(mode="json"), request=request, started_at=started)
    finally:
        risk._check_capacity.release()


def _start_in_background(body: StartRun, request: Request, user: AuthedUser) -> CheckRunRecord:
    """Store the request and hand it to the worker. A repeat of the same id
    returns the same check and never starts a second one."""
    jobs.require_checks_enabled()
    log, dispatcher = _checks(user, request), request.app.state.copilot_dispatcher
    run_id = str(body.id)
    try:
        record = log.get(run_id)
    except APIError as exc:
        if exc.status != 404:
            raise
        jobs.admit(log, dispatcher, user, run_id)
        record = log.reserve_check(run_id, _snapshot(user, body.expected_portfolio_id))
    _same_portfolio(record, body.expected_portfolio_id)
    return _dispatched(record, dispatcher, user)


def _dispatched(record, dispatcher, user):
    if record.state == "queued" and not dispatcher.submit(user, str(record.id)):
        # Stored, but nothing will run it until this same id is asked for again.
        raise jobs.queue_full(saved=True)
    return record


def _accepted(record, request: Request, started: float | None = None) -> JSONResponse:
    return ok(
        record.public().model_dump(mode="json"),
        request=request,
        started_at=started,
        status_code=202 if record.state in {"queued", "running"} else 200,
    )


@router.get("/{run_id}", response_model=Envelope[RunOut])
def get_run(run_id: UUID, request: Request, user: AuthedUser = Depends(require_user)):
    journal = _journal(user)
    row, background = _in_background(journal, str(run_id))
    source = _checks(user, request) if background else journal
    return ok(source.get(str(run_id), row).public().model_dump(mode="json"), request=request)


@router.post("/{run_id}/cancel", response_model=Envelope[RunOut])
def cancel_run(run_id: UUID, request: Request, user: AuthedUser = Depends(require_user)):
    journal = _journal(user)
    _, background = _in_background(journal, str(run_id))
    source = _checks(user, request) if background else journal
    return ok(source.cancel(str(run_id)).public().model_dump(mode="json"), request=request)


@router.post(
    "/{run_id}/resume",
    response_model=Envelope[RunOut],
    responses={202: {"model": Envelope[RunOut], "description": "Queued or running"}},
)
def resume_run(run_id: UUID, request: Request, user: AuthedUser = Depends(require_user)):
    """Run an interrupted background check again, or start one that is stored
    but was never picked up. At most two attempts, and never a second check."""
    jobs.require_checks_enabled()
    record = _checks(user, request).resume(str(run_id))
    if record.state == "interrupted":
        raise APIError(
            409, "run_not_resumable", "This check was interrupted twice. Start a new one."
        )
    return _accepted(_dispatched(record, request.app.state.copilot_dispatcher, user), request)


@router.get(
    "/{run_id}/events",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}, "description": "Status changes"}},
)
async def watch_run(
    run_id: UUID,
    expected_portfolio_id: UUID,
    request: Request,
    user: AuthedUser = Depends(require_user),
    last_event_id: str | None = Header(default=None),
):
    """Read-only status of a background check. Closing it stops watching and
    nothing else. The result is read with the normal GET."""
    jobs.require_checks_enabled()

    def read() -> run_events.RunStatus:
        log = _checks(user, request)
        try:
            record = log.get(str(run_id))
        finally:
            log.store.close()
        _same_portfolio(record, expected_portfolio_id)
        return run_events.RunStatus.of(record)

    expires_at = float(user.raw_claims["exp"])
    seen = int(last_event_id) if (last_event_id or "").isdecimal() else None
    watchers = request.app.state.run_watchers
    # Joined before the first read, so a step committed in between is not missed.
    watcher = watchers.join(user.id, str(run_id))
    try:
        status = await run_in_threadpool(read)
    except BaseException:
        watchers.leave(watcher)
        raise
    events = watchers.events(watcher, status, seen=seen, expires_at=expires_at, reread=read)
    return run_events.EventStream(watchers, watcher, events)
