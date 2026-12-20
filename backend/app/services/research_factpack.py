"""Build the deterministic, source-attributed **FactPack** for one ticker.

This is the heart of Research 2.0: it composes the paid FMP provider (primary)
with free yfinance (fallback), then computes — in plain Python, never the LLM —
the derived signals an analyst actually reasons over: peer-relative valuation
band, revenue/EPS CAGR, analyst implied upside, the top-K drivers, and risk
flags. The output is small and fully attributed (every block carries its source
+ as_of + coverage). How the company screens follows from it by fixed rules.

Fail-soft throughout: a missing FMP key or a dead endpoint degrades a block to
``None`` (and yfinance fills the core scalars) — it never raises, so the page
renders for free-tier/no-key deploys.
"""

from __future__ import annotations

import logging
import math
import time
from typing import Callable, Optional

from ..schemas import research as R
from .cache import _iso, get_cache
from .cache_keys import make_key
from .providers import fmp_provider as fmp

_log = logging.getLogger(__name__)

# Free yfinance enrichment is ALWAYS run to fill fields FMP doesn't carry
# (forward P/E, YoY growth) — cached via the shared cache service so repeat
# searches stay snappy AND a yfinance hiccup serves the last good enrichment
# (stale) instead of dropping those fields. Bump the version to invalidate.
_ENRICH_TTL = 60 * 60
_ENRICH_VERSION = "v1"

# Cache the whole composed FactPack by ticker + version. A repeat search within
# the TTL skips every provider round-trip; a rebuild failure serves the last
# good pack marked stale (see build_fact_pack_cached). Bump on shape changes.
FACTPACK_VERSION = "v2"
_FACTPACK_TTL = 30 * 60
# A THIN pack (coverage under the shared no-directional floor — typically a
# provider throttle/outage window) must not lock research verdicts + copilot
# ticker answers behind the directional gate for the full TTL: recheck soon.
_THIN_PACK_COVERAGE = 0.40
_THIN_PACK_TTL = 5 * 60


def reset_enrich_cache() -> None:
    """Test hook — drop the shared cache (enrichment + FactPack both live there
    now). Kept under the old name so existing fixtures keep working."""
    from . import cache as _cache

    _cache.reset_cache()


def _pref(*vals):
    """First non-None value (FMP wins, yfinance fills gaps)."""
    for v in vals:
        if v is not None:
            return v
    return None


def _cagr(series: list[Optional[float]]) -> Optional[float]:
    """Compound annual growth from an oldest→newest numeric series, one entry
    per year. Needs two known, strictly-positive endpoints (negatives make the
    root undefined). A year with no figure still counts as time passed."""
    known = [(year, v) for year, v in enumerate(series) if v is not None]
    if len(known) < 2 or known[0][1] <= 0 or known[-1][1] <= 0:
        return None
    (first, start), (last, end) = known[0], known[-1]
    return (end / start) ** (1.0 / (last - first)) - 1.0


def _pct(numer: Optional[float], denom: Optional[float]) -> Optional[float]:
    if numer is None or not denom:
        return None
    return numer / denom


def _annual_growth(tk: str):
    """Annual revenue and EPS, oldest first. When the growth endpoint gives
    nothing, the annual statements (which have a free fallback) do."""
    growth = fmp.get_growth(tk)
    if growth.data:
        return growth
    statements = fmp.get_financial_statements(tk, period="annual", limit=5)
    if not statements.data:
        return growth
    rows = [
        fmp.GrowthRow(period=str(r.get("period") or ""), revenue=r.get("revenue"), eps=r.get("eps"))
        for r in reversed(statements.data)
    ]
    return statements.model_copy(update={"data": rows})


