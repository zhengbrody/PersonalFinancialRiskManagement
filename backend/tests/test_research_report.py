"""Research report: every section present and filled from the engines, fail-soft."""

from __future__ import annotations

from types import SimpleNamespace as NS

from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.schemas.research import DataProvenanceItem, FactPack, MissingDataItem
from backend.app.services import (
    research_dcf,
    research_earnings,
    research_factpack,
    research_financials,
    research_peers,
    research_thesis,
)
from backend.app.services import (
    research_report as rr,
)

REQUIRED = {
    "snapshot",
    "exec_summary",
    "financials",
    "dcf",
    "peers",
    "earnings",
    "risks",
    "monitoring",
    "provenance",
}


def _mock_all(monkeypatch, *, empty=False):
    if empty:
        for mod, fn in [
            (research_financials, "build_research_fact_pack"),
            (research_factpack, "build_fact_pack_cached"),
            (research_dcf, "build_dcf"),
            (research_peers, "build_peer_comparison"),
            (research_earnings, "build_earnings_comparison"),
            (research_thesis, "build_thesis"),
        ]:
            monkeypatch.setattr(mod, fn, lambda *a, **k: None)
        return

    monkeypatch.setattr(
        research_financials,
        "build_research_fact_pack",
        lambda t: NS(
            snapshot=NS(
                name="Apple Inc.", sector="Tech", industry="Devices", price=200.0, market_cap=3e12
            ),
            confidence_label="high",
            data_confidence=0.84,
            as_of="2024-12-28",
            quarters=[
                NS(
                    period="2024-Q4",
                    revenue=120e9,
                    gross_margin=0.45,
                    operating_margin=0.30,
                    net_margin=0.25,
                    eps=2.4,
                )
            ],
            trend=NS(ttm_revenue=450e9, revenue_yoy=0.06, revenue_qoq=0.02, eps_yoy=0.1),
            provenance=[DataProvenanceItem(dataset="income_quarterly", source="fmp", coverage=1.0)],
            missing_data=[
                MissingDataItem(dataset="income_quarterly", reason="insufficient_history")
            ],
        ),
    )
    monkeypatch.setattr(
        research_factpack,
        "build_fact_pack_cached",
        lambda t: FactPack(
            ticker=t,
            beta=1.8,
            drivers=["Strong returns on equity (50%)"],
            risk_flags=["High market sensitivity (beta 1.8)"],
        ),
    )
    monkeypatch.setattr(
        research_dcf,
        "build_dcf",
        lambda t, *a, **k: NS(
            valid=True,
            current_price=200.0,
            upside_pct=-0.5,
            inputs=NS(
                wacc=NS(value=0.096, source_type="derived"),
                terminal_growth=NS(value=0.025, source_type="default"),
                tax_rate=NS(value=0.18, source_type="derived"),
                net_debt=NS(value=4e10, source_type="reported"),
                diluted_shares=NS(value=1.5e10, source_type="reported"),
                provenance=[],
                missing_data=[],
            ),
            scenarios=[
                NS(name="bear", implied_value_per_share=75.0),
                NS(name="base", implied_value_per_share=98.0),
                NS(name="bull", implied_value_per_share=135.0),
            ],
        ),
    )
    monkeypatch.setattr(
        research_peers,
        "build_peer_comparison",
        lambda t, **k: NS(
            peer_source="fmp",
            rows=[
                NS(
                    ticker="AAPL",
                    is_subject=True,
                    market_cap=3e12,
                    revenue_growth=0.06,
                    net_margin=0.25,
                    pe=34.0,
                    ev_ebitda=22.0,
                ),
                NS(
                    ticker="MSFT",
                    is_subject=False,
                    market_cap=3e12,
                    revenue_growth=0.15,
                    net_margin=0.36,
                    pe=33.0,
                    ev_ebitda=24.0,
                ),
            ],
            missing_data=[
                MissingDataItem(dataset="peers", reason="empty"),
                MissingDataItem(dataset="subject.net_margin", reason="empty"),
            ],
        ),
    )
    monkeypatch.setattr(
        research_earnings,
        "build_earnings_comparison",
        lambda t: NS(
            as_of="2024-12-28",
            periods=[
                NS(
                    period="2024-Q4",
                    revenue=120e9,
                    revenue_yoy=0.06,
                    eps=2.4,
                    eps_yoy=0.1,
                    revenue_beat=None,
                    revenue_surprise_pct=None,
                    eps_beat=True,
                    eps_surprise_pct=0.03,
                )
            ],
            summary=NS(headline="Revenue +6% YoY"),
            transcript=NS(available=True, fiscal_year=2024, quarter=4, date="2025-02-01"),
            provenance=[],
            missing_data=[],
        ),
    )


