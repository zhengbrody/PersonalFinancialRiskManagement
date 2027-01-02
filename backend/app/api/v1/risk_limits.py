"""A loss limit the user asked us to check after each market close.

  GET    /api/v1/risk/limits/{portfolio_id}
  PUT    /api/v1/risk/limits/{portfolio_id}                         create or change
  POST   /api/v1/risk/limits/{portfolio_id}/pause | /resume
  DELETE /api/v1/risk/limits/{portfolio_id}                         ends the consent
  POST   /api/v1/risk/limits/{portfolio_id}/notices/{check_id}/read
  POST   /api/v1/risk/limits/run                                    the scheduler

Any of the caller's portfolios, not only the selected one. Every answer is the
whole status, so a page never has to combine two. Reading, pausing and deleting
work with the switch off; agreeing to something nobody would do does not.
Results stay in the app: nothing is e-mailed, texted or pushed.
"""

from __future__ import annotations

import hmac
import logging
import time
from datetime import date, datetime, timezone
from typing import Any, Callable, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request

from ...core.config import get_settings
from ...core.deps_auth import AuthedUser, require_user
from ...core.responses import APIError, NotProvisioned, not_found, ok, server_error
from ...schemas.envelope import Envelope
from ...schemas.risk_limits import LimitCheck, RiskLimit, RiskLimitIn, RiskLimitStatus
from ...services import risk_monitor_job
from ...services.risk_monitor import NOT_WATCHING_TEXT, not_watching, reason_text
from ...services.risk_monitor_store import LimitChanged, LimitStore, not_provisioned

router = APIRouter(prefix="/api/v1/risk/limits", tags=["risk-limits"])

_log = logging.getLogger(__name__)


def require_cron_token(x_risk_monitor_token: str = Header(default="")) -> None:
    expected = get_settings().risk_monitor_cron_token
    if not expected:
        raise NotProvisioned(status_code=503, detail="risk monitor token not configured")
    given = x_risk_monitor_token.encode("utf-8", "surrogatepass")
    if not hmac.compare_digest(given, expected.encode()):
        raise HTTPException(status_code=401, detail="bad risk monitor token")


@router.post(
    "/run", summary="Start one pass over the due limits", response_model=Envelope[dict[str, str]]
)
def run_endpoint(request: Request, _: None = Depends(require_cron_token)):
    """Answers at once: a pass can outlast the proxy's patience. Its counts are
    in the log, and a failed one is reported there as an error."""
    return ok({"status": risk_monitor_job.start_in_background()}, request=request)


@router.get(
    "/{portfolio_id}",
    summary="The watched limit, whether it is really watched, and its checks",
    response_model=Envelope[RiskLimitStatus],
)
def read_endpoint(portfolio_id: UUID, request: Request, user: AuthedUser = Depends(require_user)):
    return _respond(request, user, portfolio_id)


@router.put(
    "/{portfolio_id}",
    summary="Agree to have a limit watched, or change it",
    response_model=Envelope[RiskLimitStatus],
)
def save_endpoint(
    portfolio_id: UUID,
    body: RiskLimitIn,
    request: Request,
    user: AuthedUser = Depends(require_user),
):
    if not body.confirmed:
        raise APIError(
            422, "confirmation_required", "Confirm that you want this limit checked every day."
        )
    _require_switch()
    rule = body.model_dump(exclude={"confirmed", "version"})
    return _respond(request, user, portfolio_id, lambda store: store.save(body.version, rule))


@router.post(
    "/{portfolio_id}/pause",
    summary="Stop checking without forgetting the limit",
    response_model=Envelope[RiskLimitStatus],
)
def pause_endpoint(portfolio_id: UUID, request: Request, user: AuthedUser = Depends(require_user)):
    return _respond(request, user, portfolio_id, _set_status("paused"))


@router.post(
    "/{portfolio_id}/resume",
    summary="Check again after the next close",
    response_model=Envelope[RiskLimitStatus],
)
def resume_endpoint(portfolio_id: UUID, request: Request, user: AuthedUser = Depends(require_user)):
    _require_switch()
    return _respond(request, user, portfolio_id, _set_status("active"))


