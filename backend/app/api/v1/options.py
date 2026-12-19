"""``POST /api/v1/options/analyze`` — option-contract analytics.

Authed, deterministic, **credit-free** (no LLM): prices the supplied option
contracts off free yfinance chains and returns Black-Scholes Greeks / IV / mark
/ at-expiry payoff + a portfolio-level Greeks roll-up. Thin by design — the
route validates the body, then delegates to ``services.options_analytics``,
which fail-softs per contract so one bad contract never sinks the batch.
"""

from __future__ import annotations

import time

from fastapi import APIRouter, Depends, Request

from ...core.deps_auth import AuthedUser, require_user
from ...core.responses import ok
from ...schemas.envelope import Envelope
from ...schemas.options import (
    OptionAnalyzeRequest,
    OptionAnalyzeResponse,
    OptionExplainInput,
    OptionExplainOutput,
)
from ...services import (
    options_analytics,
    options_explain,
    options_exposure,
    options_scenarios,
    options_strategies,
)

router = APIRouter(prefix="/api/v1/options", tags=["options"])


@router.post(
    "/analyze",
    summary="Black-Scholes Greeks / IV / payoff for a set of option contracts",
    response_model=Envelope[
        OptionAnalyzeResponse
    ],  # we wrap the response in the envelope ourselves
)
def analyze_options_endpoint(
    body: OptionAnalyzeRequest,
    request: Request,
    user: AuthedUser = Depends(require_user),
):
    """Return per-contract analytics + a portfolio Greeks roll-up. Auth-gated
    (so anonymous scraping can't hammer yfinance), but no credit cost — every
    number is deterministic math over market data."""
    started = time.perf_counter()
    data = options_analytics.analyze_contracts(body.contracts, risk_free_rate=body.risk_free_rate)
    results = data.get("results", [])
    # Portfolio-level exposure + the BS stress grid, both over the SAME analyzed
    # results — so the cockpit gets exposure + scenarios from ONE call (no second
    # yfinance chain fetch). The grid captures gamma/vega/theta the equity
    # report's delta overlay can't.
    data["exposure"] = options_exposure.build_exposure(results)
    data["scenarios"] = options_scenarios.scenario_grid(results, risk_free_rate=body.risk_free_rate)
    data["scenarios"]["as_of"] = data.get("as_of")
    # Net multi-leg legs into recognized strategies (bull call spread, etc.) with
    # BOUNDED max-loss/gain/break-evens — so a spread's short leg never shows an
    # unreal "unbounded loss". Same analyzed results; no extra fetch.
    data["strategies"] = options_strategies.build_strategies(results)
    payload = OptionAnalyzeResponse.model_validate(data).model_dump()
    return ok(payload, request=request, started_at=started)


@router.post(
    "/explain",
    summary="Plain-language explanation of the option book's risk",
    response_model=Envelope[OptionExplainOutput],
)
def option_explain_endpoint(
    body: OptionExplainInput,
    request: Request,
    user: AuthedUser = Depends(require_user),
):
    """Deterministic unless the request sets ``use_ai``, which only an explicit
    user action may do. The model then picks an order and a phrasing by id and
    never writes text. Free to the user; any model cost is still recorded."""
    started = time.perf_counter()
    if not body.use_ai:
        return ok(options_explain.explain(body).model_dump(), request=request, started_at=started)

    from ...services.ai_cache import explain_cache, explain_key
    from ...services.ai_telemetry import record_explanation, within_spend_limit
    from ...services.llm_client import get_llm_callable, served_by

    cache_key = explain_key(
        "options",
        user_id=user.id,
        portfolio_id=body.portfolio_id,
        version=options_explain.EXPLAIN_VERSION,
        payload=body.model_dump(),
    )
    cached = explain_cache.get(cache_key) if cache_key else None
    if cached is not None:
        return ok(cached, request=request, started_at=started)

    llm = get_llm_callable(with_tools=False) if within_spend_limit(user.id, user.email) else None
    out = options_explain.explain(body, llm_callable=llm)
    if served_by(llm) is not None:
        record_explanation(user.id, "options_explain", llm=llm, request=body, response=out)
    if out.ai_generated and cache_key:
        explain_cache.put(cache_key, out.model_dump())
    return ok(out.model_dump(), request=request, started_at=started)
