"""Bounded background work on the original run store and HMAC: candidate runs,
and risk checks that keep going after the page is left.

One daemon worker per process; at most four dispatches (including active) and
one active job per owner (also enforced in the database). JWTs
are transient memory only, released on completion. Recovery requires an explicit
resume request with a freshly verified JWT. Nothing publishes after the lease
expires; Python/provider code itself is not preemptible. No automatic trades.
"""

import hashlib
import hmac
import json
import logging
from copy import copy, deepcopy
from dataclasses import asdict
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Lock, Thread
from uuid import UUID

from ..core.config import get_settings
from ..core.responses import APIError
from ..schemas.copilot_jobs import CandidateRunRecord, CheckRunRecord
from . import copilot_runs as runs

RETENTION = timedelta(days=1)
# One active (queued, or running with a live lease) background job per owner.
# Each job can hold the single process-wide analysis lane for up to
# MAX_EXECUTION, so this bounds how long one person can occupy it. The database
# enforces the same limit under a per-owner lock (migration 0020).
MAX_ACTIVE_PER_USER = 1
# In-memory dispatch slots across all owners (including the running one).
MAX_DISPATCH = 4
LEASE = timedelta(seconds=120)
MAX_EXECUTION = timedelta(minutes=5)
# Failures a user can act on. Everything else is stored as "analysis_failed".
TOLD = {"portfolio_changed", "execution_version_changed", "no_market_data", "no_priced_holdings"}
_log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def execution_fingerprint():
    from . import comparison_replay, copilot_candidates

    digest = hashlib.sha256(comparison_replay.implementation_fingerprint().encode())
    schemas = Path(__file__).parents[1] / "schemas"
    for source in (
        __file__,
        copilot_candidates.__file__,
        schemas / "copilot_jobs.py",
        schemas / "copilot_candidates.py",
        schemas / "copilot_runs.py",
    ):
        digest.update(Path(source).read_bytes())
    return digest.hexdigest()


def outdated(record):
    """Candidates are signed for replay, so newer code may not finish them. A
    check is calculated afresh from its stored inputs and has no such tie."""
    return (
        isinstance(record, CandidateRunRecord) and record.implementation != execution_fingerprint()
    )


# Domain-separated purpose key. Version-two job records must not share a MAC
# key with version-one foreground runs (which sign with the raw root) or with
# any other record type derived from the same root secret.
_KEY_PURPOSE = b"mindmarket:copilot-job:v2"


def key():
    secret = get_settings().risk_run_signing_secret.encode()
    if len(secret) < 32:
        raise APIError(503, "jobs_unavailable", "Background analysis signing is not configured.")
    return hmac.new(secret, _KEY_PURPOSE, hashlib.sha256).digest()


def require_enabled():
    if not get_settings().async_analysis_enabled or not get_settings().decision_support_enabled:
        raise APIError(503, "jobs_unavailable", "Background candidate analysis is not enabled.")
    key()


def require_checks_enabled():
    if not get_settings().async_analysis_enabled:
        raise APIError(503, "background_unavailable", "Background risk checks are not enabled.")
    runs.signing_key()  # the risk checks themselves are switched on


def stored_kind(row):
    """The kind of job a row says it is, or None for a run that is not one.
    Parsing grants no trust: the signature is checked over the same text."""
    try:
        document = json.loads(row["record"])
        version, kind = document.get("version"), document.get("kind")
    except (AttributeError, KeyError, TypeError, ValueError):
        return CandidateRunRecord  # decoding it fails, and says why
    if version != 2:
        return None
    return CheckRunRecord if kind == "risk_check" else CandidateRunRecord


