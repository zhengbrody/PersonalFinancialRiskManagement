"""End-to-end proof of rule #6: low-quality data cannot produce a high-confidence
conclusion on ANY of the four surfaces (score, risk report, research, Copilot).

These exercise each surface's real builder/gate — not just the shared helper —
so a regression that bypasses the enforcement on one surface is caught."""

from __future__ import annotations

import types

import pandas as pd

import backend.app.schemas.research as R
from backend.app.api.v1 import risk as risk_api
from backend.app.schemas.confidence import DataConfidence
from backend.app.schemas.copilot2 import EvidenceItem
from backend.app.schemas.risk_explain import RiskExplainInput
from backend.app.services import confidence as C
from backend.app.services import copilot_router, research_factpack, risk_explain
from backend.app.services.account_valuation import value_account
from backend.tests.market_rows import LAST_CLOSE, NOON, latest_rows


def _metrics(**kw):
    base = dict(
        data_coverage=1.0,
        observations=250,
        data_quality=0.9,
        dropped_tickers=[],
    )
    base.update(kw)
    return types.SimpleNamespace(**base)


def _frame(days: int) -> pd.DataFrame:
    idx = pd.date_range("2025-01-01", periods=days, freq="D")
    return pd.DataFrame({"SPY": range(days)}, index=idx)


# ── SCORE ─────────────────────────────────────────────────────────────────────
def test_score_confidence_low_data_is_low_not_high():
    # 15 observations, 40% price coverage, one dropped ticker → thin.
    dc = risk_api._score_data_confidence(
        _metrics(observations=15, data_quality=0.25),
        {"by_ticker": {"AAPL": "yfinance"}, "missing": []},
        _frame(15),
        C.PriceCoverage(2, {"XYZ": "insufficient_history"}, 0.4),
        reason_codes=[],
    )
    assert dc.label == "low"
    assert dc.directional_allowed is False  # critical coverage < 40%
    assert dc.conviction_cap == "none"


def test_score_confidence_full_data_is_high():
    dc = risk_api._score_data_confidence(
        _metrics(),
        {"by_ticker": {"AAPL": "massive", "MSFT": "massive"}, "missing": []},
        _frame(250),
        C.PriceCoverage(2, {}, 1.0),
        reason_codes=[],
    )
    assert dc.label == "high"
    assert dc.directional_allowed is True


def _coverage(holdings, closes, *, options=None, sources=None, short=()):
    rows = latest_rows(
        pd.DataFrame(closes, index=pd.bdate_range(end=LAST_CLOSE, periods=2)), closes
    )
    value = value_account(
        holdings,
        prices={row.ticker: row for row in rows},
        option_values=options or {},
        cash=0.0,
        margin_loan=0.0,
        now=NOON,
    )
    return C.price_coverage(value, sources or dict.fromkeys(closes, "yfinance"), short)


BOOK = {"AAA": {"shares": 30}, "BBB": {"shares": 10}}


def test_coverage_counts_holdings_and_money_separately():
    """BBB is one of two holdings and 1,000 of 4,000 dollars."""
    got = _coverage(BOOK, {"AAA": [100.0, 100.0], "BBB": [100.0, 100.0]}, short=["BBB"])
    assert (got.covered, got.holdings, got.by_count) == (1, 2, 0.5)
    assert got.by_value == 0.75
    assert got.missing == {"BBB": "insufficient_history"}
    assert got.reasons() == []


def test_a_holding_without_a_price_makes_the_share_of_money_unknown():
    got = _coverage(BOOK, {"AAA": [100.0, 100.0]})
    assert (got.by_count, got.by_value, got.missing) == (0.5, None, {"BBB": "empty"})
    assert [r.code for r in got.reasons()] == ["value_coverage_unknown"]


def test_an_option_without_a_price_is_a_holding_too():
    holdings = {
        "AAA": {"shares": 30},
        "C1": {"asset_type": "option", "shares": 1, "option_side": "long"},
    }
    closes = {"AAA": [100.0, 100.0]}
    unknown = _coverage(holdings, closes, options={"C1": None})
    assert (unknown.by_count, unknown.by_value) == (0.5, None)
    marked = _coverage(holdings, closes, options={"C1": 500.0})
    assert (marked.by_count, marked.by_value, marked.missing) == (1.0, 1.0, {})


def test_a_source_is_as_old_as_its_oldest_ticker():
    prov = {
        "by_ticker": {"AAPL": "yfinance", "OLD": "yfinance"},
        "as_of": {"AAPL": "2026-12-15", "OLD": "2026-12-01"},
        "stale": {"OLD": "last price is from 2026-12-01"},
        "fetched_at": {"AAPL": NOON, "OLD": None},
        "basis": {"AAPL": "adjusted_close", "OLD": "adjusted_close"},
        "missing": ["GONE"],
    }
    coverage = C.PriceCoverage(3, {"GONE": "empty"}, None)
    dc = risk_api._score_data_confidence(_metrics(), prov, _frame(250), coverage, reason_codes=[])
    (row,) = dc.sources
    assert (row.as_of, row.stale, row.note) == (
        "2026-12-01",
        True,
        "Behind the last session: OLD",
    )
    assert row.coverage == 0.667 and row.fetched_at == NOON.isoformat()
    assert dc.conviction_cap == "low"

    out = risk_api._price_provenance(prov, _frame(250), coverage)
    details = {d.ticker: d for d in out.details}
    assert details["OLD"].problem == "last price is from 2026-12-01"
    assert details["GONE"].source is None and "no source" in details["GONE"].problem
    assert details["AAPL"].basis == "adjusted_close" and details["AAPL"].problem is None
    assert (out.count_coverage, out.value_coverage) == (0.6667, None)


