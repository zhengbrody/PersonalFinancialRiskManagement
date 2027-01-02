"""Found by the independent review of 1 January 2027."""

from __future__ import annotations

import os
from pathlib import Path

from backend.app.core import deps_auth
from backend.tests.acceptance.conftest import LAST_CLOSE, PUT, STOCKS, data
from backend.tests.acceptance.edges import Clock, closes


def common_close(world) -> str:
    return data(world.overview(prices="close"))["valuation"]["common_close"]["session"]


def test_a_close_published_overnight_is_used_the_next_morning(book1):
    """The 13:00 UTC run of ``risk-limits.yml`` exists for this. The evening's
    download, without the new close, is kept for 24 hours under the same name."""
    book1.clock.set("2026-12-09T22:30:00Z")
    assert common_close(book1) == LAST_CLOSE  # not published yet
    for file in Path(".cache/market_data").iterdir():  # the disk has its own clock
        os.utime(file, (Clock.now().timestamp(),) * 2)
    book1.market.add_close("2026-12-09", **STOCKS, SPY=500.0)
    book1.clock.set("2026-12-10T13:00:00Z")
    assert common_close(book1) == "2026-12-09"


def test_liquidity_is_not_called_calm_from_the_part_that_was_measured(world, prices):
    """$20,000 of the $25,000 in stocks has no trading volume to go by."""
    prices.close("NEW", closes(LAST_CLOSE, 100.0, count=12, wave=5))
    world.book({"AAA": {"shares": 50}, "NEW": {"shares": 200}})
    report = data(world.call("POST", "/risk/report_from_active", json={}))
    measured = {row["ticker"]: row["days_to_liquidate"] for row in report["liquidity"]}
    assert measured["AAA"] is not None and measured["NEW"] is None
    liquidity = next(d for d in report["dimensions"] if d["key"] == "liquidity")
    assert liquidity["status"] not in ("calm", "normal"), liquidity["explanation"]


def test_an_option_that_was_counted_is_not_called_left_out(world, prices):
    """Without a market price its move is modelled and counted. The same report
    said that, and that it may be left out, and that it could not be sized."""
    world.book({"AAA": {"shares": 50}, "BBB": {"shares": 50}, "AAA270319P00090000": dict(PUT)})
    report = data(world.call("POST", "/risk/report_from_active", json={}))
    counted = any("Options folded into risk" in note for note in report["data_quality_notes"])
    option = next(h for h in report["approximations"]["holdings"] if "270319" in h["ticker"])
    sized = next(d for d in report["dimensions"] if d["key"] == "options")
    says_left_out = "leave out its risk" in option["explanation"]
    says_not_sized = "couldn't be sized" in sized["explanation"]
    assert (says_left_out, says_not_sized) == (not counted, not counted)


def test_a_sign_in_outage_is_not_answered_like_a_switched_off_feature(book1, monkeypatch):
    """The page hides the watched limit for the second. For the first it has to
    say that it does not know."""
    off = book1.call("PUT", f"/risk/limits/{book1.pid}", json=_AGREED)

    def down(*_):
        raise deps_auth._JWKSUnavailable

    monkeypatch.setattr(deps_auth, "_decode", down)
    outage = book1.call("GET", f"/risk/limits/{book1.pid}")
    assert off.status_code == outage.status_code == 503
    assert off.json()["error"]["code"] != outage.json()["error"]["code"]


_AGREED = {
    "confirmed": True,
    "version": 0,
    "shock_pct": -0.10,
    "max_loss_usd": 1800,
    "currency": "USD",
    "scope": "whole_account",
    "frequency": "each_close",
}


def daily_downloads(world) -> int:
    return world.market.downloads - world.market.minute_downloads


def test_a_late_close_is_asked_for_again_twice_an_hour_at_most(book1):
    """Also when nothing new comes back, and never for a download just made."""
    book1.clock.set("2026-12-09T22:30:00Z")
    common_close(book1)
    asked = daily_downloads(book1)
    common_close(book1)
    assert daily_downloads(book1) == asked  # the files are new
    for file in Path(".cache/market_data").iterdir():
        os.utime(file, (Clock.now().timestamp() - 3600,) * 2)
    common_close(book1)
    again = daily_downloads(book1)
    assert again == asked + 3  # one for each of the three stocks
    for file in Path(".cache/market_data").iterdir():  # as if nothing was sent
        os.utime(file, (Clock.now().timestamp() - 3600,) * 2)
    common_close(book1)
    assert daily_downloads(book1) == again
