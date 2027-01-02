# Retraining Runbook — Risk-Today Regime Classifier

_Applies to `backend/app/ml/` · artifact `regime_model.joblib` + `regime_meta.json` + `regime_reference.json` (+ the walk-forward `validation_report.json` that the public model card reads)_

## When to retrain

| Trigger | Source |
|---|---|
| **Scheduled** — every Monday 06:00 UTC | `train-regime.yml` (automatic: trains, regenerates the walk-forward validation report from the same cached data, runs the release gate + model-card contract, then opens an `ml/retrain-*` PR — never a direct push, never auto-merged) |
| **Drift** — `GET /api/v1/ml/health` shows `overall_status: drift` | daily `ml-health.yml` cron / Sentry "ML drift" warning — **investigate first, don't reflex-retrain** (see below) |
| **Watch** — `overall_status: watch` | look, don't act — see the measured operating point below |
| **sklearn upgrade** — `sklearn_match: false` in `/ml/health` | dependency bumps (the pickle is pinned to `scikit-learn>=1.8,<1.9`) |
| **Label/threshold change** — editing `labels.py` bands | must change `labels.py` AND `configs/risk_today.yaml` together (the config loader enforces the match) |

### Measured operating point (replayed on all 684 in-sample windows)

Honest base rates, so real alerts aren't discounted as noise:

- Per feature, `watch` fires on ~10% of windows and `drift` on ~1% **by
  construction** (p90/p99 thresholds).
- The OVERALL status is the worst of 16 channels, so composite rates are much
  higher: **watch-or-worse on 60.8% of historical windows — watch is the modal
  state, not an anomaly.** Overall `drift` fired on **7.75% (53/684)**,
  clustered in multi-week episodes across 2013 · 2015 · 2017 · 2019 · 2020 ·
  2021 · 2022 · 2023 — i.e. a red cron day means "this market window is
  extreme vs the training era" and tends to arrive in clusters during genuine
  regime breaks, a few times a year at most.

### What a drift alert means (and doesn't)

Statuses are judged against a **self-calibrated null**: `drift` = the live
120-day window's PSI exceeds the 99th percentile of all historical 120-day
training-window PSIs for that feature. So it means "the market looks more
unlike the training era than ~99% of the windows the model trained across" —
NOT necessarily that the model is broken, and NOT a signal loop where
retraining mechanically clears it:

1. **Look at which features drifted, and through which channel.** Each
   feature can flag via its calibrated PSI (shape unusual vs the training
   era) or via `oob_frac > 0.25` (a quarter of the window sits OUTSIDE the
   training min/max — PSI saturates there and can't see how far; for
   persistently trending features like `yield_slope`/`vol_63d`, whose
   calibrated p99 equals the PSI ceiling, out-of-band is the ONLY drift
   path). A rates feature alone → the macro environment moved; the model may
   still rank vol risk fine (check `elevated_risk_auc` on the next validation
   run). Most features at once → the world genuinely changed; retrain so the
   reference (and the model) include the new regime.
2. **Retraining helps only if the new regime enters the training window** —
   it does (the window is anchored to today), so a retrain folds the drifted
   period into both model and reference. If drift persists AFTER a retrain,
   do not loop: that means the CURRENT window is extreme even within a
   training set that contains it — escalate to reading the validation report
   instead of retraining again.

## Landing the weekly retrain PR

The scheduled run ends by opening a pull request. **Opening it is not landing
it**: the model only changes in production after that PR is merged and the
merge is deployed.

Only the PR's own `pull_request` CI runs satisfy the required checks. The
`ci.yml` / `contract.yml` runs the workflow also dispatches on the branch are
an early signal on the commit; they have never counted towards the merge gate
(every merged retrain PR's nine checks came from `pull_request` runs, and the
PRs that had only green dispatched runs stayed `BLOCKED` with no checks).

| Mode | What you do each week |
|---|---|
| `RETRAIN_PR_TOKEN` secret **not set** (default) | Open the PR, choose **Approve and run workflows**, wait for green, merge. The PR body says so. |
| `RETRAIN_PR_TOKEN` secret **set** | CI runs unprompted. Review and merge. |