class JobStore(runs.RunStore):
    def recent(self, portfolio_id):
        return self._execute(
            lambda: self.client.table("copilot_runs")
            .select("*")
            .eq("user_id", self.user_id)
            .eq("portfolio_id", portfolio_id)
            .order("created_at", desc=True)
            .limit(40)
        )

    def cleanup(self, portfolio_id):
        value = self._execute(
            lambda: self.client.rpc("cleanup_copilot_jobs", {"p_portfolio_id": portfolio_id})
        )
        return int(value or 0)

    def active(self):
        return self._execute(
            lambda: self.client.table("copilot_runs")
            .select("*")
            .eq("user_id", self.user_id)
            .in_("state", ["queued", "running"])
            .order("created_at", desc=True)
            .limit(20)
        )

    def _guarded(self, build):
        """Map the database's own integrity refusals to their real meaning
        instead of a generic storage outage."""
        try:
            return build().execute().data or []
        except Exception as exc:
            text = str(exc)
            if "copilot_job_limit" in text:
                raise too_many_active() from None
            if "copilot_job_replay" in text or "copilot_job_rollback" in text:
                raise APIError(
                    409, "run_conflict", "This analysis record cannot be reused. Start a new one."
                ) from None
            self._unavailable(exc)

    def reserve(self, row):
        return bool(
            self._guarded(
                lambda: self.client.table("copilot_runs").upsert(
                    row, on_conflict="id", ignore_duplicates=True
                )
            )
        )

    def transition(self, old, new):
        return bool(
            self._guarded(
                lambda: self.client.rpc(
                    "transition_copilot_job",
                    {
                        "p_id": old["id"],
                        "p_old_signature": old["signature"],
                        "p_record": new["record"],
                        "p_signature": new["signature"],
                        "p_state": new["state"],
                    },
                )
            )
        )


def too_many_active(running=None):
    # A check is named, so another tab or device can watch it instead.
    check = isinstance(running, CheckRunRecord)
    return APIError(
        429,
        "too_many_active_runs",
        "You already have a background analysis queued or running. Open it or cancel it "
        "before starting another.",
        details=(
            {"run_id": str(running.id), "portfolio_id": str(running.portfolio_id)}
            if check
            else None
        ),
    )


def admit(log, dispatcher, user, id):
    """Cheap refusals before anything is written: one active job per owner, and
    no reservation the dispatcher could not start right now. This id does not
    count: a repeat of the same request (another instance may have reserved it
    after our lookup) is idempotent, not a second job."""
    active = log.active(exclude=id)
    if len(active) >= MAX_ACTIVE_PER_USER:
        raise too_many_active(active[0])
    if not dispatcher.has_capacity(user, id):
        raise queue_full(saved=False)


def queue_full(saved: bool):
    return APIError(
        429,
        "analysis_queue_full",
        (
            (
                "Saved as queued but not started: the analysis queue is full. Retry this same "
                "request shortly; it will not be duplicated."
            )
            if saved
            else "The analysis queue is full. Nothing was saved; try again shortly."
        ),
        # Machine-readable: clients must not parse the message to know whether a
        # queued record exists for this run id.
        details={"saved": saved},
    )


