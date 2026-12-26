"""Transaction ledger repository (migrations 0021 and 0023).

Every call runs through the CALLER's JWT; the service role is never used.
Reads and deletes are decided by Postgres row-level security, not by a WHERE
clause here. Writes go through one database function, the only way rows can be
inserted: it checks that the caller owns the portfolio, stores the batch and
its events atomically, skips duplicates by a key it derives itself, and
enforces the size caps. This module only shapes input and output and
translates the database's fixed error markers.

Nothing here logs an event's contents (tickers, amounts); failures are logged
by exception type only.
"""

from __future__ import annotations

from typing import Any, Optional

_BATCHES = "transaction_import_batches"
_BATCH_COLUMNS = "id,source,date_from,date_to,rows_received,rows_stored,created_at"
_MAX_BATCHES = 200
_EVENTS = "portfolio_transactions"
_EVENT_COLUMNS = "occurred_on,kind,ticker,quantity,price,amount,option_type,strike,expiry"
_PAGE = 1000

# kind → field of a yearly total it adds to.
_CASH_FIELDS = {
    "deposit": "deposits",
    "withdrawal": "withdrawals",
    "dividend": "dividends",
    "interest": "interest",
    "margin_interest": "margin_interest",
    "bonus": "bonuses",
    "fee": "fees",
}


class LedgerError(Exception):
    """A database refusal with a fixed, non-sensitive code."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


_REFUSAL_MARKERS = frozenset({"ledger_portfolio_not_found", "ledger_full", "ledger_invalid_events"})
# Missing table / missing function (PostgreSQL and PostgREST spellings).
_NOT_PROVISIONED_CODES = frozenset({"42P01", "42883", "PGRST202", "PGRST205"})
# CHECK or NOT NULL violation, bad text-to-type cast, numeric overflow, bad date.
_MALFORMED_CODES = frozenset({"23514", "23502", "22P02", "22003", "22007", "22008"})
# Foreign-key violation: the portfolio was deleted while the import ran.
_PORTFOLIO_GONE_CODE = "23503"


def _code(exc: Exception) -> str:
    """The structured error code PostgREST reports (a SQLSTATE or PGRST code)."""
    return str(getattr(exc, "code", "") or "")


def not_provisioned(exc: Exception) -> bool:
    """True when migration 0021 has not been applied (missing table/function)."""
    return _code(exc) in _NOT_PROVISIONED_CODES


def _refusal(exc: Exception) -> Optional[str]:
    """Map a database error to its marker using the structured code and the
    function's own fixed message; free text is never searched or returned."""
    code = _code(exc)
    if code == "P0001":
        message = str(getattr(exc, "message", "") or "")
        return message if message in _REFUSAL_MARKERS else None
    if code in _MALFORMED_CODES:
        return "ledger_invalid_events"
    if code == _PORTFOLIO_GONE_CODE:
        return "ledger_portfolio_not_found"
    return None


def _client(access_token: Optional[str]):
    from libs.auth.client import get_supabase

    return get_supabase(access_token=access_token)


def import_events(
    access_token: Optional[str], portfolio_id: str, source: str, events: list[dict[str, Any]]
) -> dict[str, Any]:
    """Store the events not already saved for this portfolio. Raises
    ``LedgerError`` for a database refusal; other errors propagate."""
    try:
        rows = (
            _client(access_token)
            .rpc(
                "import_portfolio_transactions",
                {"p_portfolio_id": portfolio_id, "p_source": source, "p_events": events},
            )
            .execute()
            .data
        )
    except Exception as exc:
        marker = _refusal(exc)
        if marker:
            raise LedgerError(marker) from None
        raise
    if not rows:
        raise RuntimeError("import returned no result row")
    return dict(rows[0])


def list_batches(access_token: Optional[str], portfolio_id: str) -> list[dict[str, Any]]:
    return list(
        _client(access_token)
        .table(_BATCHES)
        .select(_BATCH_COLUMNS)
        .eq("portfolio_id", portfolio_id)
        .order("created_at", desc=True)
        .limit(_MAX_BATCHES)
        .execute()
        .data
        or []
    )


def list_events(access_token: Optional[str], portfolio_id: str) -> list[dict[str, Any]]:
    """Every saved event, oldest first. Paged: the database API caps a response."""
    client = _client(access_token)
    events: list[dict[str, Any]] = []
    while True:
        page = (
            client.table(_EVENTS)
            .select(_EVENT_COLUMNS)
            .eq("portfolio_id", portfolio_id)
            .order("occurred_on")
            .order("id")
            .range(len(events), len(events) + _PAGE - 1)
            .execute()
            .data
            or []
        )
        events += page
        if len(page) < _PAGE:
            return events


def delete_batch(access_token: Optional[str], portfolio_id: str, batch_id: str) -> bool:
    """Delete one import and (by cascade) its events. False when no such batch
    is visible to the caller — someone else's batch is indistinguishable from a
    missing one."""
    rows = (
        _client(access_token)
        .table(_BATCHES)
        .delete()
        .eq("id", batch_id)
        .eq("portfolio_id", portfolio_id)
        .execute()
        .data
        or []
    )
    return len(rows) > 0


def yearly_totals(access_token: Optional[str], portfolio_id: str) -> dict[str, Any]:
    """Per-year cash totals, aggregated in the database."""
    rows = (
        _client(access_token)
        .rpc("portfolio_transaction_summary", {"p_portfolio_id": portfolio_id})
        .execute()
        .data
        or []
    )
    return summarize(rows)


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Fold (year, kind) rows into one record per year. Pure."""
    years: dict[int, dict[str, Any]] = {}
    events = 0
    first_on: Optional[str] = None
    last_on: Optional[str] = None
    for row in rows:
        year = int(row["year"])
        count = int(row["events"])
        record = years.setdefault(
            year, {"year": year, "events": 0, **{field: 0.0 for field in _CASH_FIELDS.values()}}
        )
        record["events"] += count
        events += count
        field = _CASH_FIELDS.get(row["kind"])
        if field:
            # The table requires an amount on every cash kind, so this is never null.
            record[field] = round(record[field] + float(row["amount"]), 2)
        # ISO dates order lexically.
        if row.get("first_on") and (first_on is None or row["first_on"] < first_on):
            first_on = row["first_on"]
        if row.get("last_on") and (last_on is None or row["last_on"] > last_on):
            last_on = row["last_on"]
    for record in years.values():
        record["net_contributions"] = round(record["deposits"] + record["withdrawals"], 2)
    return {
        "years": [years[y] for y in sorted(years, reverse=True)],
        "events": events,
        "first_on": first_on,
        "last_on": last_on,
    }
