# Watched loss limits: running them

One limit per portfolio: "if every stock, fund and coin fell by X% at once, tell
me when this account would lose more than $Y". A job checks it after each US
market close and stores the result. Results are shown in the app. Nothing is
e-mailed, texted or pushed, and nothing is bought or sold.

**State today: built and tested on local databases only. Migration 0024 is not
applied anywhere else, both switches are off, and the workflow skips itself.**

## Turn it on (in this order)

1. Back up: run `db-backup.yml`, then the restore drill on that backup.
2. Apply `0024_risk_limits.sql` with `db-migrate.yml`. It only adds. The app that
   is running does not notice. It can be applied twice.
3. In the server's `.env`: `MINDMARKET_RISK_MONITOR_ENABLED=true` and
   `RISK_MONITOR_CRON_TOKEN=<openssl rand -hex 32>`. Recreate the backend.
4. Check by hand: `POST /api/v1/risk/limits/run` with the header
   `X-Risk-Monitor-Token` answers `started`, and a few seconds later the backend
   log has one `risk_monitor.pass` line with `status=done` and `reported=1`.
   This is the first time the hosted gateway switches to the `risk_monitor` role,
   so don't skip it.
5. Show it: repository variable `NEXT_PUBLIC_RISK_MONITOR_ENABLED=true`, rebuild
   and deploy the frontend.
6. Last, the repository secret `RISK_MONITOR_CRON_TOKEN` (same value). From then
   on `risk-limits.yml` runs at 22:30 UTC after each close and 13:00 UTC the
   morning after.

## Turn it off

`MINDMARKET_RISK_MONITOR_ENABLED=false` and recreate the backend. Nothing is
checked, and every page says so. People can still read, pause and delete their
limit. Remove the repository secret too, or the workflow turns red with `off`.

## Undo it

Switch it off. If the previous images are needed, go back with the frontend
first, or with both together: new pages on the old server cannot load the limit
or start a check. The old images ignore the tables. Then run the commands under "Rollback" at the top of the migration, in one
transaction. **That deletes every saved limit and its history.** Without the
tables the API answers 503 "not available" and everything else works.

## When something is wrong

| What you see | What it means |
|---|---|
| The page says the daily check has not run | No pass finished since the last close. Look for `risk_monitor.pass_failed` or `pass_incomplete` in the log or Sentry |
| `no_prices` in the log line | The price source was down. Nobody is told anything; the next pass tries again |
| `failed` in the log line | That many accounts could not be checked. The others were |
| `status=not_configured` | `SUPABASE_JWT_SECRET` is missing. The job has no other way in |
| `42501` from the database | The project no longer accepts tokens signed with that secret (for example after its signing keys were changed), or the role's grants are gone: apply 0024 again |

After restoring a backup into a **new** project, apply 0024 again. A dump does not
carry the role. Until then the functions do nothing for anyone.

## What it can't do

* An account that holds options is always "not enough data": option prices after
  a fall are not worked out.
* All prices come from one close, at most one session old. If a holding has none,
  the answer is "not enough data", never "fine".
* The move is the same for everything. It is not a forecast and not a margin call.

## Try it locally

`scripts/run_risk_limits_acceptance.py` runs the whole path in a throwaway local
Supabase project. Against a running local demo, use
`python -m scripts.local_demo.watch --every 60` with the demo API's environment.