class JobJournal:
    def __init__(self, store, signing_key, user_id, clock=runs.utcnow):
        self.store, self.key, self.user_id, self.clock = store, signing_key, user_id, clock
        self.kind = None  # any
        self.notify = None  # called with every record this journal commits

    def only(self, kind):
        """The same journal, blind to other kinds of job."""
        limited = copy(self)
        limited.kind = kind
        return limited

    def _decode(self, row, id):
        kind = stored_kind(row) or CandidateRunRecord
        return runs.decode(row, self.key, self.user_id, str(id), record_type=kind)

    def _commit(self, row, record):
        if not self.store.transition(row, runs.encode(record, self.key)):
            return False
        if self.notify:
            self.notify(record)
        return True

    def read(self, id, row=None):
        row = row or self.store.get(id)
        if row is None or (self.kind and stored_kind(row) is not self.kind):
            raise APIError(404, "run_not_found", "Analysis not found.")
        record = self._decode(row, id)
        if record.expires_at <= self.clock():
            raise APIError(410, "run_expired", "This analysis is past its retention period.")
        return row, record

    def change(self, row, record, **changes):
        updated = type(record).model_validate(
            {
                **record.model_dump(),
                **changes,
                "revision": record.revision + 1,
                "updated_at": self.clock(),
            }
        )
        if self._commit(row, updated):
            return updated
        return self.read(str(record.id))[1]

    def get(self, id, row=None):
        """``row``: what the caller has just read, to save a second read."""
        row, record = self.read(id, row)
        if record.state == "running" and record.lease_until <= self.clock():
            # A proposal only: the database interrupts a running job solely when
            # ITS clock agrees the lease expired (migration 0020). If it refuses,
            # change() returns the still-running stored record unchanged.
            return self.change(row, record, state="interrupted", error_code="execution_expired")
        return record

    def _stored(self, rows, kind=None):
        """The rows that are verified background jobs, of one kind if given.
        Others are skipped, never trusted."""
        for row in rows:
            found = stored_kind(row)
            if found is None or (kind and found is not kind):
                continue
            try:
                yield self._decode(row, row["id"])
            except (APIError, KeyError):
                continue

    def active(self, exclude=None):
        """Active jobs of any kind for this owner: queued, or running with a
        live lease. Untrusted or legacy rows do not count (they cannot run)."""
        now = self.clock()
        return [
            record
            for record in self._stored(self.store.active())
            if str(record.id) != str(exclude)
            and record.expires_at > now
            and (
                record.state == "queued"
                or (record.state == "running" and record.lease_until and record.lease_until > now)
            )
        ]

    def active_count(self, exclude=None):
        return len(self.active(exclude))

    def newer_task_version(self, portfolio_id, task_id, version):
        """True when a verified stored run for the same decision task carries a
        higher confirmed version. Bounded: the owner's recent rows only (same
        scan as recent()). Unverifiable rows are ignored, never trusted."""
        return any(
            record.task_id is not None
            and str(record.task_id) == str(task_id)
            and (record.task_version or 0) > version
            for record in self._stored(self.store.recent(str(portfolio_id)), CandidateRunRecord)
        )

    def superseded(self, record):
        return (
            isinstance(record, CandidateRunRecord)
            and record.task_id is not None
            and self.newer_task_version(
                record.portfolio_id, record.task_id, record.task_version or 0
            )
        )

    def reserve(self, id, task, snapshot, revision, task_ref=None):
        now = self.clock()
        record = CandidateRunRecord(
            id=UUID(id),
            user_id=UUID(self.user_id),
            portfolio_id=snapshot.portfolio_id,
            snapshot=snapshot,
            portfolio_revision=revision,
            task=task,
            implementation=execution_fingerprint(),
            state="queued",
            created_at=now,
            updated_at=now,
            expires_at=now + RETENTION,
            task_id=task_ref[0] if task_ref else None,
            task_version=task_ref[1] if task_ref else None,
        )
        actual = self._reserve(record)
        if getattr(actual, "task", None) != task:
            raise APIError(409, "run_conflict", "This run ID belongs to different constraints.")
        return actual

    def reserve_check(self, id, snapshot):
        now = self.clock()
        actual = self._reserve(
            CheckRunRecord(
                id=UUID(id),
                user_id=UUID(self.user_id),
                portfolio_id=snapshot.portfolio_id,
                snapshot=snapshot,
                state="queued",
                created_at=now,
                updated_at=now,
                expires_at=now + RETENTION,
            )
        )
        if actual.portfolio_id != snapshot.portfolio_id:
            raise APIError(409, "run_conflict", "This run ID belongs to a different portfolio.")
        return actual

    def _reserve(self, record):
        inserted = self.store.reserve(runs.encode(record, self.key))
        return record if inserted else self.get(str(record.id))

    def claim(self, id):
        row, record = self.read(id)
        if record.state != "queued" or record.attempts >= 2:
            return None
        if outdated(record):
            self.change(
                row, record, state="failed", step="done", error_code="execution_version_changed"
            )
            return None
        claimed = type(record).model_validate(
            {
                **record.model_dump(),
                "state": "running",
                "attempts": record.attempts + 1,
                "lease_until": self.clock() + LEASE,
                "execution_deadline": self.clock() + MAX_EXECUTION,
                "error_code": None,
                "revision": record.revision + 1,
                "updated_at": self.clock(),
            }
        )
        return claimed if self._commit(row, claimed) else None

    def recent(self, portfolio_id):
        records, untrusted = [], 0
        for row in self.store.recent(portfolio_id):
            found = stored_kind(row)
            if found is None or (self.kind and found is not self.kind):
                continue
            try:
                record = self._decode(row, row["id"])
                if str(record.portfolio_id) != portfolio_id:
                    raise ValueError("Wrong portfolio index")
                if record.expires_at > self.clock():
                    records.append(self.get(str(record.id), row))
            except (APIError, ValueError, KeyError, TypeError):
                untrusted += 1
            if len(records) >= 20:
                break
        return records, untrusted

    def renew(self, id, revision, step=None):
        row, record = self.read(id)
        now = self.clock()
        deadline = record.execution_deadline or record.lease_until
        if (
            record.state != "running"
            or record.revision != revision
            or record.lease_until <= now
            or deadline is None
            or deadline <= now
        ):
            return None
        steps = {"queued": 0, "capturing": 1, "evaluating": 2, "done": 3}
        if step is not None and steps[step] < steps[record.step]:
            return None
        updated = type(record).model_validate(
            {
                **record.model_dump(),
                "revision": record.revision + 1,
                "updated_at": now,
                "lease_until": min(now + LEASE, deadline),
                "step": step or record.step,
            }
        )
        return updated if self._commit(row, updated) else None

    def interrupt(self, id, revision):
        row, record = self.read(id)
        if record.state != "running" or record.revision != revision:
            return record
        return self.change(row, record, state="interrupted", error_code="execution_expired")

    def publish(self, id, revision, result=None, error_code=None):
        row, record = self.read(id)
        if (
            record.state != "running"
            or record.revision != revision
            or record.lease_until <= self.clock()
        ):
            return self.get(id)
        return self.change(
            row,
            record,
            state="completed" if result is not None else "failed",
            step="done",
            result=result,
            error_code=error_code,
        )

    def cancel(self, id):
        row, record = self.read(id)
        if record.state in {"queued", "running", "interrupted"}:
            return self.change(row, record, state="cancelled", result=None)
        return record

    def resume(self, id):
        record = self.get(id)
        if record.state == "interrupted" and record.attempts < 2 and not self.superseded(record):
            active = self.active(exclude=id)
            if len(active) >= MAX_ACTIVE_PER_USER:
                raise too_many_active(active[0])
            row, record = self.read(id)
            return self.change(
                row,
                record,
                state="queued",
                step="queued",
                lease_until=None,
                execution_deadline=None,
                error_code=None,
            )
        return record


