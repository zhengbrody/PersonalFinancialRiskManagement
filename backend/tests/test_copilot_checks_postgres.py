"""Background risk checks against the real database rules: RLS, the server's
clock, compare-and-swap and the one-active-job limit. No migration was added for
them, so this is the proof that the existing ones hold for the new kind.

Opt-in, like test_copilot_jobs_postgres: needs a disposable local cluster.
"""

import json
import threading
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.app.core.responses import APIError
from backend.app.schemas.copilot_jobs import CandidateRunRecord, CheckRunRecord
from backend.app.schemas.copilot_runs import RunSnapshot
from backend.app.services import copilot_jobs as jobs
from backend.app.services import copilot_runs as runs
from backend.tests import test_copilot_jobs_postgres as pg
from backend.tests.run_world import finished_check
from backend.tests.test_copilot_candidates import task
from backend.tests.test_copilot_compare import BOOK
from backend.tests.test_copilot_jobs import OTHER, USER

pytestmark = pg.pytestmark
database, migrated = pg.database, pg.migrated
KEY = b"test-only-key-0000000000000000000"
SECOND = "77777777-7777-4777-8777-777777777777"


class SqlStore(jobs.JobStore):
    """The store's own queries, sent with psql because no PostgREST is here. The
    errors go through the real mapping."""

    def __init__(self, run, user_id):
        self.sql, self.user_id = run, user_id

    def _rows(self, statement):
        def send():
            result = self.sql(statement, self.user_id, check=False)
            if result.returncode:
                raise RuntimeError(result.stderr)
            rows = [json.loads(line) for line in result.stdout.splitlines()]
            return SimpleNamespace(data=rows)

        return self._guarded(lambda: SimpleNamespace(execute=send))

    def _select(self, where, tail=""):
        owner = f"user_id='{self.user_id}'"
        query = f"select * from copilot_runs where {owner} and {where} {tail}"
        return self._rows(f"select row_to_json(r) from ({query}) r;")

    def get(self, run_id):
        return next(iter(self._select(f"id='{run_id}'")), None)

    def active(self):
        return self._select("state in ('queued','running')", "order by created_at desc limit 20")

    def recent(self, portfolio_id):
        return self._select(f"portfolio_id='{portfolio_id}'", "order by created_at desc limit 40")

    def reserve(self, row):
        names = ("id", "user_id", "portfolio_id", "state", "record", "signature")
        values = ",".join(pg.literal(str(row[name])) for name in names)
        return bool(
            self._rows(
                f"with r as (insert into copilot_runs({','.join(names)}) values ({values}) "
                "on conflict (id) do nothing returning *) select row_to_json(r) from r;"
            )
        )

    def transition(self, old, new):
        values = (old["id"], old["signature"], new["record"], new["signature"], new["state"])
        arguments = ",".join(pg.literal(str(v)) for v in values)
        return bool(
            self._rows(f"select row_to_json(r) from transition_copilot_job({arguments}) r;")
        )


@pytest.fixture
def books(migrated):
    migrated("delete from public.portfolios;")
    for id, user, default in ((BOOK, USER, True), (SECOND, USER, False)):
        migrated(
            "insert into public.portfolios(id, user_id, name, holdings, is_default) values "
            f"('{id}', '{user}', 'Fixture', '{{\"AAA\":{{\"shares\":10}}}}', {default});"
        )
    return migrated


def journal(run, user=USER, clock=runs.utcnow):
    return jobs.JobJournal(SqlStore(run, user), KEY, user, clock)


def snapshot(portfolio_id=BOOK):
    return RunSnapshot(
        portfolio_id=portfolio_id,
        holdings={"AAA": {"shares": 10, "avg_cost": 80.5}},
        cash_balance=5000,
        margin_loan=0,
        contributed_capital=20000,
        risk_preference=3,
        preference_source="neutral_baseline",
        history_days=365,
        risk_free_rate=0.045,
        market_shock=-0.1,
    )


def expire(run, log, id):
    """Move a running check's lease into the past, signed, as the cluster owner."""
    row, record = log.read(id)
    past = record.model_copy(update={"lease_until": runs.utcnow() - timedelta(seconds=1)})
    lost = runs.encode(past, KEY)
    pg.seed(
        run,
        f"update copilot_runs set record={pg.literal(lost['record'])}, "
        f"signature='{lost['signature']}' where id='{id}';",
    )


def test_a_check_goes_from_asked_to_finished(books):
    log, id = journal(books), str(uuid4())
    told = []
    log.notify = lambda record: told.append((record.state, record.step, record.revision))
    log.reserve_check(id, snapshot())
    running = log.claim(id)
    for step in ("capturing", "evaluating"):
        running = log.renew(id, running.revision, step)
    done = log.publish(id, running.revision, finished_check(BOOK), None)
    assert (done.state, done.step) == ("completed", "done")
    assert told == [
        ("running", "queued", 1),
        ("running", "capturing", 2),
        ("running", "evaluating", 3),
        ("completed", "done", 4),
    ]
    stored = log.get(id)
    assert isinstance(stored, CheckRunRecord) and stored.result == done.result
    assert stored.public().revision == 4


