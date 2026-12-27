"""Books 1, 2 and 3 through the overview and the comparison."""

from __future__ import annotations

import pytest

from backend.tests.acceptance.conftest import LAST_CLOSE, STOCKS, data, refused
from backend.tests.acceptance.edges import closes

CENT = 0.005


def eq(value):
    return pytest.approx(value, abs=CENT)


def share(value):
    """A fraction, right to a hundredth of a percent."""
    return pytest.approx(value, abs=5e-5)


def same(a, b) -> bool:
    """Equal, up to the last bits of a repeated floating-point calculation."""
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(map(same, a, b))
    if isinstance(a, float) and isinstance(b, (int, float)):
        return a == pytest.approx(b, rel=1e-9, abs=1e-9)
    return a == b


def change(ticker, amount, funding="cash"):
    return {"changes": [{"ticker": ticker, "amount_usd": amount}], "funding": funding}


KEEP = {"changes": [], "funding": "cash"}


def balanced(side):
    """What a side says about itself must add up."""
    held = sum(p["market_value"] for p in side["positions"])
    assert side["gross_assets"] == eq(held + side["cash"])
    assert side["net_equity"] == eq(side["gross_assets"] - side["margin_loan"])
    moves = sum(p["scenario_pnl_usd"] for p in side["positions"])
    assert side["scenario_pnl_usd"] == eq(moves)
    assert side["net_equity_after_scenario"] == eq(side["net_equity"] + moves)
    assert side["scenario_pct_of_net_equity"] == share(moves / side["net_equity"])
    assert side["opposite_pnl_usd"] == eq(-moves)


# ── overview ───────────────────────────────────────────────────────


def test_book1_overview(book1):
    o = data(book1.overview())
    v = o["valuation"]
    assert o["portfolio_id"] == book1.pid
    assert v["status"] == "complete" and v["gaps"] == []
    # 10,000 + 6,000 + 4,000 + 5,000 cash - 0 loan
    assert (v["net_equity"], v["gross_assets"], v["cash"]) == (25000, 25000, 5000)
    assert v["as_of"] == LAST_CLOSE
    assert v["holdings_count"] == v["valued_count"] == 3
    # Share of gross assets: 10,000 / 25,000
    weights = {p["ticker"]: p["weight"] for p in o["positions"]}
    assert weights["AAA"] == pytest.approx(0.40)
    s = o["scenario"]
    # 20,000 of stock x -10% = -2,000; / 25,000 = -8%; 25,000 - 2,000 = 23,000
    assert s["covers_whole_account"] is True
    assert s["pnl_usd"] == eq(-2000)
    assert s["pct_of_net_equity"] == pytest.approx(-0.08)
    assert s["net_equity_after"] == eq(23000)
    # Worst first: 10% of 10,000, 6,000 and 4,000
    assert [(c["ticker"], c["pnl_usd"]) for c in s["contributions"]] == [
        ("AAA", -1000),
        ("BBB", -600),
        ("CCC", -400),
    ]
    assert s["cash_usd"] == s["debt_usd"] == 0


@pytest.mark.parametrize("shock,total", [(-0.10, -2000), (0.10, 2000), (-0.333, -6660), (0, 0)])
def test_contributions_add_up_to_the_total(book1, shock, total):
    s = data(book1.overview(shock=shock))["scenario"]
    parts = sum(c["pnl_usd"] for c in s["contributions"])
    assert s["pnl_usd"] == eq(total)  # 20,000 x shock
    assert parts + s["other_usd"] + s["cash_usd"] + s["debt_usd"] == eq(s["pnl_usd"])


def test_contributions_add_up_with_awkward_cents(world, prices):
    # 10.04 + 20.04 + 30.04 = 60.12; x -10% = -6.012, which is -6.01 in cents.
    # The three parts rounded one by one make only -1.00 - 2.00 - 3.00 = -6.00.
    for ticker, price in (("AAA", 10.04), ("BBB", 20.04), ("CCC", 30.04)):
        world.market.close(ticker, closes(LAST_CLOSE, price))
    world.book({t: {"shares": 1} for t in STOCKS})
    s = data(world.overview())["scenario"]
    assert s["pnl_usd"] == pytest.approx(-6.012, abs=0.0021)
    parts = sum(c["pnl_usd"] for c in s["contributions"]) + s["other_usd"]
    assert parts == pytest.approx(s["pnl_usd"], abs=0.001)


def test_book2_overview_divides_by_net_equity_not_assets(book2):
    o = data(book2.overview())
    # 25,000 of assets - 3,000 loan; -2,000 / 22,000 = -9.0909%
    assert o["valuation"]["gross_assets"] == 25000
    assert o["valuation"]["net_equity"] == 22000
    assert o["scenario"]["pnl_usd"] == eq(-2000)
    assert o["scenario"]["pct_of_net_equity"] == share(-2000 / 22000)