def journal(user):
    # Key first: without the signing secret no stored record can be verified, so
    # the honest answer is "not configured" (503 jobs_unavailable) before any
    # storage client exists. Evaluating the store first turned a missing key
    # into a misleading run_storage_unavailable and opened a client for nothing.
    signing_key = key()
    return JobJournal(JobStore(user.access_token, user.id), signing_key, user.id)


def compute(record, user, progress=None):
    if isinstance(record, CheckRunRecord):
        from . import copilot_check_job

        return copilot_check_job.compute(record, user, progress)
    if outdated(record):
        raise APIError(
            409,
            "execution_version_changed",
            "The calculation version changed; start a fresh analysis.",
        )
    from libs.auth.active_portfolio import ActivePortfolioContext

    from . import (
        comparison_options,
        comparison_replay,
        comparison_save,
        copilot_candidates,
        copilot_scope,
        market_data,
    )

    expected = str(record.portfolio_id)
    if (
        comparison_save.portfolio_revision(user.access_token, user.id, expected)
        != record.portfolio_revision
    ):
        raise APIError(409, "portfolio_changed", "Portfolio changed; start a fresh analysis.")
    frozen = record.snapshot
    context = ActivePortfolioContext(
        expected,
        deepcopy(frozen.holdings),
        frozen.cash_balance,
        frozen.margin_loan,
        frozen.contributed_capital,
    )
    digest = copilot_scope.context_digest(asdict(context))
    copilot_scope.verify_scope(user.access_token, expected, digest)
    specs = comparison_options.option_specs(context.holdings)
    symbols = sorted(
        {
            t
            for t, h in context.holdings.items()
            if str(h.get("asset_type") or "public_security").lower() != "option"
        }
        | {s.underlying for s in specs}
    )
    if progress:
        progress("capturing")
    provenance = {}
    prices = market_data.get_price_history(symbols, days=365, provenance=provenance)
    now = runs.utcnow()
    from .copilot_compare import prepare_prices

    frame, _ = prepare_prices(prices, symbols, now=now)
    options = comparison_options.capture_options(
        specs, frame.iloc[-1].to_dict(), now=now, spot_date=frame.index[-1].date()
    )
    if progress:
        progress("evaluating")
    batch = copilot_candidates.evaluate(
        context,
        record.task,
        frame,
        provenance.get("by_ticker", {}),
        now=now,
        option_results=options,
    )
    copilot_scope.verify_scope(user.access_token, expected, digest)
    if (
        comparison_save.portfolio_revision(user.access_token, user.id, expected)
        != record.portfolio_revision
    ):
        raise APIError(409, "portfolio_changed", "Portfolio changed during calculation.")
    if get_settings().copilot_comparison_replay_enabled:
        for result in batch.candidates:
            result.replay_receipt = comparison_replay.issue_receipt(
                user.id,
                context,
                frame,
                options,
                provenance.get("by_ticker", {}),
                result,
                portfolio_revision=record.portfolio_revision,
            )
    return batch


