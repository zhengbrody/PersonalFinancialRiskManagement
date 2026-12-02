"""scripts/ml_health_alerts.py — one alert kind per independent failure, with
`unknown` never paging and never auto-resolving."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "ml_health_alerts", ROOT / "scripts" / "ml_health_alerts.py"
)
alerts = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(alerts)


def _health(**data):
    base = {
        "status": "ok",
        "overall_status": "healthy",
        "freshness": {"status": "fresh", "age_days": 3.0, "threshold_days": 21.0},
        "approved_artifact": {"match": True},
    }
    base.update(data)
    return {"data": base}


OK_RUN = {"conclusion": "success", "url": "u"}


def states(out):
    return {k: v["state"] for k, v in out.items()}


def test_all_healthy_is_all_ok():
    assert set(states(alerts.classify(_health(), OK_RUN)).values()) == {"ok"}


def test_each_kind_fires_independently():
    assert states(alerts.classify(_health(overall_status="drift"), OK_RUN))["drift"] == "firing"
    assert (
        states(alerts.classify(_health(freshness={"status": "stale"}), OK_RUN))["freshness"]
        == "firing"
    )
    assert (
        states(alerts.classify(_health(approved_artifact={"match": False}), OK_RUN))["artifact"]
        == "firing"
    )
    out = alerts.classify(_health(), {"conclusion": "failure", "url": "u"})
    assert states(out)["train_pipeline"] == "firing"
    assert states(out)["drift"] == "ok"  # one failure doesn't colour the others


def test_stale_model_does_not_fire_drift():
    out = states(alerts.classify(_health(freshness={"status": "stale"}), OK_RUN))
    assert out["drift"] == "ok"


def test_unknowns_never_fire_or_resolve():
    out = states(
        alerts.classify(
            _health(
                status="not_ready",
                overall_status=None,
                freshness={"status": "unknown"},
                approved_artifact={"match": None},
            ),
            None,
        )
    )
    assert out == {
        "endpoint": "ok",
        "drift": "unknown",
        "freshness": "unknown",
        "artifact": "unknown",
        "train_pipeline": "unknown",
    }


def test_watch_band_is_not_a_page():
    assert states(alerts.classify(_health(overall_status="watch"), OK_RUN))["drift"] == "ok"


def test_failed_probe_fires_endpoint_only():
    out = states(alerts.classify(None, OK_RUN))
    assert out["endpoint"] == "firing"
    assert out["drift"] == out["freshness"] == out["artifact"] == "unknown"


def test_drift_title_is_the_pre_dedupe_title():
    # An already-open issue from the old workflow must be reused, not duplicated.
    assert alerts.TITLES["drift"] == "ML drift monitor FAILED (/api/v1/ml/health)"
    assert len(set(alerts.TITLES.values())) == len(alerts.TITLES)


def test_cli_accepts_gh_run_list_and_empty_probe(tmp_path, capsys):
    health = tmp_path / "h.json"
    health.write_text("")  # failed probe
    run = tmp_path / "r.json"
    run.write_text(json.dumps([{"conclusion": "failure", "url": "u"}]))
    assert alerts.main(["--health", str(health), "--train-run", str(run)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["endpoint"]["state"] == "firing"
    assert out["train_pipeline"]["state"] == "firing"


# ── retrain_delivery ─────────────────────────────────────────────────────────
# Shapes below are what `gh pr list/view --json` and `gh run list --json`
# actually return (state is OPEN/CLOSED/MERGED; a never-reported PR has an
# EMPTY statusCheckRollup list, not a missing key).

from datetime import datetime, timezone  # noqa: E402

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def _pr(number, state, created, branch=None):
    return {
        "number": number,
        "state": state,
        "createdAt": created,
        "headRefName": branch or f"ml/retrain-{created[:10]}-{number}",
        "url": f"https://example.test/pull/{number}",
    }


def _open(created, rollup):
    return {"createdAt": created, "statusCheckRollup": rollup, "mergeStateStatus": "BLOCKED"}


GREEN = [{"name": "test", "conclusion": "SUCCESS"}]
AWAITING = [{"event": "pull_request", "conclusion": "action_required"}]
MERGED_267 = _pr(267, "MERGED", "2026-11-09T14:54:00Z")


def _delivery(prs, open_detail=None, runs=None):
    return alerts.retrain_delivery(prs, open_detail, runs, now=NOW)


def test_incident_shape_fires_and_names_every_cause():
    """The 2026-11-16/23/30 incident, as GitHub reported it on 2026-12-01."""
    prs = [
        _pr(273, "OPEN", "2026-11-30T18:01:14Z"),
        _pr(272, "CLOSED", "2026-11-23T17:04:00Z"),
        _pr(271, "CLOSED", "2026-11-16T14:30:00Z"),
        MERGED_267,
    ]
    out = _delivery(prs, _open("2026-11-30T18:01:14Z", []), AWAITING)
    assert out["state"] == "firing"
    assert "#271, #272" in out["detail"]
    assert "2 gated retrain PR(s)" in out["detail"]
    assert "no checks" in out["detail"] and "#273" in out["detail"]
    assert "Approve and run workflows" in out["detail"]


def test_healthy_open_pr_with_checks_is_ok():
    prs = [_pr(268, "OPEN", "2026-11-30T18:00:00Z"), MERGED_267]
    assert _delivery(prs, _open("2026-11-30T18:00:00Z", GREEN), [])["state"] == "ok"


def test_latest_merged_is_ok_and_older_discards_do_not_count():
    # A discard BEFORE the last merge is history, not a current problem.
    prs = [
        _pr(280, "MERGED", "2026-11-30T18:00:00Z"),
        _pr(279, "CLOSED", "2026-11-23T18:00:00Z"),
        MERGED_267,
    ]
    assert _delivery(prs)["state"] == "ok"


def test_one_discard_since_last_merge_fires_even_with_no_open_pr():
    prs = [_pr(272, "CLOSED", "2026-11-23T17:04:00Z"), MERGED_267]
    out = _delivery(prs)
    assert out["state"] == "firing" and "#272" in out["detail"]


def test_fresh_pr_without_checks_is_given_time_to_report():
    # 2h old: CI may simply not have finished. Must not page.
    prs = [_pr(273, "OPEN", "2026-12-01T10:00:00Z"), MERGED_267]
    assert _delivery(prs, _open("2026-12-01T10:00:00Z", []), [])["state"] == "ok"
    # Same PR, past the grace window, still silent → it never will report.
    stale = [_pr(273, "OPEN", "2026-12-01T05:00:00Z"), MERGED_267]
    assert _delivery(stale, _open("2026-12-01T05:00:00Z", []), [])["state"] == "firing"


def test_awaiting_approval_fires_immediately_without_waiting_out_the_grace():
    prs = [_pr(273, "OPEN", "2026-12-01T11:30:00Z"), MERGED_267]
    out = _delivery(prs, _open("2026-12-01T11:30:00Z", []), AWAITING)
    assert out["state"] == "firing" and "awaiting approval" in out["detail"]


def test_dispatched_runs_do_not_count_as_the_pr_reporting():
    # workflow_dispatch runs passed on the SAME commit throughout the incident
    # and the PR rollup stayed empty. A green dispatch run is not a PR check.
    prs = [_pr(273, "OPEN", "2026-11-30T18:01:14Z"), MERGED_267]
    runs = [{"event": "workflow_dispatch", "conclusion": "success"}]
    assert _delivery(prs, _open("2026-11-30T18:01:14Z", []), runs)["state"] == "firing"


def test_only_retrain_branches_are_considered():
    prs = [
        _pr(300, "CLOSED", "2026-11-30T00:00:00Z", branch="feat/abandoned"),
        _pr(280, "MERGED", "2026-11-23T00:00:00Z"),
    ]
    assert _delivery(prs)["state"] == "ok"
    assert _delivery([_pr(300, "CLOSED", "2026-11-30T00:00:00Z", branch="feat/x")])["state"] == (
        "unknown"
    )


def test_unreadable_inputs_are_unknown_never_ok_or_firing():
    assert _delivery(None)["state"] == "unknown"
    assert _delivery([])["state"] == "unknown"
    # An open PR whose checks could not be read is not "healthy".
    prs = [_pr(273, "OPEN", "2026-11-30T18:01:14Z"), MERGED_267]
    assert _delivery(prs, None, None)["state"] == "unknown"
    # …but a known discard still fires even when the open PR is unreadable.
    prs = [_pr(273, "OPEN", "2026-11-30T18:01:14Z"), _pr(272, "CLOSED", "2026-11-23T00:00:00Z")]
    assert _delivery(prs, None, None)["state"] == "firing"


def test_kind_is_absent_unless_asked_for_and_wired_through_the_cli(tmp_path, capsys):
    assert "retrain_delivery" not in alerts.classify(_health(), OK_RUN)
    prs = tmp_path / "prs.json"
    prs.write_text(json.dumps([_pr(272, "CLOSED", "2026-11-23T17:04:00Z"), MERGED_267]))
    empty = tmp_path / "empty.json"
    empty.write_text("")
    assert (
        alerts.main(
            [
                "--health",
                str(empty),
                "--train-run",
                str(empty),
                "--retrain-prs",
                str(prs),
                "--retrain-open",
                str(empty),
                "--retrain-runs",
                str(empty),
            ]
        )
        == 0
    )
    out = json.loads(capsys.readouterr().out)
    assert out["retrain_delivery"]["state"] == "firing"
    # Asked for but unreadable → present and unknown, not silently dropped.
    assert alerts.main(["--retrain-prs", str(empty)]) == 0
    assert json.loads(capsys.readouterr().out)["retrain_delivery"]["state"] == "unknown"
