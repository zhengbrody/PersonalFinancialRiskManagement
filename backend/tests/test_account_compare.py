"""Compare, save, read and review an account through the real endpoints.

Only the edges are replaced: the portfolio row, the price provider and the
database. Expected figures are worked out by hand in the comments.
"""

import hashlib
import hmac
import json
import threading
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import numpy as np
import pandas as pd
import pytest

from backend.app.api.v1 import account_compare as api
from backend.app.api.v1 import risk
from backend.app.core.config import reset_settings_cache
from backend.app.services import (
    account_compare,
    account_compare_save,
    comparison_replay,
    comparison_save,
    market_data,
    risk_plans,
    signed_plan_records,
    transaction_ledger,
    user_journey,
)
from libs.auth import active_portfolio
from libs.auth.active_portfolio import ActivePortfolioContext

USER = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
BOOK = "33333333-3333-4333-8333-333333333333"
OTHER_BOOK = "44444444-4444-4444-8444-444444444444"
REV = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
# Friday evening; the last close in the frames below is the same day.
NOW = datetime(2026, 12, 11, 22, 0, tzinfo=timezone.utc)
# AAA 100 x $100 = 10,000; BBB 120 x $50 = 6,000; CCC 160 x $25 = 4,000.
LAST = {"AAA": 100.0, "BBB": 50.0, "CCC": 25.0, "NEW": 20.0}
SHARES = {"AAA": 100, "BBB": 120, "CCC": 160}
COMPARE = "/api/v1/account/compare"


def closes(end: date, last: dict[str, float], rows: int = 252) -> pd.DataFrame:
    """Random walks whose final close is exactly the price given."""
    index = pd.bdate_range(end=end, periods=rows)
    out = {}
    for seed, (ticker, price) in enumerate(sorted(last.items())):
        walk = np.cumsum(np.random.default_rng(seed).normal(0, 0.01, rows))
        path = price * np.exp(walk - walk[-1])
        path[-1] = price
        out[ticker] = path
    return pd.DataFrame(out, index=index)


class FakeDatabase:
    """The three tables used here plus the 0015 function's checks and writes."""

    def __init__(self, world):
        self.world = world
        self.confirmations: dict[str, dict] = {}
        self.plans: dict[str, dict] = {}
        self.lose_response = False
        self.fail_updates = False

    def rpc(self, name, params):
        assert name == "confirm_copilot_comparison"
        return SimpleNamespace(execute=lambda: self._confirm(**params))

    def _confirm(self, p_record, p_signature):
        proof = json.loads(p_record)
        snap = json.loads(proof["receipt"]["record"])
        result, key = snap["result"], proof["plan_id"]
        assert result["result_id"] == key
        assert snap["account"]["portfolio_id"] == result["portfolio_id"] == proof["portfolio_id"]
        if key not in self.confirmations:
            if snap["portfolio_revision"] != self.world.revision:
                raise RuntimeError("comparison_stale")
            assert result["assumptions"]["ticker"]
            self.confirmations[key] = {
                **{k: proof[k] for k in ("user_id", "portfolio_id", "plan_id")},
                "record": p_record,
                "signature": p_signature,
            }
            self.plans[key] = {
                "id": key,
                "user_id": proof["user_id"],
                "portfolio_id": proof["portfolio_id"],
                "title": "Test reducing " + result["assumptions"]["ticker"],
                "status": "draft",
                "source": "copilot",
                "baseline": {"captured_comparison": result["baseline"]},
                "proposed_changes": result["assumptions"],
                "expected_impact": {"captured_comparison": result["candidate"]},
                "data_confidence": {"methodology_version": result["methodology_version"]},
                "review_at": None,
            }
        if self.lose_response:
            raise RuntimeError("connection reset")
        return SimpleNamespace(data=[self.confirmations[key]])

    def table(self, name):
        return _Query(self, name)


class _Query:
    def __init__(self, db, name):
        self.db, self.name, self.filters, self.patch = db, name, [], None

    def select(self, *_):
        return self

    def update(self, patch):
        self.patch = patch
        return self

    def eq(self, key, value):
        self.filters.append(lambda r: r.get(key) == value)
        return self

    def in_(self, key, values):
        self.filters.append(lambda r: r.get(key) in values)
        return self

    def order(self, *_, **__):
        return self

    def limit(self, *_):
        return self

    def execute(self):
        rows = {
            "portfolios": [
                {"user_id": USER, "id": BOOK, "comparison_revision": self.db.world.revision}
            ],
            "comparison_confirmations": list(self.db.confirmations.values()),
            "risk_plans": list(self.db.plans.values()),
        }[self.name]
        rows = [r for r in rows if all(f(r) for f in self.filters)]
        if self.patch is not None:
            if self.db.fail_updates:
                raise RuntimeError("update failed")
            for row in rows:
                row.update(self.patch)
        return SimpleNamespace(data=[dict(r) for r in rows])


class World:
    def __init__(self):
        self.now = NOW
        self.revision = REV
        self.preference = 3
        self.prices = closes(NOW.date(), LAST)
        self.sources = {}
        self.basis = {}
        self.context = self.book()
        self.active = []  # contexts returned one by one before ``context``
        self.fetches = []
        self.events = []
        self.milestones = []
        self.db = FakeDatabase(self)

    def book(self, *, loan=0.0, cash=5000.0, holdings=None, portfolio_id=BOOK):
        if holdings is None:
            holdings = {t: {"shares": n} for t, n in SHARES.items()}
        return ActivePortfolioContext(portfolio_id, holdings, cash, loan, 0.0)


