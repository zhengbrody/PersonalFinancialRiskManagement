"""Ledger endpoints: auth, validation, the provisioning 503, refusal mapping,
and that nothing sensitive is echoed. The database is a fake here; the real
rules are proven in test_transaction_ledger_postgres.py."""

import logging
import re
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from postgrest.exceptions import APIError as PostgrestError

from backend.tests.market_rows import LAST_CLOSE, Clock, latest_rows

BOOK = "55555555-5555-4555-8555-555555555555"
BATCH = "88888888-8888-4888-8888-888888888888"
URL = f"/api/v1/portfolios/{BOOK}/transactions"
BUY = {
    "occurred_on": "2025-03-03",
    "kind": "buy",
    "ticker": "AAPL",
    "quantity": 2,
    "price": 100,
    "amount": -200,
}


def db_error(code, message="x"):
    return PostgrestError({"code": code, "message": message, "details": None, "hint": None})


class FakeDb:
    """Records calls and answers them; raises ``fail`` when set."""

    def __init__(self):
        self.calls, self.fail, self.tokens = [], None, []
        self.rpc_rows = {}
        self.table_rows = []

    def __call__(self, access_token):
        self.tokens.append(access_token)
        return self

    def rpc(self, name, params):
        self.calls.append(("rpc", name, params))
        return SimpleNamespace(execute=lambda: self._answer(self.rpc_rows.get(name, [])))

    def table(self, name):
        self.calls.append(("table", name))
        return _Chain(self)

    def _answer(self, rows):
        if self.fail:
            raise self.fail
        return SimpleNamespace(data=rows)


class _Chain:
    def __init__(self, db):
        self.db, self.verb, self.filters = db, "select", {}
        self.window, self.ordered = slice(None), []

    def select(self, _):
        return self

    def delete(self):
        self.verb = "delete"
        return self

    def eq(self, key, value):
        self.filters[key] = value
        return self

    def order(self, column, **__):
        self.ordered.append(column)
        return self

    def limit(self, _):
        return self

    def range(self, first, last):
        self.window = slice(first, last + 1)
        return self

    def execute(self):
        self.db.calls.append((self.verb, dict(self.filters)))
        self.db.ordered = self.ordered
        return self.db._answer(self.db.table_rows[self.window])


@pytest.fixture
def db(monkeypatch):
    fake = FakeDb()
    # Patch the real client factory, so the service's own token plumbing runs.
    monkeypatch.setattr(
        "libs.auth.client.get_supabase", lambda access_token=None: fake(access_token)
    )
    return fake


@pytest.fixture
def auth(mint_token):
    return {"Authorization": f"Bearer {mint_token()}"}


@pytest.mark.parametrize(
    "method,path",
    [
        ("post", "/import"),
        ("get", ""),
        ("get", "/events"),
        ("get", "/performance"),
        ("delete", f"/batches/{BATCH}"),
    ],
)
def test_every_endpoint_requires_a_signed_in_user(test_client, db, method, path):
    kwargs = {"json": {"source": "robinhood_activity", "events": [BUY]}} if method == "post" else {}
    assert getattr(test_client, method)(URL + path, **kwargs).status_code == 401
    assert db.calls == []


def test_the_api_admits_exactly_the_kinds_the_database_does():
    # A kind only one of them knows has the user's whole import refused.
    from typing import get_args

    from backend.app.schemas.ledger import LedgerKind

    root = Path(__file__).resolve().parents[2]
    sql = (root / "supabase/migrations/0023_ledger_bonus_and_undone_transfers.sql").read_text()
    listed = sql.split("check (kind in (")[1].split("))")[0]
    assert set(re.findall(r"'(\w+)'", listed)) == set(get_args(LedgerKind))


def test_import_passes_the_callers_token_and_typed_events_to_the_database(test_client, db, auth):
    db.rpc_rows["import_portfolio_transactions"] = [
        {"batch_id": BATCH, "rows_received": 1, "rows_stored": 1, "rows_duplicate": 0}
    ]
    r = test_client.post(
        URL + "/import", json={"source": "robinhood_activity", "events": [BUY]}, headers=auth
    )
    assert r.status_code == 200
    assert r.json()["data"] == {
        "batch_id": BATCH,
        "rows_received": 1,
        "rows_stored": 1,
        "rows_duplicate": 0,
    }
    ((_, name, params),) = db.calls
    assert name == "import_portfolio_transactions"
    assert params["p_portfolio_id"] == BOOK and params["p_source"] == "robinhood_activity"
    # Absent optional fields are omitted, not sent as nulls.
    assert params["p_events"] == [
        {
            "occurred_on": "2025-03-03",
            "kind": "buy",
            "ticker": "AAPL",
            "quantity": "2",
            "price": "100",
            "amount": "-200",
        }
    ]
    # The caller's own JWT, never a service credential.
    assert db.tokens == [auth["Authorization"].removeprefix("Bearer ")]


