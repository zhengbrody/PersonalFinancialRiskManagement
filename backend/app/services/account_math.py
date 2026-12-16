"""The one definition of "every stock and fund moves by X% at once".

Used by the account overview and by both sides of a comparison, so Today and
the simulation can never disagree about the same move. Pure Decimal arithmetic:
the contributions add up to the total to the cent.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


def usd(value: Decimal) -> float:
    """Cents, for display and storage. ``+ 0.0`` turns a negative zero into zero."""
    return float(round(value, 2)) + 0.0


@dataclass(frozen=True)
class ShockResult:
    pnl: Decimal
    by_ticker: dict[str, Decimal]


def parallel_shock(market_values: dict[str, Decimal], shock_pct: float) -> ShockResult:
    """Signed result of one equal price move on ``market_values``.

    Not a market-index move: no beta. Cash and the loan are not in
    ``market_values`` and do not move."""
    rate = Decimal(str(shock_pct))
    by_ticker = {ticker: value * rate for ticker, value in market_values.items()}
    return ShockResult(pnl=sum(by_ticker.values(), Decimal(0)), by_ticker=by_ticker)


def limit_remaining(pnl: Decimal, limit: Decimal | None) -> Decimal | None:
    """Room under the user's own loss limit. Negative: over it. A gain uses none."""
    if limit is None:
        return None
    return limit - max(Decimal(0), -pnl)
