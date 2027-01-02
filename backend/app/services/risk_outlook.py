"""Plain-language outlook: what a bad day, week or month could cost, and how far
the account is from a margin call.

Pure assembly over numbers the score already produced; no fetching, no LLM.

**What the volatility is measured on.** The score's ``annual_volatility`` is the
deviation of the account's daily return *on net equity* at the last close:
stocks, funds and cash weighted by value, times ``leverage`` (gross assets / net
equity). Dividing by that leverage and multiplying by today's gross assets gives
today's dollar swing, so closing and intraday prices are never mixed. Option
contracts are outside all of it.

**The swing.** Zero-drift normal scaling, ``sigma * sqrt(days / 252)``. One
standard deviation either way covers about 2 in 3 outcomes; 1.645 standard
deviations to the downside is exceeded about 1 time in 20.
"""

from __future__ import annotations

import math
from typing import Optional

from ..schemas.risk import MarginDistanceOut, RiskOutlookOut, SwingOut, SwingUnavailableReason
from .leverage import MAX_LEVERAGE
from .margin import MAINTENANCE_FRACTION, UnavailableReason, margin_cushion

_TRADING_DAYS = 252
_ONE_IN_TWENTY = 1.645
_HORIZONS = (1, 5, 21)  # trading days: a day, a week, a month
_MIN_OBSERVATIONS = 60  # the score calls annualized figures low-confidence below this

_NORMAL_NOTE = (
    "Assumes ordinary, bell-curve price moves and no average gain or loss. "
    "Real markets have fatter tails, so the worst periods can be worse than this."
)
_MARGIN_NOTE = (
    f"The margin estimate uses a generic {MAINTENANCE_FRACTION:.0%} requirement and assumes "
    "all holdings fall by the same percentage. Your broker's real requirement can be "
    "higher and can differ for each security."
)


def build_risk_outlook(
    *,
    annual_volatility: Optional[float],
    leverage: Optional[float],
    observations: Optional[int],
    data_supported: bool,
    history_complete: bool,
    securities: float,
    cash: float,
    margin_loan: float,
    has_options: bool,
    margin_unavailable: Optional[UnavailableReason],
    timing_note: Optional[str] = None,
) -> RiskOutlookOut:
    """Assemble the outlook.

    ``data_supported`` is the shared confidence gate (``directional_allowed``).
    ``history_complete`` means every holding is priced and inside the volatility.
    ``securities`` is the market value of priced holdings, without cash or options.
    ``timing_note`` says the prices are from different days or too old. The
    swings stay, as rough figures; how close the loan is to a margin call is a
    statement about one moment, so it is not made.
    """
    equity = securities + cash - margin_loan
    reason: Optional[SwingUnavailableReason] = None
    swings: list[SwingOut] = []
    if not history_complete:
        reason = "missing_history"
    # At the leverage cap the volatility is clamped and understates the risk.
    elif equity <= 0 or (leverage is not None and leverage >= MAX_LEVERAGE):
        reason = "options" if has_options else "thin_equity"
    elif (
        not data_supported
        or (observations or 0) < _MIN_OBSERVATIONS
        or not leverage
        or not annual_volatility
        or not math.isfinite(annual_volatility)
    ):
        reason = "low_confidence"
    else:
        annual_usd = annual_volatility / leverage * (securities + cash)
        swings = [_swing(days, annual_usd, equity, max_loss=securities) for days in _HORIZONS]

    margin = _margin_distance(
        securities=securities,
        equity=equity,
        margin_loan=margin_loan,
        bad_month_usd=swings[-1].bad_usd if swings else None,
        unavailable=margin_unavailable,
        one_moment=timing_note is None,
    )
    notes = [_NORMAL_NOTE] if swings else []
    if timing_note:
        notes.insert(0, f"{timing_note} {_rough(margin.status, margin_unavailable)}")
    if margin.decline_to_call_pct is not None:
        notes.append(_MARGIN_NOTE)
    return RiskOutlookOut(
        basis_value=equity if swings else None,
        swings=swings,
        swings_unavailable_reason=reason,
        excludes_options=bool(swings) and has_options,
        margin=margin,
        notes=notes,
    )


def _rough(margin_status: str, margin_unavailable: Optional[UnavailableReason]) -> str:
    if margin_status == "unavailable" and margin_unavailable is None:
        return "These dollar figures are rough, and the distance to a margin call is not estimated."
    return "These dollar figures are rough."


def _swing(days: int, annual_usd: float, equity: float, *, max_loss: float) -> SwingOut:
    sigma = annual_usd * math.sqrt(days / _TRADING_DAYS)
    typical = min(sigma, max_loss)
    bad = min(_ONE_IN_TWENTY * sigma, max_loss)
    return SwingOut(
        horizon_days=days,
        typical_pct=typical / equity,
        typical_usd=typical,
        bad_pct=bad / equity,
        bad_usd=bad,
    )


def _margin_distance(
    *,
    securities: float,
    equity: float,
    margin_loan: float,
    bad_month_usd: Optional[float],
    unavailable: Optional[UnavailableReason],
    one_moment: bool,
) -> MarginDistanceOut:
    if unavailable:
        return MarginDistanceOut(status="unavailable", unavailable_reason=unavailable)
    cushion = margin_cushion(securities=securities, net_equity=equity, margin_loan=margin_loan)
    decline = cushion.decline_to_call
    if decline is None:
        return MarginDistanceOut(status="none" if cushion.status == "none" else "unavailable")
    if decline >= 1:
        return MarginDistanceOut(status="covered_by_cash")  # whatever the prices are
    if not one_moment:
        return MarginDistanceOut(status="unavailable")
    if decline <= 0:
        return MarginDistanceOut(status="below_line", decline_to_call_pct=0.0)
    if bad_month_usd is None:
        return MarginDistanceOut(status=cushion.status, decline_to_call_pct=decline)
    bad_month_fall = bad_month_usd / securities
    reaches = bad_month_fall >= decline
    return MarginDistanceOut(
        # A large cushion is no comfort when this book's own bad month crosses it.
        status="bad_month_reaches" if reaches else cushion.status,
        decline_to_call_pct=decline,
        bad_month_decline_pct=bad_month_fall,
        bad_month_reaches_line=reaches,
    )
