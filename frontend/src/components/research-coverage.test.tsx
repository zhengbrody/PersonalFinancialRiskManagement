/** The list of sources: who supplied each figure, and why one is missing. */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";

const coverageMock = vi.fn();
vi.mock("@/lib/queries", () => ({
  useResearchCoverage: () => coverageMock(),
}));

import { ResearchCoverageList } from "./research-coverage";

const DATA = {
  ticker: "AAPL",
  as_of: "2026-07-14",
  fields: [
    {
      field: "price",
      source: "fmp",
      source_type: "primary",
      label: "FMP",
      group: "Price & history",
      as_of: "2026-07-14",
      coverage: 1.0,
      critical: true,
    },
    {
      field: "analyst_estimates",
      source: "yfinance",
      source_type: "secondary",
      label: "Yahoo Finance",
      group: "Analysts & earnings",
      coverage: 1.0,
      critical: false,
      fallback_used: true,
    },
  ],
  missing: [
    {
      field: "cashflow_statement_quarterly",
      source: "unavailable",
      source_type: "derived",
      group: "Financial statements",
      coverage: 0.0,
      critical: true,
      missing_reason: "unsupported",
    },
  ],
  data_confidence: {
    label: "medium",
    confidence: 0.6,
    overall_coverage: 0.66,
    critical_coverage: 0.66,
    conviction_cap: "low",
    directional_allowed: true,
    stale: false,
    fallback_used: true,
    sources: [],
    missing: [],
    reason_codes: [],
  },
};

beforeEach(() => {
  coverageMock.mockReturnValue({ data: DATA, isLoading: false, isError: false });
});

describe("ResearchCoverageList", () => {
  it("groups the figures and names who supplied each one", () => {
    render(<ResearchCoverageList ticker="AAPL" />);
    expect(screen.getByText("Price & history")).toBeInTheDocument();
    expect(screen.getByText("FMP, to 2026-07-14")).toBeInTheDocument();
    expect(screen.getByText("Yahoo Finance")).toBeInTheDocument();
    expect(screen.getAllByText("key")).toHaveLength(2); // price and cash flow
  });

  it("says why a figure is missing, in plain words", () => {
    render(<ResearchCoverageList ticker="AAPL" />);
    expect(screen.getByText("Missing: not available")).toBeInTheDocument();
    const late = { ...DATA.missing[0], missing_reason: "rate_limited" };
    coverageMock.mockReturnValue({ data: { ...DATA, missing: [late] } });
    render(<ResearchCoverageList ticker="AAPL" />);
    expect(
      screen.getByText("Missing: could not be loaded, try again later"),
    ).toBeInTheDocument();
  });

  it("says so when the list itself could not be loaded", () => {
    coverageMock.mockReturnValue({ data: undefined, isLoading: false, isError: true });
    render(<ResearchCoverageList ticker="AAPL" />);
    expect(screen.getByText(/could not be loaded/)).toBeInTheDocument();
  });
});
