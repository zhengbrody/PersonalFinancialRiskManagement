# Risk monitor upgrade, January 2027

Valuation that says when its prices are from, risk checks that report real
progress and survive a closed tab, and a loss limit the user can ask us to watch.

Branch `codex/risk-monitor-0101`, cut from `a9a98a0`. Nothing here is pushed or
deployed. Every new capability is behind a switch that defaults to off.

## Shared contract

### When prices are from (`schemas/account_overview.py`)

Four questions with four separate answers. One never stands in for another.

| Question | Field | Values |
|---|---|---|
| Does every holding have a value? | `valuation.status` | `complete`, `partial`, `unavailable` |
| Are the prices from one moment? | `valuation.timing.alignment` | `one_session`, `mixed`, `none` |
| Are they recent? | `valuation.timing.freshness` | `current` (at most one completed session behind), `behind`, `unknown` |
| What does the price move cover? | `scenario.coverage` | `whole`, `partial`, `mixed_prices`, `stale_prices` |

* A session is a NYSE day. A coin is measured on the same session; its daily bar
  is a UTC day and final at the next UTC midnight.
* `same_session_share` divides by the value of the priced holdings. Cash, the
  loan and net equity are never in the denominator. It is `null` while any
  holding has no value, because the denominator is then unknown.
* A whole-account limit is checked only when `coverage` is `whole`. With mixed
  prices the estimate is still shown, with its range and the holdings that are
  from another day.
* `prices=close` values everything on the newest final close that every stock,
  fund and coin has, at most a week old: the day `account_compare` uses. When
  there is none, `common_close.missing` names who stands in the way. Nothing is
  filled in, and no minute prices are downloaded for it.
* `snapshot_id` identifies account, prices, method and currency. `scenarios`
  holds the usual sizes worked out from that one snapshot, so choosing another
  size sends no request.

### Background risk checks (`/api/v1/copilot/runs`)

* `POST` gains `background: bool = false`. With it, and with both
  `MINDMARKET_COPILOT_RUNS_ENABLED` and `MINDMARKET_ASYNC_ANALYSIS_ENABLED` on,
  the answer is `202` with `state: "queued"`; the existing worker, leases, limits
  and signatures do the rest. Without it nothing changes.
* `RunOut` gains `step` (`queued`, `capturing`, `evaluating`, `done`) and
  `revision`. A step is reported when the worker reaches it, never on a timer.
* `GET /runs/{id}/events?expected_portfolio_id=` is a read-only event stream.
  Authorization header only. `id:` is the revision, `event: status` carries
  `{v, run_id, portfolio_id, revision, state, step, updated_at}` and nothing else;
  the result is read with the normal `GET`. `event: end` gives the reason the
  stream closed: `finished`, `expired`, `reauthenticate`, `gone`, `shutdown`.
* Leaving the page stops watching. Only `POST /runs/{id}/cancel` cancels.

### Watching a limit (`/api/v1/risk/limits`, migration 0024)

* One limit per portfolio: price move, largest acceptable loss in US dollars,
  whole account, after each new common close. It exists only after the user
  confirms it; typing a number on Today never creates one.
* States of a check: `ok`, `at_limit` (the loss equals the limit), `over`,
  `unknown`. `unknown` never counts as a recovery.
* One notice for each meaningful change. The same close, account version, rule
  version and method produce one check, however often the job runs.
* The job has its own database role that can run three functions and read no
  table. Consent and the rule version are checked again in the transaction that
  stores the result.
* The page says "Watching" only while the job has reported recently.

### Out-of-sample model check (`/api/v1/risk/var_backtest`)

* The existing figures describe the sample they were estimated on and are
  labelled so. `out_of_sample` carries the day-by-day check: each day's figure
  uses only prices before that day, including the weights.

## File ownership while the work is in parallel

| Owner | Files |
|---|---|
| A: prices and valuation | `services/market_data.py`, `services/account_valuation.py`, `services/account_overview.py`, `api/v1/account_overview.py`, `risk.py` 600-725 |
| B: model checks | `services/var_backtest.py`, `risk_validation/*`, `services/common_exposure.py`, report notes in `risk.py`, `components/var-backtest.tsx`, `components/common-exposure.tsx` |
| C: background checks | `api/v1/copilot_runs.py`, `copilot_jobs*`, `services/run_events.py`, `lib/copilot-runs.ts`, `lib/run-stream.ts`, `lib/use-copilot-thread.ts`, Copilot components |
| D: watched limit | migration 0024, `services/risk_monitor*.py`, `api/v1/risk_limits.py` |
| E: pages | `components/today.tsx`, `components/account/*`, `components/simulate/*`, `lib/account-*` |
| Integration | `openapi.json`, `lib/api-types.ts`, `core/config.py`, compose, CI, this file |

## Baseline on the unmodified code (`a9a98a0`, 1 January 2027)

| Suite | Passed | Failed | Skipped | Why |
|---|---|---|---|---|
| Backend | 3,068 | 1 | 116 | January Treasury window (fixed in `0be367a`); skips are opt-in database tests |
| Engine | 933 | 0 | 0 | |
| Frontend units | 1,263 | 10 | 0 | dates across the new year, five files |
| Browser, desktop and phone | 221 | 4 | 1 | the same, two specs |

## Where the work stands (2027-01-01, evening)

Nothing is pushed or deployed. Branch `codex/risk-monitor-0101`.

| Part | State |
| --- | --- |
| Prices, timing, option lookup, shared downloads | merged, reviewed, acceptance tests pass |
| Out-of-sample check, approximated holdings, common exposure | merged, reviewed, acceptance tests pass |
| Watched limit: migration 0024, job, API | merged, reviewed, acceptance tests pass on a real PostgreSQL 17 |
| Model files and alert check | merged. PR 306 should wait until the date fixes reach `main` |
| Background checks over SSE | on `rm0101/c-runs`, not merged. Most of it reviewed, nothing found |
| Today, charts, what-if, mobile, watched-limit card | on `rm0101/e-pages`, not merged, not reviewed |

Next, in this order:

1. Merge `rm0101/c-runs`, regenerate the API types, run `test_monitor_runs.py`.
2. Merge `rm0101/e-pages` (it also fixes the ten frontend tests that broke with the new year).
3. Run every gate, the PostgreSQL suites and the local Supabase suites on the merged branch.
4. Local demo: the whole chain, with the browser closed and reopened; the same
   screenshots and timings as before the change.
5. An independent review of the whole diff, fixes, and the final report.

Engine tests need `SKIP_NETWORK_TESTS=1`, or three of them ask Yahoo.
