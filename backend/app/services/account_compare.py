"""Keep the account, or try up to two changes: every side from ONE capture.

Pure calculation. No network, no storage, no LLM. Money is ``Decimal`` until
it is put in a response, so equity cannot drift when money only changes form.
The price move is ``account_math``'s; volatility, VaR and the health score come
from the same engine as the score page, on the same days for every side.
"""

import hashlib
import json
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from typing import NoReturn
from uuid import UUID, uuid4

import numpy as np
import pandas as pd

from engine.quant import score_portfolio
from libs.auth.active_portfolio import ActivePortfolioContext
from libs.mindmarket_core.crypto_assets import SUPPORTED_COINS, is_crypto_pair, trades_every_day
from libs.mindmarket_core.portfolio_scoring import AssetPosition, PortfolioScore
from libs.mindmarket_core.score_version import SCORE_VERSION

from ..core.responses import APIError
from ..schemas.account_compare import (
    AccountComparison,
    CompareKind,
    ComparePosition,
    CompareSide,
    CompareSnapshot,
    HistoricalRisk,
    PlanResult,
    UserPlan,
)
from ..schemas.account_overview import GapReason, ValuationGap
from ..schemas.copilot_compare import CompareChange
from . import copilot_compare
from ._common import is_crypto_holding, is_option_holding
from .account_math import limit_remaining, parallel_shock, usd

# Bump when any figure below changes meaning. Saved plans name the version they
# were calculated with and are never reinterpreted under another one.
METHODOLOGY_VERSION = f"account-compare-v1/{SCORE_VERSION}"
MAX_PRICE_AGE_DAYS = 7
MAX_LEVERAGE = Decimal(10)
# A first price this much later than the others is a shorter history, not a
# provider starting its series a day or two apart.
SHORTER_HISTORY_DAYS = 7
MIN_SHARED_DAYS = 60
CENT = Decimal("0.01")
ZERO = Decimal(0)

_FIXES: dict[GapReason, str] = {
    "option_unpriced": (
        "Options are not revalued in this comparison. The options section shows what each "
        "contract is worth on its own."
    ),
    "unsupported_asset": "Only US-listed stocks and funds priced in US dollars can be compared here.",
    "invalid_quantity": "Enter the number of shares you own, or remove the row.",
    "no_price": "No price was found. Check the ticker in your holdings.",
    "stale_price": "The last price is more than a week old. Try again once a newer one is available.",
}


@dataclass(frozen=True)
class Capture:
    """Everything a comparison is calculated from, taken once."""

    context: ActivePortfolioContext
    # Cleaned closes: one column per ticker, NaN where there is no price.
    prices: pd.DataFrame
    sources: dict[str, str]
    # How each ticker's past prices were adjusted, as the price layer reports it.
    basis: dict[str, str]
    captured_at: datetime
    risk_preference: int


@dataclass(frozen=True)
class _Book:
    values: dict[str, Decimal]
    cash: Decimal
    loan: Decimal

    @property
    def gross(self) -> Decimal:
        return sum(self.values.values(), ZERO) + self.cash

    @property
    def equity(self) -> Decimal:
        return self.gross - self.loan


def reject(code: str, message: str, **details) -> NoReturn:
    raise APIError(422, code, message, details or None)


def _exact(value: object) -> Decimal:
    """Fixed to 1e-8 dollars, so sums and differences below are exact."""
    return Decimal(str(value)).quantize(Decimal("1e-8"))


def dollars(value: Decimal | float) -> str:
    """For a sentence: cents only when there are some."""
    return f"${usd(Decimal(str(value))):,.2f}".removesuffix(".00")


# ── what can be valued ─────────────────────────────────────────────


