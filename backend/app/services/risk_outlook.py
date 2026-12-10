"""Plain-language outlook: what a bad day, week or month could cost, and how far
the account is from a margin call.

Pure assembly over numbers the score already produced; no fetching, no LLM.

**What the volatility is measured on.** The score's ``annual_volatility`` is the
deviation of the account's daily return *on net equity*: stocks, funds and cash
(cash at a constant rate) weighted by value, then multiplied by
gross assets / net equity. It therefore already contains margin and cash and
must not be levered again. It excludes option contracts, so the dollar figures
use the equity without option value too (``equity_ex_options``).

**The swing.** Zero-drift normal scaling, ``sigma * sqrt(days / 252)``. One
standard deviation either way covers about 2 in 3 outcomes; 1.645 standard
deviations to the downside is exceeded about 1 time in 20.
"""

from __future__ import annotations

import math
from typing import Optional

from ..schemas.risk import MarginDistanceOut, RiskOutlookOut, SwingOut, SwingUnavailableReason
from .leverage import MAX_LEVERAGE
from .margin import MAINTENANCE_FRACTION, margin_cushion

_TRADING_DAYS = 252
_ONE_IN_TWENTY = 1.645
_HORIZONS = (1, 5, 21)  # trading days: a day, a week, a month

_NORMAL_NOTE = (
    "Assumes ordinary, bell-curve price moves and no average gain or loss. "
    "Real markets have fatter tails, so the worst periods can be worse than this."
)
_OPTIONS_NOTE = (
    "Option contracts are not included in these swings. They can lose or gain "
    "much faster than the stocks and funds counted here."
)
_UNPRICED_NOTE = "Some holdings had no usable price and are left out."
_MARGIN_NOTE = (
    f"The margin estimate uses a generic {MAINTENANCE_FRACTION:.0%} requirement and assumes "
    "all holdings fall by the same percentage. Your broker's real requirement can be "
    "higher and can differ for each security."
)


def build_risk_outlook(
    *,
    annual_volatility: Optional[float],
    leverage: Optional[float],
    data_supported: bool,
    securities: float,
    equity_ex_options: float,
    margin_loan: float,
    has_options: bool,
    has_unpriced: bool,
) -> RiskOutlookOut:
    """Assemble the outlook.

    ``data_supported`` is the shared confidence gate (``directional_allowed``).
    ``securities`` is the market value of priced holdings, without cash or
    options; ``equity_ex_options`` is that plus cash minus the loan.
    """
    reason = _swing_unavailable_reason(
        annual_volatility=annual_volatility,
        leverage=leverage,
        data_supported=data_supported,
        equity=equity_ex_options,
        margin_loan=margin_loan,
        has_unpriced=has_unpriced,
    )
    swings = (
        [
            _swing(days, annual_volatility, equity_ex_options, has_loan=margin_loan > 0)
            for days in _HORIZONS
        ]
        if reason is None
        else []
    )
    margin = _margin_distance(
        securities=securities,
        equity=equity_ex_options,
        margin_loan=margin_loan,
        bad_month_usd=swings[-1].bad_usd if swings else None,
        has_options=has_options,
        has_unpriced=has_unpriced,
    )

    notes: list[str] = []
    if swings:
        notes.append(_NORMAL_NOTE)
        if has_options:
            notes.append(_OPTIONS_NOTE)
        if has_unpriced:
            notes.append(_UNPRICED_NOTE)
    if margin.decline_to_call_pct is not None:
        notes.append(_MARGIN_NOTE)

    return RiskOutlookOut(
        basis_value=equity_ex_options if swings else None,
        swings=swings,
        swings_unavailable_reason=reason,
        margin=margin,
        notes=notes,
    )


def _swing_unavailable_reason(
    *,
    annual_volatility: Optional[float],
    leverage: Optional[float],
    data_supported: bool,
    equity: float,
    margin_loan: float,
    has_unpriced: bool,
) -> Optional[SwingUnavailableReason]:
    # With a loan against holdings we cannot price, both equity and leverage are
    # wrong, so this is decided before equity is judged thin.
    if has_unpriced and margin_loan > 0:
        return "unpriced_holdings"
    # At the leverage cap the volatility is clamped and understates the risk.
    if equity <= 0 or (leverage is not None and leverage >= MAX_LEVERAGE):
        return "thin_equity"
    if not data_supported or annual_volatility is None or not math.isfinite(annual_volatility):
        return "low_confidence"
    return None


def _swing(days: int, annual_volatility: float, equity: float, *, has_loan: bool) -> SwingOut:
    typical = annual_volatility * math.sqrt(days / _TRADING_DAYS)
    bad = _ONE_IN_TWENTY * typical
    if not has_loan:  # without borrowing, long holdings cannot lose more than everything
        bad = min(bad, 1.0)
    return SwingOut(
        horizon_days=days,
        typical_pct=typical,
        typical_usd=typical * equity,
        bad_pct=bad,
        bad_usd=bad * equity,
    )


def _margin_distance(
    *,
    securities: float,
    equity: float,
    margin_loan: float,
    bad_month_usd: Optional[float],
    has_options: bool,
    has_unpriced: bool,
) -> MarginDistanceOut:
    # Short options carry their own requirement even without a loan.
    if has_options:
        return MarginDistanceOut(status="unavailable", unavailable_reason="options")
    if margin_loan <= 0:
        return MarginDistanceOut(status="none")
    cushion = margin_cushion(securities=securities, net_equity=equity, margin_loan=margin_loan)
    decline = cushion.decline_to_call
    if has_unpriced or decline is None:
        return MarginDistanceOut(status="unavailable", unavailable_reason="unpriced_holdings")
    if decline >= 1:
        return MarginDistanceOut(status="covered_by_cash")
    if decline <= 0:
        return MarginDistanceOut(status="below_line", decline_to_call_pct=0.0)
    bad_month_fall = bad_month_usd / securities if bad_month_usd is not None else None
    return MarginDistanceOut(
        status=cushion.status,
        decline_to_call_pct=decline,
        bad_month_decline_pct=bad_month_fall,
        bad_month_reaches_line=(bad_month_fall >= decline if bad_month_fall is not None else None),
    )
