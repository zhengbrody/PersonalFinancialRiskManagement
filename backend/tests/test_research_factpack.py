"""Research 2.0 — FactPack composition + derived signals + verdict + endpoints.

The FMP provider is monkeypatched (offline); yfinance fallback is injected.
"""

from __future__ import annotations

import inspect

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.schemas import research as R
from backend.app.services import research_factpack as rf
from backend.app.services.providers import fmp_provider as fp


@pytest.fixture(autouse=True)
def _no_network_enrich(monkeypatch):
    """yfinance enrichment is now ALWAYS on; stub it to {} by default so offline
    tests don't hit the network. Tests that want the merge pass their own
    yf_enricher explicitly."""
    monkeypatch.setattr(rf, "_cached_enrich", lambda tk: {})
    monkeypatch.setattr(
        fp, "get_financial_statements", lambda tk, **k: fp.ProviderResult(data=None)
    )
    rf.reset_enrich_cache()


def _pr(model_or_list, *, source="fmp", as_of="2025-12-31", coverage=1.0, warnings=None):
    return fp.ProviderResult(
        data=model_or_list, source=source, as_of=as_of, coverage=coverage, warnings=warnings or []
    )


@pytest.fixture
def fmp_full(monkeypatch):
    """A fully-covered FactPack from FMP (no yfinance fallback needed)."""
    monkeypatch.setattr(
        fp,
        "get_profile",
        lambda t: _pr(
            fp.CompanyProfile(
                ticker=t,
                name="Apple Inc.",
                sector="Technology",
                industry="Consumer Electronics",
                market_cap=3.2e12,
                price=200.0,
                beta=1.2,
                currency="USD",
            )
        ),
    )
    monkeypatch.setattr(
        fp,
        "get_fundamentals",
        lambda t: _pr(
            fp.Ratios(
                pe=30.0,
                forward_pe=27.0,
                ps=8.0,
                net_margin=0.25,
                roe=0.5,
                fcf_yield=0.06,
                debt_to_equity=1.5,
                current_ratio=1.1,
            )
        ),
    )
    monkeypatch.setattr(
        fp,
        "get_growth",
        lambda t: _pr(
            [
                fp.GrowthRow(period="2022", revenue=100.0, eps=4.0),
                fp.GrowthRow(period="2023", revenue=120.0, eps=5.0),
                fp.GrowthRow(period="2024", revenue=150.0, eps=6.5),
            ]
        ),
    )
    monkeypatch.setattr(
        fp,
        "get_analyst",
        lambda t: _pr(
            fp.AnalystConsensus(
                target_low=180, target_consensus=260, target_high=300, num_analysts=30, rating="Buy"
            )
        ),
    )
    monkeypatch.setattr(
        fp,
        "get_peers",
        lambda t: _pr(
            [
                fp.PeerRow(ticker="MSFT", pe=35.0, ps=12.0, net_margin=0.34, roe=0.4),
                fp.PeerRow(ticker="GOOGL", pe=25.0, ps=6.0, net_margin=0.27, roe=0.28),
            ]
        ),
    )
    monkeypatch.setattr(
        fp,
        "get_news",
        lambda t, limit=6: _pr(
            [
                fp.NewsItem(
                    title="Apple ships new chip",
                    site="Reuters",
                    published="2026-06-01",
                    url="http://x",
                    snippet="...",
                ),
            ]
        ),
    )
    monkeypatch.setattr(
        fp,
        "get_insider",
        lambda t: _pr(fp.InsiderSummary(buys_90d=4, sells_90d=1, net_shares_90d=12000.0)),
    )


