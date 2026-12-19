"""The stand-ins behave: the comparison that already ships saves through them."""

from __future__ import annotations

import pytest

from backend.tests.acceptance.conftest import data, refused

PATH = "/copilot/compare-change"


@pytest.fixture
def shipped(book1):
    body = {
        "expected_portfolio_id": book1.pid,
        "ticker": "AAA",
        "amount": 2000,
        "proceeds": "cash",
    }
    book1.result = data(book1.call("POST", PATH, json=body))
    return book1


def confirm(world):
    return world.call(
        "POST",
        f"{PATH}/{world.result['result_id']}/confirm",
        json={
            "expected_portfolio_id": world.pid,
            "receipt": world.result["replay_receipt"],
            "confirmed": True,
        },
    )


def test_compare_save_and_read_back(shipped):
    r = shipped.result
    assert r["price_as_of"] == "2026-12-08"
    assert r["baseline"]["net_equity"] == r["candidate"]["net_equity"] == pytest.approx(25000)
    assert r["candidate"]["cash"] == pytest.approx(7000)
    first = data(confirm(shipped))
    shipped.clock.advance(hours=2)
    assert data(confirm(shipped)) == first
    assert len(shipped.db.table("risk_plans")) == 1


def test_expiry_and_edits_are_noticed(shipped):
    shipped.db.edit(shipped.pid, cash_balance=1.0)
    refused(confirm(shipped), "comparison_stale")
    shipped.clock.advance(minutes=16)
    refused(confirm(shipped), "comparison_expired")