def test_book3_overview_shows_known_parts_and_names_the_gaps(book3):
    o = data(book3.overview())
    v = o["valuation"]
    assert v["status"] == "partial"
    assert v["net_equity"] is None and v["gross_assets"] is None and v["option_value"] is None
    assert v["known_value"] == eq(25000)  # the three priced stocks and the cash
    assert (v["holdings_count"], v["valued_count"]) == (5, 3)
    assert {g["reason"] for g in v["gaps"]} == {"option_unpriced", "no_price"}
    assert any(g["ticker"] == "ZZZ" and g["fix"].strip() for g in v["gaps"])
    assert all(p["weight"] is None for p in o["positions"])
    s = o["scenario"]
    assert s["covers_whole_account"] is False
    assert s["pct_of_net_equity"] is None and s["net_equity_after"] is None
    assert s["pnl_usd"] == eq(-2000)  # known stocks only
    assert len(s["excluded"]) == 2 and "ZZZ" in s["excluded"]


@pytest.mark.parametrize("funding", ["cash", "external"])
def test_book3_comparison_gives_no_whole_account_verdict(book3, funding):
    message = refused(book3.compare(change("AAA", -2000, funding), limit=1800))
    assert message.strip()


def test_book3_refusal_names_what_is_missing(book3):
    response = book3.compare(change("AAA", -2000), limit=1800)
    refused(response)
    assert "ZZZ" in response.text


# ── comparison: book 1 ─────────────────────────────────────────────


def test_book1_sell_2000_to_cash(book1):
    c = data(book1.compare(change("AAA", -2000), limit=1800))
    base, plan = c["baseline"], c["plans"][0]
    side = plan["side"]
    balanced(base)
    balanced(side)
    assert plan["kind"] == "same_account" and plan["comparable"] is True
    assert base["scenario_pnl_usd"] == eq(-2000)
    assert base["scenario_pct_of_net_equity"] == pytest.approx(-0.08)
    assert base["limit_remaining_usd"] == eq(-200)  # 1,800 - 2,000: over by 200
    assert side["net_equity"] == eq(25000) and side["cash"] == eq(7000)
    assert side["scenario_pnl_usd"] == eq(-1800)  # 18,000 x 10%
    assert side["scenario_pct_of_net_equity"] == pytest.approx(-0.072)
    assert side["limit_remaining_usd"] == 0  # exactly at the limit
    aaa = next(p for p in side["positions"] if p["ticker"] == "AAA")
    assert aaa["market_value"] == eq(8000) and aaa["scenario_pnl_usd"] == eq(-800)
    # Largest holding over stocks only: 10,000/20,000 and 8,000/18,000
    assert base["largest_position"] == side["largest_position"] == "AAA"
    assert base["largest_position_weight"] == pytest.approx(0.5)
    assert side["largest_position_weight"] == share(8000 / 18000)
    assert c["snapshot"]["price_as_of"] == LAST_CLOSE


def test_book1_the_same_move_up_gives_up_200(book1):
    c = data(book1.compare(change("AAA", -2000), shock=0.10, limit=1800))
    base, side = c["baseline"], c["plans"][0]["side"]
    assert base["scenario_pnl_usd"] == eq(2000)
    assert side["scenario_pnl_usd"] == eq(1800)  # 200 less
    assert base["opposite_pnl_usd"] == eq(-2000) and side["opposite_pnl_usd"] == eq(-1800)
    # A gain uses none of the loss limit.
    assert base["limit_remaining_usd"] == side["limit_remaining_usd"] == eq(1800)


@pytest.mark.parametrize(
    "limit,base_left,plan_left", [(1800, -200, 0), (2000, 0, 200), (None, None, None)]
)
def test_book1_limits(book1, limit, base_left, plan_left):
    c = data(book1.compare(change("AAA", -2000), limit=limit))
    assert c["loss_limit_usd"] == limit
    assert c["baseline"]["limit_remaining_usd"] == base_left
    assert c["plans"][0]["side"]["limit_remaining_usd"] == plan_left


def test_two_plans_share_one_baseline(book1):
    both = data(book1.compare(change("AAA", -2000), change("CCC", -4000), limit=1800))
    assert len(both["plans"]) == 2
    assert len({p["result_id"] for p in both["plans"]}) == 2
    # CCC is sold completely: 16,000 x 10% = 1,600, cash 9,000
    second = both["plans"][1]["side"]
    balanced(second)
    assert second["scenario_pnl_usd"] == eq(-1600) and second["cash"] == eq(9000)
    assert all(p["market_value"] == 0 for p in second["positions"] if p["ticker"] == "CCC")
    alone = data(book1.compare(change("AAA", -2000), limit=1800))
    assert same(alone["baseline"], both["baseline"])
    assert same(alone["plans"][0]["side"], both["plans"][0]["side"])