def test_report_shows_an_eps_beat_and_whole_share_counts(monkeypatch):
    _mock_all(monkeypatch)
    html = rr.build_analyst_report("AAPL").html
    assert "<th>EPS vs estimate</th>" in html and "<td>Beat</td>" in html
    assert "15,000,000,000" in html


def test_a_blank_in_the_peer_table_is_not_a_missing_company_figure(monkeypatch):
    _mock_all(monkeypatch)
    html = rr.build_analyst_report("AAPL").html
    assert "Similar companies: not available" in html
    assert "Net margin: not available" not in html


def test_report_includes_all_required_sections(monkeypatch):
    _mock_all(monkeypatch)
    out = rr.build_analyst_report("AAPL")
    keys = {s.key for s in out.sections}
    assert REQUIRED <= keys
    # deterministic content rendered
    assert "Apple Inc." in out.html and "Executive summary" in out.html
    assert (
        "Valuation model" in out.html
        and "Peer comparison" in out.html
        and "Earnings analysis" in out.html
    )
    # the summary is the real bull and bear points, not an empty placeholder
    assert next(s for s in out.sections if s.key == "exec_summary").included
    assert "Our base case values the shares at $98, 51% below the $200 price" in out.html
    assert "Revenue grew 6% from a year earlier in 2024-Q4" in out.html
    assert out.html.count("High market sensitivity (beta 1.8)") == 2  # bear point, warnings
    # always-present disclaimer + timestamps
    assert "not financial advice" in out.html.lower()
    assert out.generated_at and out.as_of == "2024-12-28"
    # provenance appendix carries the deterministic items
    assert any(p.dataset == "income_quarterly" for p in out.provenance.items)
    assert "Quarterly results: shorter history than usual" in out.html


def test_report_failsoft_when_engines_empty(monkeypatch):
    _mock_all(monkeypatch, empty=True)
    out = rr.build_analyst_report("ZZZ")  # must not raise
    keys = {s.key for s in out.sections}
    assert REQUIRED <= keys  # every section still present (with "unavailable" notes)
    assert "not financial advice" in out.html.lower()
    # the unavailable sections are flagged included=False
    assert any(s.included is False for s in out.sections)


def test_report_does_not_call_missing_checks_good_news(monkeypatch):
    _mock_all(monkeypatch)
    monkeypatch.setattr(
        research_factpack, "build_fact_pack_cached", lambda t: FactPack(ticker=t, drivers=[])
    )
    html = rr.build_analyst_report("AAPL").html
    assert "There is not enough data to judge the risks." in html
    monkeypatch.setattr(
        research_factpack, "build_fact_pack_cached", lambda t: FactPack(ticker=t, beta=1.0)
    )
    assert "None of our checks raised a warning." in rr.build_analyst_report("AAPL").html


def test_report_uses_plain_words(monkeypatch):
    _mock_all(monkeypatch)
    text = rr.build_analyst_report("AAPL").html.lower()
    for word in ("deterministic", "income_quarterly", "insufficient_history", "provenance"):
        assert word not in text


def test_report_endpoint_requires_auth():
    client = TestClient(create_app())
    assert client.get("/api/v1/research/AAPL/report").status_code == 401
