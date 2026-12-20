"""Saving a comparison the user confirmed, and reading it back later."""

from __future__ import annotations

import json

import pytest

from backend.tests.acceptance.conftest import STOCKS, answered, data, refused

SELL = {"changes": [{"ticker": "AAA", "amount_usd": -2000}], "funding": "cash"}
OTHER_USER = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


@pytest.fixture
def ready(book1):
    """A comparison that can be saved."""
    c = data(book1.compare(SELL, limit=1800))
    assert c["save_available"] is True and c["plans"][0]["receipt"]
    book1.comparison, book1.plan = c, c["plans"][0]
    return book1


def stored(world):
    return len(world.db.table("comparison_confirmations")), len(world.db.table("risk_plans"))


@pytest.fixture
def saved(ready):
    ready.saved_plan = data(ready.save(ready.plan, title="Trim AAA", watch_metric="scenario_loss"))
    return ready


def next_day(world, **prices):
    """Thursday before the open: Wednesday 9 December has closed."""
    world.clock.set("2026-12-10T13:00:00Z")
    world.market.add_close("2026-12-09", **{**STOCKS, "SPY": 500.0, **prices})
    world.fresh_market()


# ── saving ─────────────────────────────────────────────────────────


def test_save_keeps_the_numbers_the_user_saw(saved):
    s = saved.saved_plan
    assert stored(saved) == (1, 1)
    assert s["plan_id"] == saved.plan["result_id"] and s["portfolio_id"] == saved.pid
    assert s["title"] == "Trim AAA" and s["watch_metric"] == "scenario_loss"
    assert s["loss_limit_usd"] == 1800 and s["shock_pct"] == -0.10
    assert s["baseline"] == saved.comparison["baseline"]
    assert s["plan"]["side"] == saved.plan["side"]
    assert s["snapshot"] == saved.comparison["snapshot"]


def test_saving_does_not_touch_the_portfolio(saved):
    row = saved.db.table("portfolios")[0]
    assert row["holdings"] == {t: {"shares": 100} for t in STOCKS}
    assert row["cash_balance"] == 5000


def test_the_plan_is_found_after_signing_in_again(saved):
    assert data(saved.saved(saved.plan["result_id"])) == saved.saved_plan
    listed = data(saved.call("GET", f"/risk/plans?portfolio_id={saved.pid}"))["plans"]
    assert [p["id"] for p in listed] == [saved.plan["result_id"]]


def test_saving_twice_saves_once(saved):
    saved.clock.advance(hours=3)  # also after the capture has expired
    assert data(saved.save(saved.plan, title="Trim AAA")) == saved.saved_plan
    assert stored(saved) == (1, 1)


def test_a_lost_answer_can_be_checked_and_retried(ready):
    ready.db.lose_response = True
    lost = ready.save(ready.plan)
    assert lost.status_code in (502, 503, 504)  # unknown, not refused
    assert "connection reset" not in lost.text
    ready.db.lose_response = False
    found = data(ready.saved(ready.plan["result_id"]))
    assert data(ready.save(ready.plan)) == found
    assert stored(ready) == (1, 1)


def test_checking_a_plan_that_was_never_saved(ready):
    response = ready.saved(ready.plan["result_id"])
    assert response.status_code == 404
    assert answered(response)


@pytest.mark.parametrize("confirmed", [False, "true", 1, None])
def test_saving_needs_a_real_confirmation(ready, confirmed):
    refused(ready.save(ready.plan, confirmed=confirmed))
    assert stored(ready) == (0, 0)


def _forge(receipt, how):
    record = json.loads(receipt["record"])
    if how == "amount":
        text = receipt["record"].replace("1800", "1700")
        assert text != receipt["record"]
        return {**receipt, "record": text}
    if how == "reserialised":
        return {**receipt, "record": json.dumps(record, indent=1)}
    if how == "signature":
        return {**receipt, "signature": "0" * 64}
    return {**receipt, "record": "{}"}


@pytest.mark.parametrize("how", ["amount", "reserialised", "signature", "empty"])
def test_a_changed_receipt_is_refused(ready, how):
    forged = _forge(ready.plan["receipt"], how)
    refused(ready.save(ready.plan, receipt=forged))
    assert stored(ready) == (0, 0)


def test_a_receipt_belongs_to_one_result(ready):
    other = data(ready.compare({**SELL, "funding": "cash"}, shock=-0.2))["plans"][0]
    refused(ready.save(ready.plan, result_id=other["result_id"]))
    assert stored(ready) == (0, 0)


