"""The limit check without a database: the loss, the state, what counts as news,
and a pass over several accounts. Prices are ``LatestPrice`` rows, as in the job.
"""

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from itertools import product

import pytest

from backend.app.services import risk_monitor as rm
from backend.app.services import risk_monitor_job as job
from backend.app.services.market_data import LatestPrice
from backend.app.services.risk_monitor import (
    METHOD_VERSION,
    CloseValue,
    DueLimit,
    NewCheck,
    PreviousCheck,
)

UTC = timezone.utc
TUESDAY = date(2026, 12, 15)
EVENING = datetime(2026, 12, 15, 22, 30, tzinfo=UTC)  # 17:30 in New York
ACCOUNT = "11111111-1111-4111-8111-111111111111"
KNOWN = ("ok", "at_limit", "over")


def row(ticker, **closes):
    """Final closes: ``d14=100`` is $100 on 14 December 2026."""
    dated = tuple((f"2026-12-{d[1:]}", float(p)) for d, p in sorted(closes.items()))
    return LatestPrice(ticker, dated[-1][1], dated[-1][0], "yfinance", None, dated, "yfinance")


def prices(**rows):
    return {t.replace("_", "-"): row(t, **closes) for t, closes in rows.items()}


def held(**shares):
    saved = {t.replace("_", "-"): {"shares": s} for t, s in shares.items()}
    return rm.normalized(saved)


def previous(state="ok", number=1, rule=1, method=METHOD_VERSION, day=TUESDAY, account=ACCOUNT):
    return PreviousCheck(number, state, day, rule, account, method)


def due(
    holdings=None, *, limit="1800", shock="-0.1", rule=1, last=None, known=None, was_over=False
):
    return DueLimit(
        "22222222-2222-4222-8222-222222222222", rule, ACCOUNT, Decimal(shock), Decimal(limit),
        {"AAA": {"shares": 100}} if holdings is None else holdings, last, known, was_over,
    )  # fmt: skip


# ── the loss ───────────────────────────────────────────────────────


def test_the_whole_account_is_valued_on_one_close():
    """AAA 100 x $100, BBB 100 x $60, CCC 100 x $40: 10% of $20,000."""
    value = rm.value_at_common_close(
        held(AAA=100, BBB=100, CCC=100),
        prices(AAA={"d14": 99, "d15": 100}, BBB={"d14": 61, "d15": 60}, CCC={"d15": 40}),
        EVENING,
    )
    assert value.session == TUESDAY and value.reason is None
    assert rm.loss_usd(value.stocks, Decimal("-0.1")) == Decimal("2000.00")


def test_a_trade_never_stands_in_for_a_close():
    """BBB traded on the 15th but its close isn't there yet: the 14th for both."""
    traded = datetime(2026, 12, 15, 20, 59, tzinfo=UTC)
    closes = (("2026-12-14", 20.0),)
    bbb = LatestPrice("BBB", 90.0, "2026-12-15", "massive", traded, closes, "yfinance")
    known = {**prices(AAA={"d14": 50, "d15": 70}), "BBB": bbb}
    value = rm.value_at_common_close(held(AAA=10, BBB=10), known, EVENING)
    assert value.session == date(2026, 12, 14)
    assert value.stocks == {"AAA": Decimal(500), "BBB": Decimal(200)}


def test_when_one_close_is_late_everything_uses_the_day_before():
    value = rm.value_at_common_close(
        held(AAA=10, BBB=10), prices(AAA={"d14": 50, "d15": 70}, BBB={"d14": 20}), EVENING
    )
    assert value.session == date(2026, 12, 14)
    assert value.stocks == {"AAA": Decimal(500), "BBB": Decimal(200)}


def test_a_coins_unfinished_day_is_not_a_close():
    """Its bar for the 15th is final at midnight UTC, after the evening pass."""
    book = held(AAA=10, BTC_USD=1)
    known = prices(AAA={"d14": 50, "d15": 70}, BTC_USD={"d14": 900, "d15": 950})
    assert rm.value_at_common_close(book, known, EVENING).session == date(2026, 12, 14)
    morning = datetime(2026, 12, 16, 13, 0, tzinfo=UTC)
    assert rm.value_at_common_close(book, known, morning).session == TUESDAY


