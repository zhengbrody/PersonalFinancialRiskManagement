"""The account overview: one valuation and one plain price move, no model.

Pure assembly over ``account_valuation`` and ``account_math``; the route does
the fetching. No risk engine, no forecast, no LLM.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Optional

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
    HoldingsPriceChange,
    OverviewPosition,
    ParallelShock,
    ScenarioContribution,
    ValuationGap,
)
from ._common import normalize_asset_type
from .account_math import parallel_shock, usd
from .account_valuation import AccountValue, ValuedHolding


def build_overview(
    context, value: AccountValue, *, shock_pct: float, generated_at: datetime
) -> AccountOverview:
    """Assemble the response for one ``ActivePortfolioContext``."""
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
            quote_time=value.quote_time,
            holdings_count=len(value.holdings),
            valued_count=len(value.holdings) - len(value.gaps),
            gaps=[_gap(h, context.holdings, today) for h in value.gaps],
        ),
        price_change=_price_change(value),
        positions=[_position(h, value.gross_assets, moves) for h in _by_size(value)],
        scenario=scenario,
        notes=_notes(value),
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
    net = value.net_equity
    whole = not excluded and net is not None and net > 0
    return ParallelShock(
        shock_pct=shock_pct,
        covers_whole_account=not excluded,
        pnl_usd=usd(result.pnl),
        pct_of_net_equity=float(result.pnl / net) if whole else None,
        net_equity_after=usd(net + result.pnl) if whole else None,
        contributions=contributions,
        other_usd=usd(rounding),
        excluded=excluded,
    )


def _gap(h: ValuedHolding, holdings: dict, today: date) -> ValuationGap:
    raw = next((v for k, v in holdings.items() if str(k).upper() == h.ticker), None)
    return ValuationGap(
        ticker=h.ticker,
        reason=h.gap,
        last_price_date=h.last_price_date,
        fix=_fix(h, raw if isinstance(raw, dict) else {}, today),
    )


def _fix(h: ValuedHolding, holding: dict, today: date) -> str:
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
        return (
            "No market price was found for this contract. Check its strike and expiry, "
            "or try again later."
        )
    return "No price was found. Check the ticker, or try again later."


def _notes(value: AccountValue) -> list[str]:
    notes = []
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