@pytest.fixture
def world(monkeypatch):
    w = World()
    for name in ("MINDMARKET_COMPARISON_REPLAY_ENABLED", "MINDMARKET_COMPARISON_SAVE_ENABLED"):
        monkeypatch.setenv(name, "true")
    monkeypatch.setenv("MINDMARKET_RISK_RUN_SIGNING_SECRET", "account-compare-test-key-" + "0" * 20)
    reset_settings_cache()
    api.reset_rate_limiter()

    def context(access_token=None):
        return w.active.pop(0) if w.active else w.context

    def history(symbols, *, days=365, provenance=None, **_):
        assert len(symbols) <= market_data.MAX_TICKERS_PER_CALL, "too many for one request"
        # A dividend-adjusted close is not what a share was worth that day.
        assert _.get("total_return") is False
        w.fetches.append((sorted(symbols), days))
        if provenance is not None:
            provenance["by_ticker"] = w.sources or {s: "massive" for s in symbols}
            provenance["basis"] = {s: w.basis.get(s, "split_adjusted_price") for s in symbols}
        return w.prices[[s for s in symbols if s in w.prices]]

    monkeypatch.setattr(active_portfolio, "get_active_portfolio_context", context)
    monkeypatch.setattr(market_data, "get_price_history", history)
    monkeypatch.setattr(comparison_replay, "utcnow", lambda: w.now)
    monkeypatch.setattr(
        "backend.app.services.copilot_preferences.get_confirmed_strict",
        lambda token, user: {"risk_tolerance": w.preference, "confirmed_at": "2026-01-01"},
    )
    monkeypatch.setattr(comparison_save, "_client", lambda token: w.db)
    monkeypatch.setattr(risk_plans, "_client", lambda token: w.db)
    monkeypatch.setattr(transaction_ledger, "list_events", lambda token, book: w.events)
    monkeypatch.setattr(
        user_journey, "stamp_milestone_failsoft", lambda t, u, m: w.milestones.append(m)
    )
    return w


@pytest.fixture
def call(world, test_client, mint_token):
    def _call(method, url, body=None, *, user=USER, status=200):
        response = test_client.request(
            method, url, json=body, headers={"Authorization": f"Bearer {mint_token(sub=user)}"}
        )
        payload = response.json()
        assert response.status_code == status, payload
        return payload["data"] if status == 200 else payload["error"]

    return _call


def change(ticker, amount):
    return {"ticker": ticker, "amount_usd": amount}


def request(*plans, **extra):
    return {"expected_portfolio_id": BOOK, "plans": list(plans), "loss_limit_usd": 1800, **extra}


SELL_AAA = {"changes": [change("AAA", -2000)], "funding": "cash"}
REPAY = {"changes": [change("AAA", -2000)], "funding": "margin"}
KEEP = {"changes": []}


def money(side):
    return {
        k: side[k]
        for k in (
            "net_equity",
            "cash",
            "margin_loan",
            "scenario_pnl_usd",
            "opposite_pnl_usd",
            "limit_remaining_usd",
        )
    }


# ── the worked example ─────────────────────────────────────────────


def test_book_one_sell_two_thousand_to_cash(call):
    data = call("POST", COMPARE, request(SELL_AAA))
    base, plan = data["baseline"], data["plans"][0]
    # 10,000 + 6,000 + 4,000 + 5,000; 10% of 20,000 in stocks.
    assert money(base) == {
        "net_equity": 25000,
        "cash": 5000,
        "margin_loan": 0,
        "scenario_pnl_usd": -2000,
        "opposite_pnl_usd": 2000,
        "limit_remaining_usd": -200,
    }
    assert base["scenario_pct_of_net_equity"] == -0.08
    assert base["net_equity_after_scenario"] == 23000
    assert [p["scenario_pnl_usd"] for p in base["positions"]] == [-1000, -600, -400]
    assert (base["largest_position"], base["largest_position_weight"]) == ("AAA", 0.5)
    assert base["leverage"] == 1
    # 18,000 left in stocks; the $2,000 is cash now.
    assert money(plan["side"]) == {
        "net_equity": 25000,
        "cash": 7000,
        "margin_loan": 0,
        "scenario_pnl_usd": -1800,
        "opposite_pnl_usd": 1800,
        "limit_remaining_usd": 0,
    }
    assert plan["side"]["scenario_pct_of_net_equity"] == -0.072
    assert (plan["kind"], plan["comparable"]) == ("same_account", True)
    assert data["snapshot"]["price_as_of"] == "2026-12-11"
    assert data["snapshot"]["price_basis"] == "split_adjusted_price"


def test_book_two_cash_or_loan(call, world):
    world.context = world.book(loan=3000.0)
    data = call("POST", COMPARE, request(SELL_AAA, REPAY))
    assert data["baseline"]["net_equity"] == 22000
    keep_cash, repay = (p["side"] for p in data["plans"])
    assert (keep_cash["cash"], keep_cash["margin_loan"]) == (7000, 3000)
    assert (repay["cash"], repay["margin_loan"]) == (5000, 1000)
    assert keep_cash["net_equity"] == repay["net_equity"] == 22000
    assert keep_cash["scenario_pnl_usd"] == repay["scenario_pnl_usd"] == -1800
    # 25,000 / 22,000 and 23,000 / 22,000.
    assert keep_cash["leverage"] == pytest.approx(25 / 22)
    assert repay["leverage"] == pytest.approx(23 / 22)
    assert data["snapshot"]["borrowing_rate_known"] is False
    assert any("loan rate is not known" in note for note in data["limitations"])


def test_book_three_names_the_gaps_and_gives_no_total(call, world):
    option = {
        "asset_type": "option",
        "underlying": "AAA",
        "option_type": "put",
        "option_side": "long",
        "strike": 90,
        "expiry": "2027-03-19",
        "contract_multiplier": 100,
        "shares": 1,
    }
    world.context = world.book(
        holdings={
            "AAA": {"shares": 100},
            "AAA270319P00090000": option,
            "DDD": {"shares": 10},
        }
    )
    error = call("POST", COMPARE, request(SELL_AAA), status=422)
    assert error["code"] == "account_incomplete"
    details = error["details"]
    assert details["known"] == [
        {"ticker": "AAA", "market_value": 10000.0, "price_as_of": "2026-12-11"}
    ]
    assert [(g["ticker"], g["reason"]) for g in details["gaps"]] == [
        ("AAA270319P00090000", "option_unpriced"),
        ("DDD", "no_price"),
    ]
    assert details["cash"] == 5000
    assert "net_equity" not in json.dumps(error) and "pnl" not in json.dumps(error)