def test_a_repeat_import_reports_nothing_new_without_a_batch(test_client, db, auth):
    db.rpc_rows["import_portfolio_transactions"] = [
        {"batch_id": None, "rows_received": 1, "rows_stored": 0, "rows_duplicate": 1}
    ]
    r = test_client.post(
        URL + "/import", json={"source": "robinhood_activity", "events": [BUY]}, headers=auth
    )
    assert r.status_code == 200 and r.json()["data"]["batch_id"] is None


@pytest.mark.parametrize(
    "body",
    [
        {"source": "robinhood_activity", "events": []},
        {"source": "somewhere_else", "events": [BUY]},
        {"source": "robinhood_activity", "events": [dict(BUY, kind="short_sale")]},
        {"source": "robinhood_activity", "events": [dict(BUY, ticker="=CMD()")]},
        {"source": "robinhood_activity", "events": [dict(BUY, amount=1.234)]},  # sub-cent
        {"source": "robinhood_activity", "events": [dict(BUY, amount=1e15)]},
        {"source": "robinhood_activity", "events": [dict(BUY, quantity="NaN")]},
        {"source": "robinhood_activity", "events": [dict(BUY, occurred_on="not-a-date")]},
        {"source": "robinhood_activity", "events": [dict(BUY, note="free text")]},  # unknown field
        {"source": "robinhood_activity", "events": [BUY], "user_id": "someone"},
        {"source": "robinhood_activity", "events": [BUY] * 10001},
    ],
)
def test_malformed_requests_are_rejected_before_the_database(test_client, db, auth, body):
    assert test_client.post(URL + "/import", json=body, headers=auth).status_code == 422
    assert db.calls == []


def test_a_malformed_portfolio_id_never_reaches_the_database(test_client, db, auth):
    r = test_client.get("/api/v1/portfolios/not-a-uuid/transactions", headers=auth)
    assert r.status_code == 422 and db.calls == []


@pytest.mark.parametrize(
    "error,status,code",
    [
        (db_error("P0001", "ledger_portfolio_not_found"), 404, "not_found"),
        (db_error("P0001", "ledger_full"), 409, "ledger_full"),
        (db_error("P0001", "ledger_invalid_events"), 422, "invalid_transactions"),
        (db_error("23514", "violates check constraint"), 422, "invalid_transactions"),
        (db_error("22007", "invalid input syntax for type date"), 422, "invalid_transactions"),
        (db_error("23502", "null value in column source"), 422, "invalid_transactions"),
        # The portfolio was deleted while the import ran.
        (db_error("23503", "violates foreign key constraint"), 404, "not_found"),
        # An unknown P0001 or any other failure is OUR fault, not the caller's.
        (db_error("P0001", "something_else"), 500, "server_error"),
        (db_error("57014", "canceling statement"), 500, "server_error"),
        (RuntimeError("AAPL 200 secret detail"), 500, "server_error"),
    ],
)
def test_database_refusals_map_to_fixed_responses(
    test_client, db, auth, error, status, code, caplog
):
    db.fail = error
    with caplog.at_level(logging.WARNING):
        r = test_client.post(
            URL + "/import", json={"source": "robinhood_activity", "events": [BUY]}, headers=auth
        )
    assert r.status_code == status and r.json()["error"]["code"] == code
    # Neither the response nor the log repeats database text or event contents.
    for text in (r.text, caplog.text):
        assert "secret detail" not in text and "violates check" not in text


@pytest.mark.parametrize("code", ["42P01", "42883", "PGRST202", "PGRST205"])
@pytest.mark.parametrize(
    "method,path",
    [
        ("post", "/import"),
        ("get", ""),
        ("get", "/events"),
        ("get", "/performance"),
        ("delete", f"/batches/{BATCH}"),
    ],
)
def test_an_unapplied_migration_is_a_503_on_every_endpoint(
    test_client, db, auth, book, code, method, path
):
    db.fail = db_error(code, "relation does not exist")
    kwargs = {"json": {"source": "robinhood_activity", "events": [BUY]}} if method == "post" else {}
    assert getattr(test_client, method)(URL + path, headers=auth, **kwargs).status_code == 503


