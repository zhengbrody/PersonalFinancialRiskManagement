"""Ledger endpoints: auth, validation, the provisioning 503, refusal mapping,
and that nothing sensitive is echoed. The database is a fake here; the real
rules are proven in test_transaction_ledger_postgres.py."""

import logging
from types import SimpleNamespace

import pytest
from postgrest.exceptions import APIError as PostgrestError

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

    def select(self, _):
        return self

    def delete(self):
        self.verb = "delete"
        return self

    def eq(self, key, value):
        self.filters[key] = value
        return self

    def order(self, *_, **__):
        return self

    def limit(self, _):
        return self

    def execute(self):
        self.db.calls.append((self.verb, dict(self.filters)))
        return self.db._answer(self.db.table_rows)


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
    [("post", "/import"), ("get", ""), ("delete", f"/batches/{BATCH}")],
)
def test_every_endpoint_requires_a_signed_in_user(test_client, db, method, path):
    kwargs = {"json": {"source": "robinhood_activity", "events": [BUY]}} if method == "post" else {}
    assert getattr(test_client, method)(URL + path, **kwargs).status_code == 401
    assert db.calls == []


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
    [("post", "/import"), ("get", ""), ("delete", f"/batches/{BATCH}")],
)
def test_an_unapplied_migration_is_a_503_on_every_endpoint(
    test_client, db, auth, code, method, path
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
        {"year": 2025, "kind": "split", "events": 1, "amount": None,
         "first_on": "2025-08-01", "last_on": "2025-08-01"},
        {"year": 2025, "kind": "buy", "events": 4, "amount": -800,
         "first_on": "2025-01-03", "last_on": "2025-06-01"},
    ]  # fmt: skip
    data = test_client.get(URL, headers=auth).json()["data"]
    assert data["events"] == 12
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
        "fees": 0.0,
        "events": 11,  # trades and the split are counted, but add to no cash total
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
