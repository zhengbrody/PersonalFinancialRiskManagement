"""The full research report: one self-contained, printable HTML document.

Assembled from the same cached engines as the page, with no model. Each section
fails soft: an engine that gave nothing becomes a note in its section and a line
in "Sources and gaps".
"""

from __future__ import annotations

from typing import Optional

from ..schemas.report import (
    AnalystReportOutput,
    AnalystReportProvenanceAppendix,
    AnalystReportSection,
)
from ..schemas.research import DataProvenanceItem, FactPack, MissingDataItem, dataset_words
from . import report_html as rh
from . import (
    research_dcf,
    research_earnings,
    research_factpack,
    research_financials,
    research_peers,
    research_thesis,
)
from ._common import iso_now, safe
from .providers import registry


def _whole(value: Optional[float]) -> str:
    return "—" if value is None else f"{value:,.0f}"


def _vs_estimate(beat: Optional[bool]) -> str:
    return "—" if beat is None else ("Beat" if beat else "Miss")


# How the valuation model got an assumption.
_BASIS = {
    "reported": "Reported",
    "derived": "Calculated from reports",
    "default": "Typical value",
    "user_override": "Your value",
    "unavailable": "Not available",
}


def build_analyst_report(ticker: str) -> AnalystReportOutput:
    tk = ticker.strip().upper()
    gen = iso_now()

    fin = safe(
        "research.report.financials", lambda: research_financials.build_research_fact_pack(tk)
    )
    fp = safe("research.report.factpack", lambda: research_factpack.build_fact_pack_cached(tk))
    dcf = safe("research.report.dcf", lambda: research_dcf.build_dcf(tk))
    peers = safe("research.report.peers", lambda: research_peers.build_peer_comparison(tk))
    earn = safe("research.report.earnings", lambda: research_earnings.build_earnings_comparison(tk))
    thesis = safe(
        "research.report.thesis",
        lambda: research_thesis.build_thesis(tk, fp=fp, dcf=dcf, earn=earn),
    )

    name = (getattr(fin, "snapshot", None) and fin.snapshot.name) or tk
    as_of = (getattr(fin, "as_of", None)) or (getattr(earn, "as_of", None)) or ""

    sections: list[AnalystReportSection] = []
    prov: list[DataProvenanceItem] = []
    missing: list[MissingDataItem] = []
    body: list[str] = []

    def add(key: str, title: str, inner: str | None, *, note: str | None = None):
        if inner:
            body.append(rh._section(title, inner))
            sections.append(AnalystReportSection(key=key, title=title, included=True))
        else:
            body.append(
                rh._section(title, f"<p class='muted'>{rh.esc(note or 'Data unavailable.')}</p>")
            )
            sections.append(AnalystReportSection(key=key, title=title, included=False, note=note))

    # ── Company snapshot
    if fin is not None:
        s = fin.snapshot
        add(
            "snapshot",
            "Company snapshot",
            rh._kpis(
                [
                    ("Sector", rh.esc(s.sector or "—")),
                    ("Industry", rh.esc(s.industry or "—")),
                    ("Price", rh._money(s.price)),
                    ("Market cap", rh._money(s.market_cap)),
                ]
            ),
        )
        prov.extend(fin.provenance)
        missing.extend(fin.missing_data)
    else:
        add("snapshot", "Company snapshot", None, note="Financial data unavailable.")
        missing.append(MissingDataItem(dataset="financials", reason="empty"))

    # ── Executive summary
    if thesis is not None:
        inner = ""
        if thesis.key_debate:
            inner += f"<p>{rh.esc(thesis.key_debate)}</p>"
        empty = "Nothing in the figures points this way."
        inner += "<h4>Bull case</h4>" + rh._bullets(thesis.bull_case, empty=empty)
        inner += "<h4>Bear case</h4>" + rh._bullets(thesis.bear_case, empty=empty)
        add("exec_summary", "Executive summary", inner)
    else:
        add("exec_summary", "Executive summary", None)

    # ── Financial trend
    if fin is not None and fin.quarters:
        rows = [
            [
                rh.esc(q.period),
                rh._money(q.revenue),
                rh._pct(q.gross_margin),
                rh._pct(q.operating_margin),
                rh._pct(q.net_margin),
                rh._num(q.eps),
            ]
            for q in fin.quarters
        ]
        t = fin.trend
        inner = rh._kpis(
            [
                ("TTM revenue", rh._money(t.ttm_revenue)),
                ("Revenue YoY", rh._signed_pct(t.revenue_yoy)),
                ("Revenue QoQ", rh._signed_pct(t.revenue_qoq)),
                ("EPS YoY", rh._signed_pct(t.eps_yoy)),
            ]
        ) + rh._table(["Period", "Revenue", "Gross %", "Op %", "Net %", "EPS"], rows)
        add("financials", "Financial trend (quarterly)", inner)
    else:
        add("financials", "Financial trend (quarterly)", None)

    # ── DCF model summary + scenario range
    if dcf is not None and dcf.valid:
        i = dcf.inputs
        scen = {s.name: s.implied_value_per_share for s in dcf.scenarios}
        inner = rh._kpis(
            [
                ("Current price", rh._money(dcf.current_price)),
                ("Bear", rh._money(scen.get("bear"))),
                ("Base", rh._money(scen.get("base"))),
                ("Bull", rh._money(scen.get("bull"))),
                ("Base upside", rh._signed_pct(dcf.upside_pct)),
            ]
        )
        inner += rh._table(
            ["Assumption", "Value", "Basis"],
            [
                ["Discount rate (WACC)", rh._pct(i.wacc.value), _BASIS[i.wacc.source_type]],
                [
                    "Terminal growth",
                    rh._pct(i.terminal_growth.value),
                    _BASIS[i.terminal_growth.source_type],
                ],
                ["Tax rate", rh._pct(i.tax_rate.value), _BASIS[i.tax_rate.source_type]],
                ["Net debt", rh._money(i.net_debt.value), _BASIS[i.net_debt.source_type]],
                [
                    "Diluted shares",
                    _whole(i.diluted_shares.value),
                    _BASIS[i.diluted_shares.source_type],
                ],
            ],
        )
        add("dcf", "Valuation model", inner)
        prov.extend(i.provenance)
        missing.extend(i.missing_data)
    else:
        add("dcf", "Valuation model", None, note="Not enough data to run the valuation model.")

    # ── Peer comparison
    if peers is not None and len(peers.rows) > 1:
        rows = [
            [
                rh.esc(r.ticker) + (" *" if r.is_subject else ""),
                rh._money(r.market_cap),
                rh._signed_pct(r.revenue_growth),
                rh._pct(r.net_margin),
                rh._num(r.pe),
                rh._num(r.ev_ebitda),
            ]
            for r in peers.rows
        ]
        add(
            "peers",
            "Peer comparison",
            rh._table(["Ticker", "Mkt cap", "Rev gr", "Net %", "P/E", "EV/EBITDA"], rows)
            + f"<p class='muted'>* {rh.esc(tk)}</p>",
        )
        # A blank about the company itself is already a dash in this table.
        missing.extend(m for m in peers.missing_data if m.dataset == "peers")
    else:
        add("peers", "Peer comparison", None)

    # ── Earnings analysis
    if earn is not None and earn.periods:
        rows = [
            [
                rh.esc(p.period),
                rh._money(p.revenue),
                rh._signed_pct(p.revenue_yoy),
                _vs_estimate(p.revenue_beat),
                rh._num(p.eps),
                rh._signed_pct(p.eps_yoy),
                _vs_estimate(p.eps_beat),
            ]
            for p in earn.periods
        ]
        inner = ""
        if earn.summary.headline:
            inner += f"<p>{rh.esc(earn.summary.headline)}</p>"
        inner += rh._table(
            [
                "Period",
                "Revenue",
                "Revenue YoY",
                "Revenue vs estimate",
                "EPS",
                "EPS YoY",
                "EPS vs estimate",
            ],
            rows,
        )
        tr = earn.transcript
        inner += (
            f"<p class='muted'>Transcript: {'available' if tr.available else 'unavailable'}"
            + (
                f" — FY{tr.fiscal_year} Q{tr.quarter}, {rh.esc(tr.date or '')}"
                if tr.available
                else ""
            )
            + "</p>"
        )
        add("earnings", "Earnings analysis", inner)
        prov.extend(earn.provenance)
        missing.extend(earn.missing_data)
    else:
        add("earnings", "Earnings analysis", None)

    # ── Warnings + what to watch
    facts = fp if fp is not None else FactPack(ticker=tk)
    add(
        "risks",
        "Warnings",
        rh._bullets(facts.risk_flags, empty=research_factpack.no_warnings(facts)),
    )
    monitor = thesis.monitor_next_quarter if thesis is not None else []
    add(
        "monitoring",
        "What to watch next quarter",
        rh._bullets(monitor, empty="There is not enough data to say."),
    )

    # ── Sources and gaps. Two engines can read the same statements, so each line
    # is listed once.
    prov_rows = [
        [dataset_words(p.dataset), registry.label(p.source), p.as_of or "—", rh._pct(p.coverage, 0)]
        for p in prov
    ]
    prov_rows = [row for i, row in enumerate(prov_rows) if row not in prov_rows[:i]]
    gaps = list(dict.fromkeys(m.text for m in missing))
    appendix = rh._table(["Figures", "Source", "As of", "Complete"], prov_rows) + (
        "<h4>What is missing</h4>" + rh._bullets(gaps) if gaps else ""
    )
    body.append(rh._section("Sources and gaps", appendix, appendix=True))
    sections.append(AnalystReportSection(key="provenance", title="Sources and gaps"))

    html = rh._document(
        title=f"{name} ({tk}) — Research report",
        subtitle="Every figure comes from the sources listed at the end. For education only, not financial advice.",
        as_of=str(as_of or ""),
        kind="research",
        body="".join(body),
    )

    return AnalystReportOutput(
        ticker=tk,
        title=f"{name} ({tk}) — Research report",
        generated_at=gen,
        as_of=str(as_of or "") or None,
        html=html,
        sections=sections,
        provenance=AnalystReportProvenanceAppendix(items=prov, missing_data=missing),
    )