def test_overview_folds_the_database_totals_by_year(test_client, db, auth):
    db.table_rows = [
        {
            "id": BATCH,
            "source": "robinhood_activity",
            "date_from": "2024-12-10",
            "date_to": "2025-08-01",
            "rows_received": 7,
            "rows_stored": 6,
            "created_at": "2025-09-01T00:00:00+00:00",
        }
    ]
    db.rpc_rows["portfolio_transaction_summary"] = [
        {"year": 2024, "kind": "dividend", "events": 1, "amount": 0.75,
         "first_on": "2024-12-10", "last_on": "2024-12-10"},
        {"year": 2025, "kind": "deposit", "events": 2, "amount": 1500,
         "first_on": "2025-01-02", "last_on": "2025-02-03"},
        {"year": 2025, "kind": "withdrawal", "events": 1, "amount": -200,
         "first_on": "2025-05-01", "last_on": "2025-05-01"},
        {"year": 2025, "kind": "margin_interest", "events": 3, "amount": -12.5,
         "first_on": "2025-03-01", "last_on": "2025-05-01"},
        {"year": 2025, "kind": "bonus", "events": 1, "amount": 7.25,
         "first_on": "2025-04-01", "last_on": "2025-04-01"},
        {"year": 2025, "kind": "split", "events": 1, "amount": None,
         "first_on": "2025-08-01", "last_on": "2025-08-01"},
        {"year": 2025, "kind": "buy", "events": 4, "amount": -800,
         "first_on": "2025-01-03", "last_on": "2025-06-01"},
    ]  # fmt: skip
    data = test_client.get(URL, headers=auth).json()["data"]
    assert data["events"] == 13
    assert (data["first_on"], data["last_on"]) == ("2024-12-10", "2025-08-01")
    assert [y["year"] for y in data["years"]] == [2025, 2024]
    assert data["years"][0] == {
        "year": 2025,
        "deposits": 1500.0,
        "withdrawals": -200.0,
        "net_contributions": 1300.0,
        "dividends": 0.0,
        "interest": 0.0,
        "margin_interest": -12.5,
        "bonuses": 7.25,
        "fees": 0.0,
        "events": 12,  # trades and the split are counted, but add to no cash total
    }
    assert data["batches"][0]["rows_stored"] == 6
    # Both reads are scoped to this portfolio.
    assert ("select", {"portfolio_id": BOOK}) in db.calls


def test_an_empty_history_is_an_empty_overview_not_an_error(test_client, db, auth):
    data = test_client.get(URL, headers=auth).json()["data"]
    assert data == {"batches": [], "years": [], "events": 0, "first_on": None, "last_on": None}


def test_delete_is_scoped_to_the_portfolio_and_404s_when_nothing_matched(test_client, db, auth):
    db.table_rows = [{"id": BATCH}]
    r = test_client.delete(f"{URL}/batches/{BATCH}", headers=auth)
    assert r.status_code == 200 and r.json()["data"] == {"deleted": True}
    assert ("delete", {"id": BATCH, "portfolio_id": BOOK}) in db.calls

    db.table_rows = []  # someone else's batch looks exactly like a missing one
    assert test_client.delete(f"{URL}/batches/{BATCH}", headers=auth).status_code == 404


def event(n, **over):
    return {
        "occurred_on": "2025-01-01",
        "kind": "deposit",
        "ticker": None,
        "quantity": None,
        "price": None,
        "amount": 1.0 + n,
        "option_type": None,
        "strike": None,
        "expiry": None,
        **over,
    }


@pytest.mark.parametrize("count", [0, 999, 1000, 2001])
def test_events_are_read_to_the_last_page(test_client, db, auth, count):
    db.table_rows = [event(n) for n in range(count)]
    body = test_client.get(URL + "/events", headers=auth).json()
    assert [e["amount"] for e in body["data"]["events"]] == [1.0 + n for n in range(count)]
    assert all(filters == {"portfolio_id": BOOK} for verb, filters in _selects(db))
    # Pages are only consistent under a total order.
    assert db.ordered == ["occurred_on", "id"]


def _selects(db):
    return [call for call in db.calls if call[0] == "select"]


@pytest.fixture
def book(monkeypatch):
    """The caller's saved portfolio, as the portfolios table returns it."""
    row = {
        "id": BOOK,
        "holdings": {"AAPL": {"shares": 10}},
        "cash_balance": 100,
        "margin_loan": 900,
        "contributed_capital": 0,
    }
    seen = []

    def get(portfolio_id, access_token=None):
        seen.append((portfolio_id, access_token))
        return dict(row) if row else None

    monkeypatch.setattr("libs.auth.portfolios.get_portfolio", get)
    row["seen"] = seen
    return row


def test_performance_prices_the_callers_own_portfolio(test_client, db, auth, book, monkeypatch):
    db.table_rows = [
        event(0, amount=1000),
        event(1, kind="buy", ticker="AAPL", quantity=10, amount=-1800),
    ]
    priced = []
    monkeypatch.setattr(
        "backend.app.api.v1.risk.account_net_equity",
        lambda context: priced.append(context) or 1500.0,
    )
    data = test_client.get(URL + "/performance", headers=auth).json()["data"]
    assert data["account"]["available"] is True
    assert data["account"]["gain"] == 500.0
    assert data["realized"] == {"years": [], "excluded": []}
    assert priced[0].portfolio_id == BOOK
    token = auth["Authorization"].removeprefix("Bearer ")
    assert book["seen"] == [(BOOK, token)]
    assert set(db.tokens) == {token}


