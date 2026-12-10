"""Realized P&L and account return from saved transactions. Pure: no I/O.

**Realized P&L** matches closing trades to opening lots first-in, first-out.
FIFO is used deliberately: the ledger records a date but no time of day, and a
FIFO sale reaches that day's purchases only after every older lot is gone, so
buying before or after selling on the same day gives the same result. A security whose history is not complete enough to know
what was paid is left out entirely and named, never estimated. It is not a tax
figure: wash sales and other adjustments are not modelled.

**Account return** is money-weighted: the one growth rate that turns the dated
deposits and withdrawals into today's account value. It is meaningful only if
the saved history is the WHOLE history of the account, so it is withheld unless
replaying that history reproduces the holdings and cash the user has saved.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Iterable, Optional

# Share residue left by a broker's own fractional rounding.
_SHARE_EPS = 1e-4
# Saved cash may differ from replayed cash by this much and still reconcile.
_CASH_TOLERANCE_USD = 25.0
_CASH_TOLERANCE_FRACTION = 0.005
_MIN_PERIOD_DAYS = 30
_DAYS_PER_YEAR = 365.0

Event = dict[str, Any]
# ("AAPL",) for a stock; ("AAPL", "call", 150.0, "2026-01-16") for a contract.
Security = tuple


@dataclass
class _Lot:
    quantity: float
    # Signed cash per unit when opened (bought: negative, sold short:
    # positive). None when the history does not state it.
    cash: Optional[float]


@dataclass
class _Position:
    """One security held in one direction. ``sign`` is +1 long, -1 short."""

    sign: int
    lots: deque[_Lot] = field(default_factory=deque)
    gains: dict[int, float] = field(default_factory=lambda: defaultdict(float))
    problem: Optional[str] = None  # why its P&L cannot be established

    @property
    def quantity(self) -> float:
        total = sum(lot.quantity for lot in self.lots)
        return total if total > _SHARE_EPS else 0.0

    def open(self, quantity: float, cash: Optional[float]) -> None:
        self.lots.append(_Lot(quantity, cash))

    def close(
        self, quantity: float, cash: Optional[float], year: int, *, realize: bool = True
    ) -> None:
        """Take ``quantity`` from the oldest lots, booking the gain in ``year``."""
        left = quantity
        while left > _SHARE_EPS and self.lots:
            lot = self.lots[0]
            taken = min(left, lot.quantity)
            if realize:
                if lot.cash is None or cash is None:
                    self.problem = self.problem or "cost_unknown"
                else:
                    self.gains[year] += taken * (lot.cash + cash)
            lot.quantity -= taken
            left -= taken
            if lot.quantity <= 1e-9:
                self.lots.popleft()
        if left > _SHARE_EPS:
            # More left than this history ever shows arriving.
            self.problem = "history_starts_mid_position"

    def split(self, change: float) -> None:
        before = sum(lot.quantity for lot in self.lots)
        if before <= _SHARE_EPS or before + change <= _SHARE_EPS:
            self.problem = "history_starts_mid_position"
            return
        factor = (before + change) / before
        for lot in self.lots:
            lot.quantity *= factor
            lot.cash = None if lot.cash is None else lot.cash / factor


# Within a day, after any split: openings before everything else.
_ORDER = {
    "buy": 1,
    "share_grant": 1,
    "shares_transferred_in": 1,
    "option_buy_to_open": 1,
    "option_sell_to_open": 1,
}
_LONG_CLOSES = {"option_sell_to_close", "option_exercised"}
_SHORT_CLOSES = {"option_buy_to_close", "option_assigned"}


@dataclass(frozen=True)
class Replay:
    """The state a transaction history implies."""

    positions: dict[tuple[Security, int], _Position]
    cash: float
    # A trade with no stated cash amount: the cash total cannot be trusted.
    cash_complete: bool
    has_share_transfers: bool
    flows: list[tuple[date, float]]


def _security(event: Event) -> Security:
    if event["kind"].startswith("option_"):
        return (
            event["ticker"],
            event["option_type"],
            float(event["strike"]),
            str(event["expiry"]),
        )
    return (event["ticker"],)


def _per_unit(event: Event) -> Optional[float]:
    if event.get("amount") is None:
        return None
    return float(event["amount"]) / float(event["quantity"])


def replay(events: Iterable[Event]) -> Replay:
    positions: dict[tuple[Security, int], _Position] = {}
    cash = 0.0
    cash_complete = True
    transfers = False
    flows: list[tuple[date, float]] = []

    def position(security: Security, sign: int) -> _Position:
        return positions.setdefault((security, sign), _Position(sign))

    for day, todays in _by_day(events):
        splits: dict[Security, float] = defaultdict(float)
        for event in todays:
            kind = event["kind"]
            amount = event.get("amount")
            if amount is not None:
                cash += float(amount)
            if kind in ("deposit", "withdrawal"):
                flows.append((day, float(amount)))
            elif kind == "split":
                # A reverse split arrives as a removal and an addition: net them.
                splits[_security(event)] += float(event["quantity"])
            elif kind.startswith("shares_transferred"):
                transfers = True
        for security, change in splits.items():
            position(security, 1).split(change)

        for event in sorted(todays, key=lambda e: _ORDER.get(e["kind"], 2)):
            kind = event["kind"]
            if kind in ("buy", "sell") or kind in _TRADED_OPTIONS:
                cash_complete = cash_complete and event.get("amount") is not None
            _apply(event, position, positions, day.year)

    return Replay(positions, round(cash, 2), cash_complete, transfers, flows)


_TRADED_OPTIONS = {
    "option_buy_to_open",
    "option_sell_to_close",
    "option_sell_to_open",
    "option_buy_to_close",
}


def _apply(event: Event, position, positions, year: int) -> None:
    kind = event["kind"]
    quantity = event.get("quantity")
    quantity = None if quantity is None else float(quantity)

    if kind == "buy":
        position(_security(event), 1).open(quantity, _per_unit(event))
    elif kind == "sell":
        position(_security(event), 1).close(quantity, _per_unit(event), year)
    elif kind in ("share_grant", "shares_transferred_in"):
        # The shares arrive without a stated cost.
        position(_security(event), 1).open(quantity, None)
    elif kind == "shares_transferred_out":
        position(_security(event), 1).close(quantity, None, year, realize=False)
    elif kind == "option_buy_to_open":
        position(_security(event), 1).open(quantity, _per_unit(event))
    elif kind == "option_sell_to_open":
        position(_security(event), -1).open(quantity, _per_unit(event))
    elif kind in _LONG_CLOSES or kind in _SHORT_CLOSES or kind == "option_expired":
        _close_option(event, position, positions, quantity, year)


def _close_option(event: Event, position, positions, quantity, year: int) -> None:
    kind, contract = event["kind"], _security(event)
    if kind in _LONG_CLOSES:
        target = position(contract, 1)
    elif kind in _SHORT_CLOSES:
        target = position(contract, -1)
    else:  # expired: whichever side is open
        short = positions.get((contract, -1))
        target = short if short and short.quantity else position(contract, 1)

    if quantity is None:
        if kind != "option_expired":
            target.problem = "quantity_unknown"
            return
        quantity = target.quantity  # expiry closes whatever is left
        if quantity == 0:
            target.problem = "history_starts_mid_position"
            return
    # Expiry, assignment and exercise end the option itself for no cash; the
    # share trade an assignment causes is its own event.
    cash = _per_unit(event) if kind in _TRADED_OPTIONS else 0.0
    target.close(quantity, cash, year)


def _by_day(events: Iterable[Event]) -> list[tuple[date, list[Event]]]:
    days: dict[str, list[Event]] = defaultdict(list)
    for event in events:
        days[str(event["occurred_on"])].append(event)
    return [(date.fromisoformat(day), days[day]) for day in sorted(days)]


def _label(security: Security) -> str:
    if len(security) == 1:
        return security[0]
    ticker, option_type, strike, expiry = security
    return f"{ticker} {expiry} {strike:g} {option_type}"


def realized_pnl(state: Replay) -> dict[str, Any]:
    """Per-year gains on closed positions, newest first, plus what was left out."""
    years: dict[int, dict[str, float]] = defaultdict(lambda: {"stocks": 0.0, "options": 0.0})
    excluded = []
    for (security, _sign), position in state.positions.items():
        if position.problem:
            excluded.append({"name": _label(security), "reason": position.problem})
            continue
        side = "stocks" if len(security) == 1 else "options"
        for year, gain in position.gains.items():
            years[year][side] += gain
    return {
        "years": [
            {
                "year": year,
                "stocks": round(years[year]["stocks"], 2),
                "options": round(years[year]["options"], 2),
                "total": round(years[year]["stocks"] + years[year]["options"], 2),
            }
            for year in sorted(years, reverse=True)
        ],
        "excluded": sorted(excluded, key=lambda row: row["name"]),
    }


def saved_positions(holdings: dict[str, dict[str, Any]]) -> dict[Security, float]:
    """Signed quantities in the user's saved holdings, keyed like a replay."""
    from libs.mindmarket_core.options_positions import signed_option_quantity

    out: dict[Security, float] = defaultdict(float)
    for ticker, row in (holdings or {}).items():
        if row.get("option_type") and row.get("strike") and row.get("expiry"):
            contract = (
                str(row.get("underlying") or "").upper(),
                str(row["option_type"]).lower(),
                float(row["strike"]),
                str(row["expiry"])[:10],
            )
            out[contract] += signed_option_quantity(row.get("shares"), row.get("option_side"))
        else:
            out[(str(ticker).upper(),)] += float(row.get("shares") or 0.0)
    return out


