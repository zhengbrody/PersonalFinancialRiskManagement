"""Deterministic top-risk alerts.

Pure Python — every alert's headline, severity, metric and suggested follow-up
question is derived from numbers the caller already computed. The LLM is NEVER
involved here (it only runs later if the user clicks an alert's "Ask Copilot"
CTA, which routes through the existing /copilot path). Mirrors risk_explain's
"numbers → labels" discipline so the proactive cards can never invent a figure.

Thresholds live here, documented in one place, so the rules are auditable.
"""

from __future__ import annotations

from ..schemas.risk_alerts import RiskAlert, RiskAlertsInput
from .risk_explain import (
    CONCENTRATION_HIGH,
    CONCENTRATION_NOTE,
    LEVERAGE_HIGH,
    LEVERAGE_NOTE,
    SECTOR_HIGH,
    SECTOR_NOTE,
    drawdown_loss,
    return_to_loss,
)

# ── tunable thresholds (the diagnosis shares the ones imported above) ───────
_STRESS_HIGH = 0.25  # ≥25% loss under the stress shock
_STRESS_MOD = 0.15
_VOL_HIGH = 0.30  # 30% annualized
_VOL_MOD = 0.22
_DD_HIGH = 0.45  # fall from a past high, as a positive fraction
_DD_MOD = 0.32

_SEVERITY_RANK = {"high": 3, "elevated": 2, "moderate": 1, "low": 0}

_OPTION_FLAG_LABEL = {
    "short_gamma": "net short gamma",
    "large_negative_theta": "heavy time decay (theta)",
    "concentrated_expiry": "clustered expiry",
    "high_single_underlying": "single-underlying concentration",
    "under_collateralized_short": "under-collateralized short",
    "uncovered_short_call": "uncovered short call",
    "missing_option_data": "incomplete option data",
}


def _pct(x: float) -> str:
    return f"{x * 100:.0f}%"


def _key(type_: str, severity: str, subject: str = "") -> str:
    """Stable episode id for the alert lifecycle. Includes the SUBJECT (ticker /
    sector / option flag) so distinct subjects are distinct episodes, and the
    severity so an escalation forms a new (unresolved) episode. Singleton alerts
    (margin/stress/volatility/drawdown apply to the whole book) carry no subject."""
    subj = (subject or "").strip()
    return f"{type_}:{subj}:{severity}" if subj else f"{type_}:{severity}"