def test_another_user_can_neither_save_nor_read(saved):
    pid = saved.pid
    saved.db.portfolio(OTHER_USER, holdings={"AAA": {"shares": 1}})
    before = stored(saved)
    for response in (
        saved.save(saved.plan, user=OTHER_USER, pid=pid),
        saved.saved(saved.plan["result_id"], user=OTHER_USER, pid=pid),
        saved.review(saved.plan["result_id"], user=OTHER_USER, pid=pid),
    ):
        assert response.status_code in (403, 404, 409), response.text
        assert answered(response)
        assert "net_equity" not in response.text
    assert stored(saved) == before


def test_another_portfolio_of_the_same_user(saved):
    second = saved.db.portfolio(saved.user, is_default=False, holdings={"AAA": {"shares": 1}})
    for response in (
        saved.saved(saved.plan["result_id"], pid=second),
        saved.review(saved.plan["result_id"], pid=second),
    ):
        assert response.status_code in (404, 409), response.text
        assert answered(response)


def test_changed_holdings_cannot_be_saved_against(ready):
    ready.db.edit(ready.pid, holdings={"AAA": {"shares": 80}})
    refused(ready.save(ready.plan))
    assert stored(ready) == (0, 0)


def test_changed_and_changed_back_cannot_be_saved_against(ready):
    """The account was edited in between, even if it looks the same."""
    original = ready.db.table("portfolios")[0]["holdings"]
    ready.db.edit(ready.pid, holdings={"AAA": {"shares": 80}})
    ready.db.edit(ready.pid, holdings=original)
    refused(ready.save(ready.plan))
    assert stored(ready) == (0, 0)


def test_old_captures_cannot_be_saved(ready):
    ready.clock.advance(minutes=15, seconds=1)
    refused(ready.save(ready.plan))
    assert stored(ready) == (0, 0)


def test_tampering_with_the_stored_row_is_noticed(saved):
    row = saved.db.table("comparison_confirmations")[0]
    row["record"] = row["record"].replace("1800", "1700")
    refused(saved.saved(saved.plan["result_id"]))


def test_the_receipt_holds_no_credentials(ready):
    record = ready.plan["receipt"]["record"].lower()
    assert "bearer" not in record and "eyj" not in record and "@" not in record


# ── reviewing ──────────────────────────────────────────────────────


def parts(change):
    return [
        change[k] or 0
        for k in (
            "price_effect_usd",
            "holdings_effect_usd",
            "cash_and_loan_effect_usd",
            "unexplained_usd",
        )
    ]


def test_review_after_a_price_move(saved):
    next_day(saved, AAA=110.0)
    r = data(saved.review(saved.plan["result_id"]))
    assert r["status"] == "comparable" and r["saved"] == saved.saved_plan
    assert r["now_price_as_of"] == "2026-12-09"
    assert r["now"]["net_equity"] == pytest.approx(26000)  # 100 AAA x $10 more
    assert r["now"]["scenario_pnl_usd"] == pytest.approx(-2100)  # 21,000 x 10%
    assert r["now"]["limit_remaining_usd"] == pytest.approx(-300)  # 1,800 - 2,100
    change = r["net_equity_change"]
    assert change["price_effect_usd"] == pytest.approx(1000)
    assert change["holdings_effect_usd"] == pytest.approx(0)
    assert change["cash_and_loan_effect_usd"] == pytest.approx(0)
    assert sum(parts(change)) == pytest.approx(1000)  # 26,000 - 25,000
    assert r["execution_evidence"] == "none"


def test_a_large_dividend_is_not_a_share_split(saved):
    """AAA pays $20 and opens $20 lower. Yahoo's adjusted close rewrites the day
    of the plan from $100 to $80, which looks like a 5-for-4 split."""
    next_day(saved, AAA=80.0)
    saved.market.dividend("AAA", "2026-12-09", 20.0)
    r = data(saved.review(saved.plan["result_id"]))
    assert not [note for note in r["stale_assumptions"] if "split" in note]
    assert r["net_equity_change"]["price_effect_usd"] == pytest.approx(-2000)  # 100 x -$20
    assert r["net_equity_change"]["holdings_effect_usd"] == 0  # nothing was traded


