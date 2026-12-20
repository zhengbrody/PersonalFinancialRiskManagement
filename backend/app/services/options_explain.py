"""Options risk explanation, rendered from the already-computed option exposure.

``build_skeleton`` derives severity, findings and things to check from the
exposure and its flags. All text is written here from the flag CODE and the
numeric exposure fields: the flag's own ``detail`` string comes back from the
client and is never printed. A model, when the user asks for one, only picks the
order, the phrasing and the first caveat by id (see ``risk_explain``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

from ..schemas.options import (
    OptionExplainAction,
    OptionExplainInput,
    OptionExplainOutput,
    OptionExposureOut,
)
from .risk_explain import Choice, ask_for_choice, fmt_usd, safe_ticker

# Part of the cache key. Raise it whenever the rules or the wording change.
EXPLAIN_VERSION = "options-explain-2"

_DISCLAIMER = "Educational, not financial advice."
_SEVERITY_RANK = {"high": 0, "watch": 1, "info": 2}

# Flag code → (title, what to check).
_CHECKS: dict[str, tuple[str, str]] = {
    "uncovered_short_call": (
        "Check the coverage of your sold calls",
        "Each sold call needs 100 shares or a bought call behind it. Compare that with what you hold.",
    ),
    "under_collateralized_short": (
        "Check the cash behind your sold options",
        "Confirm with your broker how much cash an assignment would take.",
    ),
    "short_gamma": (
        "See how fast losses grow",
        "Use the stress grid below to compare a small price move with a large one.",
    ),
    "large_negative_theta": (
        "Compare the time cost with your plan",
        "Check how long you expect to hold, and what that many days would cost.",
    ),
    "concentrated_expiry": (
        "Look at what happens on that date",
        "Check the cash and shares you would need if every contract on that date is exercised.",
    ),
    "high_single_underlying": (
        "Look at that one name",
        "Use the stress grid below to see what a large move in it would do.",
    ),
    "missing_option_data": (
        "Complete the missing prices",
        "Open Holdings and check the contract details, or add a price from your broker.",
    ),
}


@dataclass(frozen=True)
class Skeleton:
    severity: str
    primary_driver: str
    findings: dict[str, str] = field(default_factory=dict)  # code → text, worst first
    actions: list[OptionExplainAction] = field(default_factory=list)
    caveats: dict[str, str] = field(default_factory=dict)


def _finding(code: str, severity: str, e: OptionExposureOut) -> str:
    if code == "uncovered_short_call":
        return (
            "Uncovered short call: some sold calls have no shares or bought calls behind them, "
            "so the possible loss has no upper limit."
            if severity == "high"
            else "Some sold calls could be uncovered. We could not confirm the shares behind them, "
            "and without those the possible loss has no upper limit."
        )
    if code == "under_collateralized_short":
        return (
            f"Your sold options could need about {fmt_usd(e.short_collateral_estimate)} if "
            "assigned, which is large next to your account value."
        )
    if code == "short_gamma":
        return "You are short gamma: losses speed up as the share price moves."
    if code == "large_negative_theta":
        cost = f" about {fmt_usd(-e.net_theta)} a day" if e.net_theta < 0 else ""
        return f"Time is working against you, costing{cost or ' value'} while prices stand still."
    if code == "concentrated_expiry":
        return "Most of your option exposure ends on a single date."
    if code == "high_single_underlying":
        rows = e.underlying_exposure
        top = max(rows, key=lambda r: abs(r.net_notional)) if rows else None
        name = safe_ticker(top.underlying) if top else "One holding"
        return f"{name} accounts for most of your option exposure."
    if code == "missing_option_data":
        return "Some contracts have no live price. Their figures are estimates or are left out."
    return ""


def build_skeleton(payload: OptionExplainInput) -> Skeleton:
    e = payload.exposure
    flags = sorted(e.flags, key=lambda f: _SEVERITY_RANK.get(f.severity, 9))

    if any(f.severity == "high" for f in flags):
        severity = "high"
    elif any(f.severity == "watch" for f in flags):
        severity = "elevated"
    elif e.net_gamma < 0 or e.net_theta < 0:
        severity = "moderate"
    else:
        severity = "low"

    findings: dict[str, str] = {}
    actions: list[OptionExplainAction] = []
    for f in flags:
        if f.code not in _CHECKS or f.code in findings:
            continue
        findings[f.code] = _finding(f.code, f.severity, e)
        title, next_step = _CHECKS[f.code]
        actions.append(
            OptionExplainAction(title=title, reason=findings[f.code], next_step=next_step)
        )
    if flags and not findings:
        driver = "Your options carry a warning. See the list below."
    elif findings:
        driver = next(iter(findings.values()))
    else:
        driver = (
            "Your option exposure looks balanced: no uncovered or concentrated risk stands out."
        )
    return Skeleton(
        severity=severity,
        primary_driver=driver,
        findings=findings,
        actions=actions,
        caveats={
            "model": "Option figures are model estimates. Contracts marked as modelled have no live price.",
            "not_advice": _DISCLAIMER,
        },
    )


_HEADLINES = {
    "direct": "{severity} option risk. {driver}",
    "learn": "{severity} option risk. The main thing to understand: {driver}",
}


def render_template(skeleton: Skeleton, choice: Optional[Choice] = None) -> OptionExplainOutput:
    codes = list(skeleton.findings)
    caveats = dict(skeleton.caveats)
    if choice:
        codes = [*choice.order, *(c for c in codes if c not in choice.order)]
        if choice.caveat:
            caveats = {choice.caveat: caveats[choice.caveat], **caveats}
    headline = _HEADLINES[choice.style if choice else "direct"]
    return OptionExplainOutput(
        severity=skeleton.severity,
        headline=headline.format(
            severity=skeleton.severity.capitalize(), driver=skeleton.primary_driver
        ),
        summary_bullets=[skeleton.findings[c] for c in codes[:4]] or [skeleton.primary_driver],
        suggested_actions=skeleton.actions,
        caveats=list(caveats.values()),
        ai_generated=choice is not None,
    )


def explain(
    payload: OptionExplainInput,
    *,
    llm_callable: Optional[Callable[..., str]] = None,
) -> OptionExplainOutput:
    """Deterministic without ``llm_callable``. With one, the model is asked only
    when there are at least two findings to order."""
    skeleton = build_skeleton(payload)
    choice = None
    if llm_callable is not None and len(skeleton.findings) > 1:
        choice = ask_for_choice(
            llm_callable,
            findings=skeleton.findings,
            styles=list(_HEADLINES),
            caveats=skeleton.caveats,
        )
    return render_template(skeleton, choice)
