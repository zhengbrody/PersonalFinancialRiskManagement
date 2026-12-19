"""Review of a generic risk plan: show both sets of numbers, conclude nothing.

A plan saved through ``/risk/plans`` holds figures the browser sent, and so does
the review request. Neither says which prices, days or holdings produced them,
so a difference between them is not a change in the account. Plans with signed
evidence are recalculated instead: ``account_compare_save`` for an account
comparison, ``plan_metric_review`` for a Copilot one.
"""

from __future__ import annotations

import math
from typing import Any, Optional

_TRACKED = (
    "annual_volatility",
    "beta_to_benchmark",
    "cvar_95",
    "cvar_95_daily",
    "leverage",
    "max_drawdown",
    "overall_score",
    "sharpe_ratio",
    "top_holding_weight",
    "var_95",
    "var_95_daily",
)

_REASONS = {
    "source_not_verified": (
        "We can't confirm where this plan's starting numbers came from, so they can't be "
        "compared with today's."
    ),
    "method_changed": (
        "The score is calculated differently now than when this plan was saved, so the two "
        "can't be compared."
    ),
    "reviewed_separately": "This plan's numbers are kept in its saved comparison, not here.",
}
_NEXT_STEPS = {
    "reviewed_separately": "Open the saved comparison to review it against your account today.",
}
_RECALCULATE = "Run a new comparison to recalculate it from your account."


def _finite(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _extract(d: dict[str, Any], name: str) -> Optional[float]:
    """Read a metric from the top level OR a nested ``metrics`` block (the score
    response nests them), whichever is present."""
    if name in d:
        return _finite(d[name])
    inner = d.get("metrics")
    if isinstance(inner, dict) and name in inner:
        return _finite(inner[name])
    return None


def is_synthetic(blob: Any) -> bool:
    """True when a blob says its numbers came from the made-up demo returns."""
    if isinstance(blob, dict):
        return any(is_synthetic(v) for v in blob.values())
    if isinstance(blob, list):
        return any(is_synthetic(v) for v in blob)
    return blob == "synthetic_demo"


def build_review(
    baseline: dict[str, Any], current: dict[str, Any], *, evidence_on_file: bool = False
) -> dict[str, Any]:
    """Both sets of figures side by side (matches RiskPlanReviewOut)."""
    baseline, current = baseline or {}, current or {}
    metrics: list[dict[str, Any]] = []
    missing: list[str] = []
    for name in _TRACKED:
        before = _extract(baseline, name)
        if before is None:
            continue  # not part of this plan's baseline
        after = _extract(current, name)
        if after is None:
            missing.append(name)
        metrics.append(
            {"metric": name, "baseline": before, "current": after, "delta": None, "improved": None}
        )
    versions = baseline.get("score_version"), current.get("score_version")
    if evidence_on_file:
        code = "reviewed_separately"
    elif all(versions) and versions[0] != versions[1]:
        code = "method_changed"
    else:
        code = "source_not_verified"
    return {
        "verdict": "inconclusive",
        "confidence": "low",
        "reason_code": code,
        "reason": _REASONS[code],
        "next_step": _NEXT_STEPS.get(code, _RECALCULATE),
        "metrics": metrics,
        "missing_data": missing,
    }
