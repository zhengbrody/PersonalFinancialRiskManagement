"""Classify the daily ML health probe into independent alert kinds.

Used by .github/workflows/ml-health.yml. Pure: takes the /api/v1/ml/health
response body (or nothing, when the probe failed) and the latest COMPLETED
train-regime run, and prints one JSON object

    {"<kind>": {"state": "firing"|"ok"|"unknown", "title": ..., "detail": ...}}

The workflow keeps ONE open issue per kind: firing → open or comment;
ok → close the open issue with a recovery comment; unknown → leave alone (a
kind we cannot judge today must neither page nor auto-resolve).

The serving box cannot know the training pipeline's outcome, so the pipeline
kind is judged here from the Actions API, not from the health payload.

``train_pipeline`` only says the train RUN finished. A run "succeeds" the moment
it opens its pull request, so it stays green while every retrain is thrown
away. ``retrain_delivery`` judges the other half — did a gated retrain actually
become mergeable and land — from the retrain PRs themselves. It exists because
three consecutive weekly retrains (2026-11-16/23/30) trained, passed the release
gate, opened a PR whose required checks never reported (the bot-opened PR's
``pull_request`` runs sat at "awaiting approval"), and were each closed as
superseded by the next run. Nothing fired until ``freshness`` did, 22 days in,
and it could only name the symptom.

    python scripts/ml_health_alerts.py --health health.json --train-run run.json \
        --retrain-prs prs.json --retrain-open open.json --retrain-runs runs.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

TITLES = {
    # Kept identical to the pre-dedupe title so an already-open issue is reused.
    "drift": "ML drift monitor FAILED (/api/v1/ml/health)",
    "endpoint": "ML health endpoint unreachable (/api/v1/ml/health)",
    "freshness": "ML model is stale (/api/v1/ml/health freshness)",
    "artifact": "ML serving artifact does not match the approved hash",
    "train_pipeline": "Train regime model workflow failed",
    "retrain_delivery": "Regime retrain PRs are not landing",
}

RETRAIN_BRANCH_PREFIX = "ml/retrain-"
# CI on a retrain PR takes minutes. A PR younger than this may simply not have
# reported yet; older than this with no checks at all, it never will unaided.
CHECKS_GRACE_HOURS = 6.0


def _kind(state: str, kind: str, detail: str) -> dict[str, str]:
    return {"state": state, "title": TITLES[kind], "detail": detail}


def _parse_ts(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    try:
        ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def retrain_delivery(
    prs: Any,
    open_detail: Any = None,
    runs: Any = None,
    *,
    now: Optional[datetime] = None,
) -> dict[str, str]:
    """Did the most recent gated retrain land, or is it stuck / being discarded?

    ``prs``          recent pull requests, any state (``gh pr list --state all``).
    ``open_detail``  ``gh pr view`` of the open retrain PR, for its check rollup.
    ``runs``         workflow runs on that PR's branch.

    Fires on any of:
      * a retrain PR was closed without merging since the last merged one — a
        trained, gated model was discarded (also true when a human closes one
        on purpose; that is still "not landing" until the next merge);
      * the open retrain PR is older than ``CHECKS_GRACE_HOURS`` and has no
        check results at all, so branch protection can never be satisfied;
      * its ``pull_request`` runs are ``action_required`` (awaiting approval).

    The second condition is the direct symptom and deliberately does not depend
    on WHY the checks are missing: the cause has already changed once.
    """
    kind = "retrain_delivery"
    if not isinstance(prs, list):
        return _kind("unknown", kind, "could not list pull requests")
    retrains = sorted(
        (
            p
            for p in prs
            if isinstance(p, dict)
            and str(p.get("headRefName", "")).startswith(RETRAIN_BRANCH_PREFIX)
        ),
        key=lambda p: str(p.get("createdAt", "")),
        reverse=True,
    )
    if not retrains:
        return _kind("unknown", kind, "no retrain pull requests found")

    open_pr = retrains[0] if retrains[0].get("state") == "OPEN" else None
    discarded: list[Any] = []
    for pr in retrains[1:] if open_pr else retrains:
        if pr.get("state") == "MERGED":
            break
        if pr.get("state") == "CLOSED":
            discarded.append(pr.get("number"))

    problems: list[str] = []
    if discarded:
        nums = ", ".join(f"#{n}" for n in sorted(n for n in discarded if n is not None))
        problems.append(
            f"{len(discarded)} gated retrain PR(s) closed without merging since the "
            f"last merge ({nums})"
        )

    checks_known = False
    if open_pr is not None:
        where = f"#{open_pr.get('number')} {open_pr.get('url', '')}".strip()
        if isinstance(open_detail, dict) and isinstance(open_detail.get("statusCheckRollup"), list):
            checks_known = True
            created = _parse_ts(open_detail.get("createdAt") or open_pr.get("createdAt"))
            age_h = (
                ((now or datetime.now(timezone.utc)) - created).total_seconds() / 3600.0
                if created
                else None
            )
            if (
                not open_detail["statusCheckRollup"]
                and age_h is not None
                and age_h >= CHECKS_GRACE_HOURS
            ):
                problems.append(
                    f"open retrain PR {where} has reported no checks after "
                    f"{age_h:.0f}h (merge state {open_detail.get('mergeStateStatus')}), "
                    "so it cannot be merged"
                )
        if isinstance(runs, list) and any(
            isinstance(r, dict)
            and r.get("event") == "pull_request"
            and r.get("conclusion") == "action_required"
            for r in runs
        ):
            problems.append(
                f"CI on {where} is awaiting approval — open the PR and choose "
                "'Approve and run workflows'"
            )

    if problems:
        return _kind("firing", kind, "; ".join(problems))
    if open_pr is not None and not checks_known:
        # An open PR whose checks we could not read is neither healthy nor broken.
        return _kind("unknown", kind, f"open #{open_pr.get('number')}: checks unreadable")
    if open_pr is not None:
        return _kind("ok", kind, f"open #{open_pr.get('number')} is reporting checks")
    return _kind("ok", kind, f"latest retrain PR #{retrains[0].get('number')} merged")


def classify(
    health: Optional[dict[str, Any]],
    train_run: Optional[dict[str, Any]],
    retrain: Optional[dict[str, Any]] = None,
) -> dict:
    out: dict[str, dict[str, str]] = {}
    data = (health or {}).get("data") if isinstance(health, dict) else None

    if not isinstance(data, dict):
        out["endpoint"] = _kind("firing", "endpoint", "probe failed or envelope had no data")
        for k in ("drift", "freshness", "artifact"):
            out[k] = _kind("unknown", k, "endpoint unavailable")
    else:
        out["endpoint"] = _kind("ok", "endpoint", "endpoint answered")
        status, overall = data.get("status"), data.get("overall_status")
        if status == "ok" and overall == "drift":
            out["drift"] = _kind("firing", "drift", "overall_status=drift")
        elif status == "ok" and overall in ("healthy", "watch"):
            out["drift"] = _kind("ok", "drift", f"overall_status={overall}")
        else:
            out["drift"] = _kind("unknown", "drift", f"status={status} overall={overall}")

        fresh = data.get("freshness") or {}
        fstate = fresh.get("status")
        fdetail = (
            f"age_days={fresh.get('age_days')} threshold_days={fresh.get('threshold_days')} "
            f"trained_at={fresh.get('trained_at')}"
        )
        if fstate == "stale":
            out["freshness"] = _kind("firing", "freshness", fdetail)
        elif fstate == "fresh":
            out["freshness"] = _kind("ok", "freshness", fdetail)
        else:
            out["freshness"] = _kind("unknown", "freshness", fdetail)

        art = data.get("approved_artifact") or {}
        match = art.get("match")
        adetail = (
            f"loaded={art.get('loaded_sha256')} approved={art.get('approved_sha256')} "
            f"source={art.get('approved_source')}"
        )
        if match is False:
            out["artifact"] = _kind("firing", "artifact", adetail)
        elif match is True:
            out["artifact"] = _kind("ok", "artifact", adetail)
        else:
            out["artifact"] = _kind("unknown", "artifact", adetail)

    if not isinstance(train_run, dict) or not train_run.get("conclusion"):
        out["train_pipeline"] = _kind("unknown", "train_pipeline", "no completed run found")
    else:
        conclusion = train_run["conclusion"]
        detail = f"latest completed run: {conclusion} {train_run.get('url', '')}".strip()
        state = "ok" if conclusion == "success" else "firing"
        out["train_pipeline"] = _kind(state, "train_pipeline", detail)

    # Omitted entirely when the caller did not ask (keeps older invocations
    # byte-identical); an asked-for but unreadable input is `unknown`, above.
    if retrain is not None:
        out["retrain_delivery"] = retrain_delivery(
            retrain.get("prs"), retrain.get("open"), retrain.get("runs"), now=retrain.get("now")
        )
    return out


def _load(path: Optional[str]) -> Optional[Any]:
    if not path:
        return None
    try:
        text = Path(path).read_text().strip()
        return json.loads(text) if text else None
    except (OSError, ValueError):
        return None


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--health")
    parser.add_argument("--train-run")
    parser.add_argument("--retrain-prs")
    parser.add_argument("--retrain-open")
    parser.add_argument("--retrain-runs")
    args = parser.parse_args(argv)
    train = _load(args.train_run)
    if isinstance(train, list):  # `gh run list --json` returns a list
        train = train[0] if train else None
    retrain = None
    if args.retrain_prs is not None:
        retrain = {
            "prs": _load(args.retrain_prs),
            "open": _load(args.retrain_open),
            "runs": _load(args.retrain_runs),
        }
    print(json.dumps(classify(_load(args.health), train, retrain)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
