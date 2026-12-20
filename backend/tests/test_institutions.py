"""Contract tests for /api/v1/institutions/* (SEC 13F smart money).

The legacy ``institutional_tracker`` (SEC EDGAR) is monkeypatched so the suite
runs offline. Asserts auth gates, envelope shapes, and fail-soft behaviour
(EDGAR hiccup → empty, never 500).
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _clear_cache():
    from backend.app.services import institutions as svc

    svc.reset_cache()
    yield
    svc.reset_cache()


@pytest.fixture
def fake_active(monkeypatch):
    state = {"holdings": {"NVDA": {"shares": 10}, "MSFT": {"shares": 5}}}
    import libs.auth.active_portfolio as ap

    monkeypatch.setattr(
        ap, "get_active_holdings", lambda access_token=None: dict(state["holdings"])
    )
    return state


@pytest.fixture
def fake_tracker(monkeypatch):
    import institutional_tracker as it

    monkeypatch.setattr(
        it,
        "get_smart_money_signals",
        lambda tickers: [
            {
                "ticker": "NVDA",
                "num_institutions": 18,
                "crowding_score": 0.9,
                "top_holders": ["Berkshire", "Bridgewater"],
                "signal": "HIGH_CONVICTION",
            }
        ],
    )
    monkeypatch.setattr(
        it, "get_top_institutions", lambda: [{"name": "Berkshire Hathaway", "cik": "0001067983"}]
    )
    monkeypatch.setattr(it, "get_institution_name", lambda cik: "Berkshire Hathaway")
    monkeypatch.setattr(
        it,
        "summarize_top_holdings",
        lambda cik, top_n=20: [
            {
                "ticker": "AAPL",
                "name": "Apple",
                "shares": 1000,
                "value": 2.0e8,
                "pct_of_portfolio": 40.0,
            }
        ],
    )
    monkeypatch.setattr(
        it,
        "get_institutional_changes",
        lambda cik: {
            "latest_filing_date": "2026-03-31",
            "previous_filing_date": "2025-12-31",
            "new_positions": [
                {"ticker": "GOOG", "name": "Alphabet", "shares": 500, "value": 1.0e7}
            ],
            "increased": [],
            "decreased": [],
            "exited": [],
            "summary": {"total_new": 1},
        },
    )
    return it


def _auth(mint_token):
    return {"Authorization": f"Bearer {mint_token()}"}


def test_smart_money_requires_bearer(test_client):
    assert test_client.get("/api/v1/institutions/smart_money").status_code == 401


def test_smart_money_happy(test_client, mint_token, fake_active, fake_tracker):
    resp = test_client.get("/api/v1/institutions/smart_money", headers=_auth(mint_token))
    assert resp.status_code == 200, resp.json()
    sigs = resp.json()["data"]["signals"]
    assert sigs and sigs[0]["ticker"] == "NVDA"
    assert sigs[0]["signal"] == "HIGH_CONVICTION"
    assert sigs[0]["top_holders"] == ["Berkshire", "Bridgewater"]


def test_smart_money_empty_portfolio_returns_empty(test_client, mint_token, monkeypatch):
    import libs.auth.active_portfolio as ap

    monkeypatch.setattr(ap, "get_active_holdings", lambda access_token=None: {})
    resp = test_client.get("/api/v1/institutions/smart_money", headers=_auth(mint_token))
    assert resp.status_code == 200
    assert resp.json()["data"]["signals"] == []


def test_smart_money_fail_soft_on_edgar_error(test_client, mint_token, fake_active, monkeypatch):
    import institutional_tracker as it

    def boom(tickers):
        raise RuntimeError("SEC 503")

    monkeypatch.setattr(it, "get_smart_money_signals", boom)
    resp = test_client.get("/api/v1/institutions/smart_money", headers=_auth(mint_token))
    assert resp.status_code == 200  # never 500
    assert resp.json()["data"]["signals"] == []


def test_top_institutions(test_client, mint_token, fake_tracker):
    resp = test_client.get("/api/v1/institutions/top", headers=_auth(mint_token))
    assert resp.status_code == 200, resp.json()
    insts = resp.json()["data"]["institutions"]
    assert insts[0]["cik"] == "0001067983"


def test_institution_detail(test_client, mint_token, fake_tracker):
    resp = test_client.get("/api/v1/institutions/0001067983", headers=_auth(mint_token))
    assert resp.status_code == 200, resp.json()
    data = resp.json()["data"]
    assert data["name"] == "Berkshire Hathaway"
    assert data["holdings"][0]["ticker"] == "AAPL"
    assert data["changes"]["new_positions"][0]["ticker"] == "GOOG"


def test_filings_that_could_not_be_read_are_said_to_be_missing(
    test_client, mint_token, fake_active, monkeypatch
):
    import institutional_tracker as it

    monkeypatch.setattr(it, "get_smart_money_signals", lambda tickers: [])
    url = "/api/v1/institutions/smart_money"
    data = test_client.get(url, headers=_auth(mint_token)).json()["data"]
    assert data["signals"] == [] and data["filings_read"] is False

    monkeypatch.setattr(
        it, "get_smart_money_signals", lambda tickers: [{"ticker": "NVDA", "funds_checked": 30}]
    )
    data = test_client.get(url, headers=_auth(mint_token)).json()["data"]
    assert data["filings_read"] is False, "asked again too soon"


def test_a_failed_read_is_retried_long_before_a_good_one(monkeypatch):
    import institutional_tracker as it
    from backend.app.services import institutions as svc

    now = [1000.0]
    monkeypatch.setattr(svc.time, "monotonic", lambda: now[0])
    answers = [[], [{"ticker": "NVDA"}], [{"ticker": "OLD"}]]
    monkeypatch.setattr(it, "get_smart_money_signals", lambda tickers: answers.pop(0))
    assert svc.smart_money_signals(["NVDA"]) == []
    now[0] += 10 * 60
    assert svc.smart_money_signals(["NVDA"]) == [{"ticker": "NVDA"}]
    now[0] += 60 * 60
    assert svc.smart_money_signals(["NVDA"]) == [{"ticker": "NVDA"}]


def test_a_fund_that_could_not_be_read_is_asked_again(fake_tracker, monkeypatch):
    from backend.app.services import institutions as svc

    now = [1000.0]
    monkeypatch.setattr(svc.time, "monotonic", lambda: now[0])
    good = fake_tracker.summarize_top_holdings
    monkeypatch.setattr(fake_tracker, "summarize_top_holdings", lambda cik, n=20: [])
    assert svc.institution_detail("0001067983")["holdings"] == []
    monkeypatch.setattr(fake_tracker, "summarize_top_holdings", good)
    now[0] += 10 * 60
    assert svc.institution_detail("0001067983")["holdings"]


def test_a_portfolio_with_nothing_to_look_up_is_not_a_failed_read(
    test_client, mint_token, monkeypatch
):
    import libs.auth.active_portfolio as ap

    monkeypatch.setattr(ap, "get_active_holdings", lambda access_token=None: {})
    data = test_client.get("/api/v1/institutions/smart_money", headers=_auth(mint_token)).json()[
        "data"
    ]
    assert data["filings_read"] is None