@pytest.mark.parametrize(
    "book,known,reason,names",
    [
        (None, {}, "unreadable_holdings", ()),
        (held(AAA=1, BBB=1), prices(AAA={"d15": 5}), "no_price", ("BBB",)),
        (held(AAA=None), prices(AAA={"d15": 5}), "invalid_quantity", ("AAA",)),
        (held(AAA=-3), prices(AAA={"d15": 5}), "invalid_quantity", ("AAA",)),
        (held(AAA=1, BBB=1), prices(AAA={"d15": 5}, BBB={"d02": 5}), "stale_price", ("BBB",)),
        # No day on which both closed.
        (held(AAA=1, BBB=1), prices(AAA={"d15": 5}, BBB={"d14": 5}), "mixed_prices", ("BBB",)),
        # The same day, but two sessions ago.
        (
            held(AAA=1, BBB=1),
            prices(AAA={"d11": 5, "d15": 5}, BBB={"d11": 5}),
            "stale_prices",
            ("BBB",),
        ),
        (held(AAA=1), prices(AAA={"d11": 5}), "stale_prices", ()),
        (held(AAA=10**13), prices(AAA={"d15": 5}), "invalid_quantity", ("AAA",)),
    ],
)
def test_what_cannot_be_valued_is_unknown_and_says_why(book, known, reason, names):
    value = rm.value_at_common_close(book, known, EVENING)
    assert (value.reason, value.blocked_by) == (reason, names)
    assert value.session is None and value.stocks is None
    text = rm.reason_text(reason, list(names))
    assert text and "{" not in text and "()" not in text and " ." not in text
    assert all(name in text for name in names)


@pytest.mark.parametrize(
    "book,known",
    [
        (held(AAA=100, BBB=100), prices(AAA={"d14": 99, "d15": 100}, BBB={"d15": 60})),
        (held(AAA=100, BBB=100), prices(AAA={"d14": 99, "d15": 100}, BBB={"d14": 60})),
        (held(AAA=100), prices(AAA={"d11": 99})),
        (held(AAA=100, BBB=100), prices(AAA={"d15": 100}, BBB={"d14": 60})),
        (held(AAA=100, BBB=100), prices(AAA={"d15": 100})),
        (held(AAA=100, BBB=100), {}),
        ({}, {}),
    ],
)
def test_it_answers_exactly_when_the_account_page_covers_the_whole_account(book, known):
    from backend.app.services import account_overview
    from backend.app.services.account_valuation import value_account

    page = account_overview._scenario(
        value_account(
            book, prices=known, option_values={}, cash=0, margin_loan=0, now=EVENING,
            valued_at="close",
        ),
        -0.1,
    )  # fmt: skip
    mine = rm.value_at_common_close(book, known, EVENING)
    assert (mine.session is not None) == (page is not None and page.coverage == "whole")
    if mine.session:
        assert rm.loss_usd(mine.stocks, Decimal("-0.1")) == Decimal(str(abs(page.pnl_usd)))


def option(side="long", contracts=1):
    return {
        "shares": contracts, "asset_type": "option", "option_type": "call", "option_side": side,
        "underlying": "AAA", "strike": 100, "expiry": "2027-06-18",
    }  # fmt: skip


@pytest.mark.parametrize("side", ["long", "short"])
def test_an_account_with_options_is_unknown_and_asks_for_no_price(side):
    book = rm.normalized({"AAA": {"shares": 10}, "AAA270618C00100000": option(side)})
    value = rm.value_at_common_close(book, prices(AAA={"d15": 5}), EVENING)
    assert value.reason == "options_not_repriced"
    assert rm.price_tickers(book) == set()
    closed = rm.normalized({"AAA": {"shares": 10}, "AAA270618C00100000": option(contracts=0)})
    assert rm.value_at_common_close(closed, prices(AAA={"d15": 5}), EVENING).session == TUESDAY


def test_an_account_of_cash_loses_nothing_and_needs_no_price():
    for book in ({}, {"AAA": {"shares": 0}}):
        value = rm.value_at_common_close(rm.normalized(book), {}, EVENING)
        assert (value.session, value.stocks) == (TUESDAY, {})
        check = rm.check_limit(due(book), value, EVENING)
        assert (check.state, check.loss) == ("ok", Decimal("0.00"))