def test_a_halted_stock_is_a_gap_with_its_last_date(call, world):
    world.prices.loc[world.prices.index > "2026-12-01", "BBB"] = np.nan
    error = call("POST", COMPARE, request(KEEP), status=422)
    assert error["details"]["gaps"][0] | {"fix": ""} == {
        "ticker": "BBB",
        "reason": "stale_price",
        "last_price_date": "2026-12-01",
        "fix": "",
    }


@pytest.mark.parametrize("shares", [True, 0, -5, "many", None, float("nan")])
def test_a_bad_share_count_is_a_gap_never_zero(call, world, shares):
    world.context = world.book(holdings={"AAA": {"shares": 100}, "BBB": {"shares": shares}})
    try:
        json.dumps(shares, allow_nan=False)
    except ValueError:
        # NaN cannot be digested, so the account itself is refused earlier.
        with pytest.raises(ValueError):
            call("POST", COMPARE, request(KEEP))
        return
    error = call("POST", COMPARE, request(KEEP), status=422)
    assert error["code"] == "account_incomplete"
    assert [g["reason"] for g in error["details"]["gaps"]] == ["invalid_quantity"]


# ── kinds ──────────────────────────────────────────────────────────


def test_no_change_has_no_difference_at_all(call):
    data = call("POST", COMPARE, request(KEEP))
    assert data["plans"][0]["kind"] == "no_change"
    assert data["plans"][0]["comparable"] is True
    assert data["plans"][0]["side"] == data["baseline"]
    assert data["baseline"]["historical"] is not None


def test_only_the_preference_moves_only_the_health_score(call):
    data = call("POST", COMPARE, request(KEEP, risk_preference=1))
    plan, base = data["plans"][0], data["baseline"]
    assert plan["kind"] == "preference_only"
    assert plan["side"]["historical"]["health_score"] != base["historical"]["health_score"]
    plan["side"]["historical"]["health_score"] = base["historical"]["health_score"]
    assert plan["side"] == base
    assert (data["snapshot"]["risk_preference"], data["snapshot"]["plan_risk_preference"]) == (3, 1)


def test_outside_money_is_never_comparable(call):
    plan = {"changes": [change("AAA", 2000)], "funding": "external"}
    data = call("POST", COMPARE, request(plan))
    result = data["plans"][0]
    assert (result["kind"], result["comparable"]) == ("hypothetical_mix", False)
    assert result["side"]["net_equity"] == 27000
    assert result["side"]["cash"] == 5000
    assert "$2,000," in result["not_comparable_reason"]
    assert result["receipt"] is None and data["save_available"] is False


def test_a_swap_funded_externally_moves_no_money_so_it_compares(call):
    plan = {"changes": [change("AAA", -1000), change("BBB", 1000)], "funding": "external"}
    result = call("POST", COMPARE, request(plan))["plans"][0]
    assert (result["kind"], result["side"]["net_equity"]) == ("same_account", 25000)


def test_holdings_and_preference_together_are_not_comparable(call):
    result = call("POST", COMPARE, request(SELL_AAA, risk_preference=1))["plans"][0]
    assert (result["kind"], result["comparable"]) == ("hypothetical_mix", False)


# ── money rules ────────────────────────────────────────────────────


def test_buying_spends_cash_or_adds_to_the_loan(call):
    buy = [change("NEW", 3000)]
    data = call(
        "POST",
        COMPARE,
        request({"changes": buy, "funding": "cash"}, {"changes": buy, "funding": "margin"}),
    )
    with_cash, with_loan = (p["side"] for p in data["plans"])
    assert (with_cash["cash"], with_cash["margin_loan"]) == (2000, 0)
    assert (with_loan["cash"], with_loan["margin_loan"]) == (5000, 3000)
    assert with_cash["net_equity"] == with_loan["net_equity"] == 25000
    # 23,000 in stocks.
    assert with_cash["scenario_pnl_usd"] == with_loan["scenario_pnl_usd"] == -2300


@pytest.mark.parametrize(
    ("plan", "code", "text"),
    [
        ({"changes": [change("AAA", 5000.01)]}, "not_enough_cash", "$5,000.01"),
        ({"changes": [change("AAA", -10000.01)]}, "sell_exceeds_holding", "$10,000 "),
        (
            {"changes": [change("AAA", -3000.01)], "funding": "margin"},
            "repayment_exceeds_loan",
            "$3,000.01 and the loan is $3,000.",
        ),
        ({"changes": [change("NEW", -10)]}, "ticker_not_held", "NEW"),
        ({"changes": [change("ZZZ", 10)]}, "ticker_not_priced", "ZZZ"),
        ({"changes": [change("ABC.TO", 10)]}, "unsupported_ticker", "ABC.TO"),
        ({"changes": [change("AAA", 10.001)]}, "invalid_amount", "AAA"),
    ],
)
def test_impossible_changes_are_refused_by_name(call, world, plan, code, text):
    world.context = world.book(loan=3000.0)
    error = call("POST", COMPARE, request(plan), status=422)
    assert error["code"] == code
    assert text in error["message"]


@pytest.mark.parametrize("amount", [0, True, "2000", 1e12])
def test_bad_amounts_never_reach_the_calculation(call, world, amount):
    call("POST", COMPARE, request({"changes": [change("AAA", amount)]}), status=422)
    assert world.fetches == []


def test_the_same_ticker_twice_is_refused(call):
    twice = {"changes": [change("AAA", -1000), change("AAA", -1000)]}
    call("POST", COMPARE, request(twice), status=422)


def test_nan_is_refused(test_client, mint_token, world):
    body = json.dumps(request(SELL_AAA)).replace("-2000", "NaN")
    response = test_client.post(
        COMPARE,
        content=body,
        headers={
            "Authorization": f"Bearer {mint_token(sub=USER)}",
            "Content-Type": "application/json",
        },
    )
    assert response.status_code == 422


