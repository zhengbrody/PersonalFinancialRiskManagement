"""GET /api/v1/account/overview and /value_history, through the real route.

Only the Supabase row and the two market-data sources are replaced. The three
books are the worked examples of the account brief; every figure is hand
arithmetic."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend.app.api.v1 import risk
from backend.app.services import market_data, options_analytics, snapshots

BOOK_ID = "11111111-1111-1111-1111-111111111111"
OTHER_ID = "22222222-2222-2222-2222-222222222222"
NOW = datetime(2026, 12, 16, 17, 0, tzinfo=timezone.utc)
MON, TUE = "2026-12-14", "2026-12-15"


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW if tz is None else NOW.astimezone(tz)


@pytest.fixture
def book(monkeypatch):
    """Set the active portfolio and its closes; returns the mutable state."""
    import libs.auth.active_portfolio as ap
    from backend.app.api.v1 import account_overview

    state = {"holdings": {}, "closes": {}, "cash": 0.0, "loan": 0.0, "price_calls": []}

    def context(access_token=None):
        return ap.ActivePortfolioContext(
            BOOK_ID, state["holdings"], state["cash"], state["loan"], 0.0
        )

    def latest(tickers, **_):
        state["price_calls"].append(list(tickers))
        return [
            market_data.LatestPrice(
                ticker=t, price=c[-1][1], as_of=c[-1][0], closes=tuple(c), close_source="massive"
            )
            for t, c in state["closes"].items()
            if t in tickers
        ]

    monkeypatch.setattr(ap, "get_active_portfolio_context", context)
    monkeypatch.setattr(market_data, "get_latest_prices", latest)
    monkeypatch.setattr(risk, "datetime", Clock)
    monkeypatch.setattr(account_overview, "datetime", Clock)
    return state


def get(test_client, mint_token, path="overview", book_id=BOOK_ID, **params):
    return test_client.get(
        f"/api/v1/account/{path}",
        params={"expected_portfolio_id": book_id, **params},
        headers={"Authorization": f"Bearer {mint_token(sub='user-1')}"},
    )


def closes(monday, tuesday):
    return [(MON, monday), (TUE, tuesday)]


def worked_example(state, loan=0.0):
    state.update(
        holdings={"AAA": {"shares": 100}, "BBB": {"shares": 60}, "CCC": {"shares": 40}},
        closes={"AAA": closes(99, 100), "BBB": closes(100, 100), "CCC": closes(101, 100)},
        cash=5000.0,
        loan=loan,
    )


def test_book_one(test_client, mint_token, book):
    worked_example(book)
    response = get(test_client, mint_token)
    assert response.status_code == 200, response.json()
    data = response.json()["data"]

    valuation = data["valuation"]
    assert (valuation["status"], valuation["net_equity"]) == ("complete", 25000)
    assert (valuation["gross_assets"], valuation["cash"], valuation["margin_loan"]) == (
        25000,
        5000,
        0,
    )
    assert (valuation["as_of"], valuation["price_basis"]) == (TUE, "close")
    # +100 on AAA, nothing on BBB, -40 on CCC, over 9,900 + 6,000 + 4,040.
    change = data["price_change"]
    assert (change["amount_usd"], change["from_date"], change["to_date"]) == (60, MON, TUE)
    assert change["pct"] == pytest.approx(60 / 19940)
    assert (change["covered_count"], change["total_count"], change["excluded"]) == (3, 3, [])

    scenario = data["scenario"]
    assert (scenario["shock_pct"], scenario["pnl_usd"]) == (-0.10, -2000)
    assert scenario["pct_of_net_equity"] == pytest.approx(-0.08)
    assert (scenario["net_equity_after"], scenario["covers_whole_account"]) == (23000, True)
    assert scenario["contributions"] == [
        {"ticker": "AAA", "pnl_usd": -1000},
        {"ticker": "BBB", "pnl_usd": -600},
        {"ticker": "CCC", "pnl_usd": -400},
    ]
    assert [(p["ticker"], p["weight"], p["scenario_pnl_usd"]) for p in data["positions"]] == [
        ("AAA", 0.40, -1000),
        ("BBB", 0.24, -600),
        ("CCC", 0.16, -400),
    ]
    assert len(book["price_calls"]) == 1


def test_book_one_up_and_book_two_with_a_loan(test_client, mint_token, book):
    worked_example(book)
    up = get(test_client, mint_token, shock_pct=0.10).json()["data"]["scenario"]
    assert (up["pnl_usd"], up["net_equity_after"]) == (2000, 27000)

    worked_example(book, loan=3000.0)
    data = get(test_client, mint_token).json()["data"]
    assert (data["valuation"]["net_equity"], data["valuation"]["gross_assets"]) == (22000, 25000)
    assert data["scenario"]["pnl_usd"] == -2000
    assert (data["scenario"]["debt_usd"], data["scenario"]["cash_usd"]) == (0, 0)


OPTION = {
    "asset_type": "option",
    "shares": 1,
    "option_side": "long",
    "option_type": "call",
    "underlying": "AAA",
    "strike": 150,
    "expiry": "2027-06-18",
}


def test_book_three_shows_known_parts_and_names_the_gaps(
    test_client, mint_token, book, monkeypatch
):
    worked_example(book)
    book["holdings"].update({"AAA270618C00150000": OPTION, "ZZZ": {"shares": 5}})

    def dark(specs, **_):
        raise RuntimeError("no chain")

    monkeypatch.setattr(options_analytics, "analyze_contracts", dark)
    response = get(test_client, mint_token)
    assert response.status_code == 200
    data = response.json()["data"]
    valuation = data["valuation"]
    assert valuation["status"] == "partial"
    assert (valuation["known_value"], valuation["valued_count"], valuation["holdings_count"]) == (
        25000,
        3,
        5,
    )
    for name in ("net_equity", "gross_assets", "option_value"):
        assert valuation[name] is None
    assert {g["ticker"]: g["reason"] for g in valuation["gaps"]} == {
        "AAA270618C00150000": "option_unpriced",
        "ZZZ": "no_price",
    }
    assert all(g["fix"] for g in valuation["gaps"])
    scenario = data["scenario"]
    assert (scenario["pnl_usd"], scenario["covers_whole_account"]) == (-2000, False)
    assert scenario["pct_of_net_equity"] is None and scenario["net_equity_after"] is None
    assert set(scenario["excluded"]) == {"AAA270618C00150000", "ZZZ"}
    assert all(p["weight"] is None for p in data["positions"])
    assert data["price_change"]["covered_count"] == 3


def test_a_modelled_option_price_is_not_what_it_is_worth(
    test_client, mint_token, book, monkeypatch
):
    worked_example(book)
    book["holdings"]["AAA270618C00150000"] = OPTION
    row = {"market_value": 300.0, "source": "theoretical_fallback"}
    monkeypatch.setattr(
        options_analytics, "analyze_contracts", lambda specs, **_: {"results": [row]}
    )
    valuation = get(test_client, mint_token).json()["data"]["valuation"]
    assert (valuation["net_equity"], valuation["option_value"]) == (None, None)

    row["source"] = "stale_eod"
    valuation = get(test_client, mint_token).json()["data"]["valuation"]
    assert (valuation["net_equity"], valuation["option_value"]) == (25300, 300)


def test_a_loan_larger_than_the_assets_has_no_ratios(test_client, mint_token, book):
    worked_example(book, loan=26000.0)
    data = get(test_client, mint_token).json()["data"]
    assert data["valuation"]["net_equity"] == -1000
    assert data["scenario"]["pnl_usd"] == -2000
    assert data["scenario"]["pct_of_net_equity"] is None


def test_unreachable_prices_are_an_answer_not_a_failure(test_client, mint_token, book, monkeypatch):
    worked_example(book)

    def down(*_, **__):
        raise RuntimeError("down")

    monkeypatch.setattr(market_data, "get_latest_prices", down)
    response = get(test_client, mint_token)
    assert response.status_code == 200
    data = response.json()["data"]
    assert (data["valuation"]["status"], data["valuation"]["net_equity"]) == ("unavailable", None)
    assert data["scenario"] is None
    assert data["price_change"]["unavailable_reason"] == "incomplete"


def test_cents_lost_to_rounding_are_shown_so_the_parts_add_up(test_client, mint_token, book):
    book.update(
        holdings={t: {"shares": 1} for t in ("AAA", "BBB", "CCC")},
        closes={t: closes(0.14, 0.14) for t in ("AAA", "BBB", "CCC")},
    )
    scenario = get(test_client, mint_token).json()["data"]["scenario"]
    # Three losses of 1.4 cents: 4 cents in all, 1 cent each.
    assert scenario["pnl_usd"] == -0.04
    parts = sum(c["pnl_usd"] for c in scenario["contributions"]) + scenario["other_usd"]
    assert round(parts, 2) == -0.04
    assert scenario["other_usd"] == -0.01


@pytest.mark.parametrize("path", ["overview", "value_history"])
def test_another_portfolio_is_refused_and_a_token_is_required(test_client, mint_token, book, path):
    worked_example(book)
    response = get(test_client, mint_token, path=path, book_id=OTHER_ID)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "portfolio_changed"
    anonymous = test_client.get(
        f"/api/v1/account/{path}", params={"expected_portfolio_id": BOOK_ID}
    )
    assert anonymous.status_code == 401


@pytest.mark.parametrize("shock", ["nan", "-1", "5"])
def test_an_impossible_move_is_refused(test_client, mint_token, book, shock):
    worked_example(book)
    assert get(test_client, mint_token, shock_pct=shock).status_code == 422


# ── recorded values ──────────────────────────────────────────────────


class Table:
    def __init__(self, rows):
        self.rows, self.filters = rows, {}

    def table(self, _name):
        return self

    def select(self, _columns):
        return self

    def eq(self, column, value):
        self.filters[column] = value
        return self

    def order(self, _column, desc=False):
        assert desc
        return self

    def limit(self, n):
        return self

    def execute(self):
        assert self.filters == {"portfolio_id": BOOK_ID}
        return type("Response", (), {"data": list(self.rows)})()


def recorded(at, net_equity, contributed, quality=None):
    return {
        "created_at": f"{at}T15:00:00+00:00",
        "net_equity": net_equity,
        "contributed_capital": contributed,
        "data_quality": quality,
    }


def test_recorded_values_leave_out_incomplete_days_and_report_deposits(
    test_client, mint_token, book, monkeypatch
):
    worked_example(book)
    newest_first = [
        recorded("2026-12-15", 26500.0, 21000.0, {"account_valued": True}),
        recorded("2026-12-14", 24000.0, 20000.0, {"account_valued": False}),
        recorded("2026-12-11", None, 20000.0, {"account_valued": True}),
        recorded("2026-12-10", 25000.0, 20000.0, {"dropped_tickers": []}),  # before the flag
        recorded("2026-12-09", 9000.0, 20000.0, {"dropped_tickers": ["ZZZ"]}),
        recorded("2026-12-08", 24500.0, 0.0, None),
    ]
    monkeypatch.setattr(snapshots, "_client", lambda token: Table(newest_first))
    data = get(test_client, mint_token, path="value_history").json()["data"]
    assert [(p["at"][:10], p["net_equity"], p["net_flow_usd"]) for p in data["points"]] == [
        ("2026-12-08", 24500, None),  # no contributions recorded
        ("2026-12-10", 25000, None),
        ("2026-12-15", 26500, 1000),
    ]
    assert data["omitted_incomplete"] == 3


def test_a_history_that_could_not_be_read_is_not_an_empty_one(
    test_client, mint_token, book, monkeypatch
):
    worked_example(book)

    def down(token):
        raise RuntimeError("down")

    monkeypatch.setattr(snapshots, "_client", down)
    assert get(test_client, mint_token, path="value_history").status_code == 503


CRYPTO_NOTE = (
    "Crypto trades every day. It is valued on the same date as your stocks, at its latest "
    "trade or its end-of-day price (UTC), so weekend moves show up on the next market day."
)


def test_a_coin_is_in_the_account_with_its_name_and_moves_with_the_rest(
    test_client, mint_token, book
):
    book.update(
        holdings={"AAA": {"shares": 100}, "BTC-USD": {"shares": 0.25, "asset_type": "crypto"}},
        closes={"AAA": closes(99, 100), "BTC-USD": closes(58000, 60000)},
        cash=5000.0,
    )
    data = get(test_client, mint_token).json()["data"]
    assert (data["valuation"]["status"], data["valuation"]["net_equity"]) == ("complete", 30000)
    rows = {p["ticker"]: p for p in data["positions"]}
    assert (rows["BTC-USD"]["asset_class"], rows["BTC-USD"]["kind"]) == ("crypto", "equity")
    assert (rows["BTC-USD"]["display_name"], rows["BTC-USD"]["display_symbol"]) == (
        "Bitcoin",
        "BTC",
    )
    assert (rows["AAA"]["asset_class"], rows["AAA"]["display_name"]) == ("security", None)
    assert rows["AAA"]["display_symbol"] is None
    assert data["scenario"]["contributions"] == [
        {"ticker": "BTC-USD", "pnl_usd": -1500},
        {"ticker": "AAA", "pnl_usd": -1000},
    ]
    assert CRYPTO_NOTE in data["notes"]


def test_a_stock_account_has_no_coin_note(test_client, mint_token, book):
    worked_example(book)
    data = get(test_client, mint_token).json()["data"]
    assert CRYPTO_NOTE not in data["notes"]
    assert {p["asset_class"] for p in data["positions"]} == {"security"}


def test_a_coin_that_is_not_listed_says_which_are(test_client, mint_token, book):
    worked_example(book)
    book["holdings"]["FOO-USD"] = {"shares": 3, "asset_type": "crypto"}
    # A listed coin recorded in another currency is not "unsupported".
    book["holdings"]["ETH-USD"] = {"shares": 1, "asset_type": "crypto", "currency": "EUR"}
    data = get(test_client, mint_token).json()["data"]
    gaps = {g["ticker"]: g for g in data["valuation"]["gaps"]}
    gap = gaps["FOO-USD"]
    assert (gap["ticker"], gap["reason"]) == ("FOO-USD", "unsupported_asset")
    assert gap["fix"].startswith("This coin isn't supported yet. Supported: BTC, ETH, SOL")
    assert gaps["ETH-USD"]["reason"] == "unsupported_asset"
    assert gaps["ETH-USD"]["fix"] == (
        "Coins are valued in dollars only. Set this row's currency to USD."
    )
    assert data["valuation"]["net_equity"] is None
    # It is never priced: not even asked for.
    assert all("FOO-USD" not in call for call in book["price_calls"])
    # No coin is valued, so there is no coin rule to explain.
    assert CRYPTO_NOTE not in data["notes"]


def test_a_coin_saved_under_its_bare_symbol_is_pointed_at_its_pair(test_client, mint_token, book):
    worked_example(book)
    book["holdings"]["BTC"] = {"shares": 0.5, "asset_type": "crypto"}
    data = get(test_client, mint_token).json()["data"]
    gap = {g["ticker"]: g for g in data["valuation"]["gaps"]}["BTC"]
    assert gap["fix"] == "Choose Bitcoin (BTC) under Crypto to value this coin."


# ── sizes, coverage and the snapshot id ──────────────────────────────


def test_every_size_comes_from_the_one_valuation(test_client, mint_token, book):
    worked_example(book)
    data = get(test_client, mint_token, shock_pct=-0.2).json()["data"]
    assert [s["shock_pct"] for s in data["scenarios"]] == [
        -0.05,
        -0.10,
        -0.15,
        -0.20,
        -0.30,
        -0.40,
        -0.50,
    ]
    assert [s["pnl_usd"] for s in data["scenarios"]] == [
        -1000,
        -2000,
        -3000,
        -4000,
        -6000,
        -8000,
        -10000,
    ]
    assert data["scenarios"][3] == data["scenario"]
    assert {s["coverage"] for s in data["scenarios"]} == {"whole"}
    assert len(book["price_calls"]) == 1


def test_a_gap_comes_before_mixed_prices_and_mixed_before_old(test_client, mint_token, book):
    old, older = [("2026-12-10", 100.0)], [("2026-12-09", 100.0)]

    def coverage(closes_by_ticker, holdings=("AAA", "BBB")):
        book.update(holdings={t: {"shares": 1} for t in holdings}, closes=closes_by_ticker)
        s = get(test_client, mint_token).json()["data"]["scenario"]
        assert s["pnl_usd"] < 0  # the estimate is shown whatever it covers
        if s["coverage"] != "whole":
            assert (s["pct_of_net_equity"], s["net_equity_after"]) == (None, None)
        assert s["covers_whole_account"] is (s["coverage"] == "whole")
        return s["coverage"]

    assert coverage({"AAA": old, "BBB": older}, ("AAA", "BBB", "ZZZ")) == "partial"
    assert coverage({"AAA": old, "BBB": older}) == "mixed_prices"
    assert coverage({"AAA": old, "BBB": old}) == "stale_prices"
    assert coverage({"AAA": closes(99, 100), "BBB": closes(99, 100)}) == "whole"


def test_the_share_priced_on_the_same_day_is_unknown_while_a_value_is(
    test_client, mint_token, book
):
    worked_example(book)
    book["closes"]["CCC"] = [("2026-12-11", 50.0)]
    timing = get(test_client, mint_token).json()["data"]["valuation"]["timing"]
    # 16,000 of 18,000; the 5,000 in cash has no price date and is not in it.
    assert timing["same_session_share"] == pytest.approx(16_000 / 18_000)
    assert (timing["priced_count"], timing["same_session_count"]) == (3, 2)
    assert timing["off_session"] == [
        {"ticker": "CCC", "session": "2026-12-11", "market_value": 2000}
    ]

    book["holdings"]["ZZZ"] = {"shares": 5}
    timing = get(test_client, mint_token).json()["data"]["valuation"]["timing"]
    assert timing["same_session_share"] is None
    assert timing["alignment"] == "mixed"


def test_the_note_names_the_largest_few_and_counts_the_rest(test_client, mint_token, book):
    late = {f"L{i}": [("2026-12-11", float(i))] for i in range(1, 6)}
    book.update(
        holdings={t: {"shares": 1} for t in ["AAA", *late]},
        closes={"AAA": closes(99, 100), **late},
    )
    # Two days apart on purpose: no close is shared by all.
    book["closes"]["L1"] = [("2026-12-10", 1.0)]
    (note,) = [n for n in get(test_client, mint_token).json()["data"]["notes"] if "L5" in n]
    assert "L5 (2026-12-11), L4 (2026-12-11), L3 (2026-12-11) and 2 more." in note


def test_old_prices_from_one_day_get_a_note(test_client, mint_token, book):
    book.update(holdings={"AAA": {"shares": 1}}, closes={"AAA": [("2026-12-10", 100.0)]})
    notes = get(test_client, mint_token).json()["data"]["notes"]
    assert any("2026-12-10" in n and "3 market days ago" in n for n in notes)


def snapshot_id(test_client, mint_token, **params):
    return get(test_client, mint_token, **params).json()["data"]["snapshot_id"]


def test_the_snapshot_id_is_the_same_for_the_same_inputs_only(
    test_client, mint_token, book, monkeypatch
):
    def start():
        worked_example(book, loan=3000.0)

    start()
    first = snapshot_id(test_client, mint_token)
    assert len(first) == 16
    assert snapshot_id(test_client, mint_token) == first
    # Another size of the same move, on the same account and prices.
    assert snapshot_id(test_client, mint_token, shock_pct=-0.3) == first

    changes = {
        "a price": lambda: book["closes"].update(CCC=closes(101, 100.01)),
        "the close before": lambda: book["closes"].update(CCC=closes(101.5, 100)),
        "a date": lambda: book["closes"].update(CCC=[("2026-12-11", 101.0), (MON, 100.0)]),
        "a quantity": lambda: book["holdings"]["CCC"].update(shares=40.5),
        "a cost": lambda: book["holdings"]["CCC"].update(avg_cost=10.0),
        "cash": lambda: book.update(cash=5000.01),
        "the loan": lambda: book.update(loan=2999.0),
        "a new holding": lambda: book["holdings"].update(ZZZ={"shares": 1}),
    }
    seen = {first}
    for what, change in changes.items():
        start()
        change()
        changed = snapshot_id(test_client, mint_token)
        assert changed not in seen, what
        seen.add(changed)


def test_the_snapshot_id_follows_an_options_price(test_client, mint_token, book, monkeypatch):
    worked_example(book)
    book["holdings"]["AAA270618C00150000"] = OPTION
    row = {"market_value": 300.0, "source": "stale_eod"}
    monkeypatch.setattr(
        options_analytics, "analyze_contracts", lambda specs, **_: {"results": [row]}
    )
    first = snapshot_id(test_client, mint_token)
    row["market_value"] = 301.0
    assert snapshot_id(test_client, mint_token) != first


# ── an option without a price ────────────────────────────────────────


@pytest.mark.parametrize(
    "lookup, says, blames_the_entry",
    [
        ("failed", "could not be loaded just now", False),
        ("no_quote", "no market price right now", False),
        ("not_listed", "No listed contract has this strike and expiry", True),
    ],
)
def test_the_fix_for_an_unpriced_option_says_whose_side_it_is_on(
    test_client, mint_token, book, monkeypatch, lookup, says, blames_the_entry
):
    worked_example(book)
    book["holdings"]["AAA270618C00150000"] = OPTION
    row = {"market_value": 300.0, "source": "theoretical_fallback", "lookup": lookup}
    monkeypatch.setattr(
        options_analytics, "analyze_contracts", lambda specs, **_: {"results": [row]}
    )
    data = get(test_client, mint_token).json()["data"]
    (gap,) = data["valuation"]["gaps"]
    assert gap["reason"] == "option_unpriced" and says in gap["fix"]
    assert ("against your broker" in gap["fix"]) is blames_the_entry
    # No price, so no total and no size is a whole-account figure.
    assert data["valuation"]["net_equity"] is None
    assert {s["coverage"] for s in data["scenarios"]} == {"partial"}


def test_a_lookup_that_broke_altogether_is_on_our_side_too(
    test_client, mint_token, book, monkeypatch
):
    worked_example(book)
    book["holdings"]["AAA270618C00150000"] = OPTION

    def dark(specs, **_):
        raise RuntimeError("no chain")

    monkeypatch.setattr(options_analytics, "analyze_contracts", dark)
    (gap,) = get(test_client, mint_token).json()["data"]["valuation"]["gaps"]
    assert "could not be loaded just now" in gap["fix"]


def test_a_contract_missing_its_details_asks_for_them(test_client, mint_token, book):
    worked_example(book)
    book["holdings"]["OPT"] = {k: v for k, v in OPTION.items() if k != "strike"}
    (gap,) = get(test_client, mint_token).json()["data"]["valuation"]["gaps"]
    assert gap["fix"] == "Check this contract's stock, type, strike and expiry."


def test_an_account_of_priced_options_has_a_value_and_nothing_to_move(
    test_client, mint_token, book, monkeypatch
):
    book.update(holdings={"AAA270618C00150000": OPTION}, closes={"AAA": closes(99, 100)})
    row = {"market_value": 300.0, "source": "stale_eod", "lookup": "priced"}
    monkeypatch.setattr(
        options_analytics, "analyze_contracts", lambda specs, **_: {"results": [row]}
    )
    data = get(test_client, mint_token).json()["data"]
    timing = data["valuation"]["timing"]
    assert data["valuation"]["net_equity"] == 300
    assert (timing["alignment"], timing["freshness"]) == ("none", "unknown")
    assert (timing["untimed"], timing["same_session_share"]) == (["AAA270618C00150000"], None)
    assert (data["scenario"], data["scenarios"]) == (None, [])
