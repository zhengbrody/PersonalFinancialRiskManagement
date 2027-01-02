"""Check every watched limit that has a newer close. Nobody is signed in.

    python -m backend.app.services.risk_monitor_job --once
    python -m backend.app.services.risk_monitor_job --every 60   # local demo

One pass: take a small batch of due limits, ask for each ticker's closes once,
work out each loss, store what is new, repeat until nothing is due, then report
that the job ran. Standard output and this module's log lines hold counts only;
what the shared price layer logs goes to standard error.

A pass can stop anywhere. A limit it took is free again after three minutes, and
the database stores one result per close whoever computes it.

Exit codes: 0 done, 1 something failed, 2 switched off or not configured.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import sys
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

from libs.mindmarket_core.market_calendar import last_completed_session
from logging_config import get_logger

from ..core.config import get_settings
from .risk_monitor import DueLimit, check_limit, normalized, price_tickers, value_at_common_close
from .risk_monitor_store import MonitorDatabase, NotConfigured

_log = logging.getLogger(__name__)

BATCH = 20
# Well inside the life of the job's token.
PASS_SECONDS = 300
TICKERS_AT_ONCE = 50
# When nothing that was asked for has a price, this tells an outage from a symbol
# nobody knows.
ALWAYS_PRICED = "SPY"

_running = threading.Lock()

Fetch = Callable[[Iterable[str]], dict[str, Any]]


def fetch_closes(tickers: Iterable[str]) -> dict[str, Any]:
    """``market_data.LatestPrice`` by ticker, from the product's own price layer
    and cache: closes only. Nothing in the request says whose holdings they are."""
    from ..api.v1 import risk

    return risk.current_price_map(list(tickers), intraday=False)


class _Closes:
    """Prices for one pass. Each ticker is asked for once, until time is up."""

    def __init__(self, fetch: Fetch, stop_at: float):
        self._fetch, self._stop_at = fetch, stop_at
        self.known: dict[str, Any] = {}
        self._asked: set[str] = set()
        self._unanswered: set[str] = set()  # asked while the source was down

    def load(self, tickers: set[str]) -> None:
        new = sorted(tickers - self._asked)
        for start in range(0, len(new), TICKERS_AT_ONCE):
            if time.monotonic() >= self._stop_at:
                return
            part = new[start : start + TICKERS_AT_ONCE]
            found = self._fetch(part)
            self._asked.update(part)
            self.known.update(found)
            if not found and not self._fetch([ALWAYS_PRICED]):
                self._unanswered.update(part)

    def obstacle(self, tickers: set[str]) -> str | None:
        """Why these prices say nothing about an account, if they don't."""
        if tickers & self._unanswered:
            return "no_prices"
        return None if tickers <= self._asked else "out_of_time"


def run_once(
    database: MonitorDatabase, fetch: Fetch = fetch_closes, now: datetime | None = None
) -> dict[str, int]:
    """One pass. Returns counts: no names, no amounts."""
    now = now or datetime.now(timezone.utc)
    counts: Counter[str] = Counter()
    session = last_completed_session(now)
    stop_at = time.monotonic() + PASS_SECONDS
    closes = _Closes(fetch, stop_at)
    while time.monotonic() < stop_at:
        batch = database.claim(session, BATCH)
        if not batch:
            break
        counts["claimed"] += len(batch)
        _check_batch(database, batch, closes, now, counts)
    # Prices were needed and none came: nobody's stocks were checked. Say nothing,
    # so the page stops calling limits watched if it stays that way.
    if closes.known or not counts["no_prices"]:
        database.report(session)
        counts["reported"] = 1
    return dict(counts)


def _check_batch(
    database: MonitorDatabase,
    batch: list[DueLimit],
    closes: _Closes,
    now: datetime,
    counts: Counter[str],
) -> None:
    accounts = []
    for due in batch:
        try:
            holdings = normalized(due.holdings)
            accounts.append((due, holdings, price_tickers(holdings)))
        except Exception as exc:  # noqa: BLE001 - one account must not stop the others
            _failed(exc, counts)
    closes.load(set().union(*(tickers for _, _, tickers in accounts)))

    for due, holdings, tickers in accounts:
        if obstacle := closes.obstacle(tickers):
            counts[obstacle] += 1
            continue
        try:
            check = check_limit(due, value_at_common_close(holdings, closes.known, now), now)
            outcome = database.publish(due, check) if check else "nothing_new"
        except Exception as exc:  # noqa: BLE001
            _failed(exc, counts)
            continue
        counts[outcome] += 1
        if outcome == "published" and check.is_notice:
            counts["notices"] += 1


def _failed(exc: Exception, counts: Counter) -> None:
    counts["failed"] += 1
    _log.warning("risk_monitor.check_failed err=%s", type(exc).__name__)


def _guarded_pass() -> tuple[int, dict[str, Any]]:
    """A pass with its exit code. The caller holds ``_running``."""
    try:
        counts: dict[str, Any] = run_once(MonitorDatabase())
    except NotConfigured:
        return 2, {"status": "not_configured"}
    except Exception as exc:  # noqa: BLE001 - reported by type, never by content
        _log.error("risk_monitor.pass_failed err=%s", type(exc).__name__)
        return 1, {"status": "failed", "error": type(exc).__name__}
    failed = bool(counts.get("failed")) or not counts.get("reported")
    if failed:
        _log.error("risk_monitor.pass_incomplete %s", json.dumps(counts, sort_keys=True))
    return int(failed), {"status": "incomplete" if failed else "done", **counts}


def _pass_if_allowed() -> tuple[int, dict[str, Any]]:
    if not get_settings().risk_monitor_enabled:
        return 2, {"status": "off"}
    with _running:
        return _guarded_pass()


def start_in_background() -> str:
    """For the scheduler's request: answers at once. 'started', 'busy' or 'off'."""
    if not get_settings().risk_monitor_enabled:
        return "off"
    if not _running.acquire(blocking=False):
        return "busy"

    def work() -> None:
        try:
            _, summary = _guarded_pass()
            # Not ``_log``: nothing shows its INFO lines in the container's log.
            get_logger(__name__).info("risk_monitor.pass", **summary)
        finally:
            _running.release()

    try:
        threading.Thread(target=work, name="risk-monitor", daemon=True).start()
    except RuntimeError:
        _running.release()
        raise
    return "started"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check watched loss limits after a close.")
    how = parser.add_mutually_exclusive_group(required=True)
    how.add_argument("--once", action="store_true", help="one pass, then exit")
    how.add_argument("--every", type=int, metavar="SECONDS", help="repeat; for the local demo")
    args = parser.parse_args(argv)
    if args.every is not None and args.every < 5:
        parser.error("--every takes at least 5 seconds")
    try:
        while True:
            with contextlib.redirect_stdout(sys.stderr):
                code, summary = _pass_if_allowed()
            print(json.dumps(summary, sort_keys=True), flush=True)
            if args.once:
                return code
            time.sleep(args.every)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
