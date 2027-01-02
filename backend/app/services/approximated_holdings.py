"""Which holdings the risk report can only approximate, and how it does that.

A holding without usable prices counts as cash, and the others stand in for one that
is too new. Both can make an account look calmer than it is, so they are named next to
the figures, and no figure they could hide a risk from is read as low.

Pure. It describes the report's rules (docs/score-new-listings-2026-12.md) and changes
none of its figures.
"""

from __future__ import annotations

from typing import Collection, Iterable, Optional

from ..schemas.risk import ApproximatedHolding, ApproximationsOut
from .account_valuation import AccountValue, ValuedHolding

# Together under 5% of the assets they cannot hide much, whatever they do.
_SMALL_SHARE = 0.05

_EXPLANATIONS = {
    "counted_as_cash": (
        "No usable price history, so it is counted as cash here. Cash does not fall, so your "
        "real risk may be higher than these figures."
    ),
    "others_stand_in": (
        "Only {days} trading days of prices so far. The rest of the account stands in for it, so "
        "its own swings are not in these figures. The stress test assumes it moves with the market."
    ),
    "others_stand_in_before_listing": (
        "Only {days} trading days of prices. For the days before, the rest of the account stands "
        "in. How it would have moved then is unknown."
    ),
    "history_starts_at_listing": (
        "Only {days} trading days of prices, and the rest of the account cannot stand in for the "
        "days before. The report starts at its listing, so earlier market falls are missing."
    ),
    "last_close_used": (
        "No current price. These figures use its last close, from {last}. What it is worth now is "
        "unknown."
    ),
    "left_out": "No usable price, so it is in none of these figures. Its risk is unknown.",
    "option_unpriced": (
        "No market price for this option. What it is worth is unknown, and these figures may "
        "leave out its risk."
    ),
}
_OPTION_MODELLED = (
    "No market price for this option, so what it is worth is unknown. Its risk is counted in "
    "these figures with a modelled price."
)


def approximated_holdings(
    value: AccountValue, report, in_figures: Iterable[str], modelled: Collection[str] = ()
) -> Optional[ApproximationsOut]:
    """``report`` is the engine's ``RiskReport``, ``in_figures`` the tickers it was given,
    ``modelled`` the options without a market price whose risk was counted all the same.
    None when every holding has its own prices for the whole window."""
    given = set(in_figures)
    total = float(value.gross_assets) if value.gross_assets else None
    rows = []
    for holding in value.holdings:
        found = _approximation(holding, report, given)
        if found is None:
            continue
        reason, treatment = found
        worth = None if holding.value is None else float(holding.value)
        rows.append(
            ApproximatedHolding(
                ticker=holding.ticker,
                reason=reason,
                treatment=treatment,
                explanation=(
                    _OPTION_MODELLED if holding.ticker in modelled else _EXPLANATIONS[treatment]
                ).format(days=report.own_days.get(holding.ticker), last=holding.last_price_date),
                market_value=worth,
                share_of_assets=None if worth is None or not total else abs(worth) / total,
                trading_days=report.own_days.get(holding.ticker),
            )
        )
    if not rows:
        return None
    # An unknown value comes first: nobody can say how much it matters.
    rows.sort(key=lambda r: (r.market_value is not None, -abs(r.market_value or 0)))
    shares = [r.share_of_assets for r in rows]
    together = None if None in shares else sum(shares)
    return ApproximationsOut(
        holdings=rows,
        share_of_assets=together,
        low_readings_withheld=together is None or together >= _SMALL_SHARE,
    )


def _approximation(holding: ValuedHolding, report, given: set[str]):
    ticker = holding.ticker
    if holding.kind == "option":
        return ("no_price", "option_unpriced") if holding.gap else None
    if ticker in report.unusable:
        return "no_price", "counted_as_cash"
    if ticker not in given:
        return "no_price", "left_out"
    if ticker in report.too_new:
        return "short_history", "others_stand_in"
    if holding.gap:
        return "no_price", "last_close_used"
    stood_in = report.listed_recently.get(ticker)
    if stood_in is None:
        return None
    return "before_listing", (
        "others_stand_in_before_listing" if stood_in else "history_starts_at_listing"
    )
