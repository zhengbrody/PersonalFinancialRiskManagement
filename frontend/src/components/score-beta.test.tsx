/** Beta stands next to the score: shown on its own, with what it covers, and
 * never offered as a reason for the score or a way to raise it. */

import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import type { ScoreResponse } from "@/lib/schemas";
import { buildLevers } from "./improve-score";
import { ScoreDrivers } from "./score-drivers";
import { ScoreMetricsCard } from "./score-metrics";

vi.mock("@/components/ui/bar-chart", () => ({ HorizontalBarChart: () => null }));

function score(beta: number | null): ScoreResponse {
  return {
    overall_score: 640,
    risk_preference: 3,
    // An answer cached before the change can still carry the old beta target.
    risk_target: { label: "Balanced growth", annual_volatility: 0.14, beta: 0.8 },
    dimensions: {
      risk_match: { name: "Risk Match", score: 8, status: "Good", detail: "Vol 14.5% vs target 14.0%." },
    },
    metrics: {
      annual_return: 0.08,
      annual_volatility: 0.145,
      sharpe_ratio: 0.9,
      max_drawdown: 0.1,
      var_95_daily: 0.01,
      cvar_95_daily: 0.02,
      beta_to_benchmark: beta,
      total_value: 10_000,
      net_equity: 10_000,
      leverage: 1,
      observations: 250,
      data_quality_notes: [],
    },
  } as unknown as ScoreResponse;
}

describe("beta next to the score", () => {
  it("shows the figure, what it covers and that the score does not use it", () => {
    render(<ScoreMetricsCard result={score(1.35)} />);
    expect(screen.getByText("1.35")).toBeInTheDocument();
    expect(screen.getByText(/your account moved about 1\.35%, with any loan and cash but without options/)).toBeInTheDocument();
    expect(screen.getByText(/does not change your score/)).toBeInTheDocument();
  });

  it("says so when it could not be measured, and shows no number", () => {
    render(<ScoreMetricsCard result={score(null)} />);
    expect(screen.getByText("Not available")).toBeInTheDocument();
    expect(screen.queryByText(/your account moved about/)).toBeNull();
  });

  it("is not given as a reason for the score, or as a way to raise it", () => {
    const { container } = render(<ScoreDrivers score={score(3)} />);
    expect(screen.getByText("Volatility")).toBeInTheDocument();
    expect(container.textContent).toContain("14.50% · target 14.00%");
    expect(container.textContent).not.toMatch(/beta/i);
    expect(buildLevers(score(3))).toEqual([]);
  });
});