def _holding_gap(context: ActivePortfolioContext, ticker: str) -> GapReason | None:
    holding = context.holdings[ticker]
    if is_option_holding(holding):
        return "option_unpriced"
    if not isinstance(holding, dict):
        return "invalid_quantity"
    # The existing comparison's own rules, one holding at a time. The one-cent
    # change is only there because that validator needs one; nothing is applied.
    alone = ActivePortfolioContext(context.portfolio_id, {ticker: holding}, 0.0, 0.0, 0.0)
    try:
        probe = CompareChange(
            expected_portfolio_id=context.portfolio_id, ticker=ticker, amount=0.01, proceeds="cash"
        )
        copilot_compare.validate_holdings(alone, probe)
    except APIError as exc:
        return "unsupported_asset" if exc.code == "unsupported_comparison" else "invalid_quantity"
    except ValueError:
        return "unsupported_asset"
    return None


def stock_tickers(context: ActivePortfolioContext) -> list[str]:
    """Holdings this comparison can price. The rest are reported as gaps."""
    return sorted(t for t in context.holdings if _holding_gap(context, t) is None)


def check_request(context: ActivePortfolioContext, plans: list[UserPlan]) -> list[str]:
    """Reject what can never work before any price is fetched; return the new tickers."""
    new: set[str] = set()
    for number, plan in enumerate(plans, 1):
        for change in plan.changes:
            amount = Decimal(str(change.amount_usd))
            if amount != amount.quantize(CENT):
                reject(
                    "invalid_amount",
                    f"Enter the {change.ticker} amount in dollars and cents.",
                    plan=number,
                    ticker=change.ticker,
                )
            if change.ticker in context.holdings:
                continue
            if amount < 0:
                reject(
                    "ticker_not_held",
                    f"You can't sell {change.ticker}: it is not in this account.",
                    plan=number,
                    ticker=change.ticker,
                )
            trial = ActivePortfolioContext(
                context.portfolio_id, {change.ticker: {"shares": 1}}, 0.0, 0.0, 0.0
            )
            if _holding_gap(trial, change.ticker) is not None:
                reject(
                    "unsupported_ticker",
                    f"{change.ticker} can't be compared here. {_FIXES['unsupported_asset']}",
                    plan=number,
                    ticker=change.ticker,
                )
            new.add(change.ticker)
    return sorted(new)


def clean_prices(raw: pd.DataFrame, symbols: list[str]) -> pd.DataFrame:
    """One float column per symbol; anything that is not a usable price is NaN."""
    if raw.empty:
        raise APIError(503, "prices_unavailable", "Prices are not available right now. Try again.")
    if (
        not isinstance(raw.index, pd.DatetimeIndex)
        or raw.index.hasnans
        or raw.index.normalize().has_duplicates
    ):
        raise APIError(503, "prices_unavailable", "The price history could not be read. Try again.")
    frame = raw.reindex(columns=symbols).sort_index()
    frame = frame.apply(pd.to_numeric, errors="coerce").astype(float)
    return frame.replace([np.inf, -np.inf], np.nan).where(lambda x: x > 0)


def _price_gap(prices: pd.DataFrame, ticker: str) -> tuple[GapReason, str | None]:
    series = prices[ticker].dropna() if ticker in prices else pd.Series(dtype=float)
    if series.empty:
        return "no_price", None
    return "stale_price", series.index[-1].date().isoformat()


def _is_fresh(prices: pd.DataFrame, ticker: str, now: datetime) -> bool:
    if ticker not in prices:
        return False
    last = prices[ticker].last_valid_index()
    return last is not None and 0 <= (now.date() - last.date()).days <= MAX_PRICE_AGE_DAYS


def _fix(context: ActivePortfolioContext, ticker: str, reason: GapReason) -> str:
    holding = context.holdings[ticker]
    if (
        reason == "unsupported_asset"
        and is_crypto_holding(ticker, holding)
        and not is_crypto_pair(ticker)
    ):
        return f"This coin isn't supported yet. Supported: {SUPPORTED_COINS}."
    return _FIXES[reason]