def test_selling_the_shown_value_sells_all_of_it(call, world):
    # 3 x 33.3335 = 100.0005, shown as $100.00; 7 x 10.00065 = 70.00455 -> $70.00.
    world.prices = closes(NOW.date(), {"AAA": 33.3335, "BBB": 10.00065})
    world.context = world.book(holdings={"AAA": {"shares": 3}, "BBB": {"shares": 7}}, cash=0.0)
    swap = {"changes": [change("AAA", -100), change("BBB", 100)]}
    side = call("POST", COMPARE, request(swap))["plans"][0]["side"]
    assert [p["ticker"] for p in side["positions"]] == ["BBB"]
    assert side["net_equity"] == 170.01  # 100.0005 + 70.00455 = 170.00505


def test_a_rounded_up_sale_still_pays_for_the_purchase(call, world):
    # 3 x 33.332 = 99.996, shown as $100.00, buys $100.00 of BBB with no cash.
    world.prices = closes(NOW.date(), {"AAA": 33.332, "BBB": 10.0})
    world.context = world.book(holdings={"AAA": {"shares": 3}, "BBB": {"shares": 7}}, cash=0.0)
    swap = {"changes": [change("BBB", 100), change("AAA", -100)]}
    data = call("POST", COMPARE, request(swap))
    side = data["plans"][0]["side"]
    assert side["cash"] == 0
    assert side["net_equity"] == data["baseline"]["net_equity"] == 170.0  # 169.996


def test_order_of_changes_does_not_matter(call, world):
    world.context = world.book(cash=0.0)
    changes = [change("NEW", 1500), change("AAA", -2000), change("CCC", 500)]
    data = call("POST", COMPARE, request({"changes": changes}, {"changes": changes[::-1]}))
    assert data["plans"][0]["side"] == data["plans"][1]["side"]


def test_selling_everything_leaves_cash(call):
    plan = {"changes": [change("AAA", -10000), change("BBB", -6000), change("CCC", -4000)]}
    side = call("POST", COMPARE, request(plan))["plans"][0]["side"]
    assert (side["cash"], side["positions"], side["largest_position"]) == (25000, [], None)
    assert side["scenario_pnl_usd"] == 0
    assert side["historical"]["var_95_1d_usd"] == 0


def test_too_much_borrowing_is_refused(call, world):
    world.context = world.book(cash=0.0, loan=18500.0)  # 20,000 / 1,500 > 10
    repay = {"changes": [change("AAA", -9000)], "funding": "margin"}  # 11,000 / 1,500
    for plan in (KEEP, repay):
        assert call("POST", COMPARE, request(plan), status=422)["code"] == "unsupported_leverage"
    world.context = world.book(cash=0.0, loan=17000.0)
    borrow = {"changes": [change("AAA", 15000)], "funding": "margin"}  # 35,000 / 3,000
    assert call("POST", COMPARE, request(borrow), status=422)["code"] == "unsupported_leverage"


# ── one capture ────────────────────────────────────────────────────


def test_history_is_account_level_on_the_shared_days(call, world):
    world.context = world.book(loan=3000.0)
    data = call("POST", COMPARE, request(SELL_AAA))
    returns = world.prices.pct_change().iloc[1:]
    value = 10000 * returns["AAA"] + 6000 * returns["BBB"] + 4000 * returns["CCC"]
    # Cash and the loan both use the 4.5% a year the notes state.
    daily = (value + (5000 - 3000) * 0.045 / 252) / 22000
    found = data["baseline"]["historical"]
    assert found["annual_volatility"] == pytest.approx(daily.std(ddof=1) * np.sqrt(252))
    assert found["var_95_1d_pct"] == pytest.approx(-daily.quantile(0.05))
    assert found["var_95_1d_usd"] == pytest.approx(-daily.quantile(0.05) * 22000)
    assert data["snapshot"]["observations"] == len(returns)
    # Same move, less in stocks: the plan's swings are smaller.
    assert data["plans"][0]["side"]["historical"]["annual_volatility"] < found["annual_volatility"]


def test_a_side_that_is_mostly_new_starts_every_side_at_the_listing(call, world):
    world.prices.iloc[:100, world.prices.columns.get_loc("NEW")] = np.nan
    world.prices.iloc[:180, world.prices.columns.get_loc("CCC")] = np.nan
    plan = {"changes": [change("NEW", 90000)], "funding": "external"}
    data = call("POST", COMPARE, request(plan))
    snapshot = data["snapshot"]
    # Nothing stands in for NEW: no side has a day from before it. CCC came later.
    assert snapshot["observations"] == 151
    assert snapshot["window_limited_by"] == ["CCC", "NEW"] and snapshot["stood_in_for"] == ["CCC"]
    said = " ".join(data["limitations"])
    assert "NEW was listed less than a year ago, so every side starts there." in said
    assert "CCC was listed less than a year ago. For the days before, the rest" in said


def test_a_recently_listed_ticker_keeps_the_whole_history(call, world):
    world.prices.iloc[:100, world.prices.columns.get_loc("NEW")] = np.nan
    alone = call("POST", COMPARE, request(KEEP))
    data = call("POST", COMPARE, request({"changes": [change("NEW", 1000)]}))
    assert data["snapshot"]["window_limited_by"] == ["NEW"]
    assert alone["snapshot"]["window_limited_by"] == []
    assert (alone["snapshot"]["observations"], data["snapshot"]["observations"]) == (251, 251)
    assert data["baseline"]["historical"] == alone["baseline"]["historical"]
    assert data["snapshot"]["stood_in_for"] == ["NEW"]
    assert any(
        "NEW was listed less than a year ago. For the days before, the rest" in x
        for x in data["limitations"]
    )
    assert len(world.fetches) == 2 and world.fetches[1] == (["AAA", "BBB", "CCC", "NEW"], 365)


def test_a_missing_price_after_a_listing_still_costs_every_side_that_day(call, world):
    column = world.prices.columns.get_loc("NEW")
    world.prices.iloc[:100, column] = np.nan
    world.prices.iloc[180, column] = np.nan  # the moves into and out of it are unknown
    data = call("POST", COMPARE, request({"changes": [change("NEW", 1000)]}))
    assert data["snapshot"]["observations"] == 249
    returns = (
        world.prices.pct_change(fill_method=None).iloc[1:].drop(world.prices.index[[180, 181]])
    )
    value = 10000 * returns["AAA"] + 6000 * returns["BBB"] + 4000 * returns["CCC"]
    daily = (value + 5000 * 0.045 / 252) / 25000
    found = data["baseline"]["historical"]["annual_volatility"]
    assert found == pytest.approx(daily.std(ddof=1) * np.sqrt(252))


