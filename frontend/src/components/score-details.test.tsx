/** "All score details": closed at first, and everything the old score page
 * showed about the number is inside. */

import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import type { ScoreResponse } from "@/lib/schemas";
import { ScoreDetails } from "./score-details";

vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));
vi.mock("@/components/ui/allocation-donut", () => ({ AllocationDonut: () => null }));

const SCORE = {
  overall_score: 520,
  risk_preference: 3,
  risk_target: {},
  dimensions: {},
  metrics: {
    annual_return: 0.04,
    annual_volatility: 0.3,
    sharpe_ratio: 0.9,
    max_drawdown: 0.2,
    var_95_daily: 0.03,
    cvar_95_daily: 0.04,
    beta_to_benchmark: 1.4,
    total_value: 200000,
    net_equity: 100000,
    leverage: 2,
    cash_weight: 0,
    data_coverage: 1,
    observations: 252,
    data_quality_notes: [],
  },
  reason_codes: [{ code: "margin_leverage", severity: "high", detail: "You are using margin." }],
  options: {
    penalty: 30, base_score: 550, contracts: 1, flags: [], penalty_breakdown: [],
    net_delta: 0, net_gamma: 0, net_theta: 0, net_vega: 0,
  },
  concentration: { num_holdings: 3, top_holding_ticker: "AAA", top_holding_weight: 0.5, sectors: [] },
} as unknown as ScoreResponse;

describe("ScoreDetails", () => {
  it("is closed at first and opens on request", () => {
    const { container } = render(<ScoreDetails score={SCORE} />);
    const details = container.querySelector("details")!;
    expect(details).not.toHaveAttribute("open");
    expect(screen.getByText("Why this score")).not.toBeVisible();
    fireEvent.click(screen.getByText("All score details"));
    expect(screen.getByText("Why this score")).toBeVisible();
  });

  it("holds the reasons, option effect, concentration, market drop, figures and margin cost", () => {
    render(<ScoreDetails score={SCORE} />);
    for (const heading of [
      "You are using margin.",
      "Options are affecting this score",
      "Concentration",
      "If the market drops",
      "Metrics",
      "Financing & liquidity",
    ]) {
      expect(screen.getByText(heading)).toBeInTheDocument();
    }
  });
});