def test_factpack_momentum_ownership_insider(fmp_full):
    """Momentum derivations + ownership + insider signal compose deterministically
    from injected yfinance technicals/ownership + the stubbed FMP insider rollup."""
    yf = {
        "technicals": {
            "rsi_14": 72.0,
            "sma_50": 190.0,
            "sma_200": 170.0,
            "fifty_two_week_high": 210.0,
            "fifty_two_week_low": 150.0,
            "realized_vol_20d": 0.28,
            "realized_vol_60d": 0.31,
        },
        "fundamentals": {"fcf_cagr": 0.18},
        "ownership": {"institutional_pct": 0.62},
    }
    fp_obj = rf.build_fact_pack("aapl", yf_enricher=lambda t: yf)
    m = fp_obj.momentum
    # new: realized volatility + FCF CAGR flow through from free yfinance.
    assert m.realized_vol_20d == 0.28 and m.realized_vol_60d == 0.31
    assert fp_obj.growth.fcf_cagr == 0.18
    # price 200 vs sma50 190 -> +5.26%, vs sma200 170 -> +17.6%; both above -> uptrend
    assert m.price_vs_sma50_pct == pytest.approx((200 - 190) / 190)
    assert m.price_vs_sma200_pct == pytest.approx((200 - 170) / 170)
    assert m.trend == "uptrend"
    # 200 vs 52w high 210 -> -4.76%; vs low 150 -> +33%
    assert m.pct_from_52w_high == pytest.approx((200 - 210) / 210)
    assert m.pct_off_52w_low == pytest.approx((200 - 150) / 150)
    assert fp_obj.ownership.institutional_pct == 0.62
    # net_shares > 0 -> net buying
    assert fp_obj.insider.signal == "net buying"
    assert fp_obj.insider.buys_90d == 4 and fp_obj.insider.sells_90d == 1
    # RSI 72 (≥70) -> a stretched risk flag; net buying -> a driver
    assert any("RSI" in f for f in fp_obj.risk_flags)
    assert any("net buyers" in d for d in fp_obj.drivers)
    # provenance records the yfinance-sourced + insider fields
    fields = {s.field for s in fp_obj.data_quality.sources}
    assert {"momentum", "ownership", "insider"} <= fields


def test_factpack_full_composition_and_derivations(fmp_full):
    fp_obj = rf.build_fact_pack("aapl")
    assert fp_obj.ticker == "AAPL" and fp_obj.name == "Apple Inc."
    assert fp_obj.price == 200.0 and fp_obj.valuation.pe == 30.0
    # peer median PE = median(25,35) -> 35 (upper-mid index); band vs pe=30
    assert fp_obj.valuation.peer_median_pe in (25.0, 35.0)
    assert fp_obj.valuation.band in {"cheap", "in-line", "rich"}
    # implied upside = (260-200)/200 = 0.30
    assert fp_obj.analyst.implied_upside_pct == pytest.approx(0.30)
    # revenue CAGR from 100->150 over 2 steps
    assert fp_obj.growth.revenue_cagr == pytest.approx((150 / 100) ** 0.5 - 1)
    assert fp_obj.growth.periods == 3
    # derived drivers + risk flags fire on these inputs
    assert any("margin" in d.lower() for d in fp_obj.drivers)
    assert fp_obj.data_quality.coverage > 0.5
    assert {s.field for s in fp_obj.data_quality.sources} >= {"profile", "fundamentals", "peers"}


def test_factpack_no_key_falls_back_to_yfinance(monkeypatch):
    # Every FMP leg unavailable (no key).
    none = _pr(None, source="fmp", as_of=None, coverage=0.0, warnings=["fmp_key_missing"])
    for name in ("get_profile", "get_fundamentals", "get_analyst", "get_peers"):
        monkeypatch.setattr(fp, name, lambda t, _n=name: none)
    monkeypatch.setattr(fp, "get_growth", lambda t: _pr([], coverage=0.0))
    monkeypatch.setattr(fp, "get_news", lambda t, limit=6: _pr([], coverage=0.0))

    yf = {
        "market": {"current_price": 150.0, "market_cap": 1e12, "beta": 1.1},
        "fundamentals": {"pe_ttm": 22.0, "net_margin": 0.18, "roe": 0.3},
        "ratings": {
            "analyst_rating": "buy",
            "analyst_count": 12,
            "price_targets": {"low": 140, "mean": 180, "high": 210},
        },
    }
    fp_obj = rf.build_fact_pack("xyz", yf_enricher=lambda t: yf)
    assert fp_obj.price == 150.0 and fp_obj.valuation.pe == 22.0
    assert fp_obj.analyst.target_consensus == 180
    assert "fmp_key_missing" in fp_obj.data_quality.warnings
    # never raised, and a source row marks yfinance fallback
    assert any(s.source == "yfinance" for s in fp_obj.data_quality.sources)