def test_no_change_gives_no_difference(book1):
    c = data(book1.compare(KEEP, limit=1800))
    assert c["plans"][0]["kind"] == "no_change"
    assert c["plans"][0]["side"] == c["baseline"]


def test_cents_are_not_rounded_to_dollars(book1):
    side = data(book1.compare(change("AAA", -2000.01)))["plans"][0]["side"]
    assert side["cash"] == pytest.approx(7000.01, abs=0.0001)
    # 17,999.99 x 10% = 1,799.999
    assert side["scenario_pnl_usd"] == pytest.approx(-1800.0, abs=0.0011)
    assert side["net_equity"] == pytest.approx(25000, abs=0.0001)


def test_buy_a_recently_listed_ticker_keeps_the_accounts_history(book1):
    # DDD has 120 closes and becomes 5% of the holdings: the others stand in for it before that.
    book1.market.close("DDD", closes(LAST_CLOSE, 50.0, count=120, wave=7))
    c = data(book1.compare(change("DDD", 1000)))
    base, side = c["baseline"], c["plans"][0]["side"]
    balanced(base)
    balanced(side)
    assert side["cash"] == eq(4000) and side["net_equity"] == eq(25000)
    assert side["scenario_pnl_usd"] == eq(-2100)  # 21,000 x 10%
    assert not any(p["ticker"] == "DDD" and p["market_value"] for p in base["positions"])
    assert c["snapshot"]["window_limited_by"] == ["DDD"]
    full = data(book1.compare(KEEP))
    assert c["snapshot"]["observations"] == full["snapshot"]["observations"] > 200
    assert c["snapshot"]["history_start"] == full["snapshot"]["history_start"]
    assert same(base["historical"], full["baseline"]["historical"])
    assert full["snapshot"]["window_limited_by"] == []


@pytest.mark.parametrize(
    "plan",
    [
        change("AAA", 5000.01),  # $5,000 of cash
        change("AAA", -10000.01),  # $10,000 held
        change("AAA", -100, "margin"),  # no loan to repay
        change("QQQQ", 1000),  # no price for it
        change("SPY", -100),  # priced but not held
    ],
    ids=["overdraw", "oversell", "no-loan", "unknown-ticker", "not-held"],
)
def test_impossible_plans_are_refused(book1, plan):
    refused(book1.compare(plan))


def test_spending_or_selling_everything_is_allowed(book1):
    spent = data(book1.compare(change("AAA", 5000)))["plans"][0]["side"]
    assert spent["cash"] == 0 and spent["net_equity"] == eq(25000)
    sold = data(book1.compare(change("AAA", -10000)))["plans"][0]["side"]
    assert sold["cash"] == eq(15000) and sold["scenario_pnl_usd"] == eq(-1000)


@pytest.mark.parametrize("amount,net,loss", [(-2000, 23000, -1800), (1000, 26000, -2100)])
def test_outside_money_is_not_an_improvement(book1, amount, net, loss):
    c = data(book1.compare(change("AAA", amount, "external"), limit=1800))
    plan = c["plans"][0]
    balanced(plan["side"])
    assert plan["side"]["net_equity"] == eq(net) and plan["side"]["cash"] == eq(5000)
    assert plan["side"]["scenario_pnl_usd"] == eq(loss)
    assert plan["kind"] == "hypothetical_mix" and plan["comparable"] is False
    assert plan["not_comparable_reason"]
    assert plan["receipt"] is None


def test_changing_only_the_preference_moves_no_money(book1):
    now = data(book1.compare(KEEP))["snapshot"]["risk_preference"]
    other = 1 if now != 1 else 5
    c = data(book1.compare(KEEP, risk_preference=other))
    plan = c["plans"][0]
    assert plan["kind"] == "preference_only"
    assert c["snapshot"]["plan_risk_preference"] == other
    assert c["snapshot"]["risk_preference"] == now
    for key in ("net_equity", "cash", "margin_loan", "positions", "scenario_pnl_usd"):
        assert plan["side"][key] == c["baseline"][key]


@pytest.mark.parametrize(
    "body",
    [
        {"plans": []},
        {"plans": [KEEP] * 3},
        {"plans": [change("AAA", 0)]},
        {"plans": [change("AAA", True)]},
        {"plans": [change("AAA", "-2000")]},
        {"plans": [change("AAA", None)]},
        {"plans": [{"changes": [{"ticker": "AAA", "amount_usd": -1}] * 2}]},
        {"plans": [KEEP], "loss_limit_usd": 0},
        {"plans": [KEEP], "returns": [[0.5]]},
        {"plans": [KEEP], "analysis_mode": "live_market"},
        {"plans": [KEEP], "baseline": {"net_equity": 1}},
    ],
)
def test_bad_or_self_reported_input_is_refused(book1, body):
    response = book1.call(
        "POST", "/account/compare", json={"expected_portfolio_id": book1.pid, **body}
    )
    assert response.status_code == 422, response.text


