"""Checking a loss limit after a close: what the account would lose, what that
says about the limit, and whether it is news. Pure: no network, no storage.

**Unknown is not a result.** A holding without a price, prices from different
days or an option leave the check ``unknown``. The next result is compared with
the last one that was known, so missing data can't look like a recovery.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Mapping, Optional

from libs.auth.active_portfolio import portfolio_context
from libs.mindmarket_core.market_calendar import (
    exchange_time,
    last_completed_session,
    previous_session,
    sessions_after,
)

from ..schemas.risk_limits import CheckChange, CheckState, NotWatching
from ._common import has_own_price, is_option_holding
from .account_math import parallel_shock
from .account_valuation import AccountValue, value_account

# Bump when a figure or a state changes meaning. The next check then says the
# method changed instead of reporting a breach or a recovery.
METHOD_VERSION = "limit-check-v1"
MAX_PRICE_AGE = timedelta(days=7)
# A provider can publish a close the next morning; one session behind is normal.
MAX_SESSIONS_BEHIND = 1
# The job runs the evening of a close and the morning after. Noon is late.
REPORT_GRACE = timedelta(hours=20)
MAX_NAMED = 5

_CENT = Decimal("0.01")
# No such account exists: the quantity is a typing mistake, not a loss.
_IMPLAUSIBLE = Decimal(10) ** 13


# ── what the account would lose ────────────────────────────────────


@dataclass(frozen=True)
class CloseValue:
    """The whole account on one final close, or why there is no such value."""

    session: Optional[date] = None
    stocks: Optional[dict[str, Decimal]] = None  # market value by ticker
    reason: Optional[str] = None
    blocked_by: tuple[str, ...] = ()


def _blocked(reason: str, names: list[str]) -> CloseValue:
    return CloseValue(reason=reason, blocked_by=tuple(n[:30] for n in sorted(names)[:MAX_NAMED]))


def normalized(holdings: Optional[dict[str, Any]]) -> Optional[dict[str, dict]]:
    """Saved holdings as every other page reads them. ``None``: unreadable."""
    return None if holdings is None else portfolio_context({"holdings": holdings}).holdings


def price_tickers(holdings: Optional[Mapping[str, Any]]) -> set[str]:
    """Prices a check needs. None for an account no price could complete."""
    if holdings is None or _options(holdings):
        return set()
    return {t for t, h in holdings.items() if (h["shares"] or 0) > 0 and has_own_price(t, h)}


def _options(holdings: Mapping[str, Any]) -> list[str]:
    return [t for t, h in holdings.items() if is_option_holding(h) and h["shares"] != 0]


def value_at_common_close(
    holdings: Optional[Mapping[str, Any]], prices: Mapping[str, Any], now: datetime
) -> CloseValue:
    """Value the account on the newest final close every holding has.

    ``prices`` maps a ticker to a ``market_data.LatestPrice``; only its closes
    are used. Cash and the loan don't move with prices, so they aren't needed."""
    if holdings is None:
        return CloseValue(reason="unreadable_holdings")
    if options := _options(holdings):
        return _blocked("options_not_repriced", options)

    newest = last_completed_session(now)
    latest = _valued_on(newest, holdings, prices, now)
    if latest.gaps:
        reason = latest.gaps[0].gap or "no_price"
        return _blocked(reason, [h.ticker for h in latest.gaps if h.gap == reason])
    dated = {h.ticker: h.price_as_of for h in latest.holdings}

    session, today = newest, exchange_time(now).date()
    while today - session <= MAX_PRICE_AGE:
        value = _valued_on(session, holdings, prices, now)
        if value.complete and all(h.price_as_of == session.isoformat() for h in value.holdings):
            if sessions_after(session, newest) > MAX_SESSIONS_BEHIND:
                return _blocked("prices_behind", _laggards(dated))
            if value.stock_value >= _IMPLAUSIBLE:
                return _blocked(
                    "invalid_quantity", [max(value.stocks, key=value.stocks.__getitem__)]
                )
            return CloseValue(session, value.stocks)
        session = previous_session(session)
    return _blocked("mixed_prices", _laggards(dated))


def _valued_on(session: date, holdings, prices, now: datetime) -> AccountValue:
    """The account from closes up to ``session`` only."""
    last = session.isoformat()
    until = {
        ticker: replace(row, quote_time=None, closes=tuple(c for c in row.closes if c[0] <= last))
        for ticker, row in prices.items()
    }
    return value_account(
        holdings, prices=until, option_values={}, cash=0.0, margin_loan=0.0, now=now
    )


def _laggards(dated: Mapping[str, Optional[str]]) -> list[str]:
    """Who stands behind the others. Nobody in particular when all are equal."""
    latest = max(d for d in dated.values() if d)
    return [t for t, d in dated.items() if d != latest]


def loss_usd(stocks: Mapping[str, Decimal], shock_pct: Decimal) -> Decimal:
    """What an equal move costs, in whole cents. A gain costs nothing."""
    return max(Decimal(0), -parallel_shock(dict(stocks), float(shock_pct)).pnl).quantize(_CENT)


# ── what that says about the limit ─────────────────────────────────


@dataclass(frozen=True)
class PreviousCheck:
    number: int
    state: CheckState
    session: date
    rule_version: int
    account_version: str
    method_version: str

    @classmethod
    def read(cls, row: Optional[Mapping[str, Any]]) -> Optional["PreviousCheck"]:
        if row is None:
            return None
        return cls(**{**row, "session": date.fromisoformat(str(row["session"]))})


@dataclass(frozen=True)
class DueLimit:
    """One claimed limit with the inputs of its check."""

    limit_id: str
    rule_version: int
    account_version: str
    shock_pct: Decimal
    max_loss_usd: Decimal
    holdings: Optional[dict[str, Any]]  # as saved; ``None`` when unreadable
    last_check: Optional[PreviousCheck]  # whatever its state
    last_known: Optional[PreviousCheck]  # the last one with a result
    was_over: bool  # at any time under this version of the limit

    def same_inputs(self, check: Optional[PreviousCheck]) -> bool:
        return check is not None and (
            check.rule_version,
            check.account_version,
            check.method_version,
        ) == (self.rule_version, self.account_version, METHOD_VERSION)


@dataclass(frozen=True)
class NewCheck:
    session: date
    state: CheckState
    change: CheckChange
    is_notice: bool
    loss: Optional[Decimal] = None
    reason: Optional[str] = None
    blocked_by: tuple[str, ...] = ()


def limit_state(loss: Decimal, limit: Decimal) -> CheckState:
    if loss == limit:
        return "at_limit"
    return "over" if loss > limit else "ok"


_SEVERITY: dict[CheckState, int] = {"ok": 0, "at_limit": 1, "over": 2}


def describe_change(
    state: CheckState,
    last_check: Optional[PreviousCheck],
    last_known: Optional[PreviousCheck],
    *,
    rule_version: int,
    was_over: bool,
) -> tuple[CheckChange, bool]:
    """What this check changed, and whether the user should be told.

    One notice per change: staying where it was is never news, and neither is a
    limit the user just raised enough themselves."""
    if state == "unknown":
        return "not_enough_data", last_check is None or last_check.state != "unknown"
    if last_known is None:
        return "first_check", state != "ok"
    before = last_known.state
    if last_known.rule_version != rule_version:
        return "limit_edited", _SEVERITY[state] > _SEVERITY[before]
    if last_known.method_version != METHOD_VERSION:
        return "method_changed", state != before
    if state == before:
        return ("still_over" if state == "over" else "no_change"), False
    if state == "over":
        return ("over_again" if was_over else "went_over"), True
    return ("reached_limit" if state == "at_limit" else "back_under"), True


def check_limit(due: DueLimit, value: CloseValue, now: datetime) -> Optional[NewCheck]:
    """The check to store, or ``None`` when there is nothing newer than the last."""

    def changed(state: CheckState) -> tuple[CheckChange, bool]:
        return describe_change(
            state,
            due.last_check,
            due.last_known,
            rule_version=due.rule_version,
            was_over=due.was_over,
        )

    if value.session is None or value.stocks is None:
        session, last = last_completed_session(now), due.last_check
        if due.same_inputs(last) and last.state == "unknown" and last.session >= session:
            return None
        return NewCheck(
            session,
            "unknown",
            *changed("unknown"),
            reason=value.reason,
            blocked_by=value.blocked_by,
        )
    if due.same_inputs(due.last_known) and due.last_known.session >= value.session:
        return None
    loss = loss_usd(value.stocks, due.shock_pct)
    state = limit_state(loss, due.max_loss_usd)
    return NewCheck(value.session, state, *changed(state), loss=loss)


# ── whether anyone is really watching ──────────────────────────────


def not_watching(
    *,
    enabled: bool,
    status: Optional[str],
    updated_at: Optional[datetime],
    last_session: Optional[date],
    job_session: Optional[date],
    now: datetime,
) -> Optional[NotWatching]:
    """Why the limit is not being watched, or ``None`` when it is.

    ``last_session`` is that of the newest check of the limit as it is now,
    ``job_session`` the one the job last reported. Counted in exchange sessions,
    so a weekend or a holiday is never mistaken for a job that stopped."""
    if not enabled:
        return "off"
    if status is None:
        return "no_limit"
    if status == "paused":
        return "paused"
    due = last_completed_session(now - REPORT_GRACE)
    if job_session is None or job_session < due:
        return "job_not_reporting"
    acted_since = updated_at is not None and last_completed_session(updated_at) >= due
    checked = last_session is not None and last_session >= previous_session(due)
    return None if acted_since or checked else "not_checked_recently"


NOT_WATCHING_TEXT: dict[NotWatching, str] = {
    "off": "Watching limits is not available right now. Nothing is being checked.",
    "no_limit": "No limit is set for this portfolio.",
    "paused": "Paused. Nothing is checked until you resume.",
    "job_not_reporting": "The daily check has not run since the last close, so this limit is "
    "not being watched right now.",
    "not_checked_recently": "This limit could not be checked after the last close.",
}

_REASON_TEXT = {
    "no_price": "No price was found for {names}.",
    "stale_price": "The last price of {names} is more than a week old.",
    "invalid_quantity": "The quantity of {names} can't be used. Check it in your holdings.",
    "unsupported_asset": "{names} can't be valued here.",
    "options_not_repriced": "This account holds options ({names}). What they would be worth after "
    "a fall is not worked out, so there is no whole-account loss to compare.",
    "mixed_prices": "There is no recent day with a closing price for every holding. "
    "Behind the others: {names}.",
    "prices_behind": "The newest close that every holding has is too old. Behind the others: {names}.",
    "unreadable_holdings": "The saved holdings could not be read.",
}


def reason_text(reason: Optional[str], blocked_by: list[str]) -> Optional[str]:
    if reason is None:
        return None
    if not blocked_by and reason in {"prices_behind", "mixed_prices"}:
        return "There are no recent closing prices for this account."
    template = _REASON_TEXT.get(reason, "There was not enough data for this check.")
    return template.format(names=", ".join(blocked_by))