def _fmp_minimal(monkeypatch, *, fund=None, peers=None):
    """FMP present (profile + fundamentals OK) but otherwise sparse — used to
    prove yfinance fills only the gaps."""
    monkeypatch.setattr(
        fp, "get_profile", lambda t: _pr(fp.CompanyProfile(ticker=t, name="X", price=100.0))
    )
    monkeypatch.setattr(
        fp, "get_fundamentals", lambda t: _pr(fund if fund is not None else fp.Ratios(pe=30.0))
    )
    monkeypatch.setattr(fp, "get_growth", lambda t: _pr([]))
    monkeypatch.setattr(fp, "get_analyst", lambda t: _pr(fp.AnalystConsensus()))
    monkeypatch.setattr(fp, "get_peers", lambda t: _pr(peers if peers is not None else []))
    monkeypatch.setattr(fp, "get_news", lambda t, limit=6: _pr([]))


def test_yf_fills_forward_pe_when_fmp_present(monkeypatch):
    _fmp_minimal(monkeypatch)  # FMP has pe=30 but no forward P/E (never in /stable)
    yf = {"fundamentals": {"pe_forward": 25.0}}
    fp_obj = rf.build_fact_pack("X", yf_enricher=lambda t: yf)
    assert fp_obj.valuation.pe == 30.0  # FMP wins where present
    assert fp_obj.valuation.forward_pe == 25.0  # yfinance fills the gap


def test_yf_fills_yoy_growth_when_fmp_present(monkeypatch):
    _fmp_minimal(monkeypatch)
    yf = {"fundamentals": {"revenue_growth_yoy": 0.12, "earnings_growth_yoy": 0.20}}
    fp_obj = rf.build_fact_pack("X", yf_enricher=lambda t: yf)
    assert fp_obj.growth.revenue_growth_yoy == 0.12
    assert fp_obj.growth.earnings_growth_yoy == 0.20


def test_peer_median_pe_computes_when_peer_metrics_exist(monkeypatch):
    peers = [
        fp.PeerRow(ticker="A", pe=20.0),
        fp.PeerRow(ticker="B", pe=30.0),
        fp.PeerRow(ticker="C", pe=40.0),
    ]
    _fmp_minimal(monkeypatch, fund=fp.Ratios(pe=30.0), peers=peers)
    fp_obj = rf.build_fact_pack("X", yf_enricher=lambda t: {})
    assert fp_obj.valuation.peer_median_pe == 30.0
    assert fp_obj.valuation.band == "in-line"  # pe 30 vs median 30


def test_partial_failure_never_500s(monkeypatch):
    # Every FMP leg dead AND yfinance raises → still returns a FactPack.
    none = _pr(None, source="fmp", as_of=None, coverage=0.0, warnings=["fmp_error:X"])
    for name in ("get_profile", "get_fundamentals", "get_analyst", "get_peers"):
        monkeypatch.setattr(fp, name, lambda t, _n=name: none)
    monkeypatch.setattr(fp, "get_growth", lambda t: _pr([], coverage=0.0))
    monkeypatch.setattr(fp, "get_news", lambda t, limit=6: _pr([], coverage=0.0))

    def boom(_t):
        raise RuntimeError("yfinance down")

    fp_obj = rf.build_fact_pack("ZZZ", yf_enricher=boom)  # must not raise
    assert fp_obj.ticker == "ZZZ"


def test_factpack_blank_ticker_raises():
    with pytest.raises(ValueError):
        rf.build_fact_pack("   ")