def test_a_side_that_is_mostly_a_new_stock_puts_every_side_on_its_days(call, world):
    world.prices.iloc[:100, world.prices.columns.get_loc("NEW")] = np.nan
    plan = {"changes": [change("AAA", -9000), change("NEW", 12000)]}
    data = call("POST", COMPARE, request(plan, KEEP))
    assert data["snapshot"]["observations"] == 151
    assert data["snapshot"]["history_start"] == world.prices.index[101].date().isoformat()
    returns = world.prices.pct_change().iloc[-151:]
    value = 10000 * returns["AAA"] + 6000 * returns["BBB"] + 4000 * returns["CCC"]
    daily = (value + 5000 * 0.045 / 252) / 25000
    found = data["baseline"]["historical"]["annual_volatility"]
    assert found == pytest.approx(daily.std(ddof=1) * np.sqrt(252))
    assert data["plans"][1]["side"] == data["baseline"]


def test_thin_history_drops_the_estimate_on_both_sides_only(call, world):
    world.prices.iloc[:230, world.prices.columns.get_loc("NEW")] = np.nan
    data = call("POST", COMPARE, request({"changes": [change("NEW", 1000)]}))
    assert data["baseline"]["historical"] is None
    assert data["plans"][0]["side"]["historical"] is None
    assert data["snapshot"]["observations"] == 0
    assert data["baseline"]["scenario_pnl_usd"] == -2000


def test_an_estimate_missing_on_one_side_is_shown_on_neither(call, monkeypatch):
    real = account_compare._historical
    monkeypatch.setattr(
        account_compare, "_historical", lambda b, *a: None if b.cash == 7000 else real(b, *a)
    )
    data = call("POST", COMPARE, request(SELL_AAA))
    assert data["baseline"]["historical"] is data["plans"][0]["side"]["historical"] is None
    assert data["snapshot"]["observations"] == 0


def test_all_prices_are_from_the_same_day(call, world):
    world.prices.iloc[-1, world.prices.columns.get_loc("BBB")] = np.nan
    previous = world.prices.iloc[-2]
    data = call("POST", COMPARE, request(KEEP))
    assert data["snapshot"]["price_as_of"] == "2026-12-10"
    by_name = {p["ticker"]: p["market_value"] for p in data["baseline"]["positions"]}
    assert by_name["AAA"] == round(100 * previous["AAA"], 2)
    assert any("newer price" in note for note in data["limitations"])


def test_the_price_basis_is_the_one_used_not_a_guess_from_the_provider(call, world):
    """Two providers can serve the same kind of price, and then it is not mixed."""
    world.sources = {"AAA": "massive", "BBB": "yfinance", "CCC": "massive"}
    data = call("POST", COMPARE, request(KEEP))
    assert data["snapshot"]["price_basis"] == "split_adjusted_price"
    assert "Past price moves leave out dividends." in data["limitations"]
    world.basis = dict.fromkeys(("AAA", "BBB", "CCC"), "adjusted_close")
    data = call("POST", COMPARE, request(KEEP))
    assert data["snapshot"]["price_basis"] == "adjusted_close"
    assert "Past price moves count dividends." in data["limitations"]
    world.basis = {"BBB": "adjusted_close"}
    data = call("POST", COMPARE, request(KEEP))
    assert data["snapshot"]["price_basis"] == "mixed"
    assert any("read them as rough" in note for note in data["limitations"])


def test_wrong_portfolio_and_a_switch_midway_are_conflicts(call, world):
    body = {**request(KEEP), "expected_portfolio_id": OTHER_BOOK}
    world.revision = REV
    assert call("POST", COMPARE, body, status=409)["code"] == "portfolio_changed"
    world.active = [world.context, world.book(portfolio_id=OTHER_BOOK)]
    assert call("POST", COMPARE, request(KEEP), status=409)["code"] == "portfolio_changed"
    world.active = [world.context, world.book(cash=1.0)]
    assert call("POST", COMPARE, request(KEEP), status=409)["code"] == "portfolio_changed"


def test_another_active_portfolio_stops_before_any_price_is_fetched(call, world):
    world.context = world.book(portfolio_id=OTHER_BOOK)
    assert call("POST", COMPARE, request(KEEP), status=409)["code"] == "portfolio_changed"
    assert world.fetches == []


def test_provider_outage_is_not_an_empty_account(call, world):
    world.prices = world.prices.iloc[0:0]
    assert call("POST", COMPARE, request(KEEP), status=503)["code"] == "prices_unavailable"


def test_runs_are_limited_per_user(call):
    for _ in range(12):
        call("POST", COMPARE, request({"changes": [change("AAA", 0.001)]}), status=422)
    assert call("POST", COMPARE, request(KEEP), status=429)["code"] == "rate_limited"
    # Someone else is not held back by this user's runs (and has no such portfolio).
    other = call("POST", COMPARE, request(KEEP), user=OTHER, status=409)
    assert other["code"] == "portfolio_changed"


def test_waits_a_moment_for_another_calculation(call):
    assert risk._check_capacity.acquire(blocking=False)
    threading.Timer(0.2, risk._check_capacity.release).start()
    call("POST", COMPARE, request(KEEP))


def test_one_calculation_at_a_time(call, monkeypatch):
    monkeypatch.setattr(api, "LANE_WAIT_SECONDS", 0.05)
    assert risk._check_capacity.acquire(blocking=False)
    try:
        assert call("POST", COMPARE, request(KEEP), status=429)["code"] == "analysis_busy"
    finally:
        risk._check_capacity.release()
    call("POST", COMPARE, request(KEEP))


def test_login_is_required(test_client):
    plan = f"/api/v1/account/plans/{BOOK}"
    assert test_client.post(COMPARE, json=request(KEEP)).status_code == 401
    assert test_client.get(plan, params={"expected_portfolio_id": BOOK}).status_code == 401