def account_return(
    state: Replay,
    *,
    holdings: dict[str, dict[str, Any]],
    cash_balance: float,
    margin_loan: float,
    net_equity: Optional[float],
    today: date,
) -> dict[str, Any]:
    """The account's money-weighted return, or the reasons it cannot be given."""
    saved_cash = round(cash_balance - margin_loan, 2)
    result: dict[str, Any] = {
        "available": False,
        "reasons": [],
        "mismatched": [],
        "ledger_cash": state.cash,
        "saved_cash": saved_cash,
        "since": None,
        "net_contributions": round(sum(amount for _, amount in state.flows), 2),
        "gain": None,
        "period_return": None,
        "annualized_return": None,
    }
    reasons: list[str] = result["reasons"]

    if not any(amount > 0 for _, amount in state.flows):
        reasons.append("no_deposits")
    if state.has_share_transfers:
        reasons.append("shares_transferred")
    if not state.cash_complete:
        reasons.append("cash_not_stated")
    result["mismatched"] = _mismatches(state, saved_positions(holdings))
    if result["mismatched"]:
        reasons.append("holdings_differ")
    if net_equity is None:
        reasons.append("not_priced")
    elif net_equity <= 0:
        reasons.append("no_equity")
    tolerance = max(_CASH_TOLERANCE_USD, _CASH_TOLERANCE_FRACTION * (net_equity or 0.0))
    if state.cash_complete and abs(state.cash - saved_cash) > tolerance:
        reasons.append("cash_differs")
    days = (today - state.flows[0][0]).days if state.flows else 0
    if state.flows and days < _MIN_PERIOD_DAYS:
        reasons.append("too_short")
    if reasons:
        return result

    rate = _money_weighted_rate(state.flows, net_equity, today)
    if rate is None:
        reasons.append("no_single_answer")
        return result
    result.update(
        available=True,
        since=state.flows[0][0],
        gain=round(net_equity - result["net_contributions"], 2),
        period_return=(1 + rate) ** (days / _DAYS_PER_YEAR) - 1,
        # A part-year return is not extrapolated to a full year.
        annualized_return=rate if days >= _DAYS_PER_YEAR else None,
    )
    return result