def test_performance_does_not_price_anything_when_nothing_is_saved(
    test_client, db, auth, book, monkeypatch
):
    monkeypatch.setattr(
        "backend.app.api.v1.risk.account_net_equity", lambda _: pytest.fail("priced for nothing")
    )
    data = test_client.get(URL + "/performance", headers=auth).json()["data"]
    assert data["account"]["available"] is False


def test_performance_withholds_the_return_of_unreadable_holdings_without_echoing_them(
    test_client, db, auth, book, caplog
):
    book["holdings"] = {"AAPL": {"shares": "secret"}}
    response = test_client.get(URL + "/performance", headers=auth)
    assert response.status_code == 200
    assert response.json()["data"]["account"]["available"] is False
    assert "secret" not in response.text + caplog.text


def test_performance_of_someone_elses_portfolio_is_not_found(test_client, db, auth, monkeypatch):
    monkeypatch.setattr("libs.auth.portfolios.get_portfolio", lambda *_, **__: None)
    response = test_client.get(URL + "/performance", headers=auth)
    assert response.status_code == 404
    assert db.calls == []


# ── the account value the return is measured against ────────────────────


def net_equity(
    monkeypatch, holdings, *, prices, option_rows=(), cash=100.0, loan=40.0, last_close=LAST_CLOSE
):
    from backend.app.api.v1 import risk
    from backend.app.services import market_data, options_analytics
    from libs.auth.active_portfolio import ActivePortfolioContext

    frame = pd.DataFrame(prices)
    frame.index = pd.date_range(end=last_close, periods=len(frame))
    rows = lambda tickers, **_: latest_rows(frame, tickers)  # noqa: E731
    monkeypatch.setattr(market_data, "get_latest_prices", rows)
    monkeypatch.setattr(risk, "datetime", Clock)
    monkeypatch.setattr(
        options_analytics, "analyze_contracts", lambda specs: {"results": list(option_rows)}
    )
    return risk.account_net_equity(ActivePortfolioContext(BOOK, holdings, cash, loan, 0.0))


OPTION = {
    "asset_type": "option",
    "shares": 1,
    "option_side": "long",
    "option_type": "call",
    "underlying": "AAPL",
    "strike": 150,
    "expiry": "2030-06-21",
}


def test_net_equity_counts_stock_options_cash_and_loan(monkeypatch):
    holdings = {"AAPL": {"shares": 10}, "AAPL300621C00150000": OPTION}
    value = net_equity(
        monkeypatch, holdings, prices={"AAPL": [4.0, 5.0]}, option_rows=[{"market_value": 70.0}]
    )
    assert value == 10 * 5 + 70 + 100 - 40


def test_a_cash_only_account_is_worth_its_cash(monkeypatch):
    assert net_equity(monkeypatch, {}, prices={}) == 60.0


@pytest.mark.parametrize(
    "holdings,prices,option_rows",
    [
        ({"AAPL": {"shares": 10}, "ZZZ": {"shares": 1}}, {"AAPL": [5.0]}, []),
        ({"ZZZ": {"shares": 1}}, {"ZZZ": [float("nan")]}, []),
        ({"ZZZ": {"shares": 1}}, {"ZZZ": [0.0]}, []),
        ({"O": OPTION}, {}, [{"market_value": 70.0, "source": "theoretical_fallback"}]),
        ({"AAPL": {"shares": -10}}, {"AAPL": [5.0]}, []),
        ({"O": OPTION}, {}, [{"market_value": None}]),
    ],
)
def test_an_incompletely_priced_account_has_no_value(monkeypatch, holdings, prices, option_rows):
    assert net_equity(monkeypatch, holdings, prices=prices, option_rows=option_rows) is None


@pytest.mark.parametrize("last_close,priced", [("2026-12-09", True), ("2026-12-08", False)])
def test_an_old_price_is_no_price(monkeypatch, last_close, priced):
    value = net_equity(
        monkeypatch, {"AAPL": {"shares": 1}}, prices={"AAPL": [5.0]}, last_close=last_close
    )
    assert (value is not None) is priced


def test_an_unreachable_price_source_is_unpriced_not_an_error(monkeypatch):
    from backend.app.api.v1 import risk
    from backend.app.services import market_data
    from libs.auth.active_portfolio import ActivePortfolioContext

    def boom(*_, **__):
        raise RuntimeError("down")

    monkeypatch.setattr(market_data, "get_latest_prices", boom)
    context = ActivePortfolioContext(BOOK, {"AAPL": {"shares": 1}}, 0.0, 0.0, 0.0)
    assert risk.account_net_equity(context) is None