class ExecutionStopped(Exception):
    """Lost lease, expired authentication or shutdown; never publish this result."""


class ExecutionLease:
    def __init__(self, log, record, user, shutdown):
        self.log, self.record, self.user, self.shutdown = log, record, user, shutdown
        self.lock = Lock()
        self.stopped = Event()
        self.lost = False
        self.thread = Thread(target=self._loop, daemon=True, name="copilot-lease")

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stopped.set()
        self.thread.join(timeout=1)

    def pulse(self, step=None):
        from ..core.deps_auth import _decode

        with self.lock:
            if self.lost or self.shutdown.is_set():
                self.lost = True
                raise ExecutionStopped()
            try:
                _decode(self.user.access_token, get_settings())
                current = self.log.renew(str(self.record.id), self.record.revision, step)
                if current is None:
                    raise ExecutionStopped()
                self.record = current
            except Exception:
                self.lost = True
                raise ExecutionStopped() from None

    def _loop(self):
        while not self.stopped.wait(20):
            try:
                self.pulse()
            except ExecutionStopped:
                return

    def finish(self, result=None, error_code=None):
        from ..core.deps_auth import _decode

        with self.lock:
            if self.lost or self.shutdown.is_set():
                return self.log.interrupt(str(self.record.id), self.record.revision)
            _decode(self.user.access_token, get_settings())
            return self.log.publish(str(self.record.id), self.record.revision, result, error_code)