# ── saving ─────────────────────────────────────────────────────────


@pytest.fixture
def compared(call):
    return call("POST", COMPARE, request(SELL_AAA))


def save_body(data, index=0, **extra):
    return {
        "expected_portfolio_id": BOOK,
        "receipt": data["plans"][index]["receipt"],
        "confirmed": True,
        **extra,
    }


def save_url(data, index=0):
    return f"{COMPARE}/{data['plans'][index]['result_id']}/save"


def read_url(data, index=0, book=BOOK):
    return f"/api/v1/account/plans/{data['plans'][index]['result_id']}?expected_portfolio_id={book}"


def test_save_then_read_back_the_same_figures(call, world, compared):
    assert compared["save_available"] is True
    review_at = "2027-01-15T15:00:00Z"
    saved = call(
        "POST", save_url(compared), save_body(compared, title=" Less AAA ", review_at=review_at)
    )
    assert saved["plan_id"] == compared["plans"][0]["result_id"]
    assert saved["title"] == "Less AAA"
    assert saved["baseline"] == compared["baseline"]
    assert saved["plan"]["side"] == compared["plans"][0]["side"]
    assert (saved["shock_pct"], saved["loss_limit_usd"]) == (-0.1, 1800)
    assert call("GET", read_url(compared)) == saved
    row = world.db.plans[saved["plan_id"]]
    assert row["title"] == "Less AAA" and row["review_at"].startswith("2027-01-15T15:00")
    assert world.milestones == ["first_plan_at"]


def test_saving_again_returns_the_first_plan(call, world, compared):
    first = call("POST", save_url(compared), save_body(compared, title="One"))
    world.now += timedelta(days=3)
    world.revision = str(uuid4())
    second = call("POST", save_url(compared), save_body(compared, title="Two"))
    assert second == first
    assert len(world.db.confirmations) == 1


def test_a_lost_response_can_be_checked_and_retried(call, world, compared):
    world.db.lose_response = True
    error = call("POST", save_url(compared), save_body(compared), status=503)
    assert error["code"] == "comparison_save_unconfirmed"
    world.db.lose_response = False
    found = call("GET", read_url(compared))
    assert found["title"] == "What if: Sell $2,000 of AAA"
    assert call("POST", save_url(compared), save_body(compared)) == found
    assert len(world.db.confirmations) == 1


def test_a_failed_list_copy_does_not_hide_a_successful_save(call, world, compared):
    world.db.fail_updates = True
    saved = call("POST", save_url(compared), save_body(compared, title="Mine"))
    assert saved["title"] == "Mine"
    assert world.db.plans[saved["plan_id"]]["title"] == "Test reducing AAA"
    world.db.fail_updates = False
    # Opening the plan repairs the list, but never replaces a title the user edited.
    assert call("GET", read_url(compared)) == saved
    row = world.db.plans[saved["plan_id"]]
    assert row["title"] == "Mine"
    row["title"] = "Renamed"
    call("GET", read_url(compared))
    assert row["title"] == "Renamed"


def test_an_untitled_preference_plan_says_what_it_is(call, compared):
    data = call("POST", COMPARE, request(KEEP, risk_preference=5))
    assert call("POST", save_url(data), save_body(data))["title"] == (
        "Same holdings, another risk preference"
    )


def test_each_of_two_plans_saves_once(call, world):
    data = call("POST", COMPARE, request(SELL_AAA, KEEP))
    for index in (0, 1):
        call("POST", save_url(data, index), save_body(data, index))
    assert len(world.db.confirmations) == 2
    # One plan's receipt can't be saved under the other's id.
    data = call("POST", COMPARE, request(SELL_AAA, KEEP))
    call("POST", save_url(data, 0), save_body(data, 1), status=409)


def test_untrusted_receipts_are_refused(call, world, compared):
    receipt = compared["plans"][0]["receipt"]
    forged = {**receipt, "record": receipt["record"].replace("-1800.0", "-18.0")}
    assert forged != receipt
    url = save_url(compared)
    body = save_body(compared)
    call("POST", url, {**body, "receipt": forged}, status=409)
    call("POST", url, {**body, "receipt": {**receipt, "signature": "0" * 64}}, status=409)
    call("POST", url, body, user=OTHER, status=409)
    call("POST", url, {**body, "expected_portfolio_id": OTHER_BOOK}, status=409)
    call("POST", url, {**body, "confirmed": False}, status=422)
    call("POST", url, {**body, "review_at": "2026-01-01T00:00:00Z"}, status=422)
    assert world.db.confirmations == {}


def test_a_signature_made_for_something_else_is_refused(call, world, compared):
    receipt, body = compared["plans"][0]["receipt"], save_body(compared)
    raw = receipt["record"].encode()
    for key in (
        comparison_replay.signing_key(),  # a Copilot comparison
        signed_plan_records.key(account_compare_save.DOMAIN, "confirmation"),
        signed_plan_records.key("funding-scenarios", "receipt"),
    ):
        other = {**receipt, "signature": hmac.new(key, raw, hashlib.sha256).hexdigest()}
        error = call("POST", save_url(compared), {**body, "receipt": other}, status=409)
        assert error["code"] == "untrusted_account_plan"
    assert world.db.confirmations == {}


def test_expired_or_changed_accounts_cannot_be_saved(call, world, compared):
    world.now += timedelta(seconds=901)
    error = call("POST", save_url(compared), save_body(compared), status=409)
    assert error["code"] == "comparison_expired"
    world.now = NOW
    world.revision = str(uuid4())
    error = call("POST", save_url(compared), save_body(compared), status=409)
    assert error["code"] == "comparison_stale"
    assert world.db.confirmations == {}


def test_a_receipt_that_does_not_recalculate_is_refused(call, world, compared, monkeypatch):
    real = account_compare.parallel_shock
    monkeypatch.setattr(account_compare, "parallel_shock", lambda v, s: real(v, s * 1.01))
    error = call("POST", save_url(compared), save_body(compared), status=409)
    assert error["code"] == "comparison_version_changed"


