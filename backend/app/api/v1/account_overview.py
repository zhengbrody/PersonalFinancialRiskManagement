"""What the account is worth now, and its recorded past values.

GET /api/v1/account/overview       — value, price change and one plain price move
GET /api/v1/account/value_history  — account values recorded on past visits

Both are deterministic and light: no risk engine, no LLM.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from ...core.deps_auth import AuthedUser, require_user
from ...core.responses import APIError, ok, service_unavailable
from ...schemas.account_overview import AccountOverview, AccountValueHistory
from ...schemas.envelope import Envelope
from ...services import options_analytics, snapshots
from ...services.account_overview import build_overview
from . import risk

router = APIRouter(prefix="/api/v1/account", tags=["account"])

_log = logging.getLogger(__name__)


def _active_book(user: AuthedUser, expected: UUID):
    context = risk._resolve_active_context_or_raise(user)
    if context.portfolio_id != str(expected):
        raise APIError(
            status=409,
            code="portfolio_changed",
            message="The active portfolio changed. Reload to see the selected portfolio.",
        )
    return context


def _option_results(holdings: dict, prices: dict) -> list[dict] | None:
    """Every option leg priced off the stock prices already in hand."""
    specs = risk._option_specs_from_holdings(holdings)
    if not specs:
        return []

    def spot(underlying: str) -> float | None:
        row = prices.get(underlying.upper())
        return None if row is None else row.price

    try:
        return options_analytics.analyze_contracts(specs, spot_fn=spot)["results"]
    except Exception as exc:  # noqa: BLE001 - stocks are still worth showing
        _log.warning("account.options_failed err=%s", type(exc).__name__)
        return None


def _option_lookups(holdings: dict, results: list[dict] | None) -> dict[str, str]:
    """How the price lookup of each readable option row ended."""
    keys = [str(k).upper() for k, h in holdings.items() if risk._option_specs_from_holdings({k: h})]
    if results is None:
        return dict.fromkeys(keys, options_analytics.LOOKUP_FAILED)
    return {key: row["lookup"] for key, row in zip(keys, results) if row.get("lookup")}


@router.get(
    "/overview",
    summary="Account value, price change of the current holdings, and one plain price move",
    response_model=Envelope[AccountOverview],
)
def account_overview_endpoint(
    request: Request,
    expected_portfolio_id: UUID,
    shock_pct: float = Query(default=-0.10, ge=-0.95, le=1.0, allow_inf_nan=False),
    valued_at: Literal["latest", "close"] = Query(default="latest", alias="prices"),
    user: AuthedUser = Depends(require_user),
):
    """``prices=close`` values every stock, fund and coin on the newest close they
    all have, as the comparison does, so an amount typed from this answer is one
    it accepts. ``valuation.common_close`` names who is in the way when there is
    no such day."""
    started = time.perf_counter()
    context = _active_book(user, expected_portfolio_id)
    holdings = context.holdings
    underlyings = risk._option_underlyings(holdings)
    prices = risk.current_price_map(
        [*risk._priceable_tickers(holdings), *underlyings], intraday=valued_at == "latest"
    )
    options = _option_results(holdings, prices)
    value = risk.account_value(context, option_results=options, prices=prices, valued_at=valued_at)
    overview = build_overview(
        context,
        value,
        shock_pct=shock_pct,
        generated_at=datetime.now(timezone.utc),
        option_lookups=_option_lookups(holdings, options),
    )
    return ok(overview.model_dump(mode="json"), request=request, started_at=started)


@router.get(
    "/value_history",
    summary="Account values recorded on past visits",
    response_model=Envelope[AccountValueHistory],
)
def account_value_history_endpoint(
    request: Request,
    expected_portfolio_id: UUID,
    user: AuthedUser = Depends(require_user),
):
    started = time.perf_counter()
    context = _active_book(user, expected_portfolio_id)
    try:
        points, omitted = snapshots.get_value_history(user.access_token, context.portfolio_id)
        history = AccountValueHistory(
            portfolio_id=context.portfolio_id, points=points, omitted_incomplete=omitted
        )
    except Exception as exc:  # noqa: BLE001 - an unread history is not an empty one
        _log.warning("account.value_history_failed err=%s", type(exc).__name__)
        raise service_unavailable("Your saved account values could not be loaded.") from None
    return ok(history.model_dump(mode="json"), request=request, started_at=started)
