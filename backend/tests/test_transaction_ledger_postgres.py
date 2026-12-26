"""Migrations 0021 and 0023 against a REAL PostgreSQL: ownership, append-only, idempotent
import, atomicity, bounds, and cascade. Opt-in via MINDMARKET_TEST_PG_SOCKET
(a disposable local cluster; never a remote or existing database)."""

import json
import os

import pytest

from backend.tests import test_comparison_save_postgres as shared

pytestmark = pytest.mark.skipif(
    not os.environ.get("MINDMARKET_TEST_PG_SOCKET"), reason="Disposable PostgreSQL not requested"
)

USER, OTHER = shared.USER, shared.OTHER
BOOK = "55555555-5555-4555-8555-555555555555"
SECOND_BOOK = "66666666-6666-4666-8666-666666666666"
OTHER_BOOK = "77777777-7777-4777-8777-777777777777"

BUY = {
    "occurred_on": "2025-03-03",
    "kind": "buy",
    "ticker": "AAPL",
    "quantity": 2,
    "price": 100,
    "amount": -200,
}
DIVIDEND = {"occurred_on": "2025-06-10", "kind": "dividend", "ticker": "AAPL", "amount": 1.25}
DEPOSIT = {"occurred_on": "2025-01-02", "kind": "deposit", "amount": 1000}
LONG_CALL = {
    "occurred_on": "2025-04-01",
    "kind": "option_buy_to_open",
    "ticker": "AAPL",
    "quantity": 1,
    "price": 3.1,
    "amount": -310,
    "option_type": "call",
    "strike": 150,
    "expiry": "2026-01-16",
}


def _migrations(run, root):
    run((root / "0001_init.sql").read_text())
    # Supabase grants table privileges to these roles by default; 0021 must
    # hold with that in place (its own revokes/grants narrow it).
    run("grant select, insert, update, delete on all tables in schema public to authenticated;")
    run('create schema extensions; alter extension "uuid-ossp" set schema extensions;')
    migration = (root / "0021_transaction_ledger.sql").read_text()
    run(migration)
    run(migration)  # safe to apply twice
    run((root / "0023_ledger_bonus_and_undone_transfers.sql").read_text())


@pytest.fixture(scope="module")
def database():
    with shared.open_database(_migrations) as handle:
        yield handle


@pytest.fixture
def run(database):
    run, _, _ = database
    run("delete from public.portfolios;")  # cascades to batches and events
    run(f"""insert into public.portfolios(id, user_id, name, holdings, is_default) values
        ('{BOOK}', '{USER}', 'Mine', '{{}}', true),
        ('{SECOND_BOOK}', '{USER}', 'Mine too', '{{}}', false),
        ('{OTHER_BOOK}', '{OTHER}', 'Theirs', '{{}}', true);""")
    return run


def imported(run, events, user=USER, book=BOOK, check=True):
    sql = (
        "select batch_id, rows_received, rows_stored, rows_duplicate from "
        f"import_portfolio_transactions('{book}', 'robinhood_activity', "
        f"{shared.literal(json.dumps(events))}::jsonb);"
    )
    return run(sql, user, check=check)


def counts(run, user=USER):
    out = run(
        "select (select count(*) from portfolio_transactions), "
        "(select count(*) from transaction_import_batches);",
        user,
    ).stdout.strip()
    return tuple(int(x) for x in out.split("|"))


def test_import_stores_events_once_and_reimport_is_a_noop(run):
    first = imported(run, [BUY, DIVIDEND, DEPOSIT, LONG_CALL]).stdout.strip().split("|")
    assert first[1:] == ["4", "4", "0"] and first[0]
    assert counts(run) == (4, 1)

    again = imported(run, [BUY, DIVIDEND, DEPOSIT, LONG_CALL]).stdout.strip().split("|")
    # Nothing new: no rows, and no empty batch either.
    assert again == ["", "4", "0", "4"]
    assert counts(run) == (4, 1)

    # A longer file that overlaps stores only what is new.
    later = {"occurred_on": "2025-07-01", "kind": "sell", "ticker": "AAPL",
             "quantity": 1, "price": 120, "amount": 120}  # fmt: skip
    overlap = imported(run, [BUY, DIVIDEND, later]).stdout.strip().split("|")
    assert overlap[1:] == ["3", "1", "2"]
    assert counts(run) == (5, 2)
    span = run(
        "select date_from, date_to from transaction_import_batches order by created_at desc limit 1;",
        USER,
    ).stdout.strip()
    assert span == "2025-07-01|2025-07-01"  # the batch records what IT stored


