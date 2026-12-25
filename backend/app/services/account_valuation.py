"""What an account is worth, and how the prices of its current holdings moved.

One pure calculation behind the account overview, the score's account figures
and the saved snapshots. Nothing is fetched here.

**One day for every stock.** All stocks are valued on the same exchange day, so
a live price for one holding is never added to yesterday's close for another:

* a day's price is its final close, or a trade from that day whose exact time
  is known; a price whose time is unknown is never used;
* the day is the newest session, or the one before it when that covers more of
  the holdings. A holding without a price on that day keeps its own last close
  for a week, and is left out of the price change.

**Coins** are valued on that same day. A coin's daily bar is a UTC day and
final at the next UTC midnight; a weekend or holiday bar is never used, so a
coin's weekend move is in the next session's price change.

**Unknown is not zero.** A holding that cannot be valued becomes a named gap,
and every whole-account figure is ``None`` until it is closed.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal, Mapping, Optional

from libs.mindmarket_core.crypto_assets import bar_is_final, is_crypto_pair
from libs.mindmarket_core.market_calendar import (
    close_is_final,
    exchange_time,
    is_session,
    previous_session,
)
from libs.mindmarket_core.options_positions import signed_option_quantity

from ..schemas.account_overview import GapReason
from ._common import is_crypto_holding, is_option_holding, normalize_asset_type

_STALE_AFTER = timedelta(days=7)

# US symbols, share classes (BRK.B) and dollar pairs (BTC-USD).
_US_SYMBOL = re.compile(r"[A-Z0-9]{1,12}([.\-][A-Z0-9]{1,3})?")
# Suffixes of exchanges that do not quote in dollars.
_FOREIGN_SUFFIX = {
    *("L", "T", "V", "F", "HK", "SS", "SZ", "TO", "NE", "CN", "PA", "DE", "AS", "SW", "MI"),
    *("AX", "NZ", "KS", "KQ", "TW", "TWO", "SI", "NS", "BO", "SA", "MX", "ST", "OL", "CO", "HE"),
    *("BR", "MC", "LS", "VI", "IR", "JK", "BK", "KL", "TA", "JO", "IS", "WA"),
}

ChangeUnavailable = Literal["no_prior_close", "dates_differ", "incomplete"]


@dataclass(frozen=True)
class ValuedHolding:
    ticker: str
    kind: Literal["equity", "option"]
    quantity: Optional[float]
    price: Optional[float] = None
    price_as_of: Optional[str] = None
    source: Optional[str] = None
    value: Optional[Decimal] = None  # signed: a written option is negative
    previous_value: Optional[Decimal] = None  # the same quantity at the earlier close
    gap: Optional[GapReason] = None
    last_price_date: Optional[str] = None
    asset_class: Literal["security", "crypto"] = "security"

    @property
    def change(self) -> Optional[Decimal]:
        if self.value is None or self.previous_value is None:
            return None
        return self.value - self.previous_value


@dataclass(frozen=True)
class PriceChange:
    """Price move of the covered holdings between two consecutive sessions."""

    covered: tuple[str, ...]
    excluded: tuple[str, ...]
    amount: Optional[Decimal] = None
    previous_value: Optional[Decimal] = None
    from_date: Optional[str] = None
    to_date: Optional[str] = None
    unavailable: Optional[ChangeUnavailable] = None


@dataclass(frozen=True)
class AccountValue:
    holdings: tuple[ValuedHolding, ...]
    cash: Decimal
    loan: Decimal
    change: PriceChange
    basis: Literal["close", "intraday"]
    quote_time: Optional[datetime]  # the oldest trade used, when intraday

    @property
    def gaps(self) -> tuple[ValuedHolding, ...]:
        return tuple(h for h in self.holdings if h.gap)

    @property
    def complete(self) -> bool:
        return not self.gaps

    @property
    def stocks(self) -> dict[str, Decimal]:
        return {
            h.ticker: h.value for h in self.holdings if h.kind == "equity" and h.value is not None
        }

    @property
    def stock_value(self) -> Decimal:
        """Stocks and funds that could be valued. Not a total when there are gaps."""
        return sum(self.stocks.values(), Decimal(0))

    @property
    def option_value(self) -> Optional[Decimal]:
        """Signed. Zero without options, ``None`` while any contract is unpriced."""
        values = [h.value for h in self.holdings if h.kind == "option"]
        return None if None in values else sum(values, Decimal(0))

    @property
    def known_value(self) -> Decimal:
        return sum((h.value for h in self.holdings if h.value is not None), self.cash)

    @property
    def gross_assets(self) -> Optional[Decimal]:
        return self.known_value if self.complete else None

    @property
    def net_equity(self) -> Optional[Decimal]:
        return self.known_value - self.loan if self.complete else None

    @property
    def as_of(self) -> Optional[str]:
        return min((h.price_as_of for h in self.holdings if h.price_as_of), default=None)


def value_account(
    holdings: Mapping[str, Any],
    *,
    prices: Mapping[str, Any],
    option_values: Mapping[str, Optional[float]],
    cash: float,
    margin_loan: float,
    now: datetime,
) -> AccountValue:
    """Value one account at ``now``.

    ``prices`` maps an upper-case ticker to a ``market_data.LatestPrice``;
    ``option_values`` maps a holding's key to its signed market value, ``None``
    when no market price was found. Rows with a quantity of zero are ignored."""
    stocks: list[tuple[ValuedHolding, _Prices]] = []
    rows: dict[str, ValuedHolding] = {}
    for key, raw in holdings.items():
        holding = raw if isinstance(raw, Mapping) else {}
        ticker = str(key).upper()
        if is_option_holding(holding):
            row = _option(ticker, holding, option_values.get(key))
        else:
            coin = is_crypto_holding(ticker, holding)
            row = ValuedHolding(
                ticker,
                "equity",
                _number(holding.get("shares")),
                gap=_unusable(ticker, holding),
                asset_class="crypto" if coin else "security",
            )
            if row.gap is None and row.quantity:
                stocks.append((row, _Prices.read(prices.get(ticker), now, coin=coin)))
        if row.quantity != 0:
            rows[ticker] = row

    day = _valuation_day([p for _, p in stocks])
    for row, known in stocks:
        rows[row.ticker] = _stock(row, known, day, now)

    quoted = [
        p.quote_time for r, p in stocks if rows[r.ticker].value is not None and p.quoted_on(day)
    ]
    return AccountValue(
        holdings=tuple(rows.values()),
        cash=_money(cash),
        loan=_money(margin_loan),
        change=_price_change(tuple(rows.values()), day),
        basis="intraday" if quoted else "close",
        quote_time=min(quoted, default=None),
    )


@dataclass(frozen=True)
class _Prices:
    """What is known about one ticker: final closes, and one timed trade."""

    closes: Mapping[date, float]
    quote: Optional[float] = None
    quote_day: Optional[date] = None
    quote_time: Optional[datetime] = None
    source: Optional[str] = None
    close_source: Optional[str] = None

    @classmethod
    def read(cls, row: Any, now: datetime, *, coin: bool = False) -> "_Prices":
        """A coin keeps only what is dated on a session, so a weekend can never
        become its valuation day."""
        if row is None:
            return cls({})
        final = bar_is_final if coin else close_is_final
        closes = {}
        for day_text, value in row.closes:
            day, price = date.fromisoformat(day_text), _number(value)
            if price and price > 0 and final(day, now) and (not coin or is_session(day)):
                closes[day] = price
        quote, at = _number(row.price), row.quote_time
        close_source = row.close_source or row.source
        if not quote or quote <= 0 or at is None or at > now:
            return cls(closes, close_source=close_source)
        day = exchange_time(at).date()
        if coin and not is_session(day):
            return cls(closes, close_source=close_source)
        return cls(closes, quote, day, at, row.source, close_source)

    def quoted_on(self, day: Optional[date]) -> bool:
        return day is not None and self.quote_day == day and day not in self.closes

    def on(self, day: date) -> Optional[float]:
        return self.quote if self.quoted_on(day) else self.closes.get(day)

    def newest(self) -> Optional[date]:
        return max((d for d in [*self.closes, self.quote_day] if d is not None), default=None)


def _valuation_day(known: list[_Prices]) -> Optional[date]:
    days = [d for p in known for d in [*p.closes, p.quote_day] if d is not None and is_session(d)]
    if not days:
        return None
    newest = max(days)

    def comparable(day: date) -> int:
        before = previous_session(day)
        return sum(p.on(day) is not None and p.on(before) is not None for p in known)

    earlier = previous_session(newest)
    return earlier if comparable(earlier) > comparable(newest) else newest


def _stock(row: ValuedHolding, known: _Prices, day: Optional[date], now: datetime) -> ValuedHolding:
    used = day if day is not None and known.on(day) is not None else known.newest()
    price = known.on(used) if used is not None else None
    if used is None or price is None:
        return replace(row, gap="no_price")
    if exchange_time(now).date() - used > _STALE_AFTER:
        return replace(row, gap="stale_price", last_price_date=used.isoformat())
    before = known.on(previous_session(used)) if used == day else None
    shares = Decimal(str(row.quantity))
    return replace(
        row,
        price=price,
        price_as_of=used.isoformat(),
        source=known.source if known.quoted_on(used) else known.close_source,
        value=shares * Decimal(str(price)),
        previous_value=None if before is None else shares * Decimal(str(before)),
        last_price_date=used.isoformat(),
    )


def _option(key: str, holding: Mapping[str, Any], value: Optional[float]) -> ValuedHolding:
    contracts = _number(holding.get("shares"))
    if contracts is None:
        return ValuedHolding(key, "option", None, gap="invalid_quantity")
    quantity = signed_option_quantity(contracts, holding.get("option_side"))
    known = _number(value)
    if known is None and quantity:
        return ValuedHolding(key, "option", quantity, gap="option_unpriced")
    return ValuedHolding(key, "option", quantity, value=Decimal(str(known or 0.0)))


def _unusable(ticker: str, holding: Mapping[str, Any]) -> Optional[GapReason]:
    if normalize_asset_type(holding.get("asset_type")) in {"cash", "real_estate"}:
        return "unsupported_asset"
    if is_crypto_holding(ticker, holding) and not is_crypto_pair(ticker):
        return "unsupported_asset"
    suffix = ticker.rpartition(".")[2] if "." in ticker else ""
    in_dollars = str(holding.get("currency") or "USD").upper() == "USD"
    if not in_dollars or suffix in _FOREIGN_SUFFIX or not _US_SYMBOL.fullmatch(ticker):
        return "unsupported_asset"
    quantity = _number(holding.get("shares"))
    return "invalid_quantity" if quantity is None or quantity < 0 else None


def _price_change(rows: tuple[ValuedHolding, ...], day: Optional[date]) -> PriceChange:
    covered = [h for h in rows if h.change is not None]
    names = tuple(h.ticker for h in covered)
    excluded = tuple(h.ticker for h in rows if h.change is None)
    valued = [h for h in rows if h.kind == "equity" and h.value is not None]
    if not valued:
        return PriceChange(names, excluded, unavailable="incomplete")
    if day is None or not covered:
        return PriceChange(names, excluded, unavailable="no_prior_close")
    value = sum((h.value for h in covered), Decimal(0))
    # A move of a small part of the stocks says little about the holdings.
    if value * 2 < sum((h.value for h in valued), Decimal(0)):
        return PriceChange(names, excluded, unavailable="dates_differ")
    before = sum((h.previous_value for h in covered), Decimal(0))
    return PriceChange(
        covered=names,
        excluded=excluded,
        amount=value - before,
        previous_value=before,
        from_date=previous_session(day).isoformat(),
        to_date=day.isoformat(),
    )


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _money(value: Any) -> Decimal:
    return Decimal(str(max(0.0, _number(value) or 0.0)))