# ── the state ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "price,state",
    # $1,799.99, $1,799.996, $1,800, $1,800.004 and $1,800.01 against $1,800.
    [
        (179.999, "ok"),
        (179.9996, "at_limit"),
        (180, "at_limit"),
        (180.0004, "at_limit"),
        (180.001, "over"),
    ],
)
def test_the_limit_is_compared_to_the_cent(price, state):
    value = CloseValue(TUESDAY, {"AAA": Decimal(str(price)) * 100})
    check = rm.check_limit(due(), value, EVENING)
    assert check.state == state
    assert check.loss == check.loss.quantize(Decimal("0.01"))


# state now, last known state -> what it is called and whether it is told, for
# the same limit and method. The other dimensions follow below.
SAME_RULE = {
    ("ok", "ok"): ("no_change", False),
    ("ok", "at_limit"): ("back_under", True),
    ("ok", "over"): ("back_under", True),
    ("at_limit", "ok"): ("reached_limit", True),
    ("at_limit", "at_limit"): ("no_change", False),
    ("at_limit", "over"): ("reached_limit", True),
    ("over", "ok"): ("went_over", True),
    ("over", "at_limit"): ("went_over", True),
    ("over", "over"): ("still_over", False),
}


def every_case():
    """Each state now, after each possible history."""
    for state in (*KNOWN, "unknown"):
        for before, edited, method, gap, was_over in product(
            (None, *KNOWN), (False, True), (False, True), (False, True), (False, True)
        ):
            known = previous(before, 1, 1, "old" if method else METHOD_VERSION) if before else None
            last = previous("unknown", 2) if gap else known
            yield state, before, edited, method, gap, was_over, rm.describe_change(
                state, last, known, rule_version=2 if edited else 1, was_over=was_over
            )


def test_every_history_has_exactly_one_reading():
    cases = list(every_case())
    assert len(cases) == 256
    for state, before, edited, method, gap, was_over, (change, notice) in cases:
        case = (state, before, edited, method, gap, was_over, change, notice)
        if state == "unknown":
            # Said when data goes missing, not again while it stays missing.
            assert (change, notice) == ("not_enough_data", not gap), case
        elif before is None:
            assert (change, notice) == ("first_check", state != "ok"), case
        elif edited:
            worse = KNOWN.index(state) > KNOWN.index(before)
            assert (change, notice) == ("limit_edited", worse), case
        elif method:
            assert (change, notice) == ("method_changed", state != before), case
        else:
            expected, told = SAME_RULE[state, before]
            if expected == "went_over" and was_over:
                expected = "over_again"
            assert (change, notice) == (expected, told), case


def test_missing_data_changes_nothing_about_the_next_result():
    """Over, no data, over: the same as over, over. Never a recovery."""
    readings = {}
    for state, before, edited, method, gap, was_over, reading in every_case():
        if state != "unknown":
            readings.setdefault((state, before, edited, method, was_over), set()).add(reading)
    assert all(len(r) == 1 for r in readings.values())


# ── one check ──────────────────────────────────────────────────────

AT_100 = CloseValue(TUESDAY, {"AAA": Decimal(20000)})  # loses $2,000
MISSING = CloseValue(reason="no_price", blocked_by=("AAA",))


def test_the_same_close_is_checked_once():
    known = previous("over")
    assert rm.check_limit(due(last=known, known=known), AT_100, EVENING) is None
    older = previous("over", day=date(2026, 12, 14))
    assert rm.check_limit(due(last=older, known=older), AT_100, EVENING).change == "still_over"


@pytest.mark.parametrize(
    "other", [{"rule": 7}, {"method": "old"}, {"account": "33333333-3333-4333-8333-333333333333"}]
)
def test_the_same_close_is_checked_again_for_another_limit_account_or_method(other):
    known = previous("over", **other)
    assert rm.check_limit(due(last=known, known=known), AT_100, EVENING).state == "over"


def test_an_older_close_never_follows_a_newer_one():
    known = previous("over", day=date(2026, 12, 16))
    assert rm.check_limit(due(last=known, known=known), AT_100, EVENING) is None