def test_another_user_sees_and_changes_nothing(books):
    mine, theirs, id = journal(books), journal(books, OTHER), str(uuid4())
    mine.reserve_check(id, snapshot())
    for call in (theirs.get, theirs.cancel, theirs.claim, theirs.resume):
        with pytest.raises(APIError) as refused:
            call(id)
        assert refused.value.code == "run_not_found"
    row = mine.store.get(id)
    assert not theirs.store.transition(row, {**row, "state": "cancelled"})
    with pytest.raises(APIError):  # their row for my portfolio
        theirs.reserve_check(str(uuid4()), snapshot())
    assert mine.get(id).state == "queued" and theirs.active() == []


def test_one_active_job_across_kinds_and_portfolios(books):
    log, first = journal(books), str(uuid4())
    log.reserve_check(first, snapshot())
    for start in (
        lambda: log.reserve_check(str(uuid4()), snapshot(SECOND)),
        lambda: log.reserve(str(uuid4()), task(), snapshot(), uuid4()),
    ):
        with pytest.raises(APIError) as refused:
            start()
        assert refused.value.code == "too_many_active_runs"
    assert [r.id for r in log.active()] == [log.get(first).id]
    log.cancel(first)
    other = log.reserve_check(str(uuid4()), snapshot(SECOND))
    assert other.state == "queued"


def test_a_duplicate_submit_is_one_check(books):
    id, answers = str(uuid4()), []
    workers = [
        threading.Thread(
            target=lambda: answers.append(journal(books).reserve_check(id, snapshot()))
        )
        for _ in range(4)
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(20)
    assert [str(a.id) for a in answers] == [id] * 4
    assert books("select count(*) from copilot_runs;", USER).stdout.strip() == "1"


def test_two_servers_cannot_both_run_it(books):
    a, b, id = journal(books), journal(books), str(uuid4())
    a.reserve_check(id, snapshot())
    row, record = b.read(id)
    assert a.claim(id) is not None
    assert b.claim(id) is None
    late = record.model_copy(update={"state": "running", "revision": 1})
    assert not b.store.transition(row, runs.encode(late, KEY))


def test_cancelling_keeps_a_late_result_out(books):
    log, id = journal(books), str(uuid4())
    log.reserve_check(id, snapshot())
    running = log.claim(id)
    assert log.cancel(id).state == "cancelled"
    assert log.publish(id, running.revision, finished_check(BOOK), None).state == "cancelled"
    assert log.renew(id, running.revision, "evaluating") is None
    assert log.get(id).result is None


def test_a_dead_worker_leaves_an_interrupted_check_that_runs_once_more(books):
    log, id = journal(books), str(uuid4())
    log.reserve_check(id, snapshot())
    for attempt in (1, 2):
        running = log.claim(id)
        assert running.attempts == attempt
        assert log.get(id).state == "running", "a live lease is left alone"
        expire(books, log, id)
        assert log.publish(id, running.revision, finished_check(BOOK), None).state != "completed"
        stopped = log.get(id)
        assert (stopped.state, stopped.error_code) == ("interrupted", "execution_expired")
        if attempt == 1:
            assert log.resume(id).state == "queued"
    assert log.resume(id).state == "interrupted", "no third attempt"


def test_switching_portfolio_does_not_touch_the_check(books):
    """0015 gives a portfolio a new revision when another becomes active, which
    is why checks compare content and not that number."""
    log, id = journal(books), str(uuid4())
    log.reserve_check(id, snapshot())
    books(f"select activate_portfolio('{SECOND}');", USER)
    running = log.claim(id)
    assert log.publish(id, running.revision, finished_check(BOOK), None).state == "completed"


def test_old_checks_are_cleaned_up_with_the_other_jobs(books):
    two_days_ago = runs.utcnow() - timedelta(days=2)
    log, kept = journal(books, clock=lambda: two_days_ago), []
    log.store.reserve = lambda row: kept.append(row) or True
    log.reserve_check(str(uuid4()), snapshot())
    row = kept[0]
    pg.seed(
        books,
        "insert into copilot_runs(id,user_id,portfolio_id,state,record,signature,created_at) "
        f"values ('{row['id']}','{USER}','{BOOK}','queued',{pg.literal(row['record'])},"
        f"'{row['signature']}','{two_days_ago.isoformat()}');",
    )
    fresh = journal(books).reserve_check(str(uuid4()), snapshot())
    assert books(f"select cleanup_copilot_jobs('{BOOK}');", USER).stdout.strip() == "1"
    assert [r.id for r in journal(books).active()] == [fresh.id]


def test_the_kind_is_under_the_signature(books):
    log, id = journal(books), str(uuid4())
    log.reserve_check(id, snapshot())
    row = log.store.get(id)
    with pytest.raises(APIError) as refused:
        row["record"] = row["record"].replace('"kind":"risk_check",', "")
        log.get(id, row)
    assert refused.value.code == "untrusted_run"
    with pytest.raises(APIError) as refused:
        log.only(CandidateRunRecord).get(id)
    assert refused.value.code == "run_not_found"


def test_an_earlier_release_still_reads_its_own_checks(books):
    """Version-one rows keep their shape beside the new kind."""
    row = {"version": 1, "x": 1}
    books(
        "insert into copilot_runs(id,user_id,portfolio_id,state,record,signature) values "
        f"(gen_random_uuid(),'{USER}','{BOOK}','running',{pg.literal(json.dumps(row))},"
        "repeat('a',64));",
        USER,
    )
    log = journal(books)
    log.reserve_check(str(uuid4()), snapshot())
    assert len(log.active()) == 1 and log.recent(BOOK)[1] == 0