def test_nan_amount_is_refused(book1):
    raw = (
        '{"expected_portfolio_id":"%s","plans":[{"changes":'
        '[{"ticker":"AAA","amount_usd":NaN}]}]}' % book1.pid
    )
    response = book1.call(
        "POST", "/account/compare", content=raw, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422
    assert "amount_usd" in response.text  # refused for the number, not for the request


# ── comparison: book 2 ─────────────────────────────────────────────


def test_book2_cash_or_repay(book2):
    c = data(book2.compare(change("AAA", -2000), change("AAA", -2000, "margin"), limit=1800))
    keep, repay = (p["side"] for p in c["plans"])
    for side in (c["baseline"], keep, repay):
        balanced(side)
        assert side["net_equity"] == eq(22000)
    assert (keep["cash"], keep["margin_loan"]) == (7000, 3000)
    assert (repay["cash"], repay["margin_loan"]) == (5000, 1000)
    assert keep["scenario_pnl_usd"] == repay["scenario_pnl_usd"] == eq(-1800)
    assert all(p["comparable"] for p in c["plans"])
    # Gross assets over net equity: 25,000/22,000 and 23,000/22,000
    assert keep["leverage"] == pytest.approx(25000 / 22000, abs=0.005)
    assert repay["leverage"] == pytest.approx(23000 / 22000, abs=0.005)
    assert c["snapshot"]["borrowing_rate_known"] is False


def test_book2_cannot_repay_more_than_the_loan(book2):
    refused(book2.compare(change("AAA", -3000.01, "margin")))
    side = data(book2.compare(change("AAA", -3000, "margin")))["plans"][0]["side"]
    assert side["margin_loan"] == 0 and side["net_equity"] == eq(22000)


def test_book2_buying_on_margin_adds_debt_not_wealth(book2):
    side = data(book2.compare(change("BBB", 1000, "margin")))["plans"][0]["side"]
    balanced(side)
    assert side["margin_loan"] == eq(4000) and side["cash"] == eq(5000)
    assert side["net_equity"] == eq(22000) and side["scenario_pnl_usd"] == eq(-2100)


# ── account boundaries ─────────────────────────────────────────────


def test_every_account_route_checks_the_active_portfolio(book1):
    other = "99999999-9999-4999-8999-999999999999"
    for response in (
        book1.overview(pid=other),
        book1.call("GET", f"/account/value_history?expected_portfolio_id={other}"),
        book1.compare(change("AAA", -2000), pid=other),
    ):
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "portfolio_changed"


def test_account_routes_need_a_signed_in_user(book1):
    base = "/api/v1/account"
    query = f"?expected_portfolio_id={book1.pid}"
    assert book1.http.get(f"{base}/overview{query}").status_code == 401
    assert book1.http.get(f"{base}/value_history{query}").status_code == 401
    assert book1.http.post(f"{base}/compare", json={}).status_code == 401


def test_comparing_writes_nothing(book1):
    before = {name: len(rows) for name, rows in book1.db.rows.items()}
    data(book1.compare(change("AAA", -2000), limit=1800))
    for name in ("risk_plans", "comparison_confirmations", "portfolio_snapshots", "portfolios"):
        assert len(book1.db.table(name)) == before.get(name, 0), name


def test_the_signed_out_demo_still_says_it_is_synthetic(world):
    body = {"holdings": [{"ticker": "AAA", "market_value": 8000}], "risk_preference": 3}
    response = world.http.post("/api/v1/risk/score", json=body)
    assert data(response)["analysis_mode"] == "synthetic_demo"


# ── value history ──────────────────────────────────────────────────


def test_a_deposit_is_a_flow_not_a_gain(book1):
    """Two visits a day apart, same prices, $1,000 paid in between."""
    book1.db.edit(book1.pid, contributed_capital=20000)
    data(book1.call("POST", "/risk/score_from_active", json={}))
    book1.clock.set("2026-12-10T13:00:00Z")
    book1.market.add_close("2026-12-09", **STOCKS, SPY=500.0)
    book1.fresh_market()
    book1.db.edit(book1.pid, cash_balance=6000, contributed_capital=21000)
    data(book1.call("POST", "/risk/score_from_active", json={}))
    assert len(book1.db.table("portfolio_snapshots")) == 2
    path = f"/account/value_history?expected_portfolio_id={book1.pid}"
    points = data(book1.call("GET", path))["points"]
    assert [p["net_equity"] for p in points] == [25000, 26000]
    assert points[0]["net_flow_usd"] is None  # nothing to compare the first one with
    assert points[1]["net_flow_usd"] == eq(1000)  # 21,000 - 20,000: all of the rise