def test_two_identical_events_on_one_day_are_both_kept_and_stay_idempotent(run):
    assert imported(run, [BUY, BUY]).stdout.strip().split("|")[1:] == ["2", "2", "0"]
    assert imported(run, [BUY, BUY]).stdout.strip().split("|")[1:] == ["2", "0", "2"]
    # A third identical buy in a later export is one new event, not zero or three.
    assert imported(run, [BUY, BUY, BUY]).stdout.strip().split("|")[1:] == ["3", "1", "2"]
    assert counts(run) == (3, 2)


def test_keys_are_derived_in_the_database_not_taken_from_the_caller(run):
    forged = dict(BUY, event_key="f" * 64, user_id=OTHER, portfolio_id=OTHER_BOOK)
    imported(run, [forged])
    row = run(
        "select user_id::text, portfolio_id::text, event_key from portfolio_transactions;", USER
    ).stdout.strip()
    user_id, portfolio_id, key = row.split("|")
    assert (user_id, portfolio_id) == (USER, BOOK)
    assert key != "f" * 64 and len(key) == 64


def test_another_users_portfolio_cannot_be_written_or_read(run):
    imported(run, [BUY])
    denied = imported(run, [DIVIDEND], user=OTHER, book=BOOK, check=False)
    assert denied.returncode != 0 and "ledger_portfolio_not_found" in denied.stderr
    assert counts(run, OTHER) == (0, 0)  # and they see none of the owner's rows
    assert counts(run) == (1, 1)

    summary = run(f"select count(*) from portfolio_transaction_summary('{BOOK}');", OTHER)
    assert summary.stdout.strip() == "0"


def test_rows_can_only_be_written_through_the_import_function(run):
    """A signed-in user talking to the database API directly holds no insert
    privilege, so the size caps, the derived key and batch integrity cannot be
    bypassed — not even for their own portfolio."""
    imported(run, [BUY])
    batch = run("select id from transaction_import_batches;", USER).stdout.strip()
    own_event = (
        "insert into portfolio_transactions(user_id, portfolio_id, batch_id, occurred_on, kind, "
        f"amount, event_key) values ('{USER}', '{BOOK}', '{batch}', '2025-01-01', 'deposit', 5, "
        f"'{'a' * 64}');"
    )
    own_batch = (
        "insert into transaction_import_batches(user_id, portfolio_id, source, date_from, "
        f"date_to, rows_received, rows_stored) values ('{USER}', '{BOOK}', 'robinhood_activity', "
        "'2025-01-01', '2025-01-02', 1, 1);"
    )
    for statement in (own_event, own_batch):
        for who in (USER, OTHER):
            denied = run(statement, who, check=False)
            assert denied.returncode != 0 and "permission denied" in denied.stderr
    # The internal parse/key helper is not callable either.
    helper = run("select * from ledger_keyed_events('[]'::jsonb);", USER, check=False)
    assert helper.returncode != 0 and "permission denied" in helper.stderr
    assert counts(run) == (1, 1)


def test_anonymous_role_has_no_access(run):
    imported(run, [BUY])
    for statement in (
        "select count(*) from portfolio_transactions;",
        "select count(*) from transaction_import_batches;",
        f"select * from import_portfolio_transactions('{BOOK}', 'robinhood_activity', '[]'::jsonb);",
        f"select * from portfolio_transaction_summary('{BOOK}');",
        "select * from ledger_keyed_events('[]'::jsonb);",
    ):
        denied = run("set role anon; " + statement, check=False)
        assert denied.returncode != 0 and "permission denied" in denied.stderr, statement


def test_history_is_append_only_and_removed_only_by_batch(run):
    imported(run, [BUY, DIVIDEND])
    for statement in (
        "update portfolio_transactions set amount = 0;",
        "update transaction_import_batches set rows_stored = 1;",
        "delete from portfolio_transactions;",
    ):
        denied = run(statement, USER, check=False)
        assert denied.returncode != 0 and "permission denied" in denied.stderr, statement
    assert counts(run) == (2, 1)

    # Someone else's delete matches nothing; the owner's removes batch + events.
    run("delete from transaction_import_batches;", OTHER)
    assert counts(run) == (2, 1)
    run("delete from transaction_import_batches;", USER)
    assert counts(run) == (0, 0)