def build_fact_pack(
    ticker: str,
    *,
    yf_enricher: Optional[Callable[[str], dict]] = None,
) -> R.FactPack:
    """Compose provider + free data into a compact FactPack. Pure data — no LLM.

    ``yf_enricher`` is injectable for tests; defaults to the proven free
    ``equity_research._enrich_from_yfinance``.
    """
    tk = (ticker or "").strip().upper()
    if not tk:
        raise ValueError("ticker is required")

    profile = fmp.get_profile(tk)
    fund = fmp.get_fundamentals(tk)
    growth = _annual_growth(tk)
    analyst = fmp.get_analyst(tk)
    peers = fmp.get_peers(tk)
    news = fmp.get_news(tk, limit=6)
    insider = fmp.get_insider(tk)

    # ALWAYS enrich from free yfinance, then let FMP win where present (the merge
    # below uses _pref(fmp, yf)). yfinance backfills the fields FMP /stable simply
    # doesn't expose — forward P/E and YoY revenue/earnings growth — and is a
    # safety net for any FMP leg that came back thin. Best-effort: never raises.
    yf: dict = {}
    try:
        enr = yf_enricher if yf_enricher is not None else _cached_enrich
        yf = enr(tk) or {}
    except Exception:  # noqa: BLE001 - enrichment is best-effort
        _log.warning("research.factpack.yf_enrich_failed ticker=%s", tk)
        yf = {}

    yf_mkt = yf.get("market", {})
    yf_fund = yf.get("fundamentals", {})
    yf_rate = yf.get("ratings", {})
    yf_tgt = yf_rate.get("price_targets", {})
    yf_tech = yf.get("technicals", {})
    yf_own = yf.get("ownership", {})

    p = profile.data
    f = fund.data
    price = _pref(getattr(p, "price", None), yf_mkt.get("current_price"))

    valuation = R.ValuationBlock(
        pe=_pref(getattr(f, "pe", None), yf_fund.get("pe_ttm")),
        forward_pe=_pref(getattr(f, "forward_pe", None), yf_fund.get("pe_forward")),
        ps=_pref(getattr(f, "ps", None), yf_fund.get("ps_ttm")),
        pb=_pref(getattr(f, "pb", None), yf_fund.get("pb")),
        ev_ebitda=_pref(getattr(f, "ev_ebitda", None), yf_fund.get("ev_ebitda")),
        fcf_yield=_pref(getattr(f, "fcf_yield", None), yf_fund.get("fcf_yield")),
        dividend_yield=_pref(getattr(f, "dividend_yield", None), yf_fund.get("dividend_yield")),
    )
    quality = R.QualityBlock(
        gross_margin=_pref(getattr(f, "gross_margin", None), yf_fund.get("gross_margin")),
        operating_margin=_pref(
            getattr(f, "operating_margin", None), yf_fund.get("operating_margin")
        ),
        net_margin=_pref(getattr(f, "net_margin", None), yf_fund.get("net_margin")),
        roe=_pref(getattr(f, "roe", None), yf_fund.get("roe")),
        roa=_pref(getattr(f, "roa", None), yf_fund.get("roa")),
        roic=getattr(f, "roic", None),
        current_ratio=_pref(getattr(f, "current_ratio", None), yf_fund.get("current_ratio")),
        debt_to_equity=_pref(getattr(f, "debt_to_equity", None), yf_fund.get("debt_to_equity")),
        interest_coverage=getattr(f, "interest_coverage", None),
    )

    grows = growth.data or []
    growth_block = R.GrowthBlock(
        revenue_cagr=_cagr([g.revenue for g in grows]),
        eps_cagr=_cagr([g.eps for g in grows]),
        fcf_cagr=yf_fund.get("fcf_cagr"),  # free yfinance cash-flow statement
        revenue_growth_yoy=yf_fund.get("revenue_growth_yoy"),
        earnings_growth_yoy=yf_fund.get("earnings_growth_yoy"),
        periods=sum(1 for g in grows if g.revenue is not None),
    )

    a = analyst.data
    consensus = _pref(getattr(a, "target_consensus", None), yf_tgt.get("mean"))
    analyst_block = R.AnalystBlock(
        rating=_pref(getattr(a, "rating", None), yf_rate.get("analyst_rating")),
        num_analysts=_pref(getattr(a, "num_analysts", None), yf_rate.get("analyst_count")),
        target_low=_pref(getattr(a, "target_low", None), yf_tgt.get("low")),
        target_consensus=consensus,
        target_high=_pref(getattr(a, "target_high", None), yf_tgt.get("high")),
        implied_upside_pct=_pct((consensus - price) if (consensus and price) else None, price),
    )

    peer_rows = [
        R.PeerCompareRow(
            ticker=pr.ticker,
            name=pr.name or "",
            market_cap=pr.market_cap,
            pe=pr.pe,
            ps=pr.ps,
            net_margin=pr.net_margin,
            roe=pr.roe,
        )
        for pr in (peers.data or [])
    ]
    peer_pes = sorted(pr.pe for pr in peer_rows if pr.pe and pr.pe > 0)
    if peer_pes:
        mid = peer_pes[len(peer_pes) // 2]
        valuation.peer_median_pe = mid
        if valuation.pe and valuation.pe > 0:
            ratio = valuation.pe / mid
            valuation.band = "cheap" if ratio < 0.85 else "rich" if ratio > 1.15 else "in-line"

    news_items = [
        R.NewsHeadline(title=n.title, site=n.site, published=n.published, url=n.url)
        for n in (news.data or [])
        if n.title
    ]

    momentum = _momentum_block(price, yf_tech)
    ownership = R.OwnershipBlock(institutional_pct=yf_own.get("institutional_pct"))
    insider_block = _insider_block(insider.data)

    fp = R.FactPack(
        ticker=tk,
        name=_pref(getattr(p, "name", None)),
        sector=_pref(getattr(p, "sector", None)),
        industry=_pref(getattr(p, "industry", None)),
        currency=_pref(getattr(p, "currency", None)) or "USD",
        as_of=_pref(profile.as_of, fund.as_of),
        price=price,
        market_cap=_pref(getattr(p, "market_cap", None), yf_mkt.get("market_cap")),
        beta=_pref(getattr(p, "beta", None), yf_mkt.get("beta")),
        valuation=valuation,
        quality=quality,
        growth=growth_block,
        analyst=analyst_block,
        momentum=momentum,
        ownership=ownership,
        insider=insider_block,
        peers=peer_rows,
        news=news_items,
    )
    fp.drivers = _drivers(fp)
    fp.risk_flags = _risk_flags(fp)
    fp.data_quality = _data_quality(fp, profile, fund, growth, analyst, peers, news, insider)
    # Cross-source agreement — computed at the ONE point where both providers'
    # raw values are simultaneously in scope, BEFORE the _pref merge discards
    # the loser. Independence guard: the profile result is itself yfinance-
    # backfilled when FMP was partial (source "fmp+yfinance"/"yfinance"), in
    # which case per-field origin can't be attributed → only_one_source, never
    # a fake self-agreement.
    fp.data_quality.cross_checks = _cross_checks(profile, yf_mkt)

    # Momentum + ownership ride free yfinance scalars — record their provenance
    # so the frontend can source-badge those cards too.
    def _yf_source(field: str, *values) -> None:
        if any(v is not None for v in values):
            fp.data_quality.sources.append(
                R.SourceRef(field=field, source="yfinance", as_of=fp.as_of, coverage=1.0)
            )

    _yf_source("momentum", momentum.rsi_14, momentum.sma_50, momentum.fifty_two_week_high)
    _yf_source("ownership", ownership.institutional_pct)
    return fp


def _cross_checks(profile, yf_mkt: dict) -> list:
    """Per-field cross-source checks for last_price + market_cap.

    Emitted ONLY when the FMP profile is PURE FMP (``source == "fmp"`` — the
    yfinance profile-backfill was skipped, so every profile scalar is
    FMP-reported) AND the independent yfinance enrichment also reported the
    field. Anything else is honestly ``only_one_source``. A STALE-served
    enrichment (cache stale-on-error) is a DIFFERENT observation time, not a
    second opinion — those pairs are ``incomparable``, never a false
    disagreement. Fail-soft: an unexpected shape returns [] rather than
    breaking the FactPack."""
    from ..schemas.confidence import FieldAgreement, SourceObservation
    from .source_agreement import compare_field

    try:
        p = getattr(profile, "data", None)
        pure_fmp = getattr(profile, "source", None) == "fmp" and p is not None
        enrich_stale = bool(yf_mkt.get("_cache_stale"))
        as_of = getattr(profile, "as_of", None)
        checks = []
        for field, fmp_val, yf_val, unit in (
            ("last_price", getattr(p, "price", None), yf_mkt.get("current_price"), "usd"),
            ("market_cap", getattr(p, "market_cap", None), yf_mkt.get("market_cap"), "usd_total"),
        ):
            fmp_ok = pure_fmp and fmp_val is not None
            yf_ok = yf_val is not None
            if fmp_ok and yf_ok:
                a = SourceObservation(
                    source="fmp",
                    source_type="primary",
                    value=float(fmp_val),
                    unit=unit,
                    as_of=as_of,
                )
                b = SourceObservation(
                    source="yfinance",
                    source_type="secondary",
                    value=float(yf_val),
                    unit=unit,
                )
                if enrich_stale:
                    checks.append(
                        FieldAgreement(
                            field=field,
                            status="incomparable",
                            observations=[a, b],
                            note=(
                                "yfinance value served from a stale cache — "
                                "observation times differ"
                            ),
                        )
                    )
                else:
                    checks.append(compare_field(field, a, b))
            elif fmp_ok or yf_ok:
                one = (
                    SourceObservation(
                        source="fmp",
                        source_type="primary",
                        value=float(fmp_val),
                        unit=unit,
                        as_of=as_of,
                    )
                    if fmp_ok
                    else SourceObservation(
                        source="yfinance", source_type="secondary", value=float(yf_val), unit=unit
                    )
                )
                checks.append(compare_field(field, one, None))
        return checks
    except Exception:  # noqa: BLE001 — agreement is an annotation, never a breaker
        _log.warning("research.factpack.cross_checks_failed")
        return []


def _momentum_block(price: Optional[float], tech: dict) -> "R.MomentumBlock":
    """Price-trend technicals + deterministic derived ratios. Fail-soft: any
    missing input just leaves that field None."""
    sma50 = tech.get("sma_50")
    sma200 = tech.get("sma_200")
    hi = tech.get("fifty_two_week_high")
    lo = tech.get("fifty_two_week_low")

    # Trend = price relative to BOTH moving averages (no advice, just position).
    trend = None
    if price and sma50 and sma200:
        if price >= sma50 and price >= sma200:
            trend = "uptrend"
        elif price < sma50 and price < sma200:
            trend = "downtrend"
        else:
            trend = "mixed"

    return R.MomentumBlock(
        rsi_14=tech.get("rsi_14"),
        sma_50=sma50,
        sma_200=sma200,
        price_vs_sma50_pct=_pct((price - sma50) if (price and sma50) else None, sma50),
        price_vs_sma200_pct=_pct((price - sma200) if (price and sma200) else None, sma200),
        fifty_two_week_high=hi,
        fifty_two_week_low=lo,
        pct_from_52w_high=_pct((price - hi) if (price and hi) else None, hi),
        pct_off_52w_low=_pct((price - lo) if (price and lo) else None, lo),
        realized_vol_20d=tech.get("realized_vol_20d"),
        realized_vol_60d=tech.get("realized_vol_60d"),
        trend=trend,
    )


def _insider_block(summary) -> "R.InsiderBlock":
    """FMP Form-4 90-day rollup → a balanced/net-buying/net-selling label."""
    if summary is None:
        return R.InsiderBlock()
    buys = int(getattr(summary, "buys_90d", 0) or 0)
    sells = int(getattr(summary, "sells_90d", 0) or 0)
    net = getattr(summary, "net_shares_90d", None)
    signal = None
    if buys or sells:
        if net is not None and net > 0:
            signal = "net buying"
        elif net is not None and net < 0:
            signal = "net selling"
        else:
            signal = "balanced"
    return R.InsiderBlock(buys_90d=buys, sells_90d=sells, net_shares_90d=net, signal=signal)


def _default_enricher(tk: str) -> dict:
    from libs.analysis.equity_research import _enrich_from_yfinance

    return _enrich_from_yfinance(tk)


def _cached_enrich(tk: str) -> dict:
    """yfinance enrichment via the shared cache service. A fresh hit skips the
    network; if yfinance is down on a refresh, the last good enrichment is
    served (stale) rather than dropping the fields it fills. A stale serve is
    flagged on the market block (COPIED — never mutate the shared cached dict)
    so cross-source checks can refuse to compare observations from different
    times."""
    key = make_key("research:enrich", _ENRICH_VERSION, tk)
    res = get_cache().fetch(key, lambda: _default_enricher(tk), ttl=_ENRICH_TTL)
    d = res.value or {}
    if res.stale and isinstance(d.get("market"), dict):
        d = {**d, "market": {**d["market"], "_cache_stale": True}}
    return d


def build_fact_pack_cached(
    ticker: str,
    *,
    yf_enricher: Optional[Callable[[str], dict]] = None,
) -> R.FactPack:
    """``build_fact_pack`` cached by ticker + ``FACTPACK_VERSION`` in the shared
    cache, with stale-on-failure. A repeat search within the TTL returns the
    cached pack (zero provider round-trips); if the rebuild raises and a stale
    pack exists, that's served marked stale. Cache state is attached to
    ``fp.cache`` so the UI can show "cached · as of … · stale"."""
    tk = (ticker or "").strip().upper()
    if not tk:
        raise ValueError("ticker is required")
    key = make_key("research:factpack", FACTPACK_VERSION, tk)
    res = get_cache().fetch(
        key,
        lambda: build_fact_pack(tk, yf_enricher=yf_enricher).model_dump(),
        ttl=_FACTPACK_TTL,
    )
    fp = R.FactPack.model_validate(res.value)
    expires_at = res.expires_at
    if not res.cache_hit and float(fp.data_quality.coverage or 0.0) < _THIN_PACK_COVERAGE:
        # Freshly-built THIN pack: shorten its freshness window so a transient
        # provider failure doesn't pin low-coverage answers for the full TTL.
        # Clamped — a thin pack must never outlive a normal one, whatever
        # _FACTPACK_TTL is configured (or monkeypatched) to.
        now = time.time()
        thin_window = min(_THIN_PACK_TTL, _FACTPACK_TTL)
        get_cache().set(
            key,
            {"v": res.value, "fetched_at": now, "expires_at": now + thin_window},
            ttl=max(float(_FACTPACK_TTL), thin_window + 3600.0),  # stale copy survives
        )
        expires_at = _iso(now + thin_window)
    fp.cache = R.CacheProvenance(
        cache_hit=res.cache_hit,
        fetched_at=res.fetched_at,
        expires_at=expires_at,
        stale=res.stale,
    )
    return fp


# ── how the company screens (rules only, no model) ──────────────────

_BAND_SCORES = {"cheap": 78.0, "in-line": 55.0, "rich": 32.0}
INSUFFICIENT_DATA = "Insufficient data"


def _known(value: Optional[float]) -> Optional[float]:
    return value if value is not None and math.isfinite(value) else None


def _dimension_scores(fp: R.FactPack) -> list[R.DimensionScore]:
    """0-100 per area, higher is better (for `risk`, fewer warnings). An area
    with none of its inputs has no score, and its note says what is missing."""

    def dim(name: str, score: Optional[float], note: str) -> R.DimensionScore:
        whole = None if score is None else int(max(0, min(100, round(score))))
        return R.DimensionScore(name=name, score=whole, note=note)

    def sentence(parts: list[str], missing: str) -> str:
        text = ", ".join(parts)
        return f"{text[0].upper()}{text[1:]}." if text else missing

    v = fp.valuation
    band, fcf = _BAND_SCORES.get(v.band or ""), _known(v.fcf_yield)
    pe, peers = _known(v.pe), _known(v.peer_median_pe)
    value_parts = []
    if band is not None:
        value_parts.append(
            f"P/E {pe:.0f} against a peer median of {peers:.0f}"
            if pe is not None and peers is not None
            else f"priced {v.band} against its peers"
        )
    if fcf is not None:
        value_parts.append(f"free cash flow yield {fcf:.1%}")
    value = band
    if fcf is not None:
        value = 40 + fcf * 500 if band is None else band + min(15, fcf * 100)

    cagr, last_year = _known(fp.growth.revenue_cagr), _known(fp.growth.revenue_growth_yoy)
    pace = cagr if cagr is not None else last_year
    growth_note = "No revenue growth figure."
    if pace is not None:
        span = (
            "over the last year"
            if cagr is None
            else f"a year across {fp.growth.periods} annual reports"
        )
        growth_note = f"Revenue {'fell' if pace < 0 else 'grew'} {abs(pace):.0%} {span}."

    profit = [
        (label, x)
        for label, x in (
            ("net margin", _known(fp.quality.net_margin)),
            ("return on equity", _known(fp.quality.roe)),
        )
        if x is not None
    ]

    upside = _known(fp.analyst.implied_upside_pct)
    target_note = "No analyst price targets."
    if upside is not None:
        side = "below" if upside < 0 else "above"
        target_note = f"The average analyst target is {abs(upside):.0%} {side} the price."

    checks = _risk_checks(fp)
    ran = [warning for had_data, warning in checks if had_data]
    raised = sum(1 for warning in ran if warning)
    count = {0: "No warnings", 1: "1 warning"}.get(raised, f"{raised} warnings")

    return [
        dim("valuation", value, sentence(value_parts, "No peer comparison or cash flow yield.")),
        dim("growth", None if pace is None else 40 + pace * 250, growth_note),
        dim(
            "quality",
            sum(40 + x * 150 for _, x in profit) / len(profit) if profit else None,
            sentence(
                [f"{label} {x:.0%}" for label, x in profit],
                "No profit margin or return on equity.",
            ),
        ),
        dim("momentum", None if upside is None else 50 + upside * 100, target_note),
        dim(
            "risk",
            80 - 12 * raised if ran else None,
            (
                f"{count} in the {len(ran)} of {len(checks)} checks that had data."
                if ran
                else "None of our risk checks had data."
            ),
        ),
    ]


def nothing_stands_out(fp: R.FactPack) -> str:
    """What to say when there are no drivers: an answer needs something to judge."""
    scored = any(d.score is not None for d in _dimension_scores(fp) if d.name != "risk")
    return "Nothing stands out." if scored else "There is not enough data to judge this."


def no_warnings(fp: R.FactPack) -> str:
    """What to say when there are no risk flags. Silence is only good news when
    a check could run."""
    ran = any(had_data for had_data, _ in _risk_checks(fp))
    return (
        "None of our checks raised a warning."
        if ran
        else "There is not enough data to judge the risks."
    )


# How the stock SCREENS on the data, deliberately not buy/sell/hold.
def _rating_from(score: float) -> str:
    if score >= 72:
        return "Strong"
    if score >= 60:
        return "Favorable"
    if score >= 45:
        return "Mixed"
    if score >= 33:
        return "Weak"
    return "Very Weak"


_CRITICAL_FACTPACK_FIELDS = {"profile", "fundamentals", "financials", "price"}


def _data_base_conviction(critical_coverage: float) -> str:
    """The strongest conviction the data supports."""
    if critical_coverage >= 0.85:
        return "high"
    if critical_coverage >= 0.70:
        return "medium"
    if critical_coverage >= 0.40:
        return "low"
    return "none"


def _verdict_confidence(fp: R.FactPack):
    """Map the FactPack's coverage/provenance into the unified DataConfidence +
    apply the conviction cap. Critical coverage = how complete the core financial
    facts (profile + fundamentals) are — the inputs a rating actually depends on."""
    from ..services import confidence as C

    dq = fp.data_quality
    overall = float(getattr(dq, "coverage", 0.0) or 0.0)
    crit = [s for s in dq.sources if s.field in _CRITICAL_FACTPACK_FIELDS]
    critical = (sum(float(s.coverage or 0.0) for s in crit) / len(crit)) if crit else overall
    cache = fp.cache
    cache_stale = bool(getattr(cache, "stale", False)) if cache else False
    sources = [
        C.field_provenance(
            s.field,
            s.source,
            coverage=float(s.coverage or 0.0),
            as_of=s.as_of,
            stale=cache_stale,
            critical=s.field in _CRITICAL_FACTPACK_FIELDS,
        )
        for s in dq.sources
    ]
    reason = C.classify_missing_reason(*dq.warnings)
    missing = [
        C.field_provenance(
            s.field,
            "unavailable",
            missing_reason=reason,
            coverage=0.0,
            critical=s.field in _CRITICAL_FACTPACK_FIELDS,
        )
        for s in dq.sources
        if float(s.coverage or 0.0) <= 0.0
    ]
    return C.build_data_confidence(
        overall_coverage=overall,
        critical_coverage=critical,
        sources=sources,
        missing=missing,
        base_conviction=_data_base_conviction(critical),
        confidence=overall,  # the FactPack's own coverage is its confidence signal
        as_of=fp.as_of,
        fetched_at=getattr(cache, "fetched_at", None) if cache else None,
    )


def build_verdict(fp: R.FactPack) -> R.ResearchVerdict:
    """How the company screens on the figures we have. Same pack, same answer.

    There is no rating when the core figures are mostly missing (the shared
    data-confidence rule), or when nothing but the risk checks could run:
    finding no warning is not a strength."""
    dc = _verdict_confidence(fp)
    dims = _dimension_scores(fp)
    scores = [d.score for d in dims if d.score is not None]
    name = fp.name or fp.ticker
    if not dc.directional_allowed:
        rating = INSUFFICIENT_DATA
        summary = (
            f"Only {dc.critical_coverage:.0%} of the core figures for {name} are available. "
            "That is not enough to rate it."
        )
    elif all(d.score is None for d in dims if d.name != "risk"):
        rating = INSUFFICIENT_DATA
        summary = f"We have no valuation, growth, profit or analyst figures to rate {name} on."
    else:
        rating = _rating_from(sum(scores) / len(scores))
        summary = (
            f"{name} screens as {rating.lower()}. {len(scores)} of {len(dims)} areas had data."
            + (f" Main strength: {fp.drivers[0]}." if fp.drivers else "")
            + (f" Main warning: {fp.risk_flags[0]}." if fp.risk_flags else "")
        )
    changes = [
        text
        for text, figure in (
            ("The P/E moving closer to its peers, or further away", fp.valuation.band),
            ("Faster or slower revenue growth", _known(fp.growth.revenue_cagr)),
            ("A change in the net profit margin", _known(fp.quality.net_margin)),
        )
        if figure is not None
    ]
    return R.ResearchVerdict(
        rating=rating,
        conviction="none" if rating == INSUFFICIENT_DATA else dc.conviction_cap,
        summary=summary,
        dimensions=dims,
        catalysts=fp.drivers[:3],
        risks=fp.risk_flags[:3],
        what_would_change_my_mind=changes,
        data_only=True,
        data_confidence=dc,
    )


def _drivers(fp: R.FactPack) -> list[str]:
    """Top plain-language positives, strongest first."""
    out: list[tuple[float, str]] = []
    q, v, g, a = fp.quality, fp.valuation, fp.growth, fp.analyst
    if q.net_margin and q.net_margin > 0.20:
        out.append((q.net_margin, f"High profitability — {q.net_margin:.0%} net margin"))
    if q.roe and q.roe > 0.20:
        out.append((q.roe, f"Strong returns on equity ({q.roe:.0%})"))
    if v.fcf_yield and v.fcf_yield > 0.05:
        out.append((v.fcf_yield, f"Attractive free-cash-flow yield ({v.fcf_yield:.1%})"))
    if g.revenue_cagr and g.revenue_cagr > 0.10:
        out.append((g.revenue_cagr, f"Double-digit revenue growth ({g.revenue_cagr:.0%} CAGR)"))
    if a.implied_upside_pct and a.implied_upside_pct > 0.15:
        out.append(
            (a.implied_upside_pct, f"Analyst targets imply {a.implied_upside_pct:.0%} upside")
        )
    if v.band == "cheap":
        out.append((1.0, "Trades at a discount to sector peers"))
    m = fp.momentum
    if m.trend == "uptrend" and m.price_vs_sma200_pct:
        out.append((0.9, f"In an uptrend — {m.price_vs_sma200_pct:+.0%} vs its 200-day average"))
    if fp.insider.signal == "net buying":
        out.append((0.8, "Insiders were net buyers over the last 90 days"))
    out.sort(key=lambda t: t[0], reverse=True)
    return [s for _, s in out[:4]]


def _risk_checks(fp: R.FactPack) -> list[tuple[bool, Optional[str]]]:
    """Every risk check as (it had data, the warning it raised)."""
    q, v, m = fp.quality, fp.valuation, fp.momentum
    debt, margin, current = map(_known, (q.debt_to_equity, q.net_margin, q.current_ratio))
    cagr, pe, peers = map(_known, (fp.growth.revenue_cagr, v.pe, v.peer_median_pe))
    analysts, beta = fp.analyst.num_analysts, _known(fp.beta)
    rsi, off_high = _known(m.rsi_14), _known(m.pct_from_52w_high)
    checks: list[tuple[bool, Optional[str]]] = []

    def check(had_data: bool, raised: bool, warning: str) -> None:
        checks.append((had_data, warning if raised else None))

    check(
        debt is not None,
        (debt or 0) > 2.0,
        f"High leverage — debt/equity {debt or 0:.1f}×",
    )
    check(margin is not None, (margin or 0) < 0, "Unprofitable — negative net margin")
    check(
        current is not None,
        current is not None and current < 1.0,
        f"Weak liquidity — current ratio {current or 0:.2f}",
    )
    check(cagr is not None, (cagr or 0) < 0, "Shrinking revenue over the trailing window")
    compared = bool(v.band) and pe is not None and peers is not None
    check(
        compared,
        compared and v.band == "rich" and pe > 40,
        f"Rich valuation — P/E {pe or 0:.0f} vs peer median {peers or 0:.0f}",
    )
    check(analysts is not None, analysts is not None and analysts < 3, "Thin analyst coverage")
    check(beta is not None, (beta or 0) > 1.5, f"High market sensitivity (beta {beta or 0:.1f})")
    check(
        rsi is not None,
        (rsi or 0) >= 70,
        f"Technically stretched — RSI {rsi or 0:.0f} (overbought zone)",
    )
    check(
        off_high is not None,
        (off_high or 0) <= -0.30,
        f"Deep below its 52-week high ({off_high or 0:.0%})",
    )
    check(
        fp.insider.signal is not None,
        fp.insider.signal == "net selling",
        "Insiders were net sellers over the last 90 days",
    )
    return checks


def _risk_flags(fp: R.FactPack) -> list[str]:
    """Material risks a reviewer should not miss."""
    return [warning for _, warning in _risk_checks(fp) if warning]


def _present(value) -> bool:
    if isinstance(value, float):
        return math.isfinite(value)
    return value is not None and value != ""


def _data_quality(
    fp: R.FactPack, profile, fund, growth, analyst, peers, news, insider
) -> R.DataQuality:
    """How complete each block is and who supplied it, read from the block the
    page shows. ``_pref`` lets the provider's figure win, so whatever the
    provider did not have came from the free enrichment."""
    v, q, g, a = fp.valuation, fp.quality, fp.growth, fp.analyst

    def merged(field: str, result, shown: dict, core: list, own: Optional[dict] = None):
        if own is None:
            own = result.data.model_dump() if result.data else {}
        names = [name for name, value in shown.items() if _present(value)]
        suppliers = set()
        for name in names:
            suppliers |= set(result.source.split("+")) if _present(own.get(name)) else {"yfinance"}
        from_provider = any(_present(own.get(name)) for name in names)
        return R.SourceRef(
            field=field,
            source="+".join(sorted(suppliers)) or "unavailable",
            as_of=result.as_of if from_provider else None,
            coverage=round(sum(map(_present, core)) / len(core), 3),
        )

    def provider_only(field: str, result):
        return R.SourceRef(
            field=field,
            source=result.source if result.ok else "unavailable",
            as_of=result.as_of,
            coverage=result.coverage,
        )

    rows = growth.data or []
    sources = [
        merged(
            "profile",
            profile,
            fp.model_dump(include={"name", "sector", "industry", "market_cap", "price", "beta"}),
            [fp.name, fp.sector, fp.market_cap, fp.price, fp.beta],
        ),
        merged(
            "fundamentals",
            fund,
            {**v.model_dump(exclude={"peer_median_pe", "band"}), **q.model_dump()},
            [v.pe, v.ps, q.net_margin, q.roe, q.debt_to_equity],
        ),
        merged(
            "growth",
            growth,
            g.model_dump(exclude={"periods"}),
            [
                _pref(g.revenue_cagr, g.revenue_growth_yoy),
                _pref(g.eps_cagr, g.earnings_growth_yoy),
            ],
            own={
                "revenue_cagr": _cagr([r.revenue for r in rows]),
                "eps_cagr": _cagr([r.eps for r in rows]),
            },
        ),
        merged(
            "analyst",
            analyst,
            a.model_dump(exclude={"implied_upside_pct"}),
            [a.num_analysts, a.target_low, a.target_consensus, a.target_high],
        ),
        provider_only("peers", peers),
        provider_only("news", news),
        provider_only("insider", insider),
    ]
    warnings: list[str] = []
    for result in (profile, fund, growth, analyst, peers, news, insider):
        warnings += [w for w in result.warnings if w not in warnings]
    overall = sum(s.coverage for s in sources) / len(sources)
    return R.DataQuality(coverage=round(overall, 3), sources=sources, warnings=warnings)