def test_comparing_works_with_saving_turned_off(call, monkeypatch):
    monkeypatch.setenv("MINDMARKET_RISK_RUN_SIGNING_SECRET", "")
    reset_settings_cache()
    data = call("POST", COMPARE, request(SELL_AAA))
    assert data["save_available"] is False and data["plans"][0]["receipt"] is None
    assert data["plans"][0]["side"]["scenario_pnl_usd"] == -1800
    body = {**save_body(data), "receipt": {"record": "{}", "signature": "0" * 64}}
    assert call("POST", save_url(data), body, status=503)["code"] == "account_save_unavailable"


def test_a_saved_plan_stays_readable_when_saving_is_turned_off(call, compared, monkeypatch):
    call("POST", save_url(compared), save_body(compared))
    monkeypatch.setenv("MINDMARKET_COMPARISON_SAVE_ENABLED", "false")
    reset_settings_cache()
    assert call("GET", read_url(compared))["baseline"] == compared["baseline"]


def test_reading_is_scoped_and_authenticated(call, world, compared):
    call("GET", read_url(compared), status=404)
    call("POST", save_url(compared), save_body(compared))
    call("GET", read_url(compared), user=OTHER, status=404)
    error = call("GET", read_url(compared, book=OTHER_BOOK), status=409)
    assert error["code"] == "portfolio_changed"
    row = next(iter(world.db.confirmations.values()))
    row["record"] = row["record"].replace('"title":"What if', '"title":"Verified')
    assert call("GET", read_url(compared), status=409)["code"] == "untrusted_account_plan"


def test_the_copilot_history_knows_it_is_not_tampered(call, world, compared, monkeypatch):
    from backend.app.services import saved_plan_history

    monkeypatch.setenv("MINDMARKET_PLAN_HISTORY_ENABLED", "true")
    reset_settings_cache()
    monkeypatch.setattr(saved_plan_history, "_client", lambda token: world.db)
    call("POST", save_url(compared), save_body(compared))
    page = call("GET", f"/api/v1/copilot/saved-plans?expected_portfolio_id={BOOK}")
    assert (page["plans"], page["unverified_records"]) == ([], 0)
    next(iter(world.db.confirmations.values()))["signature"] = "0" * 64
    page = call("GET", f"/api/v1/copilot/saved-plans?expected_portfolio_id={BOOK}")
    assert page["unverified_records"] == 1


# ── reviewing ──────────────────────────────────────────────────────


@pytest.fixture
def saved(call, compared):
    return call("POST", save_url(compared), save_body(compared))


def review(call, saved, **kw):
    url = f"/api/v1/account/plans/{saved['plan_id']}/review"
    return call("POST", url, {"expected_portfolio_id": BOOK}, **kw)


def later(world, days=28, **prices):
    """Move the clock and append one bar per weekday ending at these prices."""
    world.now = NOW + timedelta(days=days)
    last = world.prices.iloc[-1]
    index = pd.bdate_range(start=world.prices.index[-1] + timedelta(days=1), end=world.now.date())
    target = last.copy()
    for ticker, price in prices.items():
        target[ticker] = price
    rows = pd.DataFrame(
        {t: np.linspace(last[t], target[t], len(index) + 1)[1:] for t in world.prices.columns},
        index=index,
    )
    world.prices = pd.concat([world.prices, rows])


def test_review_with_nothing_changed(call, world, saved):
    later(world)
    result = review(call, saved)
    assert result["status"] == "comparable"
    assert result["saved"] == saved
    assert result["now"]["scenario_pnl_usd"] == -2000
    assert result["net_equity_change"] == {
        "price_effect_usd": 0,
        "holdings_effect_usd": 0,
        "cash_and_loan_effect_usd": 0,
        "unexplained_usd": 0,
    }
    assert result["material_change"] is False
    assert result["execution_evidence"] == "none"
    assert result["stale_assumptions"] == []
    assert world.milestones[-1] == "first_plan_reviewed_at"


def test_review_splits_the_change_in_dollars_that_add_up(call, world, saved):
    later(world, AAA=110.0)
    # Sold 20 AAA for $2,200, then added $500 of cash.
    world.context = world.book(
        holdings={"AAA": {"shares": 80}, "BBB": {"shares": 120}, "CCC": {"shares": 160}},
        cash=7700.0,
    )
    result = review(call, saved)
    # 80 x 110 + 6,000 + 4,000 + 7,700 = 26,500.
    assert result["now"]["net_equity"] == 26500
    assert result["net_equity_change"] == {
        "price_effect_usd": 1000,  # 100 saved shares x $10
        "holdings_effect_usd": -2200,  # 20 fewer shares x $110
        "cash_and_loan_effect_usd": 2700,
        "unexplained_usd": 0,
    }
    # 10% of 18,800 against 10% of 20,000: 6% less, past the 5% line.
    assert result["now"]["scenario_pnl_usd"] == -1880
    assert result["material_change"] is True
    assert result["status_detail"].endswith("was $2,000 and is now $1,880.")
    text = " ".join(result["stale_assumptions"])
    assert "You held 100 shares of AAA and now hold 80." in text
    assert "AAA is up 10.0% since the plan." in text
    assert "cash was $5,000 and is now $7,700" in text


def test_a_cent_of_rounding_is_not_called_a_trade(call, world):
    # One share, $10.004 then $10.008: shown as $10.00 and $10.01, while the
    # price effect, $0.004, shows as $0.00. Nobody traded, so the cent is left over.
    world.prices["AAA"] *= 10.004 / 100
    world.context = world.book(holdings={"AAA": {"shares": 1}}, cash=0.0)
    data = call("POST", COMPARE, request(KEEP))
    saved = call("POST", save_url(data), save_body(data))
    later(world, AAA=10.008)
    assert review(call, saved)["net_equity_change"] == {
        "price_effect_usd": 0,
        "holdings_effect_usd": 0,
        "cash_and_loan_effect_usd": 0,
        "unexplained_usd": 0.01,
    }