def test_deleting_the_portfolio_or_the_user_removes_the_history(run):
    imported(run, [BUY])
    imported(run, [DEPOSIT], book=SECOND_BOOK)
    run(f"delete from public.portfolios where id = '{BOOK}';")
    assert counts(run) == (1, 1)
    run(f"delete from auth.users where id = '{USER}';")
    try:
        assert run("select count(*) from portfolio_transactions;").stdout.strip() == "0"
        assert run("select count(*) from transaction_import_batches;").stdout.strip() == "0"
    finally:
        run(f"insert into auth.users values ('{USER}');")


@pytest.mark.parametrize(
    "bad",
    [
        dict(BUY, kind="short_sale"),  # unknown kind
        dict(BUY, quantity=0),  # a trade needs a size
        dict(BUY, quantity=-2),
        dict(BUY, ticker="aapl"),  # tickers are upper-case symbols
        dict(BUY, ticker="=CMD()"),
        dict(DEPOSIT, amount=0),  # a transfer moves money
        dict(DEPOSIT, kind="withdrawal", amount=0),
        dict(DEPOSIT, amount=None),
        dict(DEPOSIT, kind="bonus", amount=None),
        dict(DEPOSIT, kind="bonus", ticker="AAPL"),
        dict(BUY, kind="unapplied_change"),  # its size is what is not known
        dict(DIVIDEND, amount=None),
        dict(BUY, option_type="call"),  # a stock trade names no contract
        dict(LONG_CALL, strike=None),  # an option event names all of it
        dict(LONG_CALL, expiry=None),
        dict(LONG_CALL, ticker=None),
        dict(BUY, occurred_on="2999-01-01"),  # not in the future
        dict(BUY, occurred_on="1900-01-01"),
        dict(BUY, occurred_on=None),
        # Only yyyy-mm-dd is a date: no locale forms, no special words.
        dict(BUY, occurred_on="01/02/2025"),
        dict(BUY, occurred_on="today"),
        dict(BUY, occurred_on="epoch"),
        dict(BUY, occurred_on="2025-02-31"),
        dict(BUY, expiry="not-a-date"),  # a malformed field is refused, never ignored
        dict(LONG_CALL, expiry="infinity"),
        dict(LONG_CALL, expiry="1/16/2026"),
        dict(LONG_CALL, expiry="2999-01-16"),
        dict(LONG_CALL, quantity=-1),  # only a split may be negative
        {"occurred_on": "2025-03-04", "kind": "share_grant", "ticker": "AAPL", "quantity": -5},
        {
            "occurred_on": "2025-03-04",
            "kind": "option_expired",
            "ticker": "AAPL",
            "quantity": -3,
            "option_type": "call",
            "strike": 150,
            "expiry": "2026-01-16",
        },
        dict(DEPOSIT, ticker="AAPL"),  # a pure cash event carries nothing else
        dict(DEPOSIT, quantity=9),
        dict(DEPOSIT, price=5),
        dict(DIVIDEND, quantity=1),
    ],
)
def test_a_malformed_event_rejects_the_whole_import(run, bad):
    out = imported(run, [DIVIDEND, bad], check=False)
    assert out.returncode != 0
    # Atomic: the valid event in the same call was not stored either.
    assert counts(run) == (0, 0)


def test_an_undone_transfer_is_taken_off_its_own_kind_and_a_bonus_is_its_own(run):
    bounced = dict(DEPOSIT, occurred_on="2025-01-05", amount=-1000)
    cancelled = dict(DEPOSIT, occurred_on="2025-01-06", kind="withdrawal", amount=40)
    bonus = dict(DEPOSIT, occurred_on="2025-01-07", kind="bonus", amount=7.25)
    assert imported(run, [DEPOSIT, bounced, cancelled, bonus]).stdout.strip().split("|")[2] == "4"
    rows = run(f"select kind, amount from portfolio_transaction_summary('{BOOK}');", USER)
    assert rows.stdout.splitlines() == ["bonus|7.25", "deposit|0.00", "withdrawal|40.00"]


def test_a_change_that_was_not_applied_is_stored_with_what_the_file_did_state(run):
    bare = {"occurred_on": "2025-02-03", "kind": "unapplied_change"}
    named = dict(bare, ticker="HALF", amount=5)
    assert imported(run, [bare, named]).stdout.strip().split("|")[2] == "2"
    assert counts(run) == (2, 1)


def test_a_trade_whose_cash_the_file_did_not_state_is_stored_without_one(run):
    stated = dict(BUY)
    unstated = {k: v for k, v in BUY.items() if k != "amount"}
    imported(run, [stated, unstated])
    amounts = run("select amount from portfolio_transactions order by amount nulls last;", USER)
    assert amounts.stdout.splitlines() == ["-200.00", ""]  # NULL, not an estimate