def test_risk_flags_fire_on_distress(monkeypatch):
    monkeypatch.setattr(
        fp,
        "get_profile",
        lambda t: _pr(fp.CompanyProfile(ticker=t, name="Distressed Co", beta=1.8, price=10.0)),
    )
    monkeypatch.setattr(
        fp,
        "get_fundamentals",
        lambda t: _pr(fp.Ratios(pe=None, net_margin=-0.1, debt_to_equity=3.0, current_ratio=0.6)),
    )
    monkeypatch.setattr(
        fp,
        "get_growth",
        lambda t: _pr(
            [fp.GrowthRow(period="2023", revenue=200.0), fp.GrowthRow(period="2024", revenue=150.0)]
        ),
    )
    monkeypatch.setattr(fp, "get_analyst", lambda t: _pr(fp.AnalystConsensus(num_analysts=1)))
    monkeypatch.setattr(fp, "get_peers", lambda t: _pr([]))
    monkeypatch.setattr(fp, "get_news", lambda t, limit=6: _pr([]))

    flags = rf.build_fact_pack("dist").risk_flags
    joined = " ".join(flags).lower()
    assert "leverage" in joined and "negative net margin" in joined
    assert "liquidity" in joined and "thin analyst" in joined


# ── coverage is measured on what the page shows ─────────────────────

_FREE = {
    "market": {"current_price": 150.0, "market_cap": 1e12, "beta": 1.1},
    "fundamentals": {
        "pe_ttm": 29.8,
        "pe_forward": 25.0,
        "ps_ttm": 7.0,
        "net_margin": 0.18,
        "roe": 0.3,
        "debt_to_equity": 0.8,
        "revenue_growth_yoy": 0.12,
        "earnings_growth_yoy": 0.10,
    },
    "ratings": {
        "analyst_count": 12,
        "price_targets": {"low": 140, "mean": 180, "high": 210},
    },
}


def _fmp_down(monkeypatch, profile=None):
    """No paid data at all. `profile` is what the free profile lookup returned."""
    none = _pr(None, as_of=None, coverage=0.0, warnings=["fmp_rate_limited"])
    for name in ("get_fundamentals", "get_growth", "get_analyst", "get_peers", "get_insider"):
        monkeypatch.setattr(fp, name, lambda t: none)
    monkeypatch.setattr(fp, "get_news", lambda t, limit=6: none)
    monkeypatch.setattr(fp, "get_profile", lambda t: profile or none)


def _free_profile() -> fp.ProviderResult:
    return _pr(
        fp.CompanyProfile(
            ticker="XYZ", name="Xyz", sector="Tech", market_cap=1e12, price=150.0, beta=1.1
        ),
        source="yfinance",
        as_of=None,
        warnings=["fmp_rate_limited"],
    )


def _statements(*revenues, source="yfinance") -> fp.ProviderResult:
    """Annual rows, newest first, the way the provider returns them."""
    rows = [
        {"period": str(2025 - i), "fiscal_date": f"{2025 - i}-12-31", "revenue": r, "eps": None}
        for i, r in enumerate(revenues)
    ]
    return _pr(rows, source=source, as_of=rows[0]["fiscal_date"])


def _sources(pack: R.FactPack) -> dict:
    return {s.field: (s.source, s.coverage) for s in pack.data_quality.sources}


def test_figures_from_the_free_source_count_as_coverage(monkeypatch):
    _fmp_down(monkeypatch, _free_profile())
    pack = rf.build_fact_pack("xyz", yf_enricher=lambda t: _FREE)
    src = _sources(pack)
    assert src["profile"] == ("yfinance", 1.0)
    assert src["fundamentals"] == ("yfinance", 1.0)
    assert src["growth"] == ("yfinance", 1.0)
    assert src["analyst"] == ("yfinance", 1.0)
    # Nobody supplied these, so they stay missing and name no source.
    for field in ("peers", "news", "insider"):
        assert src[field] == ("unavailable", 0.0)
    assert pack.data_quality.coverage == pytest.approx(4 / 7, abs=0.001)

    v = rf.build_verdict(pack)
    assert v.rating != "Insufficient data"
    assert v.data_confidence.critical_coverage == 1.0
    assert v.data_confidence.fallback_used is True  # a fallback is still called one


