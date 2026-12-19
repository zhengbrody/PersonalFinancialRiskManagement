"""Compare the active account with up to two changes the user typed, save one
as a plan, and look at it again later.

Every figure comes from the caller's own saved account and prices this server
fetched; nothing in the request can supply a return, a score or a price. No
holdings, snapshots or orders are written.
"""

import logging
from copy import deepcopy
from dataclasses import asdict
from uuid import UUID

import pandas as pd
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from ...core.deps_auth import AuthedUser, require_user
from ...core.responses import APIError, ok
from ...schemas.account_compare import (
    AccountCompareRequest,
    AccountComparison,
    AccountPlanReview,
    SaveAccountPlan,
    SavedAccountPlan,
)
from ...schemas.envelope import Envelope
from ...services import (
    account_compare,
    account_compare_save,
    comparison_replay,
    comparison_save,
    copilot_scope,
    market_data,
    risk_plans,
    risk_profile,
    transaction_ledger,
    user_journey,
)
from ...services.rate_limit import TokenBucket
from . import risk

router = APIRouter(prefix="/api/v1/account", tags=["account"])
_log = logging.getLogger(__name__)

# Trying a few amounts in a row is the normal use; a loop is not.
_bucket = TokenBucket(capacity=12.0, refill_per_sec=1.0 / 5.0)


def reset_rate_limiter() -> None:
    """Clear the in-process bucket for deterministic tests."""
    _bucket.reset()


class ReviewAccountPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_portfolio_id: UUID


# A comparison takes about a second, so someone else's is worth a short wait.
LANE_WAIT_SECONDS = 3.0


class _Lane:
    """The process-wide single analysis slot, shared with the other risk work."""

    def __enter__(self):
        if not risk._check_capacity.acquire(timeout=LANE_WAIT_SECONDS):
            raise APIError(
                429, "analysis_busy", "Another calculation is running. Try again in a moment."
            )

    def __exit__(self, *_):
        risk._check_capacity.release()


def _limit(user: AuthedUser) -> None:
    if not _bucket.allow(user.id):
        raise APIError(429, "rate_limited", "That is a lot of runs. Wait a few seconds and retry.")


def _active_context(user: AuthedUser, expected: str):
    context = deepcopy(risk._resolve_active_context_or_raise(user))
    if context.portfolio_id != expected:
        raise APIError(
            409, "portfolio_changed", "You switched portfolios. Switch back or start again."
        )
    return context, copilot_scope.context_digest(asdict(context))


def _preference(user: AuthedUser) -> int:
    try:
        return risk_profile.resolve_risk_preference(user).value
    except Exception as exc:  # noqa: BLE001
        _log.warning("account_compare.preference_failed err=%s", type(exc).__name__)
        raise APIError(
            503, "risk_preference_unavailable", "Your risk preference could not be read. Try again."
        ) from None


def _prices(symbols: list[str], days: int):
    """Split-adjusted closes: what a share was worth on a day. Closes that also
    take dividends out change when one is paid, and a large one would look like
    a share split when a saved plan is read again."""
    frames: list[pd.DataFrame] = []
    by_ticker: dict[str, str] = {}
    basis: dict[str, str] = {}
    cap = market_data.MAX_TICKERS_PER_CALL
    try:
        for start in range(0, len(symbols), cap):
            provenance: dict = {}
            frames.append(
                market_data.get_price_history(
                    symbols[start : start + cap],
                    days=days,
                    provenance=provenance,
                    total_return=False,
                )
            )
            by_ticker.update(provenance.get("by_ticker") or {})
            basis.update(provenance.get("basis") or {})
        raw = frames[0] if len(frames) == 1 else pd.concat(frames, axis=1)
    except Exception as exc:  # noqa: BLE001
        _log.warning("account_compare.prices_failed err=%s", type(exc).__name__)
        raise APIError(
            503, "prices_unavailable", "Prices are not available right now. Try again."
        ) from None
    return raw, {"by_ticker": by_ticker, "basis": basis}


def _revision(user: AuthedUser, portfolio_id: str) -> UUID | None:
    """Read BEFORE the account, so any later edit makes a save fail. ``None``
    (saving is off or storage is down) still allows comparing."""
    if not account_compare_save.saving_enabled():
        return None
    try:
        return comparison_save.portfolio_revision(user.access_token, user.id, portfolio_id)
    except APIError as exc:
        if exc.status == 503:
            return None
        raise