def test_review_after_trades_and_prices_still_adds_up(saved):
    next_day(saved, AAA=110.0)
    holdings = {"AAA": {"shares": 80}, "BBB": {"shares": 100}, "CCC": {"shares": 100}}
    saved.db.edit(saved.pid, holdings=holdings, cash_balance=7000)
    r = data(saved.review(saved.plan["result_id"]))
    # 80 x 110 + 6,000 + 4,000 + 7,000 = 25,800; 800 more than the 25,000 saved
    assert r["now"]["net_equity"] == pytest.approx(25800)
    change = r["net_equity_change"]
    assert change["cash_and_loan_effect_usd"] == pytest.approx(2000)
    assert sum(parts(change)) == pytest.approx(800)
    # Holdings that match the plan do not prove the plan was carried out.
    assert r["execution_evidence"] == "none"


def test_review_after_a_deposit_is_not_a_price_gain(saved):
    next_day(saved)
    saved.db.edit(saved.pid, cash_balance=6000)
    change = data(saved.review(saved.plan["result_id"]))["net_equity_change"]
    assert change["price_effect_usd"] == pytest.approx(0)
    assert change["cash_and_loan_effect_usd"] == pytest.approx(1000)


def test_review_when_part_of_the_account_is_unknown(saved):
    next_day(saved)
    holdings = {**{t: {"shares": 100} for t in STOCKS}, "ZZZ": {"shares": 50}}
    saved.db.edit(saved.pid, holdings=holdings)
    r = data(saved.review(saved.plan["result_id"]))
    assert r["status"] == "account_incomplete" and r["status_detail"]
    assert r["now"] is None and r["net_equity_change"] is None
    assert r["material_change"] is None
    assert r["saved"] == saved.saved_plan


def test_review_after_the_method_changed_claims_no_difference(saved, monkeypatch):
    import sys

    for name, module in list(sys.modules.items()):
        if not name.startswith(("backend.app.services", "libs.mindmarket_core")) or module is None:
            continue
        for attr, value in list(vars(module).items()):
            if attr == "implementation_fingerprint":
                monkeypatch.setattr(module, attr, lambda: "another-build")
            elif (
                attr.isupper()
                and "VERSION" in attr
                and "SCHEMA" not in attr  # the shape of the record, not the method
                and isinstance(value, str)
            ):
                monkeypatch.setattr(module, attr, value + "-next")
    next_day(saved, AAA=110.0)
    r = data(saved.review(saved.plan["result_id"]))
    assert r["status"] == "version_changed" and r["status_detail"]
    assert r["net_equity_change"] is None and r["material_change"] is None
    assert r["saved"] == saved.saved_plan  # the old evidence is still readable


# ── ordinary records are not evidence ──────────────────────────────


@pytest.mark.parametrize(
    "claim",
    [
        {"analysis_mode": "live_market", "label": "high", "critical_coverage": 1.0},
        {"verified": True, "signature": "a" * 64, "methodology_version": "reduce-close-v1"},
        {"analysis_mode": "synthetic_demo"},
        {},
    ],
    ids=["live", "signed", "synthetic", "nothing"],
)
def test_a_plain_record_never_reviews_as_improved(book1, claim):
    before = {"annual_volatility": 0.40, "var_95_daily": 0.05, "overall_score": 300}
    body = {
        "portfolio_id": book1.pid,
        "title": "My plan",
        "source": "scenario",
        "baseline": {**before, **claim},
        "expected_impact": {"overall_score": 900},
        "data_confidence": claim,
    }
    created = book1.call("POST", "/risk/plans", json=body)
    if created.status_code == 422:
        return  # refusing the claim outright is fine too
    plan_id = data(created)["id"]
    better = {"annual_volatility": 0.10, "var_95_daily": 0.01, "overall_score": 900}
    out = data(book1.call("POST", f"/risk/plans/{plan_id}/review", json={"current": better}))
    assert out["verdict"] != "improved"
    assert not any(m["improved"] for m in out["metrics"])
    # It stays readable as a record.
    assert data(book1.call("GET", f"/risk/plans/{plan_id}"))["title"] == "My plan"


def test_a_plain_record_cannot_pose_as_a_saved_comparison(book1):
    body = {"portfolio_id": book1.pid, "title": "x", "source": "copilot"}
    plan_id = data(book1.call("POST", "/risk/plans", json=body))["id"]
    for response in (book1.saved(plan_id), book1.review(plan_id)):
        assert response.status_code in (404, 409), response.text
        assert answered(response)
