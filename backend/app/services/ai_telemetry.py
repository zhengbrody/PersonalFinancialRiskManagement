"""One place to record an AI call's full telemetry.

Principle 6 of the upgrade brief: every AI call logs tokens_in/out, cost_usd,
latency_ms, model, cache_hit, and input_hash for the owner dashboard. The
scalar cost fields go in the dedicated ``usage_events`` columns (so credits
deplete + the existing dashboard aggregates them); the richer signals
(latency_ms / cache_hit / input_hash) ride along in the ``metadata`` jsonb —
no migration needed. Never raises: telemetry must not break a user action.
"""

from __future__ import annotations

import hashlib
import logging

_log = logging.getLogger(__name__)

# Fixed prompt scaffold of the explain surfaces, in tokens (rough).
_EXPLAIN_SYSTEM_TOKENS = 900


def input_hash(text: str) -> str:
    """Stable short hash of an LLM input — lets the dashboard spot
    cache-worthy repeats without storing the prompt itself."""
    return hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()[:16]


def record_ai_call(
    user_id: str,
    kind: str,
    *,
    llm: object,
    tokens_in: int,
    tokens_out: int,
    latency_ms: float | None = None,
    cache_hit: bool = False,
    input_hash: str | None = None,
    eval_metadata: dict | None = None,
) -> None:
    """Record one AI call's cost + latency + optional quality-eval signals.

    ``llm`` is the callable the request used. The provider and model come from
    what it actually called (``llm_client.served_by``), never from a constant at
    the call site: a hardcoded model priced every DeepSeek call as Claude. When
    it reached no provider the row says so (model ``none``, zero tokens, zero
    cost) instead of charging for an answer a template wrote.

    ``eval_metadata`` (from ``ai_eval.eval_signals``) carries privacy-safe scalar
    flags — intent / tool_turn_count / answer_grounded / invented_number_detected
    / direct_advice_detected / fallback_used — for monitoring the assistant over
    time. It rides the existing ``usage_events.metadata`` jsonb (no migration).
    """
    try:
        from libs.billing.costs import estimate_cost_usd
        from libs.billing.usage import record_event

        from .llm_client import served_by

        served = served_by(llm)
        if served is None:
            provider, model, tokens_in, tokens_out, cost = None, "none", 0, 0, 0.0
        else:
            provider, model = served
            cost = estimate_cost_usd(provider, model, tokens_in=tokens_in, tokens_out=tokens_out)
        metadata: dict = {"cache_hit": bool(cache_hit), "input_hash": input_hash}
        if latency_ms is not None:
            metadata["latency_ms"] = round(float(latency_ms), 1)
        if eval_metadata:
            metadata.update(eval_metadata)
        record_event(
            user_id,
            kind,
            provider=provider,
            model=model,
            tokens_in=int(tokens_in),
            tokens_out=int(tokens_out),
            cost_usd=cost,
            metadata=metadata,
        )
    except Exception:  # noqa: BLE001 - telemetry never breaks the action
        _log.warning("ai_telemetry.record_failed kind=%s", kind)


def within_spend_limit(user_id: str, email: str | None) -> bool:
    """False once the platform's daily or monthly AI spend limit is reached.

    The free explanations have no per-user gate, and their cost counts towards
    the shared limit. Without this check one account could spend the whole
    day's limit on them and lock everyone out of the paid surfaces. A caller
    that gets False uses its deterministic template. An unreadable ledger also
    answers False, as it does for every other cost control: the template is a
    complete answer, an unbounded bill is not.
    """
    try:
        from libs.billing.usage import check_spend_limit

        check_spend_limit(user_id, email=email)
        return True
    except Exception as exc:  # noqa: BLE001 - CostLimitExceeded or a failed read
        _log.info("ai_telemetry.explanation_uses_template reason=%s", type(exc).__name__)
        return False


def record_explanation(
    user_id: str, kind: str, *, llm: object, request: object, response: object
) -> None:
    """Record a free explanation (risk / options): the user is not charged for
    it, the owner still sees what it cost. Token counts are estimated from the
    two payloads plus the fixed system prompt. Never raises."""
    try:
        import json

        from libs.billing.costs import estimate_tokens

        def _size(model: object) -> int:
            dump = getattr(model, "model_dump", None)
            return estimate_tokens(json.dumps(dump() if dump else model, default=str))

        record_ai_call(
            user_id,
            kind,
            llm=llm,
            tokens_in=_size(request) + _EXPLAIN_SYSTEM_TOKENS,
            tokens_out=_size(response),
        )
    except Exception:  # noqa: BLE001 - telemetry never breaks the action
        _log.warning("ai_telemetry.record_failed kind=%s", kind)