def _mismatches(state: Replay, saved: dict[Security, float]) -> list[str]:
    replayed: dict[Security, float] = defaultdict(float)
    for (security, sign), position in state.positions.items():
        replayed[security] += sign * position.quantity
    return sorted(
        _label(security)
        for security in set(replayed) | set(saved)
        if abs(replayed.get(security, 0.0) - saved.get(security, 0.0)) > _SHARE_EPS * 10
    )


def _money_weighted_rate(
    flows: list[tuple[date, float]], value: float, today: date
) -> Optional[float]:
    """Annual rate at which the flows grow to ``value``; None unless exactly
    one rate does (money going in and out can admit several)."""

    def excess(rate: float) -> float:
        return (
            sum(
                amount * (1 + rate) ** ((today - day).days / _DAYS_PER_YEAR)
                for day, amount in flows
            )
            - value
        )

    # From almost total loss to several-thousand-fold a year.
    grid = [1.05**step - 1 for step in range(-180, 181)]
    values = [excess(rate) for rate in grid]
    brackets = [
        (low, high)
        for low, high, a, b in zip(grid, grid[1:], values, values[1:])
        if (a < 0) != (b < 0)
    ]
    if len(brackets) != 1:
        return None
    low, high = brackets[0]
    rising = excess(high) >= 0
    for _ in range(100):
        middle = (low + high) / 2
        if (excess(middle) >= 0) == rising:
            high = middle
        else:
            low = middle
    return (low + high) / 2
