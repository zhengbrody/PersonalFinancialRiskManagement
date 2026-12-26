"""Realized P&L and account return from saved transactions. Pure: no I/O.

**Realized P&L** matches closing trades to opening trades first-in, first-out.
The ledger records a date but no time, so a day's purchases of one security are
pooled at their average price and come before that day's sales: the result never
depends on the order rows arrive in. Shares the broker gave away were bought for
nothing, so all of what they sold for is gain. A security whose history does not
establish what was paid, or does not add up to what the user holds, is left out
entirely and named, never estimated. It is not a tax figure: wash sales and
other adjustments are not modelled.

**Account return** is today's value against the money put in. It means
something only if the saved history is the WHOLE history of the account, so it
is withheld unless replaying that history reproduces the holdings and cash the
user has saved.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Iterable, Optional

# Share residue left by a broker's own fractional rounding.
_SHARE_EPS = 1e-4
# Saved cash may differ from replayed cash by this much and still reconcile.
_CASH_TOLERANCE_USD = 25.0
_CASH_TOLERANCE_FRACTION = 0.005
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
    day: date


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

    def open(self, quantity: float, cash: Optional[float], day: date) -> None:
        last = self.lots[-1] if self.lots else None
        if last is None or last.day != day:
            self.lots.append(_Lot(quantity, cash, day))
            return
        total = last.quantity + quantity
        known = last.cash is not None and cash is not None
        last.cash = (last.cash * last.quantity + cash * quantity) / total if known else None
        last.quantity = total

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


# Within a day, after any split: openings, then closing trades, then expiry and
# the like, which settle whatever is left.
_ORDER = {
    "buy": 1,
    "share_grant": 1,
    "shares_transferred_in": 1,
    "option_buy_to_open": 1,
    "option_sell_to_open": 1,
    "option_expired": 3,
    "option_assigned": 3,
    "option_exercised": 3,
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
    # A merger or the like whose effect on a holding the file does not give.
    has_unapplied_changes: bool
    # Shares that arrived free count as gains.
    has_share_grants: bool
    # Money the owner moved in (+) and out (-). A deposit that was cancelled or
    # returned later is not among them.
    deposits: list[tuple[date, float]]
    withdrawals: list[tuple[date, float]]


def _security(event: Event) -> Security:
    if event["kind"].startswith("option_"):
        return (
            event["ticker"],
            event["option_type"],
            float(event["strike"]),
            str(event["expiry"]),
        )
    return (event["ticker"],)


def _arrived(deposits: list[tuple[date, float]]) -> list[tuple[date, float]]:
    """``deposits`` in date order, without those a later equal and opposite
    entry undid. One whose original is not here stays, as a negative."""
    kept = dict(enumerate(deposits))
    standing: dict[float, list[int]] = defaultdict(list)
    for index, (_, amount) in enumerate(deposits):
        if amount < 0 and standing[-amount]:
            del kept[standing[-amount].pop()], kept[index]
        else:
            standing[amount].append(index)
    return list(kept.values())


def _per_unit(event: Event) -> Optional[float]:
    if event.get("amount") is None:
        return None
    return float(event["amount"]) / float(event["quantity"])


def replay(events: Iterable[Event]) -> Replay:
    positions: dict[tuple[Security, int], _Position] = {}
    cash = 0.0
    cash_complete = True
    transfers = grants = unapplied = False
    moved: dict[str, list[tuple[date, float]]] = {"deposit": [], "withdrawal": []}

    def position(security: Security, sign: int) -> _Position:
        return positions.setdefault((security, sign), _Position(sign))

    for day, todays in _by_day(events):
        splits: dict[Security, float] = defaultdict(float)
        for event in todays:
            kind = event["kind"]
            amount = event.get("amount")
            if amount is not None:
                cash += float(amount)
            if kind in moved:
                moved[kind].append((day, float(amount)))
            elif kind == "split":
                # A reverse split arrives as a removal and an addition: net them.
                splits[_security(event)] += float(event["quantity"])
            elif kind.startswith("shares_transferred"):
                transfers = True
            elif kind == "share_grant":
                grants = True
            elif kind == "unapplied_change":
                unapplied = True
                if event.get("ticker"):
                    position(_security(event), 1).problem = "change_not_applied"
        for security, change in splits.items():
            position(security, 1).split(change)

        for event in sorted(todays, key=lambda e: _ORDER.get(e["kind"], 2)):
            kind = event["kind"]
            if kind in ("buy", "sell") or kind in _TRADED_OPTIONS:
                cash_complete = cash_complete and event.get("amount") is not None
            _apply(event, position, positions, day)

    return Replay(
        positions,
        round(cash, 2),
        cash_complete,
        transfers,
        unapplied,
        grants,
        deposits=_arrived(moved["deposit"]),
        withdrawals=moved["withdrawal"],
    )


_TRADED_OPTIONS = {
    "option_buy_to_open",
    "option_sell_to_close",
    "option_sell_to_open",
    "option_buy_to_close",
}


def _apply(event: Event, position, positions, day: date) -> None:
    kind = event["kind"]
    quantity = event.get("quantity")
    quantity = None if quantity is None else float(quantity)

    if kind == "buy":
        position(_security(event), 1).open(quantity, _per_unit(event), day)
    elif kind == "sell":
        position(_security(event), 1).close(quantity, _per_unit(event), day.year)
    elif kind == "share_grant":
        position(_security(event), 1).open(quantity, 0.0, day)
    elif kind == "shares_transferred_in":
        # The shares arrive without a stated cost.
        position(_security(event), 1).open(quantity, None, day)
    elif kind == "shares_transferred_out":
        position(_security(event), 1).close(quantity, None, day.year, realize=False)
    elif kind == "option_buy_to_open":
        position(_security(event), 1).open(quantity, _per_unit(event), day)
    elif kind == "option_sell_to_open":
        position(_security(event), -1).open(quantity, _per_unit(event), day)
    elif kind in _LONG_CLOSES or kind in _SHORT_CLOSES or kind == "option_expired":
        _close_option(event, position, positions, quantity, day.year)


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
    cash = None if event.get("amount") is None else float(event["amount"]) / quantity
    if cash is None and kind not in _TRADED_OPTIONS:
        # Expiry, assignment and exercise normally end an option for no cash;
        # the share trade an assignment causes is its own event.
        cash = 0.0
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


def realized_pnl(state: Replay, mismatched: list[str]) -> dict[str, Any]:
    """Per-year gains on closed positions, newest first, plus what was left out.

    ``mismatched``: securities whose replayed and saved quantities differ, so
    their history is known to be missing something."""
    years: dict[int, dict[str, float]] = defaultdict(lambda: {"stocks": 0.0, "options": 0.0})
    excluded = {name: "holdings_differ" for name in mismatched}
    # Both sides of a contract share a name, so find every problem first.
    for (security, _sign), position in state.positions.items():
        if position.problem:
            excluded[_label(security)] = position.problem
    for (security, _sign), position in state.positions.items():
        if _label(security) in excluded:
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
        "excluded": [{"name": name, "reason": excluded[name]} for name in sorted(excluded)],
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
    mismatched: list[str],
    saved_cash: float,
    price_account: Callable[[], Optional[float]],
    today: date,
) -> dict[str, Any]:
    """Today's account value against the money put in, or why that is unknown.

    ``price_account`` fetches prices, so it is called only once everything else
    has checked out."""
    deposited = round(sum(amount for _, amount in state.deposits), 2)
    withdrawn = round(-sum(amount for _, amount in state.withdrawals), 2)
    result: dict[str, Any] = {
        "available": False,
        "reasons": [],
        "mismatched": mismatched,
        "ledger_cash": state.cash,
        "saved_cash": saved_cash,
        "since": None,
        "deposited": deposited,
        "withdrawn": withdrawn,
        "includes_free_shares": state.has_share_grants,
        "gain": None,
        "return_on_deposits": None,
        "annualized_return": None,
    }
    reasons: list[str] = result["reasons"]
    if deposited <= 0:
        reasons.append("no_deposits")
    if state.has_share_transfers:
        reasons.append("shares_transferred")
    if state.has_unapplied_changes:
        reasons.append("change_not_applied")
    if not state.cash_complete:
        reasons.append("cash_not_stated")
    if mismatched:
        reasons.append("holdings_differ")
    tolerance = max(_CASH_TOLERANCE_USD, _CASH_TOLERANCE_FRACTION * deposited)
    if state.cash_complete and abs(state.cash - saved_cash) > tolerance:
        reasons.append("cash_differs")
    if reasons:
        return result

    net_equity = price_account()
    if net_equity is None:
        reasons.append("not_priced")
        return result
    gain = net_equity - (deposited - withdrawn)
    result.update(
        available=True,
        since=state.deposits[0][0],
        gain=round(gain, 2),
        return_on_deposits=gain / deposited,
        annualized_return=_annualized(state, net_equity, today),
    )
    return result


def mismatches(state: Replay, holdings: dict[str, dict[str, Any]], today: date) -> list[str]:
    """Securities the history and the saved holdings disagree on. An option
    the history leaves open past its expiry counts: how it ended is unknown."""
    saved = saved_positions(holdings)
    replayed: dict[Security, float] = defaultdict(float)
    for (security, sign), position in state.positions.items():
        replayed[security] += sign * position.quantity
    return sorted(
        _label(security)
        for security in set(replayed) | set(saved)
        if abs(replayed.get(security, 0.0) - saved.get(security, 0.0)) > _SHARE_EPS * 10
        or (replayed.get(security) and len(security) > 1 and security[3] < today.isoformat())
    )


def _annualized(state: Replay, value: float, today: date) -> Optional[float]:
    """The yearly rate at which the dated deposits and withdrawals grow to ``value``.

    None when the average deposited dollar has been there under a year (a
    recent lump sum would make the rate absurd), and when no single rate fits."""
    by_day: dict[int, float] = defaultdict(float)  # days held -> net flow
    for day, amount in state.deposits + state.withdrawals:
        by_day[(today - day).days] += amount
    dollar_days = sum((today - day).days * amount for day, amount in state.deposits)
    if dollar_days < _DAYS_PER_YEAR * sum(amount for _, amount in state.deposits):
        return None

    def excess(rate: float) -> float:
        return sum(a * (1 + rate) ** (d / _DAYS_PER_YEAR) for d, a in by_day.items()) - value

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