def test_the_readers_of_coverage_follow(monkeypatch):
    from backend.app.services import copilot_router, research_coverage

    _fmp_down(monkeypatch, _free_profile())
    monkeypatch.setattr(rf, "_cached_enrich", lambda tk: _FREE)
    pack = rf.build_fact_pack_cached("XYZ")

    cited = {e.label: e.source for e in copilot_router._factpack_evidence(pack)}
    assert cited["P/E"] == cited["ROE"] == cited["Net margin"] == "yfinance"
    assert pack.data_quality.coverage >= 0.40  # the Copilot's floor for an answer

    for loader in ("_financials", "_earnings", "_dcf_input"):
        monkeypatch.setattr(research_coverage, loader, lambda tk: None)
    rows = {r.field: r for r in research_coverage.build_coverage("XYZ").fields}
    for field in ("valuation_pe", "profit_margins", "return_on_equity", "analyst_estimates"):
        assert (rows[field].source, rows[field].source_type) == ("yfinance", "secondary")


def test_a_block_filled_by_both_names_both(monkeypatch):
    _fmp_down(monkeypatch)
    monkeypatch.setattr(
        fp, "get_fundamentals", lambda t: _pr(fp.Ratios(pe=30.0, net_margin=0.2), coverage=0.4)
    )
    pack = rf.build_fact_pack("xyz", yf_enricher=lambda t: _FREE)
    assert pack.valuation.pe == 30.0
    assert _sources(pack)["fundamentals"] == ("fmp+yfinance", 1.0)
    # The free enrichment filled the price, size and beta, but not the name.
    assert _sources(pack)["profile"] == ("yfinance", 0.6)


def test_a_block_the_paid_source_filled_alone_is_not_called_a_fallback(fmp_full):
    src = _sources(rf.build_fact_pack("aapl"))
    assert src["fundamentals"] == ("fmp", 1.0) and src["analyst"] == ("fmp", 1.0)
    assert src["growth"] == ("fmp", 1.0)


def test_a_figure_nobody_supplied_stays_missing(monkeypatch):
    _fmp_down(monkeypatch)
    partial = {"fundamentals": {"net_margin": 0.2, "roe": float("nan")}}
    src = _sources(rf.build_fact_pack("xyz", yf_enricher=lambda t: partial))
    assert src["fundamentals"] == ("yfinance", 0.2)  # one of five
    assert src["growth"] == src["analyst"] == src["profile"] == ("unavailable", 0.0)


def test_no_facts_at_all_is_still_insufficient(monkeypatch):
    _fmp_down(monkeypatch)
    pack = rf.build_fact_pack("xyz", yf_enricher=lambda t: {})
    assert pack.data_quality.coverage == 0.0
    assert {s for s, _ in _sources(pack).values()} == {"unavailable"}
    v = rf.build_verdict(pack)
    assert v.rating == "Insufficient data" and v.data_confidence.directional_allowed is False


def test_a_pack_stored_before_this_version_is_not_served(monkeypatch):
    from backend.app.services.cache import get_cache
    from backend.app.services.cache_keys import make_key

    old = R.FactPack(ticker="XYZ", name="Old pack").model_dump()
    key = make_key("research:factpack", "v1", "XYZ")
    get_cache().fetch(key, lambda: old, ttl=600)
    _fmp_down(monkeypatch, _free_profile())
    assert rf.build_fact_pack_cached("XYZ", yf_enricher=lambda t: _FREE).name == "Xyz"


def test_multi_year_growth_uses_the_free_annual_statements(monkeypatch):
    _fmp_down(monkeypatch)
    asked = []

    def statements(tk, **kw):
        asked.append(kw)
        return _statements(146.41, 133.1, 121.0, 110.0, 100.0)

    monkeypatch.setattr(fp, "get_financial_statements", statements)
    pack = rf.build_fact_pack("xyz", yf_enricher=lambda t: {})
    assert asked == [{"period": "annual", "limit": 5}]
    assert pack.growth.revenue_cagr == pytest.approx(0.10)
    assert pack.growth.periods == 5
    assert _sources(pack)["growth"][0] == "yfinance"