def require_complete(context: ActivePortfolioContext, prices: pd.DataFrame, now: datetime) -> None:
    """422 ``account_incomplete`` naming what is known and what is missing.

    A total that skipped a holding would look like a smaller, safer account, so
    there is no whole-account figure at all."""
    gaps: list[ValuationGap] = []
    known: list[dict] = []
    for ticker in sorted(context.holdings):
        reason, last = _holding_gap(context, ticker), None
        if reason is None:
            if _is_fresh(prices, ticker, now):
                last_row = prices[ticker].last_valid_index()
                shares = Decimal(str(context.holdings[ticker]["shares"]))
                value = shares * Decimal(str(prices[ticker][last_row]))
                known.append(
                    {
                        "ticker": ticker,
                        "market_value": usd(value),
                        "price_as_of": last_row.date().isoformat(),
                    }
                )
                continue
            reason, last = _price_gap(prices, ticker)
        gaps.append(
            ValuationGap(
                ticker=ticker,
                reason=reason,
                last_price_date=last,
                fix=_fix(context, ticker, reason),
            )
        )
    if gaps:
        names = ", ".join(g.ticker for g in gaps[:5]) + (" and others" if len(gaps) > 5 else "")
        reject(
            "account_incomplete",
            f"Part of this account can't be valued here: {names}. "
            "Without it there is no whole-account result to compare.",
            known=known,
            cash=context.cash_balance,
            margin_loan=context.margin_loan,
            gaps=[g.model_dump(mode="json") for g in gaps],
        )


# ── the shared days ────────────────────────────────────────────────


@dataclass(frozen=True)
class _Window:
    closes: dict[str, Decimal]
    price_as_of: str
    history_start: str
    # None: too few shared days for a historical estimate.
    returns: pd.DataFrame | None
    limited_by: list[str]
    last_is_older: bool
    stood_in_for: list[str] = field(default_factory=list)


def _shared_window(prices: pd.DataFrame, now: datetime) -> _Window:
    """The days to measure on: up to the last one on which every ticker has a close.
    The score fills in for a ticker listed after the others."""
    symbols = list(prices.columns)
    if any(map(trades_every_day, symbols)):
        prices = copilot_compare.coin_days(prices, now)
    complete = prices.dropna(how="any")
    if complete.empty or (now.date() - complete.index[-1].date()).days > MAX_PRICE_AGE_DAYS:
        raise APIError(
            503, "prices_unavailable", "There is no recent day with a price for every holding."
        )
    last = complete.index[-1]
    first = {s: prices[s].first_valid_index() for s in symbols}
    start = min(first.values())
    limited = sorted(s for s in symbols if (first[s] - start).days > SHORTER_HISTORY_DAYS)
    frame = prices.loc[start:last]
    try:
        _, returns = copilot_compare.prepare_prices(frame, symbols, now=now, late_listings=True)
        history_start = returns.index[0].date().isoformat()
    except APIError:
        returns, history_start = None, frame.index[0].date().isoformat()
    return _Window(
        closes={s: Decimal(str(float(complete.iloc[-1][s]))) for s in symbols},
        price_as_of=last.date().isoformat(),
        history_start=history_start,
        returns=returns,
        limited_by=limited,
        last_is_older=bool(last != prices.dropna(how="all").index[-1]),
    )


# ── applying a change ──────────────────────────────────────────────


def _whole(amount: Decimal, available: Decimal) -> Decimal:
    """The amount the user sees is rounded to cents. Typing exactly that figure
    means all of it, so no fraction of a cent is left over or refused."""
    return available if amount == available.quantize(CENT) else amount


