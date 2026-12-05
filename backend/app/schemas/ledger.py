"""Transaction ledger contracts (migration 0021).

The request model validates shape, enums and numeric bounds only. The rules
that relate fields to each other (a deposit is money in, an option event names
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
    "fee",
    "deposit",
    "withdrawal",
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
    of saved events; none is an estimate. Outflows are negative."""

    year: int
    deposits: float
    withdrawals: float
    net_contributions: float
    dividends: float
    interest: float
    margin_interest: float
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