@router.post(
    "/compare",
    summary="Compare the active account with up to two user-typed changes",
    response_model=Envelope[AccountComparison],
)
def compare_account(
    body: AccountCompareRequest, request: Request, user: AuthedUser = Depends(require_user)
):
    _limit(user)
    expected = str(body.expected_portfolio_id)
    with _Lane():
        revision = _revision(user, expected)
        context, digest = _active_context(user, expected)
        new_tickers = account_compare.check_request(context, body.plans)
        stocks = account_compare.stock_tickers(context)
        symbols = sorted({*stocks, *new_tickers})
        if not symbols:
            # Nothing here can be priced, so there are no prices to ask for.
            account_compare.require_complete(context, pd.DataFrame(), comparison_replay.utcnow())
        preference = _preference(user)
        raw, provenance = _prices(symbols, 365)
        capture = account_compare.Capture(
            context=context,
            prices=account_compare.clean_prices(raw, symbols),
            sources=provenance["by_ticker"],
            basis=provenance["basis"],
            captured_at=comparison_replay.utcnow(),
            risk_preference=preference,
        )
        result = account_compare.compare(
            capture,
            body.plans,
            shock_pct=body.shock_pct,
            loss_limit_usd=body.loss_limit_usd,
            plan_risk_preference=body.risk_preference,
        )
        copilot_scope.verify_scope(user.access_token, expected, digest)
        if revision is not None:
            result = account_compare_save.with_receipts(user.id, capture, revision, result)
    return ok(result.model_dump(mode="json"), request=request)


@router.post(
    "/compare/{result_id}/save",
    summary="Save one comparison as a plan to look at again (never an order)",
    response_model=Envelope[SavedAccountPlan],
)
def save_comparison(
    result_id: UUID,
    body: SaveAccountPlan,
    request: Request,
    user: AuthedUser = Depends(require_user),
):
    if not body.confirmed:
        raise APIError(422, "confirmation_required", "Confirm the plan before saving it.")
    account_compare_save.require_enabled()
    with _Lane():
        saved = account_compare_save.save(user.access_token, user.id, str(result_id), body)
    user_journey.stamp_milestone_failsoft(user.access_token, user.id, "first_plan_at")
    return ok(saved.model_dump(mode="json"), request=request)


@router.get(
    "/plans/{plan_id}",
    summary="A saved account plan, as signed when it was saved",
    response_model=Envelope[SavedAccountPlan],
)
def read_plan(
    plan_id: UUID,
    expected_portfolio_id: UUID,
    request: Request,
    user: AuthedUser = Depends(require_user),
):
    saved, _ = account_compare_save.load(
        user.access_token, user.id, str(expected_portfolio_id), str(plan_id)
    )
    return ok(saved.model_dump(mode="json"), request=request)


@router.post(
    "/plans/{plan_id}/review",
    summary="The saved account next to today's, by the same rules",
    response_model=Envelope[AccountPlanReview],
)
def review_plan(
    plan_id: UUID,
    body: ReviewAccountPlan,
    request: Request,
    user: AuthedUser = Depends(require_user),
):
    _limit(user)
    expected = str(body.expected_portfolio_id)
    saved, signed = account_compare_save.load(user.access_token, user.id, expected, str(plan_id))
    with _Lane():
        now = comparison_replay.utcnow()
        try:
            context, digest = _active_context(user, expected)
        except APIError as exc:
            if exc.code != "no_active_portfolio":
                raise
            # Everything was sold since. The plan is still worth reading.
            empty = AccountPlanReview(
                saved=saved,
                reviewed_at=now,
                status="account_incomplete",
                status_detail="Your active portfolio has no holdings now, so there is nothing to compare.",
            )
            return ok(empty.model_dump(mode="json"), request=request)
        raw, provenance = _prices(
            account_compare_save.review_symbols(signed, context),
            account_compare_save.history_days(signed, now),
        )
        result = account_compare_save.review(
            saved,
            signed,
            context,
            raw,
            provenance,
            risk_preference=_preference(user),
            events=_ledger_events(user, expected),
            now=now,
        )
        copilot_scope.verify_scope(user.access_token, expected, digest)
    if result.status == "comparable":
        _mark_reviewed(user, str(plan_id))
    return ok(result.model_dump(mode="json"), request=request)


def _ledger_events(user: AuthedUser, portfolio_id: str) -> list[dict]:
    """Imported trades, if any. Without them there is simply no evidence."""
    try:
        return transaction_ledger.list_events(user.access_token, portfolio_id)
    except Exception as exc:  # noqa: BLE001
        _log.warning("account_compare.ledger_unavailable err=%s", type(exc).__name__)
        return []


def _mark_reviewed(user: AuthedUser, plan_id: str) -> None:
    try:
        risk_plans.mark_reviewed(user.access_token, user.id, plan_id)
    except Exception as exc:  # noqa: BLE001
        _log.warning("account_compare.mark_reviewed_failed err=%s", type(exc).__name__)
    user_journey.stamp_milestone_failsoft(user.access_token, user.id, "first_plan_reviewed_at")