def _apply(book: _Book, plan: UserPlan, number: int) -> tuple[_Book, Decimal]:
    """The book after the plan, and money that entered (+) or left (-) it."""
    values = dict(book.values)
    net_bought = ZERO
    for change in plan.changes:
        amount = Decimal(str(change.amount_usd))
        held = values.get(change.ticker, ZERO)
        if amount < 0:
            sold = _whole(-amount, held)
            if sold > held:
                reject(
                    "sell_exceeds_holding",
                    f"You hold {dollars(held)} of {change.ticker}, less than the "
                    f"{dollars(sold)} you want to sell.",
                    plan=number,
                    ticker=change.ticker,
                    available=usd(held),
                )
            amount = -sold
        values[change.ticker] = held + amount
        net_bought += amount
    cash, loan, flow = book.cash, book.loan, ZERO
    if plan.funding == "external":
        flow = net_bought
    elif plan.funding == "cash":
        short = net_bought - cash
        if 0 < short < CENT:
            # Swapping whole positions can leave a fraction of a cent to pay.
            last_bought = [c.ticker for c in plan.changes if c.amount_usd > 0][-1]
            values[last_bought] -= short
            net_bought = cash
        if net_bought > cash:
            reject(
                "not_enough_cash",
                f"This needs {dollars(net_bought)} in cash and the account has {dollars(cash)}.",
                plan=number,
                available=usd(cash),
            )
        cash -= net_bought
    else:
        loan += net_bought
        if loan <= -CENT:
            reject(
                "repayment_exceeds_loan",
                f"This would repay {dollars(-net_bought)} and the loan is {dollars(book.loan)}.",
                plan=number,
                available=usd(book.loan),
            )
        if loan < 0:
            cash, loan = cash - loan, ZERO
    values = {t: v for t, v in values.items() if v > 0}
    return _Book(values, cash, loan), flow


def _kind(plan: UserPlan, flow: Decimal, same_preference: bool) -> tuple[CompareKind, str | None]:
    """What the plan is, and why its figures must not be subtracted (or None)."""
    if not plan.changes:
        return ("no_change", None) if same_preference else ("preference_only", None)
    if flow != 0:
        moved = "adds" if flow > 0 else "takes out"
        return "hypothetical_mix", (
            f"This {moved} {dollars(abs(flow))}, so the two sides hold different amounts of "
            "money. A smaller or larger loss would come partly from that."
        )
    if not same_preference:
        return "hypothetical_mix", (
            "This changes your holdings and your risk preference at once, so the health scores "
            "answer different questions. Test one at a time."
        )
    return "same_account", None


# ── one side ───────────────────────────────────────────────────────


def _score(book: _Book, window: _Window, preference: int) -> PortfolioScore | None:
    if window.returns is None:
        return None
    positions = [
        AssetPosition(t, t, "public_security", float(v)) for t, v in book.values.items() if v > 0
    ]
    if book.cash > 0:
        positions.append(AssetPosition("__CASH__", "Account cash", "cash", float(book.cash)))
    try:
        score = score_portfolio(
            positions,
            window.returns,
            risk_preference=preference,
            risk_free_rate=0.045,
            leverage=float(book.gross / book.equity),
        )
    except ValueError:
        return None
    if score.metrics.dropped_tickers or score.metrics.data_coverage < 0.999999:
        return None
    return score


def _same_days(books: list[_Book], window: _Window) -> _Window:
    """Every side on the same days. A side that is mostly one new stock has no
    history from before it was listed, and then no side uses those days."""
    scores = [_score(book, window, 3) for book in books]
    days = min(s.metrics.observations if s else 0 for s in scores)
    if window.returns is None or days < MIN_SHARED_DAYS:
        return replace(window, returns=None)
    returns = window.returns.tail(days)
    start = returns.index[0]
    return replace(
        window,
        returns=returns,
        history_start=start.date().isoformat(),
        stood_in_for=[t for t in window.limited_by if returns[t].first_valid_index() > start],
    )


def _historical(book: _Book, window: _Window, preference: int) -> HistoricalRisk | None:
    score = _score(book, window, preference)
    if score is None:
        return None
    metrics, equity = score.metrics, float(book.equity)
    return HistoricalRisk(
        annual_volatility=metrics.annual_volatility,
        var_95_1d_pct=metrics.var_95_daily,
        var_95_1d_usd=metrics.var_95_daily * equity,
        cvar_95_1d_pct=metrics.cvar_95_daily,
        cvar_95_1d_usd=metrics.cvar_95_daily * equity,
        health_score=int(score.overall_score),
    )


def _check_leverage(book: _Book) -> None:
    if book.equity <= 0 or book.gross / book.equity > MAX_LEVERAGE:
        reject(
            "unsupported_leverage",
            f"The account would be worth {dollars(book.equity)} after the loan, with "
            f"{dollars(book.gross)} invested or in cash. That is outside what can be compared here.",
        )


