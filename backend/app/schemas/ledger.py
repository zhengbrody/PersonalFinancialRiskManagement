"""Transaction ledger contracts (migrations 0021 and 0023).

The request model validates shape, enums and numeric bounds only. The rules
that relate fields to each other (a cash event states an amount, an option event names
its whole contract, ...) live in ONE place, the table's CHECK constraints, and
the API reports a violation of them as 422.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

LedgerKind = Literal[
    "buy",
    "sell",
    "option_buy_to_open",
    "option_sell_to_close",
    "option_sell_to_open",
    "option_buy_to_close",
    "option_expired",
    "option_assigned",
    "option_exercised",
    "dividend",
    "interest",
    "margin_interest",
    "bonus",
    "fee",
    "deposit",
    "withdrawal",
    "unapplied_change",
    "shares_transferred_in",
    "shares_transferred_out",
    "split",
    "share_grant",
]
LedgerSource = Literal["robinhood_activity"]

MAX_EVENTS_PER_IMPORT = 10_000


class LedgerEventIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    occurred_on: date
    kind: LedgerKind
    ticker: Optional[str] = Field(
        default=None, pattern=r"^[A-Z][A-Z0-9]{0,9}([.\-][A-Z0-9]{1,4})?$"
    )
    quantity: Optional[Decimal] = Field(default=None, max_digits=19, decimal_places=8)
    price: Optional[Decimal] = Field(default=None, ge=0, max_digits=17, decimal_places=6)
    amount: Optional[Decimal] = Field(default=None, max_digits=15, decimal_places=2)
    option_type: Optional[Literal["call", "put"]] = None
    strike: Optional[Decimal] = Field(default=None, gt=0, max_digits=13, decimal_places=4)
    expiry: Optional[date] = None


class LedgerImportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: LedgerSource
    events: list[LedgerEventIn] = Field(min_length=1, max_length=MAX_EVENTS_PER_IMPORT)


class LedgerImportOut(BaseModel):
    # None when every event was already saved (nothing new, so no batch).
    batch_id: Optional[UUID]
    rows_received: int
    rows_stored: int
    rows_duplicate: int


class LedgerBatchOut(BaseModel):
    id: UUID
    source: LedgerSource
    date_from: date
    date_to: date
    rows_received: int
    rows_stored: int
    created_at: datetime


class LedgerYearOut(BaseModel):
    """One calendar year of recorded cash activity. Every figure is a plain sum
    of saved events; none is an estimate. Outflows are negative. A deposit that
    was cancelled or returned is taken off ``deposits``."""

    year: int
    deposits: float
    withdrawals: float
    net_contributions: float
    dividends: float
    interest: float
    margin_interest: float
    bonuses: float
    fees: float
    events: int


class LedgerOverviewOut(BaseModel):
    batches: list[LedgerBatchOut]
    years: list[LedgerYearOut]
    events: int
    # Span of the saved events; None when nothing is saved.
    first_on: Optional[date]
    last_on: Optional[date]


class LedgerBatchDeletedOut(BaseModel):
    deleted: bool


class LedgerEventOut(BaseModel):
    occurred_on: date
    kind: LedgerKind
    ticker: Optional[str]
    quantity: Optional[float]
    price: Optional[float]
    amount: Optional[float]
    option_type: Optional[Literal["call", "put"]]
    strike: Optional[float]
    expiry: Optional[date]


class LedgerEventsOut(BaseModel):
    events: list[LedgerEventOut]


class RealizedYearOut(BaseModel):
    year: int
    stocks: float
    options: float
    total: float


class RealizedExclusionOut(BaseModel):
    """A security whose closed trades are in no total, and why."""

    name: str
    reason: Literal[
        "history_starts_mid_position",
        "cost_unknown",
        "quantity_unknown",
        "change_not_applied",
        "holdings_differ",
    ]


class RealizedPnlOut(BaseModel):
    years: list[RealizedYearOut]
    excluded: list[RealizedExclusionOut]


AccountReturnReason = Literal[
    "no_deposits",
    "shares_transferred",
    "change_not_applied",
    "cash_not_stated",
    "holdings_differ",
    "cash_differs",
    "not_priced",
]


class AccountReturnOut(BaseModel):
    """Today's value against the money put in. Every result is null unless ``available``;
    ``reasons`` then says what stands in the way."""

    available: bool
    reasons: list[AccountReturnReason]
    # Securities whose saved quantity differs from what the history implies.
    mismatched: list[str]
    ledger_cash: float
    saved_cash: float
    since: Optional[date]
    deposited: float
    withdrawn: float
    includes_free_shares: bool
    gain: Optional[float]
    # gain / deposited
    return_on_deposits: Optional[float]
    # Only when the average deposited dollar has been there a year or more.
    annualized_return: Optional[float]


class LedgerPerformanceOut(BaseModel):
    realized: RealizedPnlOut
    account: AccountReturnOut
