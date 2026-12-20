"""Bull and bear points, and the research report document."""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field

from .research import DataProvenanceItem, MissingDataItem

_DISCLAIMER = (
    "For education and research only, not investment advice. Every sentence is built from the "
    "figures shown. Check them against the company's own filings."
)


class ThesisOutput(BaseModel):
    ticker: str
    generated_at: Optional[str] = None
    bull_case: list[str] = Field(default_factory=list)
    bear_case: list[str] = Field(default_factory=list)
    key_debate: Optional[str] = None
    what_would_change_view: list[str] = Field(default_factory=list)
    monitor_next_quarter: list[str] = Field(default_factory=list)
    questions_for_management: list[str] = Field(default_factory=list)
    ai_generated: bool = False  # True = a model picked the order; the words are always ours
    # Always empty. Pages loaded before this release need them to be present.
    red_flags: list[str] = Field(default_factory=list)
    flagged_numbers: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    disclaimer: str = _DISCLAIMER


# ── Analyst HTML report (Part C) ─────────────────────────────────────


class AnalystReportSection(BaseModel):
    key: str  # "cover" | "snapshot" | "exec_summary" | "financials" | ...
    title: str
    included: bool = True
    note: Optional[str] = None  # e.g. why a section is empty/partial


class AnalystReportProvenanceAppendix(BaseModel):
    items: list[DataProvenanceItem] = Field(default_factory=list)
    missing_data: list[MissingDataItem] = Field(default_factory=list)


class AnalystReportOutput(BaseModel):
    ticker: str
    title: str
    generated_at: Optional[str] = None
    as_of: Optional[str] = None
    html: str  # full self-contained HTML document (PDF-ready)
    sections: list[AnalystReportSection] = Field(default_factory=list)
    provenance: AnalystReportProvenanceAppendix = Field(
        default_factory=AnalystReportProvenanceAppendix
    )
    disclaimer: str = _DISCLAIMER