def test_a_year_without_revenue_is_not_counted_as_a_year_of_growth(monkeypatch):
    """The free source often returns an empty oldest year, and can miss one in
    the middle. 100 to 121 over two years is 10% a year, not 21%."""
    _fmp_down(monkeypatch)
    monkeypatch.setattr(
        fp, "get_financial_statements", lambda tk, **k: _statements(121.0, None, 100.0, None)
    )
    growth = rf.build_fact_pack("xyz", yf_enricher=lambda t: {}).growth
    assert growth.revenue_cagr == pytest.approx(0.10)
    assert growth.periods == 2


# ── how it screens (no model) ───────────────────────────────────────


def _pack(**blocks) -> R.FactPack:
    """A pack whose core sources all answered, with only these figures in it."""
    pack = R.FactPack(
        ticker="TST",
        data_quality=R.DataQuality(
            coverage=1.0,
            sources=[
                R.SourceRef(field="profile", source="fmp", coverage=1.0),
                R.SourceRef(field="fundamentals", source="fmp", coverage=1.0),
            ],
        ),
        **blocks,
    )
    pack.drivers = rf._drivers(pack)
    pack.risk_flags = rf._risk_flags(pack)
    return pack


def _scores(pack: R.FactPack) -> dict:
    return {d.name: d.score for d in rf.build_verdict(pack).dimensions}


def _notes(pack: R.FactPack) -> dict:
    return {d.name: d.note for d in rf.build_verdict(pack).dimensions}


def _full_pack() -> R.FactPack:
    return _pack(
        name="Apple Inc.",
        beta=1.2,
        valuation=R.ValuationBlock(pe=30, band="in-line", peer_median_pe=35, fcf_yield=0.06),
        quality=R.QualityBlock(net_margin=0.25, roe=0.2, debt_to_equity=2.5, current_ratio=1.1),
        growth=R.GrowthBlock(revenue_cagr=0.12, periods=3),
        analyst=R.AnalystBlock(num_analysts=30, implied_upside_pct=0.10),
    )


def test_scores_on_complete_data_have_not_moved():
    """Pinned from the version before scores could be missing."""
    v = rf.build_verdict(_full_pack())
    assert {d.name: d.score for d in v.dimensions} == {
        "valuation": 61,
        "growth": 70,
        "quality": 74,
        "momentum": 60,
        "risk": 68,
    }
    assert v.rating == "Favorable"
    assert v.data_only is True


def test_no_figures_means_no_scores_and_no_rating():
    v = rf.build_verdict(_pack())
    assert {d.name for d in v.dimensions} == {"valuation", "growth", "quality", "momentum", "risk"}
    assert [d.score for d in v.dimensions] == [None] * 5
    assert all(d.note for d in v.dimensions)  # each says what is missing
    assert v.rating == "Insufficient data" and v.conviction == "none"
    assert (v.catalysts, v.risks, v.what_would_change_my_mind) == ([], [], [])
    assert "screens as" not in v.summary


def test_one_known_figure_is_not_averaged_with_an_invented_one():
    """Return on equity of 20% scores 70. With no margin it used to be averaged
    with a made-up 50."""
    v = rf.build_verdict(_pack(quality=R.QualityBlock(roe=0.2)))
    assert {d.name: d.score for d in v.dimensions} == {
        "valuation": None,
        "growth": None,
        "quality": 70,
        "momentum": None,
        "risk": None,
    }
    assert v.rating == "Favorable"  # quality alone, not pulled down by four guesses
    assert "1 of 5 areas" in v.summary


def test_zero_is_a_known_figure():
    scores = _scores(
        _pack(
            quality=R.QualityBlock(net_margin=0.2, roe=0.0),
            growth=R.GrowthBlock(revenue_cagr=0.0, periods=4),
            analyst=R.AnalystBlock(implied_upside_pct=0.0),
        )
    )
    assert scores["quality"] == 55  # margin 70 and return on equity 40
    assert scores["growth"] == 40
    assert scores["momentum"] == 50


def test_cash_flow_yield_without_a_peer_comparison_is_scored_on_its_own():
    assert _scores(_pack(valuation=R.ValuationBlock(fcf_yield=0.05)))["valuation"] == 65
    assert _scores(_pack(valuation=R.ValuationBlock(fcf_yield=-0.05)))["valuation"] == 15
    assert _scores(_pack(valuation=R.ValuationBlock(pe=30)))["valuation"] is None