def build_risk_alerts(inp: RiskAlertsInput, *, limit: int = 5) -> list[RiskAlert]:
    """Return the top-`limit` deterministic risk alerts, ranked by severity.
    At most one alert per type; only fires a type when its threshold is met."""
    alerts: list[RiskAlert] = []

    # ── single-name concentration ───────────────────────────────────────────
    cv = sorted(inp.component_var_pct, key=lambda r: r.pct, reverse=True)
    top = cv[0] if cv else None
    conc = inp.concentration
    name = top.ticker if top else (conc.top_holding_ticker if conc else None)
    weight = top.pct if top else (conc.top_holding_weight if conc else None)
    if name and weight is not None:
        sev = (
            "high"
            if weight >= CONCENTRATION_HIGH
            else "elevated" if weight >= CONCENTRATION_NOTE else None
        )
        if sev:
            alerts.append(
                RiskAlert(
                    type="concentration",
                    key=_key("concentration", sev, name),
                    severity=sev,
                    headline=(
                        f"{name} drives {_pct(weight)} of your risk"
                        if top
                        else f"{name} is {_pct(weight)} of your holdings"
                    ),
                    detail=f"A large part of any loss would come from {name}.",
                    metric=f"{_pct(weight)} of {'portfolio VaR' if top else 'holdings'}",
                    ask_copilot=f"Why is {name} the biggest risk in my portfolio?",
                )
            )

    # ── sector / theme concentration ────────────────────────────────────────
    if conc and conc.top_sector and conc.top_sector_weight is not None:
        w = conc.top_sector_weight
        sev = "high" if w >= SECTOR_HIGH else "elevated" if w >= SECTOR_NOTE else None
        if sev:
            alerts.append(
                RiskAlert(
                    type="sector",
                    key=_key("sector", sev, conc.top_sector),
                    severity=sev,
                    headline=f"{_pct(w)} of your book is in {conc.top_sector}",
                    detail=f"One sector shock to {conc.top_sector} moves most of your portfolio at once.",
                    metric=f"{_pct(w)} {conc.top_sector}",
                    ask_copilot=f"How concentrated is my {conc.top_sector} exposure?",
                )
            )

    # ── margin fragility ────────────────────────────────────────────────────
    if inp.leverage and inp.leverage > 1.0001:
        lev = inp.leverage
        sev = "high" if lev >= LEVERAGE_HIGH else "elevated" if lev >= LEVERAGE_NOTE else "moderate"
        cost = inp.margin_cost_annual
        cost_txt = f", costing ~{cost * 100:.1f}%/yr" if cost else ""
        alerts.append(
            RiskAlert(
                type="margin",
                key=_key("margin", sev),
                severity=sev,
                headline=f"You're running {lev:.1f}× leverage",
                detail=f"Margin amplifies losses{cost_txt}; a drawdown hits your equity ~{lev:.1f}× harder.",
                metric=f"{lev:.2f}× gross/equity",
                ask_copilot="Am I over-leveraged, and what happens to my margin in a selloff?",
            )
        )

    # ── stress loss ─────────────────────────────────────────────────────────
    # ``stress_loss`` is the report's signed return: a book that gains in the
    # scenario has nothing to warn about.
    stress = return_to_loss(inp.stress_loss)
    if stress is not None and stress >= _STRESS_MOD:
        sev = "high" if stress >= _STRESS_HIGH else "elevated"
        shock = inp.stress_market_shock
        shock_txt = (
            f"A {_pct(abs(shock))} market {'drop' if shock < 0 else 'rise'}"
            if shock
            else "The modelled market move"
        )
        worst = min(inp.stress_asset_losses, key=lambda r: r.loss_pct, default=None)
        worst_txt = f" {worst.ticker} falls the most." if worst and worst.loss_pct < 0 else ""
        alerts.append(
            RiskAlert(
                type="stress",
                key=_key("stress", sev),
                severity=sev,
                headline=f"{shock_txt} would cost about {_pct(stress)}",
                detail=f"That is a large loss for one market move.{worst_txt}",
                metric=f"-{_pct(stress)} in this scenario",
                ask_copilot="What would hurt my portfolio most in a crash?",
            )
        )

    # ── options exposure ────────────────────────────────────────────────────
    if inp.option_flags:
        flag = inp.option_flags[0]
        label = _OPTION_FLAG_LABEL.get(flag, flag.replace("_", " "))
        alerts.append(
            RiskAlert(
                type="options",
                key=_key("options", "elevated", flag),
                severity="elevated",
                headline=f"Options risk: {label}",
                detail="Your option positions carry a flagged exposure worth inspecting before expiry.",
                metric=label,
                # Phrased to route to the options_risk intent (avoids the
                # explain_metric 'explain'/'what is' triggers).
                ask_copilot="How risky are my options positions before expiry?",
            )
        )

    # ── volatility / drawdown (work even with score-only input) ─────────────
    if inp.annual_volatility is not None and inp.annual_volatility >= _VOL_MOD:
        sev = "elevated" if inp.annual_volatility >= _VOL_HIGH else "moderate"
        alerts.append(
            RiskAlert(
                type="volatility",
                key=_key("volatility", sev),
                severity=sev,
                headline=f"Large swings: about {_pct(inp.annual_volatility)} a year",
                detail="Your holdings move more than a typical broad stock fund.",
                metric=f"{_pct(inp.annual_volatility)} yearly volatility",
                ask_copilot="Why is my portfolio so volatile?",
            )
        )
    fall = drawdown_loss(inp.max_drawdown)
    if fall is not None and fall >= _DD_MOD:
        sev = "high" if fall >= _DD_HIGH else "elevated"
        alerts.append(
            RiskAlert(
                type="drawdown",
                key=_key("drawdown", sev),
                severity=sev,
                headline=f"Today's mix once fell {_pct(fall)} from its high",
                detail="That is the deepest fall in the price history we used. It could happen again.",
                metric=f"-{_pct(fall)} max drawdown",
                ask_copilot="How bad could my drawdown get?",
            )
        )

    alerts.sort(key=lambda a: _SEVERITY_RANK.get(a.severity, 0), reverse=True)
    return alerts[:limit]