def test_an_event_dated_after_tomorrow_is_refused(run):
    from datetime import date, timedelta

    ok = dict(BUY, occurred_on=str(date.today()))
    late = dict(BUY, occurred_on=str(date.today() + timedelta(days=30)))
    assert imported(run, [ok]).stdout.strip().split("|")[2] == "1"
    out = imported(run, [late], check=False)
    assert out.returncode != 0 and "ledger_invalid_events" in out.stderr


@pytest.mark.parametrize("payload", ["[]", "{}", "null", '"x"'])
def test_the_events_argument_must_be_a_non_empty_array(run, payload):
    out = run(
        f"select * from import_portfolio_transactions('{BOOK}', 'robinhood_activity', "
        f"{shared.literal(payload)}::jsonb);",
        USER,
        check=False,
    )
    assert out.returncode != 0 and "ledger_invalid_events" in out.stderr


def test_per_call_and_per_portfolio_bounds(run):
    def deposits(n, start):
        return [
            {"occurred_on": "2024-01-01", "kind": "deposit", "amount": start + i + 1}
            for i in range(n)
        ]

    too_many = imported(run, deposits(10001, 0), check=False)
    assert too_many.returncode != 0 and "ledger_invalid_events" in too_many.stderr

    for chunk in range(5):  # exactly at the cap
        imported(run, deposits(10000, chunk * 10000))
    assert counts(run) == (50000, 5)
    over = imported(run, deposits(1, 50000), check=False)
    assert over.returncode != 0 and "ledger_full" in over.stderr
    assert counts(run) == (50000, 5)
    # The cap counts stored rows: a pure re-import is still a no-op, not an error.
    assert imported(run, deposits(10, 0)).stdout.strip().split("|")[1:] == ["10", "0", "10"]
    # And it is per portfolio.
    assert imported(run, deposits(1, 0), book=SECOND_BOOK).stdout.strip().split("|")[2] == "1"


def test_only_a_known_source_is_accepted(run):
    out = run(
        f"select * from import_portfolio_transactions('{BOOK}', 'somewhere_else', "
        f"{shared.literal(json.dumps([BUY]))}::jsonb);",
        USER,
        check=False,
    )
    assert out.returncode != 0 and counts(run) == (0, 0)


def test_summary_totals_by_year_and_kind_for_the_callers_book_only(run):
    imported(
        run,
        [
            DEPOSIT,
            dict(DEPOSIT, occurred_on="2025-02-03", amount=500),
            {"occurred_on": "2025-05-01", "kind": "withdrawal", "amount": -200},
            DIVIDEND,
            dict(DIVIDEND, occurred_on="2024-12-10", amount=0.75),
            {"occurred_on": "2025-08-01", "kind": "split", "ticker": "AAPL", "quantity": 3},
        ],
    )
    imported(run, [dict(DEPOSIT, amount=9999)], book=SECOND_BOOK)
    rows = run(
        "select year, kind, events, amount, first_on, last_on from "
        f"portfolio_transaction_summary('{BOOK}');",
        USER,
    ).stdout.strip()
    assert rows.splitlines() == [
        "2024|dividend|1|0.75|2024-12-10|2024-12-10",
        "2025|deposit|2|1500.00|2025-01-02|2025-02-03",
        "2025|dividend|1|1.25|2025-06-10|2025-06-10",
        "2025|split|1||2025-08-01|2025-08-01",  # no cash effect: NULL, not zero
        "2025|withdrawal|1|-200.00|2025-05-01|2025-05-01",
    ]


def test_function_privileges_are_exactly_as_designed(run):
    """Only the import gate runs with elevated rights (callers cannot insert);
    it and every other function pin an empty search path, so nothing a caller
    creates can stand in for a name used inside."""
    rows = run(
        "select proname, prosecdef, proconfig::text from pg_proc "
        "where pronamespace = 'public'::regnamespace and proname in "
        "('import_portfolio_transactions', 'portfolio_transaction_summary', "
        "'ledger_keyed_events') order by proname;"
    ).stdout.strip()
    assert rows.splitlines() == [
        'import_portfolio_transactions|t|{"search_path=\\"\\""}',
        'ledger_keyed_events|f|{"search_path=\\"\\""}',
        'portfolio_transaction_summary|f|{"search_path=\\"\\""}',
    ]


