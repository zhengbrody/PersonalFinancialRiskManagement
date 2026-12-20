"""The Copilot's question, preference and insight endpoints.

``POST /ask`` gathers evidence for the question and answers from sentences the
server wrote. A model may only choose which of them to show, and without a model
the standard sentences are shown. The work lives in ``services/copilot_router.py``.
"""

from __future__ import annotations

import logging
import time

from fastapi import APIRouter, Depends, Request

from ...core.deps_auth import AuthedUser, require_user
from ...core.responses import ok, service_unavailable, too_many_requests
from ...schemas.copilot2 import CopilotAnswer, CopilotAskRequest
from ...schemas.copilot_insights import InsightsOut
from ...schemas.copilot_prefs import (
    CopilotPreferencesCleared,
    CopilotPreferencesIn,
    CopilotPreferencesOut,
)
from ...schemas.envelope import Envelope
from ...services.llm_client import get_llm_callable

router = APIRouter(prefix="/api/v1/copilot", tags=["copilot"])

_log = logging.getLogger(__name__)


@router.post(
    "/ask",
    summary="Copilot 2.0 — intent-routed, evidence-grounded answer",
    response_model=Envelope[CopilotAnswer],
)
def copilot_ask_endpoint(
    body: CopilotAskRequest,
    request: Request,
    user: AuthedUser = Depends(require_user),
):
    """Copilot 2.0: classify the message into one of 8 intents, gather
    deterministic evidence (ticker FactPacks, portfolio score, macro regime,
    fee/tax scans, metric glossary), then return ONE answer in the fixed
    six-section format. A model may only choose which of our sentences to show.

    No active portfolio is required: ticker / compare / macro / explain intents
    answer with no holdings. Evidence gathering is fail-soft (a dead provider
    just thins the evidence). Credit-gated (LLM); fail-open on a metering blip;
    data-only without a key.
    """
    started = time.perf_counter()

    # ── Response cache (input-hash, 30 min). Keyed per-user because the
    # evidence folds in the caller's portfolio — never share across users.
    # Checked before the credit gate so a repeated question is free.
    from ...services import copilot_scope
    from ...services.ai_cache import ask_cache, user_generation
    from ...services.ai_telemetry import input_hash

    scoped = "expected_portfolio_id" in body.model_fields_set
    scope = (
        copilot_scope.resolve_scope(user.access_token, body.expected_portfolio_id)
        if scoped
        else None
    )

    # route + ticker steer intent/tools, so they must be in the cache key — else
    # the same question on two pages could return a stale cross-context answer.
    # The per-user GENERATION is bumped when confirmed preferences change, so a
    # cached answer that folded the old preference evidence can't be re-served.
    from ...core.config import get_settings

    # The decision-support answer embeds which capabilities are AVAILABLE
    # (candidate comparison / Put / save / funding). Those come from feature
    # flags, so every flag that shapes the answer must be in the key — else a
    # flag flip serves a stale "unavailable" for the cache TTL.
    st = get_settings()
    flag_fp = "".join(
        "1" if f else "0"
        for f in (
            st.decision_support_enabled,
            st.async_analysis_enabled,
            st.cash_secured_put_enabled,
            st.cash_secured_put_save_enabled,
            st.funding_scenarios_enabled,
            st.copilot_comparison_replay_enabled,
        )
    )
    cache_key = input_hash(
        f"decision-v1:{flag_fp}|"
        f"{user.id}|g{user_generation(user.id)}|{body.message.strip()}"
        f"|{body.route or ''}|{(body.ticker or '').upper()}"
        f"|scope:{scope or 'legacy'}"
    )
    # ── Open decision task (multi-turn). Decided BEFORE the cache: a follow-up
    # that answers the pending question gets a deterministic, uncached reply.
    task_env, task_open = _task_follow_up(body, user, scope, st)
    if isinstance(task_env, dict):  # a handled follow-up: complete answer
        return ok(task_env, request=request, started_at=started)

    cached = ask_cache.get(cache_key)
    if cached is not None:
        return ok(
            _attach_task(cached, task_env, task_open, body, user, scope),
            request=request,
            started_at=started,
        )

    from libs.billing.usage import ESTIMATED_COST_USD, QuotaExceeded, check_credits

    try:
        check_credits(user.id, email=user.email, estimated_cost_usd=ESTIMATED_COST_USD["chat"])
    except QuotaExceeded as exc:
        raise too_many_requests(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - fail-open on metering blip
        _log.warning("copilot.ask.credit_check_failed reason=%s", type(exc).__name__)

    from ...services import copilot_router

    llm = get_llm_callable()
    result = copilot_router.answer(
        body.message, user=user, llm_callable=llm, route=body.route, ticker=body.ticker
    )

    if scope is not None:
        copilot_scope.verify_scope(user.access_token, body.expected_portfolio_id, scope)

    from ...services.llm_client import served_by

    if served_by(llm) is not None:  # paid for, even if no section survived the gate
        _record_ask_cost(user.id, result, started, llm)
    if llm is not None and not result.data_only:
        ask_cache.put(cache_key, result.model_dump())

    return ok(
        _attach_task(result.model_dump(), task_env, task_open, body, user, scope),
        request=request,
        started_at=started,
    )


def _task_follow_up(body, user, scope, settings):
    """Return ``(envelope_or_answer, still_open)`` for an echoed task token.

    * ``dict`` → the message answered the open task; it is the whole response.
    * ``TaskStateEnvelope`` → keep/close the task alongside a normal answer.
    * ``None`` → no task context (flag off, no token, no signing key).

    The token is untrusted: a bad signature, another user's token or another
    portfolio's token is discarded (never an error that blocks the question).
    """
    from ...core.responses import APIError
    from ...schemas.copilot_task_state import TaskStateEnvelope
    from ...services import copilot_router, copilot_runs, copilot_scope
    from ...services import copilot_task_state as tasks

    if not settings.decision_support_enabled or body.task_state is None or scope is None:
        return None, False
    try:
        record = tasks.verify(body.task_state, user.id)
    except APIError as exc:
        if exc.status == 503:
            return None, False
        return TaskStateEnvelope(outcome="discarded"), False
    if str(record.portfolio_id) != str(body.expected_portfolio_id):
        return TaskStateEnvelope(outcome="discarded"), False
    now = copilot_runs.utcnow()
    updated, outcome = tasks.follow_up(record, body.message, now)
    if outcome in ("continued", "ambiguous", "turn_limit", "closed"):
        lang = copilot_router._lang_code(body.message)
        answer = copilot_router.task_answer(updated.view(), outcome, lang)
        copilot_scope.verify_scope(user.access_token, body.expected_portfolio_id, scope)
        payload = answer.model_dump()
        payload["task_state"] = tasks.envelope(updated, outcome).model_dump(mode="json")
        return payload, False
    if outcome == "expired":
        return tasks.envelope(updated, "expired"), False
    return tasks.envelope(record, "unrelated"), True


def _attach_task(payload, task_env, task_open, body, user, scope):
    """Attach the task envelope; open a NEW task only when none is open and the
    answer is a reduction-candidate clarification bound to a selected book."""
    from ...core.responses import APIError
    from ...services import copilot_runs
    from ...services import copilot_task_state as tasks

    payload = dict(payload)
    support = payload.get("decision_support") or {}
    task = support.get("task") or {}
    if (
        not task_open
        and scope is not None
        and body.expected_portfolio_id
        and task.get("kind") in ("candidate_request", "clarification")
        and "goal" in (task.get("missing_inputs") or [])
    ):
        try:
            record = tasks.open_task(
                user_id=user.id,
                portfolio_id=body.expected_portfolio_id,
                kind=task["kind"],
                message=body.message,
                now=copilot_runs.utcnow(),
            )
            task_env = tasks.envelope(record, "started")
        except (APIError, ValueError):
            pass  # no signing key / non-UUID ids: answer without task continuity
    if task_env is not None:
        payload["task_state"] = task_env.model_dump(mode="json")
    return payload


def _record_ask_cost(user_id: str, result, started: float, llm: object) -> None:
    """Best-effort telemetry — never raises (an already-computed, already-paid
    answer must not become a 500 because bookkeeping hiccupped)."""
    try:
        _record_ask_cost_inner(user_id, result, started, llm)
    except Exception as exc:  # noqa: BLE001
        _log.warning("copilot.ask.telemetry_failed err=%s", type(exc).__name__)


def _record_ask_cost_inner(user_id: str, result, started: float, llm: object) -> None:
    from libs.billing.costs import estimate_tokens

    from ...services.ai_eval import eval_signals
    from ...services.ai_telemetry import input_hash, record_ai_call

    ev_text = "\n".join(f"{e.label}:{e.value}" for e in result.evidence)
    # How many of the three sections a model may choose kept the standard text
    # (privacy-safe scalar; None on the all-deterministic path).
    narrative_keys = {"direct_answer", "portfolio_relevance", "what_would_change"}
    sections_failed = (
        sum(1 for s in result.sections if s.key in narrative_keys and not s.ai_generated)
        if result.sections and not result.data_only
        else None
    )
    record_ai_call(
        user_id,
        "chat",
        llm=llm,
        tokens_in=estimate_tokens(ev_text) + 600,
        tokens_out=estimate_tokens(result.answer_markdown or ""),
        latency_ms=(time.perf_counter() - started) * 1000,
        input_hash=input_hash(result.intent + "|" + ev_text),
        # Privacy-safe AI-quality eval signals (no tickers/$/prompt) for
        # monitoring the assistant over time — see services/ai_eval.py.
        eval_metadata=eval_signals(
            text=result.answer_markdown,
            evidence_count=len(result.evidence),
            intent=result.intent,
            fallback_used=bool(result.data_only),
            sections_failed_grounding=sections_failed,
        ),
    )


# ── user-CONFIRMED preferences (Copilot PR3) ─────────────────────────
#
# ONLY the explicit PUT (the user's confirmation act) writes; the app never
# auto-infers preferences. RLS (auth.uid() = user_id) enforces isolation at
# the database — the repository always uses the CALLER's JWT, never the
# service role. A missing 0009 table maps to 503 (the UI hides the card),
# mirroring the digest-prefs contract. Preference VALUES never reach logs
# or telemetry.


def _prefs_out(row: dict | None) -> dict:
    row = row or {}
    return CopilotPreferencesOut(
        confirmed=bool(row.get("confirmed_at")),
        risk_tolerance=row.get("risk_tolerance"),
        investment_horizon=row.get("investment_horizon"),
        liquidity_need=row.get("liquidity_need"),
        concentration_limit=row.get("concentration_limit"),
        margin_limit=row.get("margin_limit"),
        metadata=row.get("metadata") or {},
        confirmed_at=row.get("confirmed_at"),
        updated_at=row.get("updated_at"),
    ).model_dump()


@router.get(
    "/preferences",
    summary="The caller's confirmed Copilot preferences (empty = no memory)",
    response_model=Envelope[CopilotPreferencesOut],
)
def copilot_preferences_get(request: Request, user: AuthedUser = Depends(require_user)):
    started = time.perf_counter()
    from ...services import copilot_preferences as prefs

    try:
        row = prefs.get_row(user.access_token, user.id)
    except Exception as exc:  # noqa: BLE001
        if prefs.table_missing(exc):
            raise service_unavailable("Copilot preferences are not provisioned yet.") from None
        _log.warning("copilot.preferences.get_failed err=%s", type(exc).__name__)
        raise service_unavailable("Copilot preferences are temporarily unavailable.") from None
    return ok(_prefs_out(row), request=request, started_at=started)


@router.put(
    "/preferences",
    summary="Explicitly CONFIRM (save) Copilot preferences — the only write path",
    response_model=Envelope[CopilotPreferencesOut],
)
def copilot_preferences_put(
    body: CopilotPreferencesIn,
    request: Request,
    user: AuthedUser = Depends(require_user),
):
    started = time.perf_counter()
    from ...services import copilot_preferences as prefs

    try:
        row = prefs.upsert_confirmed(user.access_token, user.id, body.model_dump())
    except Exception as exc:  # noqa: BLE001
        if prefs.table_missing(exc):
            raise service_unavailable("Copilot preferences are not provisioned yet.") from None
        _log.warning("copilot.preferences.put_failed err=%s", type(exc).__name__)
        raise service_unavailable("Copilot preferences are temporarily unavailable.") from None
    # Cached /ask answers folded the OLD preference evidence — invalidate them.
    from ...services.ai_cache import bump_user_generation

    bump_user_generation(user.id)
    return ok(_prefs_out(row), request=request, started_at=started)


@router.delete(
    "/preferences",
    summary="Completely clear the caller's Copilot preferences",
    response_model=Envelope[CopilotPreferencesCleared],
)
def copilot_preferences_delete(request: Request, user: AuthedUser = Depends(require_user)):
    started = time.perf_counter()
    from ...services import copilot_preferences as prefs

    try:
        prefs.clear(user.access_token, user.id)
    except Exception as exc:  # noqa: BLE001
        if prefs.table_missing(exc):
            raise service_unavailable("Copilot preferences are not provisioned yet.") from None
        _log.warning("copilot.preferences.delete_failed err=%s", type(exc).__name__)
        raise service_unavailable("Copilot preferences are temporarily unavailable.") from None
    # Erasure must also unreference cached answers that cited the preference.
    from ...services.ai_cache import bump_user_generation

    bump_user_generation(user.id)
    return ok(CopilotPreferencesCleared().model_dump(), request=request, started_at=started)


# ── proactive insights (Copilot PR4) ─────────────────────────────────


@router.get(
    "/insights",
    summary="Deterministic proactive insights — material changes only, no advice",
    response_model=Envelope[InsightsOut],
)
def copilot_insights_endpoint(request: Request, user: AuthedUser = Depends(require_user)):
    """Server-computed, deterministic, credit-free. Materiality thresholds +
    one-per-kind dedup + stable episode ids (client dismissal survives while a
    condition persists). Thin data → only the data-quality insight. FAIL-SOFT:
    any internal failure degrades to an empty list, never a 500."""
    started = time.perf_counter()
    from ...services.copilot_insights import build_insights

    try:
        out = build_insights(user)
    except Exception as exc:  # noqa: BLE001 - insights are a nice-to-have
        _log.warning("copilot.insights_failed err=%s", type(exc).__name__)
        out = InsightsOut(insights=[], portfolio_available=False)
    return ok(out.model_dump(), request=request, started_at=started)