# ── RISK REPORT ───────────────────────────────────────────────────────────────
def test_report_confidence_missing_benchmark_and_short_history():
    dc = risk_api._report_data_confidence(
        {"by_ticker": {"AAPL": "yfinance"}, "missing": ["MSFT", "GOOG"]},
        _frame(20),
        C.PriceCoverage(3, {"MSFT": "empty", "GOOG": "empty"}, None),
        notes=["Benchmark data was unavailable — the stress test assumed market beta (1.0)."],
    )
    assert dc.label in ("low", "medium")
    assert dc.conviction_cap != "high"  # thin history + missing benchmark caps it
    assert any(r.code == "missing_benchmark_beta" for r in dc.reason_codes)


# ── RESEARCH VERDICT ──────────────────────────────────────────────────────────
def _factpack(critical_cov: float) -> R.FactPack:
    return R.FactPack(
        ticker="TST",
        name="Test Co",
        data_quality=R.DataQuality(
            coverage=critical_cov,
            sources=[
                R.SourceRef(field="profile", source="fmp", coverage=critical_cov),
                R.SourceRef(field="fundamentals", source="fmp", coverage=critical_cov),
            ],
            warnings=[],
        ),
    )


def test_research_verdict_low_critical_gives_no_directional_rating():
    v = research_factpack.build_verdict(_factpack(0.25), llm_callable=None)
    assert v.rating == "Insufficient data"
    assert v.conviction == "none"
    assert v.data_confidence.directional_allowed is False


def test_research_verdict_llm_cannot_exceed_data_ceiling():
    # medium-coverage data → the LLM claiming "high" is capped down.
    def fake_llm(**kw):
        return '{"rating":"Strong","conviction":"high","summary":"s","dimensions":[]}'

    v = research_factpack.build_verdict(_factpack(0.6), llm_callable=fake_llm)
    assert v.conviction in ("none", "low")  # 40–70% critical → cap at low
    assert v.data_confidence.conviction_cap in ("none", "low")


def test_research_noncritical_gap_does_not_cap_complete_core_facts():
    fp = R.FactPack(
        ticker="TST",
        data_quality=R.DataQuality(
            coverage=0.86,
            sources=[
                R.SourceRef(field="profile", source="fmp", coverage=1.0),
                R.SourceRef(field="fundamentals", source="fmp", coverage=1.0),
                R.SourceRef(field="news", source="unavailable", coverage=0.0),
            ],
            warnings=["news_empty"],
        ),
    )
    v = research_factpack.build_verdict(fp, llm_callable=None)
    assert v.data_confidence.critical_coverage == 1.0
    assert v.data_confidence.missing[0].field == "news"
    assert v.data_confidence.missing[0].critical is False
    assert v.data_confidence.conviction_cap == "high"


def test_research_stale_factpack_is_visible_and_caps_conviction():
    fp = _factpack(1.0)
    fp.cache = R.CacheProvenance(stale=True, fetched_at="2026-07-01T00:00:00Z")
    v = research_factpack.build_verdict(fp, llm_callable=None)
    assert v.data_confidence.stale is True
    assert v.data_confidence.conviction_cap == "low"


# ── COPILOT ───────────────────────────────────────────────────────────────────
def test_copilot_no_evidence_is_not_directional():
    dc = copilot_router._answer_confidence([])
    assert dc.conviction_cap == "none"
    assert dc.directional_allowed is False


def test_copilot_only_soft_evidence_caps_conviction():
    # glossary/reference only (no hard computed/provider facts) → not directional.
    ev = [
        EvidenceItem(label="Sharpe def", value="…", source="glossary"),
        EvidenceItem(label="Neutral band", value="…", source="reference"),
    ]
    dc = copilot_router._answer_confidence(ev)
    assert dc.directional_allowed is False


def test_copilot_hard_evidence_can_be_directional():
    ev = [EvidenceItem(label=f"m{i}", value="1", source="engine") for i in range(4)]
    dc = copilot_router._answer_confidence(ev)  # no grounding floor → trusts evidence
    assert dc.directional_allowed is True
    assert dc.conviction_cap == "high"


def test_copilot_thin_grounding_data_is_not_directional():
    # All-engine evidence but the portfolio score itself is low-quality (thin
    # history) — the quality_floor clamps critical coverage, so NO directional
    # answer. This is the review's HIGH: evidence source-mix alone must not gate.
    ev = [EvidenceItem(label=f"m{i}", value="1", source="engine") for i in range(4)]
    dc = copilot_router._answer_confidence(ev, quality_floor=0.25)
    assert dc.directional_allowed is False
    assert dc.conviction_cap == "none"


# ── RISK EXPLAIN GATE ─────────────────────────────────────────────────────────
def test_risk_explain_gates_directional_on_low_confidence():
    dc = DataConfidence(
        label="low",
        confidence=0.2,
        overall_coverage=0.3,
        critical_coverage=0.25,
        directional_allowed=False,
        conviction_cap="none",
    )
    out = risk_explain.render_template(
        risk_explain.build_skeleton(
            RiskExplainInput(source="score", overall_score=700, data_confidence=dc)
        )
    )
    assert out.directional_allowed is False
    assert out.confidence_label == "low"
    assert any("provisional" in c.lower() for c in out.caveats)