def test_the_key_and_accepted_dates_do_not_depend_on_the_sessions_date_style(run):
    imported(run, [BUY, LONG_CALL])
    again = run(
        "set datestyle = 'German, DMY'; "
        "select rows_stored, rows_duplicate from import_portfolio_transactions("
        f"'{BOOK}', 'robinhood_activity', {shared.literal(json.dumps([BUY, LONG_CALL]))}::jsonb);",
        USER,
    ).stdout.strip()
    assert again == "0|2"  # the same events, whatever the session's date format
    assert counts(run) == (2, 1)


def test_a_caller_cannot_shadow_what_the_import_gate_uses(run):
    """With elevated rights, name resolution must not be steerable by the caller."""
    hijack = run(
        "create temp table portfolios (id uuid, user_id uuid); "
        f"insert into portfolios values ('{OTHER_BOOK}', '{USER}'); "
        "select rows_stored from import_portfolio_transactions("
        f"'{OTHER_BOOK}', 'robinhood_activity', {shared.literal(json.dumps([BUY]))}::jsonb);",
        USER,
        check=False,
    )
    assert hijack.returncode != 0 and "ledger_portfolio_not_found" in hijack.stderr
    assert run("select count(*) from portfolio_transactions;").stdout.strip() == "0"


def test_concurrent_imports_of_the_same_file_store_it_once(run):
    from concurrent.futures import ThreadPoolExecutor

    events = [
        {"occurred_on": "2024-01-01", "kind": "deposit", "amount": i + 1} for i in range(2000)
    ]
    with ThreadPoolExecutor(6) as pool:
        outs = list(pool.map(lambda _: imported(run, events).stdout.strip(), range(6)))
    stored = sorted(int(o.split("|")[2]) for o in outs)
    assert stored == [0, 0, 0, 0, 0, 2000]
    assert counts(run) == (2000, 1)


def test_imports_per_portfolio_are_capped_so_every_one_stays_listable(run):
    for i in range(200):
        imported(run, [dict(DEPOSIT, amount=i + 1)])
    assert counts(run) == (200, 200)
    over = imported(run, [dict(DEPOSIT, amount=999)], check=False)
    assert over.returncode != 0 and "ledger_full" in over.stderr
    # Deleting one makes room again.
    run("delete from transaction_import_batches where id = "
        "(select id from transaction_import_batches limit 1);", USER)  # fmt: skip
    assert imported(run, [dict(DEPOSIT, amount=999)]).stdout.strip().split("|")[2] == "1"


def test_the_api_request_shape_is_exactly_what_the_database_accepts(run):
    """The endpoint forwards ``model_dump(mode="json", exclude_none=True)``:
    decimals as strings, absent fields omitted. Prove the function reads that."""
    from backend.app.schemas.ledger import LedgerImportIn

    body = LedgerImportIn.model_validate(
        {"source": "robinhood_activity", "events": [BUY, DIVIDEND, DEPOSIT, LONG_CALL]}
    )
    events = [e.model_dump(mode="json", exclude_none=True) for e in body.events]
    assert events[0]["amount"] == "-200" and "option_type" not in events[0]
    assert imported(run, events).stdout.strip().split("|")[1:] == ["4", "4", "0"]
    # Numbers and their string forms are the same event: re-sending the raw
    # dicts (JSON numbers) stores nothing new.
    assert imported(run, [BUY, DIVIDEND, DEPOSIT, LONG_CALL]).stdout.strip().split("|")[2] == "0"
    stored = run(
        "select quantity, price, amount, strike from portfolio_transactions "
        "where kind = 'option_buy_to_open';",
        USER,
    ).stdout.strip()
    assert stored == "1.00000000|3.100000|-310.00|150.0000"


def test_events_the_real_importer_emits_are_all_stored(run):
    """Cross-layer contract: the golden file is produced (and pinned) by the
    frontend importer's own test from the synthetic broker fixture."""
    from pathlib import Path

    from backend.app.schemas.ledger import LedgerImportIn

    golden = (
        Path(__file__).resolve().parents[2]
        / "frontend/e2e/fixtures/broker-activity-synthetic.events.json"
    )
    raw = json.loads(golden.read_text())
    body = LedgerImportIn.model_validate({"source": "robinhood_activity", "events": raw})
    events = [e.model_dump(mode="json", exclude_none=True) for e in body.events]
    out = imported(run, events).stdout.strip().split("|")
    assert out[1:] == [str(len(raw)), str(len(raw)), "0"]
    kinds = run("select distinct kind from portfolio_transactions order by 1;", USER).stdout.split()
    assert kinds == sorted({e["kind"] for e in raw})
