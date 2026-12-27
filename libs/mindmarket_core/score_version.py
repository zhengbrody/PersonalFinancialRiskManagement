"""The SINGLE source of truth for the Health Score methodology version.

This string identifies the exact methodology — the three dimension weights, the
scoring thresholds, the risk-preference targets, the history window, benchmark,
risk-free rate, leverage/cash/options handling, and the missing-data
stabilization — that produced a score. It is stamped onto every score response,
every snapshot, the weekly digest, and exported reports so a number is always
auditable back to the rules that made it.

RULES (do not skip):
  * Bump this version WHENEVER a threshold, weight, or formula in the scoring
    methodology changes — i.e. any edit to `portfolio_scoring.py`'s
    `_DIM_WEIGHTS`, `RISK_TARGETS`, the Sharpe / drawdown / VaR score cutoffs,
    the stabilization constants, or the roll-up formula. A math change without a
    version bump makes historical comparisons silently wrong.
  * When you bump it, ADD a `SCORE_VERSION_CHANGELOG` entry describing what
    changed and why. The public methodology page renders this changelog.
  * An entry may repeat the current version when only the DESCRIPTION was wrong
    and no stored score could have come out differently. Say so in the entry.
  * Two snapshots with DIFFERENT versions are NOT directly comparable, unless the
    earlier one provably comes out the same (see `is_comparable`) — the
    "what changed?" engine refuses to express a cross-version delta as a market
    or holdings move (see `services/score_changes.py`).

Semantic versioning: MAJOR = the 0..1000 scale or a dimension's meaning changed
(old scores not comparable at all); MINOR = a threshold/weight/formula changed
(scores shift, trend still meaningful within a version); PATCH = a
non-scoring/stabilization or wording fix that cannot move a score.

`context_cache.RISK_ENGINE_VERSION` is aliased to this value so the deterministic
risk-score cache invalidates automatically on any methodology bump — the cache
key and the audit label are ONE constant, never maintained separately.
"""

from __future__ import annotations

from typing import Any, Mapping

# ── the one constant everything references ──────────────────────────────────
SCORE_VERSION = "mindmarket-score-v1.1.0"

# Sentinel written to snapshots whose methodology predates versioning (or whose
# provenance can't be proven). NOT the current version — we never fake it.
LEGACY_SCORE_VERSION = "legacy"


# ── changelog (newest first) — rendered on /methodology/health-score ─────────
SCORE_VERSION_CHANGELOG: list[dict[str, str]] = [
    {
        "version": "mindmarket-score-v1.1.0",
        "date": "2026-12-26",
        "summary": (
            "A holding listed less than a year ago no longer shortens the whole account's "
            "history. For the days before it was listed, your other holdings stand in for "
            "it, scaled to how much the account has moved since. It counts from 30 trading "
            "days, before about 100. Until now an account with a new listing was scored on "
            "the days since then only, which could leave out an earlier fall. Accounts "
            "without one keep the same score."
        ),
    },
    {
        "version": "mindmarket-score-v1.0.0",
        "date": "2026-12-26",
        "summary": (
            "Correction to this page; no account's score changed. We used to say Risk "
            "Match was 65% volatility and 35% beta. Scores of signed-in accounts have "
            "only ever used volatility. Beta against SPY is now measured and shown next "
            "to the score, and is not part of it."
        ),
    },
    {
        "version": "mindmarket-score-v1.0.0",
        "date": "2026-07-10",
        "summary": (
            "First versioned methodology. No math change from the prior "
            "unversioned scores — this release only makes the methodology "
            "auditable (dimensions 0.35 / 0.35 / 0.30, risk-preference vol/beta "
            "targets, Sharpe/drawdown/daily-VaR thresholds, 365-day history, SPY "
            "benchmark, 4.5% risk-free rate, leverage/cash/options handling, and "
            "missing-data stabilization are all captured under this label)."
        ),
    },
]


# v1.1.0 changed only accounts with a holding listed inside the window. Such a holding
# cost every v1.0.0 score at least five of the year's 248 or more daily returns.
_WHOLE_WINDOW_OBS = 247


def _same_under_v1_1(quality: Mapping[str, Any] | None) -> bool:
    """Would v1.1.0 have given this v1.0.0 snapshot the same score?"""
    q = quality or {}
    return not q.get("dropped_tickers") and (q.get("observations") or 0) >= _WHOLE_WINDOW_OBS


def is_comparable(
    earlier: object, later: object, *, earlier_quality: Mapping[str, Any] | None = None
) -> bool:
    """Two snapshots are directly comparable only when the rules that produced them
    give the same score: the SAME methodology version, or a change of version that
    ``earlier_quality`` (the snapshot's ``data_quality``) proves did not touch the
    earlier one. A missing / legacy / unknown version is never treated as comparable
    (we can't prove it matches the current rules)."""
    a = str(earlier or "").strip()
    b = str(later or "").strip()
    if not a or not b:
        return False
    if a == LEGACY_SCORE_VERSION or b == LEGACY_SCORE_VERSION:
        return False
    if (a, b) == ("mindmarket-score-v1.0.0", "mindmarket-score-v1.1.0"):
        return _same_under_v1_1(earlier_quality)
    return a == b