def test_missing_data_is_recorded_once_per_close_without_an_amount():
    check = rm.check_limit(due(), MISSING, EVENING)
    assert check == NewCheck(
        TUESDAY, "unknown", "not_enough_data", True, reason="no_price", blocked_by=("AAA",)
    )
    told = previous("unknown")
    assert rm.check_limit(due(last=told), MISSING, EVENING) is None
    next_day = rm.check_limit(due(last=told), MISSING, EVENING + timedelta(days=1))
    assert (next_day.state, next_day.is_notice) == ("unknown", False)


def test_after_a_gap_the_next_result_is_compared_with_the_last_known_one():
    gap = previous("unknown", 2, day=date(2026, 12, 14))
    before = {state: previous(state, 1, day=date(2026, 12, 11)) for state in KNOWN}
    still = rm.check_limit(due(last=gap, known=before["over"]), AT_100, EVENING)
    assert (still.change, still.is_notice) == ("still_over", False)
    fallen = CloseValue(TUESDAY, {"AAA": Decimal(1000)})
    back = rm.check_limit(due(last=gap, known=before["over"]), fallen, EVENING)
    assert (back.change, back.is_notice) == ("back_under", True)


# ── whether anyone is watching ─────────────────────────────────────

FRIDAY, MONDAY, THURSDAY = date(2026, 12, 18), date(2026, 12, 21), date(2026, 12, 24)


def watching(now, job_session, last=None, updated="2026-12-01T12:00", **over):
    values = {"enabled": True, "status": "active", **over}
    return rm.not_watching(
        **values,
        updated_at=datetime.fromisoformat(updated + "+00:00") if updated else None,
        last_session=last,
        job_session=job_session,
        now=datetime.fromisoformat(now + "+00:00"),
    )


def test_why_a_limit_is_not_watched():
    now = "2026-12-19T12:00"
    assert watching(now, FRIDAY, FRIDAY, enabled=False) == "off"
    assert watching(now, FRIDAY, FRIDAY, status=None, updated=None) == "no_limit"
    assert watching(now, FRIDAY, FRIDAY, status="paused") == "paused"
    assert watching(now, None) == "job_not_reporting"
    assert watching(now, FRIDAY, FRIDAY) is None
    assert set(rm.NOT_WATCHING_TEXT) == {
        "off", "no_limit", "paused", "job_not_reporting", "not_checked_recently"
    }  # fmt: skip


def test_weekends_and_holidays_are_not_a_job_that_stopped():
    assert watching("2026-12-20T20:00", FRIDAY, FRIDAY) is None  # Sunday
    assert watching("2026-12-21T20:30", FRIDAY, FRIDAY) is None  # Monday, before the close
    assert watching("2026-12-27T20:00", THURSDAY, THURSDAY) is None  # after Christmas
    # Monday's close: still fine that evening, late by Tuesday evening.
    assert watching("2026-12-22T02:00", FRIDAY, FRIDAY) is None
    assert watching("2026-12-22T23:00", FRIDAY, FRIDAY) == "job_not_reporting"
    assert watching("2026-12-22T23:00", MONDAY, MONDAY) is None


def test_a_running_job_that_skips_this_limit_is_not_watching_it():
    now = "2026-12-22T23:00"
    assert watching(now, MONDAY, FRIDAY) is None  # one close behind: a late price
    assert watching(now, MONDAY, date(2026, 12, 17)) == "not_checked_recently"
    assert watching(now, MONDAY, None) == "not_checked_recently"
    # Agreed to after Monday's close: nothing is overdue yet.
    assert watching(now, MONDAY, None, updated="2026-12-22T15:00") is None


def test_the_job_asks_for_closes_only(monkeypatch):
    from backend.app.services import market_data

    asked = []

    def latest(tickers, **options):
        asked.append((list(tickers), options["intraday"]))
        return [row(t, d15=5) for t in tickers]

    monkeypatch.setattr(market_data, "get_latest_prices", latest)
    assert set(job.fetch_closes(["BBB", "AAA"])) == {"AAA", "BBB"}
    assert asked == [(["AAA", "BBB"], False)]


# ── a pass over several accounts ───────────────────────────────────