def _side(
    book: _Book, window: _Window, preference: int, shock_pct: float, limit: Decimal | None
) -> CompareSide:
    equity, gross = book.equity, book.gross
    down = parallel_shock(book.values, shock_pct)
    up = parallel_shock(book.values, -shock_pct)
    remaining = limit_remaining(down.pnl, limit)
    invested = sum(book.values.values(), ZERO)
    ordered = sorted(book.values.items(), key=lambda kv: (-kv[1], kv[0]))
    return CompareSide(
        net_equity=usd(equity),
        gross_assets=usd(gross),
        cash=usd(book.cash),
        margin_loan=usd(book.loan),
        leverage=float(gross / equity),
        largest_position=ordered[0][0] if ordered else None,
        largest_position_weight=float(ordered[0][1] / invested) if ordered else None,
        positions=[
            ComparePosition(ticker=t, market_value=usd(v), scenario_pnl_usd=usd(down.by_ticker[t]))
            for t, v in ordered
        ],
        scenario_pnl_usd=usd(down.pnl),
        scenario_pct_of_net_equity=float(down.pnl / equity),
        net_equity_after_scenario=usd(equity + down.pnl),
        opposite_pnl_usd=usd(up.pnl),
        limit_remaining_usd=None if remaining is None else usd(remaining),
        historical=_historical(book, window, preference),
    )


# ── the comparison ─────────────────────────────────────────────────


_BASIS_NOTE = {
    "split_adjusted_price": "Past price moves leave out dividends.",
    "adjusted_close": "Past price moves count dividends.",
    "mixed": "Some past price moves count dividends and some do not, so read them as rough.",
}


def _price_basis(basis: dict[str, str], symbols: list[str]):
    """How past prices were adjusted: for splits only, or for dividends too. One
    unnamed or different ticker makes it "mixed", never a guess."""
    used = {basis.get(s) for s in symbols}
    for one in ("split_adjusted_price", "adjusted_close"):
        if used == {one}:
            return one
    return "mixed"


def _digest(capture: Capture, shock_pct: float, limit: float | None, plan_preference: int) -> str:
    payload = {
        "account": copilot_compare.account_payload(capture.context),
        "prices": capture.prices.to_json(date_format="iso", double_precision=15),
        "sources": capture.sources,
        "basis": capture.basis,
        "version": METHODOLOGY_VERSION,
        "shock_pct": shock_pct,
        "loss_limit_usd": limit,
        "risk_preference": [capture.risk_preference, plan_preference],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, allow_nan=False).encode()).hexdigest()