`RETRAIN_PR_TOKEN` is a fine-grained personal access token restricted to this
repository with **Pull requests: read and write** and nothing else. It is used
for exactly one call (`gh pr create`); the branch push and everything else stay
on `GITHUB_TOKEN`. Fine-grained tokens expire — when it does, the run fails and
opens an issue saying so (the issue is filed with `GITHUB_TOKEN`, not the
expired token).

If a retrain PR is left alone, the next weekly run closes it as superseded and
its trained, gated model is discarded. `ml-health` reports this as
**"Regime retrain PRs are not landing"** (`retrain_delivery`): it fires when a
retrain PR was closed unmerged since the last merge, when the open one has
reported no checks six hours after opening, or when its CI is awaiting
approval. It closes itself once a retrain PR merges. Before this check existed
the only signal was `freshness`, 21 days later — which is how the 2026-11-16,
-23 and -30 retrains were all lost before anyone was told.

**If a required check fails on the retrain PR, first see whether `main` passes
the same check today.** A test that depends on the date can turn `main` red with
nobody touching it, and the retrain PR then fails for the same reason: its
waiting runs use the code of the day it was opened, so approving or re-running
them does not help. Fix `main` first, then choose **Update branch** on the PR so
that it gets new runs. If the next weekly run is due sooner, leave the PR: it is
replaced by one that starts from the fixed `main`.

## How to retrain (locally, reproducible)

```bash
pip install -r requirements.txt -r backend/requirements-backend.txt \
            -r backend/app/ml/requirements-train.txt
python -m backend.app.ml.train --config backend/app/ml/configs/risk_today.yaml \
                               --cache-dir .cache/ml
python -m backend.app.ml.validate --config backend/app/ml/configs/risk_today.yaml \
                                  --cache-dir .cache/ml   # regenerate the honest report
mlflow ui --backend-store-uri mlruns/                      # inspect the run
```

Bump `model_version` in the config (semantic: `regime-vMAJOR.MINOR.PATCH`)
whenever features, labels, hyperparameters, or the training window policy
change — not for a routine data refresh.

## Pre-commit checklist

1. `regime_meta.json` sanity: `elevated_risk_auc` in a familiar band (~0.7);
   `class_distribution` has no empty class; `sklearn_version` matches the pin.
2. Validation report regenerated (`validation_report.json` + `docs/ml/validation_report.md`
   + the reliability PNG) from the SAME `--cache-dir` snapshot as training.
   The weekly workflow does this automatically; by hand, run the `validate`
   command above. The served card's headline (beats / does not beat the
   persistence baseline) and `test_model_card.py`'s expectations are derived
   from that JSON, so nothing needs hand-editing when the numbers move — but
   read the headline anyway. `test_model_card.py` also enforces the public
   quality floor on the regenerated report (hold-out size ≥ 500, elevated-risk
   AUC ≥ 0.70, Brier below the base-rate reference) and fails the run if a
   fresh report drops below it.
3. `pytest backend/tests/test_ml_regime.py backend/tests/test_ml_train_repro.py -q`
   (the inference-schema test exercises the NEW artifact).
4. Commit `regime_model.joblib + regime_meta.json + regime_reference.json`
   together — the reference must describe the SAME training run as the model,
   or `/ml/health` compares live data against a stale distribution. Commit the
   validation report (json + md + png) with them for the same reason: the model
   card must describe the fit that ships. `regime_provenance.json` records the
   sha256 of the validation report alongside the model artifacts.

## Rollback

The artifact trio is plain files in git: `git checkout <last-good-sha> --
backend/app/ml/artifacts/` and redeploy (or let the weekly train overwrite).
The serving layer fail-softs to the vol-bucket heuristic if the artifact is
unloadable, so a bad artifact degrades the label source — it never 500s.

## Post-deploy verification

```bash
curl -s https://mindmarket.app/api/v1/ml/regime  | jq '.data | {regime, source, model_version}'
curl -s https://mindmarket.app/api/v1/ml/health | jq '.data | {status, overall_status, model_version, data_as_of}'
```

Expect `source: "model"`, the new `model_version`, and `overall_status:
"healthy"` or `"watch"` right after a retrain — the live window is one of the
calibration windows, so it sits inside the null by construction (it can still
land in a feature's top decile → watch; that is normal). A `drift` reading
immediately after a retrain is the escalation case in "What a drift alert
means" above.