class Memory:
    """The job's database in memory: what it was asked, what it was given."""

    def __init__(self, *limits, fail_on=()):
        self.queue, self.fail_on = list(limits), fail_on
        self.published, self.reported = [], []

    def claim(self, session, batch):
        taken, self.queue = self.queue[:batch], self.queue[batch:]
        return taken

    def publish(self, one, check):
        if one in self.fail_on:
            raise RuntimeError("synthetic outage")
        self.published.append((one, check))
        return "published"

    def report(self, session):
        self.reported.append(session)


def source(known):
    def fetch(tickers):
        fetch.asked.append(list(tickers))
        return {t: known[t] for t in tickers if t in known}

    fetch.asked = []
    return fetch


def test_each_price_is_asked_for_once_per_batch():
    books = [{"AAA": {"shares": 1}, "BBB": {"shares": 1}}, {"bbb": {"shares": 2}}] * 4
    fetch = source(prices(AAA={"d15": 5}, BBB={"d15": 5}))
    memory = Memory(*[due(b) for b in books])
    counts = job.run_once(memory, fetch, EVENING)
    assert fetch.asked == [["AAA", "BBB"]]
    assert counts == {"claimed": 8, "published": 8, "reported": 1}


def test_prices_are_asked_for_in_slices_and_never_twice_in_a_pass(monkeypatch):
    monkeypatch.setattr(job, "TICKERS_AT_ONCE", 2)
    monkeypatch.setattr(job, "BATCH", 2)
    fetch = source({t: row(t, d15=5) for t in ("AAA", "BBB", "CCC", "DDD")})
    big = {t: {"shares": 1} for t in ("AAA", "BBB", "CCC")}
    memory = Memory(due(big), due({"AAA": {"shares": 1}}), due({"CCC": {"shares": 1}, **big}))
    memory.queue.append(due({"DDD": {"shares": 1}, "BBB": {"shares": 1}}))
    counts = job.run_once(memory, fetch, EVENING)
    assert fetch.asked == [["AAA", "BBB"], ["CCC"], ["DDD"]]
    assert counts["published"] == 4


def test_one_broken_account_does_not_stop_the_others(caplog):
    bad = due({"AAA": {"shares": 1}, "ZZZ": {"shares": 1}})
    memory = Memory(bad, due({"AAA": {"shares": 1}}), fail_on=[bad])
    counts = job.run_once(memory, source(prices(AAA={"d15": 5})), EVENING)
    assert (counts["failed"], counts["published"], len(memory.published)) == (1, 1, 1)
    assert "RuntimeError" in caplog.text and "synthetic" not in caplog.text
    assert "ZZZ" not in caplog.text and bad.limit_id not in caplog.text


def test_a_price_outage_is_nobodys_missing_price():
    memory = Memory(due(), due({"BBB": {"shares": 1}}))
    counts = job.run_once(memory, source({}), EVENING)
    assert memory.published == [] and memory.reported == []
    assert counts == {"claimed": 2, "no_prices": 2}
    # An account of cash needs no price, so its check still counts; the job does
    # not claim to have run for the others.
    memory = Memory(due(), due({}))
    job.run_once(memory, source({}), EVENING)
    assert len(memory.published) == 1 and memory.reported == []


def test_an_unknown_symbol_is_not_an_outage():
    """The only watched account holds one symbol nobody has a price for."""
    memory = Memory(due({"ZZZ": {"shares": 1}}))
    fetch = source({job.ALWAYS_PRICED: row(job.ALWAYS_PRICED, d15=600)})
    counts = job.run_once(memory, fetch, EVENING)
    ((_, check),) = memory.published
    assert (check.state, check.reason, check.blocked_by) == ("unknown", "no_price", ("ZZZ",))
    assert memory.reported == [TUESDAY] and "no_prices" not in counts


def test_an_outage_half_way_keeps_what_was_already_known(monkeypatch):
    monkeypatch.setattr(job, "BATCH", 1)
    known = prices(AAA={"d15": 5})
    memory = Memory(due(), due({"BBB": {"shares": 1}}), due())
    counts = job.run_once(memory, source(known), EVENING)
    assert (counts["published"], counts["no_prices"]) == (2, 1)
    assert memory.reported == [TUESDAY]


def test_nothing_to_do_is_still_a_report():
    memory = Memory()
    assert job.run_once(memory, source({}), EVENING) == {"reported": 1}
    assert memory.reported == [TUESDAY]