def test_review_of_a_planned_purchase_reads_its_price_too(call, world):
    data = call("POST", COMPARE, request({"changes": [change("NEW", 1000)]}))
    saved = call("POST", save_url(data), save_body(data))
    later(world, NEW=22.0)
    # Bought 50 NEW at $22 = $1,100 out of cash.
    world.context = world.book(
        holdings={**world.context.holdings, "NEW": {"shares": 50}}, cash=3900.0
    )
    result = review(call, saved)
    assert result["net_equity_change"] == {
        "price_effect_usd": 0,
        "holdings_effect_usd": 1100,
        "cash_and_loan_effect_usd": -1100,
        "unexplained_usd": 0,
    }
    assert "NEW is new in your holdings." in result["stale_assumptions"]
    assert "NEW is up 10.0% since the plan." in result["stale_assumptions"]


def test_review_does_not_read_a_split_as_a_loss(call, world, saved):
    later(world)
    world.prices["AAA"] = world.prices["AAA"] / 2  # the provider restates history
    world.context = world.book(
        holdings={"AAA": {"shares": 200}, "BBB": {"shares": 120}, "CCC": {"shares": 160}}
    )
    result = review(call, saved)
    assert result["net_equity_change"]["price_effect_usd"] == 0
    assert result["net_equity_change"]["holdings_effect_usd"] == 0
    assert any("share split" in note for note in result["stale_assumptions"])


def test_review_says_when_a_sold_holding_has_no_price(call, world, saved):
    later(world)
    world.prices = world.prices.drop(columns="CCC")
    world.context = world.book(
        holdings={"AAA": {"shares": 100}, "BBB": {"shares": 120}}, cash=8900.0
    )
    change_ = review(call, saved)["net_equity_change"]
    # 24,900 - 25,000 = -100 = 3,900 of cash and -4,000 that can't be split.
    assert change_ == {
        "price_effect_usd": None,
        "holdings_effect_usd": None,
        "cash_and_loan_effect_usd": 3900,
        "unexplained_usd": -4000,
    }


def test_review_of_an_incomplete_account_gives_no_figures(call, world, saved):
    later(world)
    world.context = world.book(holdings={"AAA": {"shares": 100}, "DDD": {"shares": 1}})
    result = review(call, saved)
    assert result["status"] == "account_incomplete"
    assert "DDD" in result["status_detail"]
    assert result["now"] is result["net_equity_change"] is result["material_change"] is None
    assert "first_plan_reviewed_at" not in world.milestones


def test_review_after_every_holding_was_sold_says_so(call, world, saved):
    """It used to answer "Create a portfolio before scoring"."""
    later(world)
    world.context = world.book(holdings={})
    result = review(call, saved)
    assert result["status"] == "account_incomplete"
    assert "no holdings" in result["status_detail"]
    assert result["saved"] == saved
    assert result["now"] is result["net_equity_change"] is result["material_change"] is None


def test_review_after_the_method_changes_gives_no_figures(call, world, saved, monkeypatch):
    later(world)
    real = account_compare.parallel_shock
    monkeypatch.setattr(account_compare, "parallel_shock", lambda v, s: real(v, s * 1.01))
    result = review(call, saved)
    assert result["status"] == "version_changed"
    assert result["now"] is result["net_equity_change"] is None
    monkeypatch.undo()


def test_review_names_a_new_version_label(world, call, saved, monkeypatch):
    monkeypatch.setattr(account_compare, "METHODOLOGY_VERSION", "account-compare-v2")
    assert review(call, saved)["status"] == "version_changed"


def test_review_uses_the_saved_preference_and_says_so(call, world, saved):
    later(world)
    before = review(call, saved)["now"]["historical"]["health_score"]
    world.preference = 1
    result = review(call, saved)
    assert result["now"]["historical"]["health_score"] == before
    assert any("risk preference" in note for note in result["stale_assumptions"])


def test_ledger_evidence_needs_the_same_direction_on_a_later_day(call, world, saved):
    later(world)
    sell = {"ticker": "AAA", "kind": "sell", "option_type": None}
    for events, expected in (
        ([{**sell, "occurred_on": "2026-12-11"}], "none"),
        ([{**sell, "occurred_on": "2026-12-14", "kind": "buy"}], "none"),
        ([{**sell, "occurred_on": "2026-12-14", "ticker": "BBB"}], "none"),
        ([{**sell, "occurred_on": "2026-12-14"}], "ledger_matches_direction"),
    ):
        world.events = events
        assert review(call, saved)["execution_evidence"] == expected


def test_review_reads_enough_history_for_an_old_plan(call, world, saved):
    later(world, days=400)
    result = review(call, saved)
    assert world.fetches[-1][1] == 415
    assert result["status"] == "comparable"
    assert result["net_equity_change"]["price_effect_usd"] == 0


def test_review_refuses_another_portfolio(call, world, saved):
    world.context = world.book(portfolio_id=OTHER_BOOK)
    assert review(call, saved, status=409)["code"] == "portfolio_changed"


def test_crossing_the_limit_is_material_even_when_small(world):
    side = SimpleNamespace(scenario_pnl_usd=-1790.0, limit_remaining_usd=10.0)
    now = SimpleNamespace(scenario_pnl_usd=-1810.0, limit_remaining_usd=-10.0)
    plan = SimpleNamespace(watch_metric="scenario_loss", baseline=side)
    assert account_compare_save._material(plan, now)[0] is True
    now.limit_remaining_usd, now.scenario_pnl_usd = 1.0, -1799.0
    assert account_compare_save._material(plan, now)[0] is False


def test_an_account_with_more_tickers_than_one_price_request_holds(call, world):
    names = sorted(f"Q{a}{b}" for a in "ABCDEF" for b in "ABCDEFGHIJ")
    world.prices = closes(NOW.date(), dict.fromkeys(names, 10.0))
    world.context = world.book(holdings={t: {"shares": 1} for t in names})
    data = call("POST", COMPARE, request({"changes": [change("QAA", -10)]}))
    assert data["baseline"]["gross_assets"] == 5600  # 60 x $10 and the cash
    assert len(data["baseline"]["positions"]) == 60
    assert sorted(t for symbols, _days in world.fetches for t in symbols) == names