def compare(
    capture: Capture,
    plans: list[UserPlan],
    *,
    shock_pct: float,
    loss_limit_usd: float | None,
    plan_risk_preference: int | None = None,
    result_ids: list[UUID] | None = None,
) -> AccountComparison:
    """Pure: the same capture and plans always give the same figures."""
    context = capture.context
    for label, value in (("cash", context.cash_balance), ("loan", context.margin_loan)):
        if isinstance(value, bool) or not np.isfinite(value) or value < 0:
            reject(
                "invalid_account", f"The account's {label} amount is not valid. Correct it first."
            )
    require_complete(context, capture.prices, capture.captured_at)
    for ticker in check_request(context, plans):
        if not _is_fresh(capture.prices, ticker, capture.captured_at):
            reason, last = _price_gap(capture.prices, ticker)
            since = f" Its last price is from {last}." if last else ""
            reject(
                "ticker_not_priced",
                f"No current price was found for {ticker}.{since}",
                ticker=ticker,
                reason=reason,
            )
    window = _shared_window(capture.prices, capture.captured_at)
    baseline_preference = capture.risk_preference
    preference = plan_risk_preference or baseline_preference
    limit = None if loss_limit_usd is None else Decimal(str(loss_limit_usd))
    book = _Book(
        {
            t: _exact(Decimal(str(h["shares"])) * window.closes[t])
            for t, h in sorted(context.holdings.items())
        },
        _exact(context.cash_balance),
        _exact(context.margin_loan),
    )
    _check_leverage(book)
    applied: list[tuple[_Book, Decimal]] = []
    for number, plan in enumerate(plans, 1):
        after, flow = _apply(book, plan, number)
        if after.equity != book.equity + flow:
            raise RuntimeError("The comparison created or lost money")
        _check_leverage(after)
        applied.append((after, flow))
    window = _same_days([book, *(after for after, _ in applied)], window)
    baseline = _side(book, window, baseline_preference, shock_pct, limit)
    results: list[PlanResult] = []
    for index, (plan, (after, flow)) in enumerate(zip(plans, applied)):
        kind, reason = _kind(plan, flow, preference == baseline_preference)
        results.append(
            PlanResult(
                result_id=result_ids[index] if result_ids else uuid4(),
                plan=plan,
                kind=kind,
                comparable=reason is None,
                not_comparable_reason=reason,
                side=_side(after, window, preference, shock_pct, limit),
            )
        )
    sides = [baseline, *(r.side for r in results)]
    has_history = all(s.historical is not None for s in sides)
    if not has_history:
        # Never an estimate on one side only.
        for side in sides:
            side.historical = None
    symbols = list(capture.prices.columns)
    basis = _price_basis(capture.basis, symbols)
    return AccountComparison(
        portfolio_id=context.portfolio_id,
        snapshot=CompareSnapshot(
            captured_at=capture.captured_at,
            input_digest=_digest(capture, shock_pct, loss_limit_usd, preference),
            methodology_version=METHODOLOGY_VERSION,
            price_as_of=window.price_as_of,
            history_start=window.history_start,
            observations=len(window.returns) if has_history and window.returns is not None else 0,
            window_limited_by=window.limited_by,
            stood_in_for=window.stood_in_for,
            price_basis=basis,
            sources={s: capture.sources.get(s, "unknown") for s in symbols},
            risk_preference=baseline_preference,
            plan_risk_preference=preference,
        ),
        shock_pct=shock_pct,
        loss_limit_usd=loss_limit_usd,
        baseline=baseline,
        plans=results,
        limitations=_limitations(window, sides, has_history, basis),
    )


def _listed(tickers: list[str]) -> str:
    return (
        f"{', '.join(tickers)} {'was' if len(tickers) == 1 else 'were'} listed less than a year ago"
    )


def _limitations(
    window: _Window, sides: list[CompareSide], has_history: bool, basis: str
) -> list[str]:
    moved = (
        "stock, fund and coin"
        if any(is_crypto_pair(s) for s in window.closes)
        else "stock and fund"
    )
    notes = [
        "This is a calculation on paper. Nothing was bought, sold or moved.",
        f"Every side uses the closing prices of {window.price_as_of}. Fees, taxes and the gap "
        "between buying and selling prices are counted as zero.",
        f"The scenario moves every {moved} by the same percentage at once. Real prices "
        "move by different amounts.",
    ]
    if window.last_is_older:
        notes.append(
            f"{window.price_as_of} is the latest day with a price for every holding. Some have a "
            "newer price that is not used."
        )
    if any(s.margin_loan for s in sides):
        notes.append(
            "Your broker's loan rate is not known here, so any difference in interest is not shown."
        )
    if has_history:
        notes.append(
            "Past swings and the health score use the same days for every side, so they can "
            "differ from the Today page. They assume 4.5% a year on cash and on the loan, and a "
            "real loss can be larger."
        )
        notes.append(_BASIS_NOTE[basis])
    else:
        notes.append(
            "There are too few shared days of price history for past swings or a health score."
        )
    filled = window.stood_in_for
    first = [t for t in window.limited_by if t not in filled]
    if has_history and first:
        notes.append(f"{_listed(first)}, so every side starts there.")
    if has_history and filled:
        notes.append(
            f"{_listed(filled)}. For the days before, the rest of the account stands in, scaled "
            "to how much it has moved since."
        )
    return notes
