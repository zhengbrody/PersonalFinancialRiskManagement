/**
 * HistoricalScenarios: renders one card per replayed crisis; renders nothing
 * when there are no usable episodes (fail-soft).
 */

import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { HistoricalScenarios } from "./historical-scenarios";
import type { HistoricalScenarios as HS } from "@/lib/queries";

const DATA: HS = {
  scenarios: [
    {
      label: "COVID-19 crash",
      start: "2020-02-19",
      end: "2020-03-23",
      portfolio_return: -0.28,
      market_return: -0.34,
      max_drawdown: -0.3,
      coverage: 1.0,
      missing: [],
      recovery_status: "recovered",
      recovery_days: 120,
      recovery_as_of: "2020-08-10",
    },
    {
      label: "Global Financial Crisis",
      start: "2007-10-09",
      end: "2009-03-09",
      portfolio_return: -0.5,
      market_return: -0.55,
      max_drawdown: -0.56,
      coverage: 0.6,
      missing: ["NEWCO", "ZZZ"],
      recovery_status: "not_recovered",
      recovery_days: null,
      recovery_as_of: "2026-12-15",
    },
  ],
  notes: ["Cash and any margin loan are left out."],
};

describe("HistoricalScenarios", () => {
  it("renders an episode card per crisis with the portfolio return", () => {
    render(<HistoricalScenarios data={DATA} loading={false} />);
    expect(screen.getByText("If history repeated")).toBeInTheDocument();
    expect(screen.getByText("COVID-19 crash")).toBeInTheDocument();
    expect(screen.getByText("-28.0%")).toBeInTheDocument(); // portfolio return
    expect(screen.getByText("120 trading days")).toBeInTheDocument();
    expect(screen.getByText("not recovered as of 2026-12-15")).toBeInTheDocument();
    expect(screen.getByText("60%")).toBeInTheDocument();
    expect(screen.getByText("NEWCO, ZZZ")).toBeInTheDocument();
    expect(screen.getByText(/not what your account earned/)).toBeInTheDocument();
    expect(screen.getByText("Cash and any margin loan are left out.")).toBeInTheDocument();
  });

  it("says it cannot tell, rather than that the holdings never recovered", () => {
    const [covid, crisis] = DATA.scenarios;
    const unknown = {
      ...crisis,
      portfolio_return: null,
      market_return: null,
      max_drawdown: null,
      coverage: null,
      recovery_status: "unknown" as const,
      recovery_as_of: null,
    };
    render(<HistoricalScenarios data={{ scenarios: [covid, unknown] }} loading={false} />);
    expect(screen.getByText("cannot estimate")).toBeInTheDocument();
    expect(screen.getByText("not enough price history for this period")).toBeInTheDocument();
    expect(screen.queryByText(/not recovered/)).toBeNull();
  });

  it("never reads a share it does not know as full", () => {
    const [covid] = DATA.scenarios;
    const row = { ...covid, coverage: null, missing: ["ZZZ"] };
    render(<HistoricalScenarios data={{ scenarios: [row] }} loading={false} />);
    expect(screen.getByText("unknown")).toBeInTheDocument();
    expect(screen.getByText("ZZZ")).toBeInTheDocument();
  });

  it("renders nothing when there are no episodes", () => {
    const { container } = render(
      <HistoricalScenarios data={{ scenarios: [] }} loading={false} />,
    );
    expect(container.firstChild).toBeNull();
  });
});
