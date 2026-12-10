"""Saved transaction history for a portfolio (migration 0021).

  POST   /api/v1/portfolios/{id}/transactions/import
  GET    /api/v1/portfolios/{id}/transactions
  GET    /api/v1/portfolios/{id}/transactions/events
  GET    /api/v1/portfolios/{id}/transactions/performance
  DELETE /api/v1/portfolios/{id}/transactions/batches/{batch_id}

Saving is opt-in per import: nothing reaches these endpoints unless the user
ticked the box. All access is through the caller's JWT; row-level security
decides ownership. Until 0021 is applied every endpoint answers 503, which the
client reads as "not available" and hides the option.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from ...core.deps_auth import AuthedUser, require_user
from ...core.responses import APIError, NotProvisioned, not_found, ok, server_error
from ...schemas.envelope import Envelope
from ...schemas.ledger import (
    LedgerBatchDeletedOut,
    LedgerEventsOut,
    LedgerImportIn,
    LedgerImportOut,
    LedgerOverviewOut,
    LedgerPerformanceOut,
)
from ...services import ledger_performance as performance
from ...services import transaction_ledger as ledger

router = APIRouter(prefix="/api/v1/portfolios/{portfolio_id}/transactions", tags=["ledger"])

_log = logging.getLogger(__name__)

_REFUSALS = {
    "ledger_portfolio_not_found": (404, "not_found", "Portfolio not found."),
    "ledger_full": (
        409,
        "ledger_full",
        "This portfolio's saved history is full. Delete an earlier import to save more.",
    ),
    "ledger_invalid_events": (
        422,
        "invalid_transactions",
        "Some transactions could not be saved as written. Nothing was saved.",
    ),
}


def _fault(exc: Exception, action: str) -> Exception:
    """A provisioning gap is the designed 503; anything else is a real fault,
    logged by type only (never the exception text, which may echo row data)."""
    if ledger.not_provisioned(exc):
        return NotProvisioned(status_code=503, detail="transaction history unavailable")
    _log.warning("ledger.%s_failed err=%s", action, type(exc).__name__)
    return server_error("Transaction history is unavailable right now.")


@router.post(
    "/import",
    summary="Save an import's transactions (idempotent)",
    response_model=Envelope[LedgerImportOut],
)
def import_transactions_endpoint(
    portfolio_id: UUID,
    body: LedgerImportIn,
    request: Request,
    user: AuthedUser = Depends(require_user),
):
    started = time.perf_counter()
    events = [event.model_dump(mode="json", exclude_none=True) for event in body.events]
    try:
        result = ledger.import_events(user.access_token, str(portfolio_id), body.source, events)
    except ledger.LedgerError as refusal:
        status, code, message = _REFUSALS[refusal.code]
        raise APIError(status=status, code=code, message=message) from None
    except Exception as exc:
        raise _fault(exc, "import") from None
    return ok(
        LedgerImportOut.model_validate(result).model_dump(mode="json"),
        request=request,
        started_at=started,
    )


@router.get(
    "",
    summary="Saved imports and per-year cash totals",
    response_model=Envelope[LedgerOverviewOut],
)
def ledger_overview_endpoint(
    portfolio_id: UUID,
    request: Request,
    user: AuthedUser = Depends(require_user),
):
    started = time.perf_counter()
    try:
        batches = ledger.list_batches(user.access_token, str(portfolio_id))
        totals = ledger.yearly_totals(user.access_token, str(portfolio_id))
    except Exception as exc:
        raise _fault(exc, "overview") from None
    return ok(
        LedgerOverviewOut.model_validate({"batches": batches, **totals}).model_dump(mode="json"),
        request=request,
        started_at=started,
    )


@router.get(
    "/events",
    summary="Every saved transaction (for export)",
    response_model=Envelope[LedgerEventsOut],
)
def ledger_events_endpoint(
    portfolio_id: UUID,
    request: Request,
    user: AuthedUser = Depends(require_user),
):
    started = time.perf_counter()
    try:
        events = ledger.list_events(user.access_token, str(portfolio_id))
    except Exception as exc:
        raise _fault(exc, "events") from None
    return ok(
        LedgerEventsOut.model_validate({"events": events}).model_dump(mode="json"),
        request=request,
        started_at=started,
    )


@router.get(
    "/performance",
    summary="Realized P&L and account return from the saved transactions",
    response_model=Envelope[LedgerPerformanceOut],
)
def ledger_performance_endpoint(
    portfolio_id: UUID,
    request: Request,
    user: AuthedUser = Depends(require_user),
):
    from libs.auth.active_portfolio import portfolio_context
    from libs.auth.portfolios import get_portfolio

    from .risk import account_net_equity

    started = time.perf_counter()
    try:
        row = get_portfolio(str(portfolio_id), access_token=user.access_token)
        result = None
        if row is not None:
            context = portfolio_context(row)
            state = performance.replay(ledger.list_events(user.access_token, str(portfolio_id)))
            today = datetime.now(timezone.utc).date()
            mismatched = performance.mismatches(state, context.holdings, today)
            result = {
                "realized": performance.realized_pnl(state, mismatched),
                "account": performance.account_return(
                    state,
                    mismatched=mismatched,
                    saved_cash=round(context.cash_balance - context.margin_loan, 2),
                    price_account=lambda: account_net_equity(context),
                    today=today,
                ),
            }
    except Exception as exc:
        raise _fault(exc, "performance") from None
    if result is None:
        raise not_found("Portfolio not found.")
    return ok(
        LedgerPerformanceOut.model_validate(result).model_dump(mode="json"),
        request=request,
        started_at=started,
    )


@router.delete(
    "/batches/{batch_id}",
    summary="Delete one saved import and its transactions",
    response_model=Envelope[LedgerBatchDeletedOut],
)
def delete_batch_endpoint(
    portfolio_id: UUID,
    batch_id: UUID,
    request: Request,
    user: AuthedUser = Depends(require_user),
):
    started = time.perf_counter()
    try:
        deleted = ledger.delete_batch(user.access_token, str(portfolio_id), str(batch_id))
    except Exception as exc:
        raise _fault(exc, "delete") from None
    if not deleted:
        raise not_found("Import not found.")
    return ok({"deleted": True}, request=request, started_at=started)
