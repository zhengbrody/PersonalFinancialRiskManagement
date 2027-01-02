"""The account overview: one valuation and one plain price move, no model.

Pure assembly over ``account_valuation`` and ``account_math``; the route does
the fetching. No risk engine, no forecast, no LLM.

The price move is for stocks, funds and coins. Options are NOT revalued for it:
an account that holds one is never fully covered, so it gets no percentage and
no verdict on a loss limit.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from decimal import Decimal
from typing import Mapping, Optional

from libs.mindmarket_core.crypto_assets import (
    SUPPORTED_COINS,
    crypto_asset,
    display_label,
    pair_for_coin,
)
from libs.mindmarket_core.market_calendar import exchange_time

from ..schemas.account_overview import (
    AccountOverview,
    AccountValuation,
    CommonClose,
    HoldingsPriceChange,
    OffSessionHolding,
    OverviewPosition,
    ParallelShock,
    PriceTiming,
    ScenarioContribution,
    ValuationGap,
)
from ._common import normalize_asset_type
from .account_math import parallel_shock, usd
from .account_valuation import VALUATION_VERSION, AccountValue, ValuedHolding
from .options_analytics import LOOKUP_FAILED, LOOKUP_NO_QUOTE, LOOKUP_NOT_LISTED

CURRENCY = "USD"
# The sizes the page offers, all worked out from one valuation.
SHOCK_SIZES = (-0.05, -0.10, -0.15, -0.20, -0.30, -0.40, -0.50)


def build_overview(
    context,
    value: AccountValue,
    *,
    shock_pct: float,
    generated_at: datetime,
    option_lookups: Optional[Mapping[str, str]] = None,
) -> AccountOverview:
    """Assemble the response for one ``ActivePortfolioContext``.

    ``option_lookups`` is how the price lookup of each option row ended
    (``options_analytics.LOOKUP_*``); it only words the fix for a missing one."""
    scenario = _scenario(value, shock_pct)
    moves = {c.ticker: c.pnl_usd for c in scenario.contributions} if scenario else {}
    today = exchange_time(generated_at).date()
    status = "complete" if value.complete else "partial"
    if not any(h.value is not None for h in value.holdings):
        status = "unavailable"
    option_value = value.option_value
    return AccountOverview(
        portfolio_id=context.portfolio_id,
        generated_at=generated_at,
        valuation=AccountValuation(
            status=status,
            net_equity=_usd(value.net_equity),
            gross_assets=_usd(value.gross_assets),
            known_value=usd(value.known_value),
            cash=usd(value.cash),
            margin_loan=usd(value.loan),
            option_value=_usd(option_value),
            as_of=value.as_of,
            price_basis=value.basis,
            valued_at=value.valued_at,
            timing=_timing(value),
            common_close=CommonClose(
                session=value.common_close.session, missing=list(value.common_close.missing)
            ),
            quote_time=value.quote_time,
            holdings_count=len(value.holdings),
            valued_count=len(value.holdings) - len(value.gaps),
            gaps=[_gap(h, context.holdings, today, option_lookups or {}) for h in value.gaps],
        ),
        price_change=_price_change(value),
        positions=[_position(h, value.gross_assets, moves) for h in _by_size(value)],
        snapshot_id=_snapshot_id(context, value),
        scenario=scenario,
        scenarios=[s for s in (_scenario(value, size) for size in SHOCK_SIZES) if s is not None],
        notes=_notes(value),
    )


def _snapshot_id(context, value: AccountValue) -> str:
    """The same id means the same account, prices, method and currency, so the
    figures may be put side by side. A digest: it carries no amount.

    The size of the price move is not in it, and neither is what was asked for:
    when every exchange is closed, "latest" and "close" are the same prices."""
    payload = {
        "version": VALUATION_VERSION,
        "currency": CURRENCY,
        "portfolio": str(context.portfolio_id),
        "holdings": context.holdings,
        "cash": value.cash,
        "loan": value.loan,
        "prices": [
            [
                *(h.ticker, h.price, h.price_as_of, h.quote_time, h.source),
                *(h.value, h.previous_value, h.gap, h.last_price_date),
            ]
            for h in value.holdings
        ],
        # Unchanged prices stop supporting a whole-account claim as they age.
        "freshness": value.days.freshness,
    }
    text = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _timing(value: AccountValue) -> PriceTiming:
    days, off = value.days, value.off_session
    priced = len(value.stocks)
    share = None
    if value.complete and value.stock_value > 0:
        share = float(1 - sum((h.value for h in off), Decimal(0)) / value.stock_value)
    return PriceTiming(
        alignment=days.alignment,
        session=days.session,
        oldest_session=days.oldest,
        newest_session=days.newest,
        sessions_behind=days.behind,
        freshness=days.freshness,
        priced_count=priced,
        same_session_count=priced - len(off),
        same_session_share=share,
        off_session=[
            OffSessionHolding(ticker=h.ticker, session=h.price_as_of, market_value=usd(h.value))
            for h in off
        ],
        untimed=[h.ticker for h in value.holdings if h.kind == "option" and h.value is not None],
    )


def _usd(value: Optional[Decimal]) -> Optional[float]:
    return None if value is None else usd(value)


def _by_size(value: AccountValue) -> list[ValuedHolding]:
    return sorted(value.holdings, key=lambda h: (h.value is None, -abs(h.value or 0), h.ticker))


def _position(
    h: ValuedHolding, gross: Optional[Decimal], moves: dict[str, float]
) -> OverviewPosition:
    before = h.previous_value
    coin = crypto_asset(h.ticker) if h.asset_class == "crypto" else None
    return OverviewPosition(
        ticker=h.ticker,
        kind=h.kind,
        asset_class=h.asset_class,
        display_name=coin.name if coin else None,
        display_symbol=coin.coin if coin else None,
        quantity=h.quantity,
        price=h.price,
        price_as_of=h.price_as_of or h.last_price_date,
        source=h.source,
        market_value=_usd(h.value),
        weight=float(h.value / gross) if gross and gross > 0 and h.value is not None else None,
        price_change_usd=_usd(h.change),
        price_change_pct=float(h.change / before) if before and h.change is not None else None,
        scenario_pnl_usd=moves.get(h.ticker),
        gap=h.gap,
    )


def _price_change(value: AccountValue) -> HoldingsPriceChange:
    change = value.change
    before = change.previous_value
    return HoldingsPriceChange(
        amount_usd=_usd(change.amount),
        pct=float(change.amount / before) if before and change.amount is not None else None,
        from_date=change.from_date,
        to_date=change.to_date,
        covered_count=len(change.covered),
        total_count=len(value.holdings),
        excluded=list(change.excluded),
        unavailable_reason=change.unavailable,
    )


def _scenario(value: AccountValue, shock_pct: float) -> Optional[ParallelShock]:
    """``None`` when nothing it moves has a price."""
    stocks = value.stocks
    excluded = [h.ticker for h in value.holdings if h.ticker not in stocks]
    if not stocks and excluded:
        return None
    result = parallel_shock(stocks, shock_pct)
    contributions = sorted(
        (ScenarioContribution(ticker=t, pnl_usd=usd(v)) for t, v in result.by_ticker.items()),
        key=lambda c: (c.pnl_usd, c.ticker),
    )
    # Cents lost by rounding each holding, so the parts still add up exactly.
    rounding = round(result.pnl, 2) - sum(Decimal(str(c.pnl_usd)) for c in contributions)
    coverage = "partial" if excluded else value.days.problem or "whole"
    net = value.net_equity
    known = coverage == "whole" and net is not None and net > 0
    return ParallelShock(
        shock_pct=shock_pct,
        covers_whole_account=coverage == "whole",
        coverage=coverage,
        pnl_usd=usd(result.pnl),
        pct_of_net_equity=float(result.pnl / net) if known else None,
        net_equity_after=usd(net + result.pnl) if known else None,
        contributions=contributions,
        other_usd=usd(rounding),
        excluded=excluded,
    )


def _gap(
    h: ValuedHolding, holdings: dict, today: date, option_lookups: Mapping[str, str]
) -> ValuationGap:
    raw = next((v for k, v in holdings.items() if str(k).upper() == h.ticker), None)
    return ValuationGap(
        ticker=h.ticker,
        reason=h.gap,
        last_price_date=h.last_price_date,
        fix=_fix(h, raw if isinstance(raw, dict) else {}, today, option_lookups.get(h.ticker)),
    )


# Whose side the missing price is on. Only an answer that names other contracts
# is about what the user entered.
_OPTION_FIXES = {
    LOOKUP_FAILED: (
        "Option prices could not be loaded just now. Try again in a few minutes. If it keeps "
        "happening, check the contract's stock and expiry."
    ),
    LOOKUP_NOT_LISTED: (
        "No listed contract has this strike and expiry. Check both against your broker."
    ),
    LOOKUP_NO_QUOTE: "This contract has no market price right now. Try again later.",
}


def _fix(h: ValuedHolding, holding: dict, today: date, option_lookup: Optional[str]) -> str:
    if h.gap == "stale_price":
        return (
            f"The last price is from {h.last_price_date}. Check whether it was renamed, "
            "merged or delisted."
        )
    if h.gap == "invalid_quantity":
        if h.kind == "option":
            return "Enter the number of contracts you hold."
        return "Enter how many shares you hold. Short positions cannot be valued yet."
    if h.gap == "unsupported_asset":
        if h.asset_class == "crypto":
            if crypto_asset(h.ticker) is not None:
                return "Coins are valued in dollars only. Set this row's currency to USD."
            pair = pair_for_coin(h.ticker)
            if pair is not None:
                return f"Choose {display_label(pair)} under Crypto to value this coin."
            return f"This coin isn't supported yet. Supported: {SUPPORTED_COINS}."
        if normalize_asset_type(holding.get("asset_type")) == "cash":
            return "Record this amount under cash in the portfolio instead."
        return "Only US-listed stocks and funds priced in dollars can be valued."
    if h.gap == "option_unpriced":
        if str(holding.get("expiry") or "9999") < today.isoformat():
            return "This contract has expired. Remove it or record what happened to it."
        return _OPTION_FIXES.get(
            option_lookup, "Check this contract's stock, type, strike and expiry."
        )
    return "No price was found. Check the ticker, or try again later."


_NAMED_IN_NOTE = 3


def price_timing_note(value: AccountValue) -> Optional[str]:
    """Why the prices support no whole-account claim, in one sentence, or ``None``."""
    days = value.days
    if days.problem == "mixed_prices":
        off = [f"{display_label(h.ticker)} ({h.price_as_of})" for h in value.off_session]
        named = ", ".join(off[:_NAMED_IN_NOTE])
        more = f" and {len(off) - _NAMED_IN_NOTE} more" if len(off) > _NAMED_IN_NOTE else ""
        return f"Prices are not all from {days.session}: {named}{more}."
    if days.problem == "stale_prices":
        return f"The latest prices are from {days.session}, {days.behind} market days ago."
    return None


def _notes(value: AccountValue) -> list[str]:
    notes = []
    timing = price_timing_note(value)
    if timing:
        notes.append(
            f"{timing} Read these figures as an estimate: they are not checked against a loss "
            "limit."
        )
    if value.change.amount is not None:
        notes.append(
            "The price change is for the holdings you have now. Trades, deposits, "
            "dividends and fees are not in it."
        )
    if any(h.kind == "option" for h in value.holdings):
        notes.append("Options are not in the price change or the what-if move.")
    if value.option_value:
        notes.append("Option prices are delayed and may be from the last trade.")
    # Only a coin that is valued is in the figures the note explains.
    if any(h.asset_class == "crypto" and h.gap is None for h in value.holdings):
        notes.append(
            "Crypto trades every day. It is valued on the same date as your stocks, at its "
            "latest trade or its end-of-day price (UTC), so weekend moves show up on the next "
            "market day."
        )
    return notes