@router.delete(
    "/{portfolio_id}",
    summary="Stop watching and remove the limit with everything recorded for it",
    response_model=Envelope[RiskLimitStatus],
)
def delete_endpoint(portfolio_id: UUID, request: Request, user: AuthedUser = Depends(require_user)):
    return _respond(request, user, portfolio_id, lambda store: store.delete())


@router.post(
    "/{portfolio_id}/notices/{check_id}/read",
    summary="Mark one notice as read",
    response_model=Envelope[RiskLimitStatus],
)
def read_notice_endpoint(
    portfolio_id: UUID, check_id: UUID, request: Request, user: AuthedUser = Depends(require_user)
):
    def mark(store: LimitStore) -> None:
        limit = store.limit()
        if limit is None or not store.notice_exists(limit["id"], str(check_id)):
            raise not_found("Notice not found.")
        store.mark_read(str(check_id))

    return _respond(request, user, portfolio_id, mark)


# ── one way to answer ──────────────────────────────────────────────


def _require_switch() -> None:
    if not get_settings().risk_monitor_enabled:
        raise NotProvisioned(status_code=503, detail=NOT_WATCHING_TEXT["off"])


def _set_status(status: str) -> Callable[[LimitStore], None]:
    def change(store: LimitStore) -> None:
        if not store.set_status(status):
            raise not_found("No limit is set for this portfolio.")

    return change


def _respond(
    request: Request,
    user: AuthedUser,
    portfolio_id: UUID,
    change: Optional[Callable[[LimitStore], None]] = None,
):
    """Apply ``change`` to the caller's own portfolio, then return the status."""
    started = time.perf_counter()
    try:
        store = LimitStore(user.access_token, user.id, str(portfolio_id))
        account_version = store.account_version()
        if account_version is None:
            raise not_found("Portfolio not found.")
        if change is not None:
            change(store)
        status = _status(store, str(portfolio_id), account_version)
    except APIError:
        raise
    except LimitChanged:
        raise APIError(
            409, "limit_changed", "This limit was changed somewhere else. Check it and try again."
        ) from None
    except Exception as exc:  # noqa: BLE001 - by type only: the text can echo a row
        if not_provisioned(exc):
            raise NotProvisioned(status_code=503, detail=NOT_WATCHING_TEXT["off"]) from None
        _log.warning("risk_limits.failed err=%s", type(exc).__name__)
        # A change may have been stored before the answer was lost, so don't say it wasn't.
        raise server_error("Something went wrong. Reload to see what is saved.") from None
    return ok(status.model_dump(mode="json"), request=request, started_at=started)


def _status(store: LimitStore, portfolio_id: str, account_version: str) -> RiskLimitStatus:
    limit, heartbeat = store.limit(), store.heartbeat()
    checks = store.checks(limit["id"]) if limit else []
    last = checks[0] if limit and checks and checks[0]["rule_version"] == limit["version"] else None
    why = not_watching(
        enabled=get_settings().risk_monitor_enabled,
        status=limit["status"] if limit else None,
        updated_at=datetime.fromisoformat(limit["updated_at"]) if limit else None,
        last_session=date.fromisoformat(last["session"]) if last else None,
        job_session=date.fromisoformat(heartbeat["session"]) if heartbeat else None,
        now=datetime.now(timezone.utc),
    )
    unread = []
    if limit and (notices := store.checks(limit["id"], notices=True)):
        read = store.read_notices()
        unread = [_check(row) for row in notices if row["id"] not in read]
    return RiskLimitStatus(
        portfolio_id=portfolio_id,
        limit=RiskLimit.model_validate(limit) if limit else None,
        watching=why is None,
        not_watching=why,
        message=NOT_WATCHING_TEXT[why] if why else None,
        job_reported_at=heartbeat["reported_at"] if heartbeat else None,
        last_check=_check(last) if last else None,
        account_saved_since=bool(last and last["account_version"] != account_version),
        history=[_check(row) for row in checks],
        unread=unread,
    )


def _check(row: dict[str, Any]) -> LimitCheck:
    loss = row["loss_usd"]
    return LimitCheck(
        **{k: row[k] for k in LimitCheck.model_fields if k in row},
        remaining_usd=None if loss is None else round(float(row["limit_usd"]) - float(loss), 2),
        message=reason_text(row["reason"], row["blocked_by"]),
    )