def test_a_pass_gives_up_in_time(monkeypatch):
    """Each request takes half the time there is. The account whose prices were
    never asked for waits for the next pass: nothing is said about it."""
    clock = [0.0]
    monkeypatch.setattr(job.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(job, "TICKERS_AT_ONCE", 1)
    monkeypatch.setattr(job, "BATCH", 3)
    known = source(prices(AAA={"d15": 5}, BBB={"d15": 5}, CCC={"d15": 5}))

    def slow(tickers):
        clock[0] += job.PASS_SECONDS / 2
        return known(tickers)

    memory = Memory(*[due({t: {"shares": 1}}) for t in ("AAA", "BBB", "CCC", "AAA")])
    counts = job.run_once(memory, slow, EVENING)
    assert known.asked == [["AAA"], ["BBB"]]
    assert (counts["published"], counts["out_of_time"], len(memory.queue)) == (2, 1, 1)


# ── the command ────────────────────────────────────────────────────


@pytest.fixture
def switched_on(monkeypatch, jwt_secret):
    from backend.app.core.config import reset_settings_cache

    monkeypatch.setenv("MINDMARKET_RISK_MONITOR_ENABLED", "true")
    reset_settings_cache()
    yield
    reset_settings_cache()


def run_command(monkeypatch, capsys, memory, known, now=EVENING):
    real = job.run_once

    def chatty(db):
        print("price layer: AAA downloaded")  # as the shared price code does
        return real(db, source(known), now)

    monkeypatch.setattr(job, "MonitorDatabase", lambda: memory)
    monkeypatch.setattr(job, "run_once", chatty)
    code = job.main(["--once"])
    return code, json.loads(capsys.readouterr().out)


def test_the_command_prints_counts_and_says_how_it_went(monkeypatch, capsys, switched_on):
    good = prices(AAA={"d15": 200})
    code, out = run_command(monkeypatch, capsys, Memory(due()), good)
    assert code == 0
    assert out == {
        "status": "done", "claimed": 1, "published": 1, "notices": 1, "reported": 1,
    }  # fmt: skip


def test_the_command_fails_when_a_check_or_the_prices_did(monkeypatch, capsys, switched_on):
    bad = due()
    code, out = run_command(
        monkeypatch, capsys, Memory(bad, fail_on=[bad]), prices(AAA={"d15": 200})
    )
    assert (code, out["status"]) == (1, "incomplete")


def test_the_command_fails_without_prices_or_a_database(monkeypatch, capsys, switched_on):
    code, out = run_command(monkeypatch, capsys, Memory(due()), {})
    assert (code, out["status"]) == (1, "incomplete")

    def unreachable():
        raise ConnectionError("https://project.example refused")

    monkeypatch.setattr(job, "MonitorDatabase", unreachable)
    assert job.main(["--once"]) == 1
    printed = capsys.readouterr().out
    assert json.loads(printed) == {"status": "failed", "error": "ConnectionError"}


def test_switched_off_or_without_a_secret_nothing_is_opened(monkeypatch, capsys):
    from backend.app.core.config import reset_settings_cache

    monkeypatch.setattr("libs.auth.client.get_supabase", lambda **_: pytest.fail("opened"))
    monkeypatch.delenv("SUPABASE_JWT_SECRET", raising=False)
    for enabled, status in (("false", "off"), ("true", "not_configured")):
        monkeypatch.setenv("MINDMARKET_RISK_MONITOR_ENABLED", enabled)
        reset_settings_cache()
        assert job.main(["--once"]) == 2
        assert json.loads(capsys.readouterr().out) == {"status": status}
    reset_settings_cache()


def test_the_local_mode_repeats_until_it_is_stopped(monkeypatch, capsys, switched_on):
    waited = []

    def sleep(seconds):
        waited.append(seconds)
        if len(waited) == 3:
            raise KeyboardInterrupt

    monkeypatch.setattr(job, "MonitorDatabase", Memory)
    monkeypatch.setattr(job.time, "sleep", sleep)
    assert job.main(["--every", "30"]) == 0
    printed = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert printed == [{"status": "done", "reported": 1}] * 3 and waited == [30] * 3
    for wrong in (["--every", "1"], [], ["--once", "--every", "30"]):
        with pytest.raises(SystemExit):
            job.main(wrong)
