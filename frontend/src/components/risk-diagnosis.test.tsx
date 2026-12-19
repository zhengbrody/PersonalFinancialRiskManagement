/**
 * RiskDiagnosis / ActionCards renderer tests.
 *
 * Presentational components, fed the explain query state directly (no network,
 * no auth).
 */

import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { ActionCards, RiskDiagnosis } from "./risk-diagnosis";
import type { RiskExplain } from "@/lib/queries";

// analytics is a prod-only no-op; stub so the effect never touches PostHog.
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));

const BASE: RiskExplain = {
  severity: "elevated",
  headline: "Concentration is your main risk right now.",
  summary_bullets: ["NVDA drives 41% of portfolio VaR.", "Returns lag the risk taken."],
  primary_driver: "Concentration in NVDA (41% of portfolio VaR)",
  watch_items: ["Daily VaR 95: -2.1%"],
  suggested_actions: [
    {
      reason: "Single-name concentration in NVDA",
      evidence: "NVDA contributes 41% of total portfolio VaR.",
      next_step: "Compare downside in the What-if lab with your largest position scaled down.",
      disclaimer: "Educational, not financial advice.",
    },
  ],
  caveats: ["Educational, not financial advice."],
  ai_generated: false,
};

describe("RiskDiagnosis", () => {
  it("shows a skeleton while loading with no data", () => {
    const { container } = render(
      <RiskDiagnosis explain={undefined} loading source="score" />,
    );
    expect(container.querySelector(".animate-pulse")).toBeTruthy();
  });

  it("renders severity, headline, bullets, the first thing to look at and the price date", () => {
    render(
      <RiskDiagnosis explain={{ ...BASE, price_date: "2026-12-14" }} loading={false} source="score" />,
    );
    expect(screen.getByText(/elevated risk/i)).toBeInTheDocument();
    expect(screen.getByText(/concentration is your main risk/i)).toBeInTheDocument();
    expect(screen.getByText(/NVDA drives 41% of portfolio VaR/i)).toBeInTheDocument();
    expect(screen.getByText(BASE.primary_driver)).toBeInTheDocument();
    expect(screen.getByText(/prices up to 2026-12-14/i)).toBeInTheDocument();
  });

  it("shows no rating without enough data, names the gaps and says where to fix them", () => {
    render(
      <RiskDiagnosis
        explain={{
          ...BASE,
          severity: "high",
          directional_allowed: false,
          primary_driver: "Missing: a price for BBB",
          data_gaps: ["a price for BBB", "the deepest past fall"],
        }}
        loading={false}
        source="risk"
      />,
    );
    expect(screen.queryByText(/high risk/i)).not.toBeInTheDocument();
    expect(screen.getByText("Not rated")).toBeInTheDocument();
    expect(screen.queryByText(/look at this first/i)).not.toBeInTheDocument();
    expect(screen.getByText("a price for BBB")).toBeInTheDocument();
    expect(screen.getByText("the deepest past fall")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /check your holdings/i })).toHaveAttribute(
      "href",
      "/portfolios",
    );
  });

  it("offers Copilot with the question ready, and says nothing is sent yet", () => {
    render(<RiskDiagnosis explain={BASE} loading={false} source="score" />);
    const href = screen.getByRole("link", { name: /ask copilot/i }).getAttribute("href")!;
    expect(new URL(href, "https://x.test").searchParams.get("q")).toMatch(/main risks/);
    expect(screen.getByText(/nothing is sent until you press ask/i)).toBeInTheDocument();
  });
});

describe("ActionCards", () => {
  it("renders each action with its disclaimer", () => {
    render(<ActionCards explain={BASE} loading={false} />);
    expect(screen.getByText(/single-name concentration in NVDA/i)).toBeInTheDocument();
    expect(screen.getByText(/educational, not financial advice/i)).toBeInTheDocument();
  });

  it("shows a calm message when there are no actions", () => {
    render(<ActionCards explain={{ ...BASE, suggested_actions: [] }} loading={false} />);
    expect(screen.getByText(/none of the checks/i)).toBeInTheDocument();
  });
});