class Dispatcher:
    def __init__(self, notify=None):
        self.notify = notify
        self.queue = Queue(maxsize=MAX_DISPATCH)
        self.pending = set()
        self.lock = Lock()
        self.started = False
        self.stopping = Event()
        self.worker = None

    def _free(self, user_id):
        return (
            not self.stopping.is_set()
            and len(self.pending) < MAX_DISPATCH
            and sum(1 for owner, _ in self.pending if owner == user_id) < MAX_ACTIVE_PER_USER
        )

    def has_capacity(self, user, id):
        """Whether this job could be dispatched right now, or already is: two
        copies of one request can both get here before either is saved."""
        with self.lock:
            return (user.id, id) in self.pending or self._free(user.id)

    def submit(self, user, id):
        identity = (user.id, id)
        with self.lock:
            if self.stopping.is_set():
                return False
            if identity in self.pending:
                return True
            # Fair share: one owner cannot fill every slot (and then the lane).
            if not self._free(user.id):
                return False
            try:
                self.queue.put_nowait((user, id))
            except Full:
                return False
            self.pending.add(identity)
            if not self.started:
                self.worker = Thread(target=self._loop, daemon=True, name="copilot-worker")
                self.worker.start()
                self.started = True
        return True

    def shutdown(self):
        self.stopping.set()
        # Drop queued in-memory JWTs; the durable queued rows remain recoverable.
        while True:
            try:
                user, id = self.queue.get_nowait()
            except Empty:
                break
            with self.lock:
                self.pending.discard((user.id, id))
            self.queue.task_done()
        if self.worker:
            self.worker.join(timeout=1)

    def recover(self, user, portfolio_id, kind=CandidateRunRecord):
        from ..core.deps_auth import _decode

        _decode(user.access_token, get_settings())
        checks = kind is CheckRunRecord
        require_checks_enabled() if checks else require_enabled()
        log = journal(user).only(kind)
        records, untrusted = log.recent(portfolio_id)
        dispatched = 0
        for record in reversed(records):
            # An interrupted check waits for the user, who is told and asked.
            if record.state == "interrupted" and record.attempts < 2 and not checks:
                try:
                    record = log.resume(str(record.id))
                except APIError as exc:
                    if exc.code != "too_many_active_runs":
                        raise
                    continue  # another job is active; leave this one interrupted
            if record.state == "queued" and self.submit(user, str(record.id)):
                dispatched += 1
            if dispatched >= MAX_DISPATCH:
                break
        return dispatched, untrusted

    def _loop(self):
        while not self.stopping.is_set():
            try:
                user, id = self.queue.get(timeout=0.5)
            except Empty:
                continue
            try:
                self.run(user, id, self.stopping, self.notify)
            except Exception as exc:
                _log.warning("copilot_job.worker_failed type=%s", type(exc).__name__)
            finally:
                with self.lock:
                    self.pending.discard((user.id, id))
                self.queue.task_done()
            if not self.stopping.is_set():
                try:
                    log = journal(user)
                    record = log.get(id)
                    self.recover(user, str(record.portfolio_id), type(record))
                    log.store.cleanup(str(record.portfolio_id))
                except Exception:
                    pass  # expired auth cannot be elevated for recovery
            del user

    @staticmethod
    def run(user, id, shutdown=None, notify=None):
        from ..api.v1 import risk
        from ..core.deps_auth import _decode

        shutdown = shutdown or Event()
        _decode(user.access_token, get_settings())
        # Short waits make process shutdown observable even when another analysis owns the lane.
        import time

        deadline = time.monotonic() + 120
        while not shutdown.is_set():
            if risk._check_capacity.acquire(timeout=1):
                break
            if time.monotonic() >= deadline:
                return
        else:
            return
        try:
            _decode(user.access_token, get_settings())
            log = journal(user)
            log.notify = notify
            record = log.claim(id)
            if record is None:
                return
            with ExecutionLease(log, record, user, shutdown) as lease:
                try:
                    result = compute(record, user, progress=lease.pulse)
                except ExecutionStopped:
                    log.interrupt(id, lease.record.revision)
                except Exception as exc:
                    code = (
                        exc.code
                        if isinstance(exc, APIError) and exc.code in TOLD
                        else "analysis_failed"
                    )
                    lease.finish(error_code=code)
                else:
                    lease.finish(result=result)
        finally:
            risk._check_capacity.release()