def test_last_years_growth_stands_in_when_there_is_no_multi_year_rate():
    pack = _pack(growth=R.GrowthBlock(revenue_growth_yoy=0.1))
    assert _scores(pack)["growth"] == 65
    assert "10%" in _notes(pack)["growth"] and "year" in _notes(pack)["growth"]


def test_a_figure_that_is_not_a_number_is_missing():
    pack = _pack(quality=R.QualityBlock(roe=float("nan")), beta=float("inf"))
    assert _scores(pack)["quality"] is None and _scores(pack)["risk"] is None


def test_risk_needs_a_check_that_could_run_and_says_how_many_did():
    assert _scores(_pack(quality=R.QualityBlock(gross_margin=0.4)))["risk"] is None

    quiet = _pack(beta=1.1)
    assert _scores(quiet)["risk"] == 80
    assert "1 of 10 checks" in _notes(quiet)["risk"]

    loud = _pack(beta=1.9, quality=R.QualityBlock(debt_to_equity=3.0))
    assert _scores(loud)["risk"] == 56
    assert "2 warnings" in _notes(loud)["risk"] and "2 of 10 checks" in _notes(loud)["risk"]


def test_a_quiet_risk_check_alone_is_not_a_rating():
    """Nothing wrong in one check is not "Strong"."""
    v = rf.build_verdict(_pack(beta=1.0))
    assert v.rating == "Insufficient data" and v.conviction == "none"


def test_a_pack_sent_back_without_its_peer_median_does_not_break_the_check():
    pack = _pack(valuation=R.ValuationBlock(pe=60, band="cheap"))
    pack.valuation.band = "rich"
    assert _scores(pack)["valuation"] == 32


def test_what_would_change_the_read_only_names_figures_we_have():
    texts = rf.build_verdict(_pack(growth=R.GrowthBlock(revenue_cagr=0.1, periods=3)))
    joined = " ".join(texts.what_would_change_my_mind).lower()
    assert "revenue" in joined and "peer" not in joined and "margin" not in joined


def test_the_screen_takes_no_model():
    assert list(inspect.signature(rf.build_verdict).parameters) == ["fp"]


# ── the endpoint never spends ───────────────────────────────────────


@pytest.fixture
def no_spending(monkeypatch):
    """Any model, credit check or cost record fails the test."""
    from backend.app.services import llm_client
    from libs.billing import usage

    touched: list[str] = []

    def trap(name):
        def _trap(*a, **k):
            touched.append(name)
            raise AssertionError(f"{name} must not run")

        return _trap

    monkeypatch.setattr(llm_client, "get_llm_callable", trap("model"))
    monkeypatch.setattr(usage, "check_credits", trap("credit check"))
    monkeypatch.setattr(usage, "record_event", trap("cost record"))
    return touched


def test_verdict_endpoint_is_free_and_deterministic(test_client, mint_token, no_spending):
    body = {"fact_pack": _full_pack().model_dump()}
    headers = {"Authorization": f"Bearer {mint_token()}"}
    first = test_client.post("/api/v1/research/verdict", json=body, headers=headers)
    again = test_client.post("/api/v1/research/verdict", json=body, headers=headers)
    assert first.status_code == again.status_code == 200, first.json()
    verdict = first.json()["data"]["verdict"]
    assert verdict == again.json()["data"]["verdict"]
    assert verdict["data_only"] is True and verdict["rating"] == "Favorable"
    assert set(verdict) >= {"rating", "conviction", "summary", "dimensions", "catalysts", "risks"}
    assert no_spending == []


# ── endpoints ───────────────────────────────────────────────────────


def test_fact_pack_endpoint_requires_auth():
    client = TestClient(create_app())
    assert client.get("/api/v1/research/fact_pack/AAPL").status_code == 401


def test_verdict_endpoint_requires_auth():
    client = TestClient(create_app())
    assert client.post("/api/v1/research/verdict", json={"ticker": "AAPL"}).status_code == 401
