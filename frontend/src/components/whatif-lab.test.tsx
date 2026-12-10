/** What-if lab: testing a different risk tolerance, and what that means for
 * saving the result as a plan. */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ScoreResponse } from "@/lib/schemas";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  apiFetch,
}));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));
const book = { id: "pf1" };
const registerUnsavedGuard = () => () => {};
vi.mock("@/lib/portfolio-context", () => ({
  usePortfolioContext: () => ({ current: book, registerUnsavedGuard }),
}));
vi.mock("@/lib/queries", () => ({
  useMyPortfolios: () => ({ data: undefined }),
  useMarketPrices: () => ({ data: undefined }),
  useCopilotPreferences: () => ({ data: undefined, isLoading: false, isError: false }),
}));
vi.mock("@/components/whatif-compare", () => ({ WhatIfCompare: () => <div>compare</div> }));
vi.mock("@/components/save-as-plan", () => ({ SaveAsPlan: () => <div>save-form</div> }));

import { WhatIfLab } from "./whatif-lab";

const BASELINE = { overall_score: 700, risk_preference: 2 } as ScoreResponse;

async function runWith(tolerance?: string) {
  const user = userEvent.setup();
  render(
    <WhatIfLab baseline={BASELINE} saveContext={{ portfolioId: "pf1", source: "scenario" }} />,
  );
  await user.click(screen.getByRole("button", { name: "Add row" }));
  await user.type(screen.getByLabelText("Ticker"), "spy");
  await user.type(screen.getByLabelText("Market value"), "1000");
  if (tolerance) {
    await user.selectOptions(screen.getByLabelText("Risk tolerance for this test"), tolerance);
  }
  await user.click(screen.getByRole("button", { name: "Run what-if" }));
  await screen.findByText("compare");
}

beforeEach(() => {
  apiFetch.mockReset();
  apiFetch.mockImplementation(async (_path: string, init: { body: { risk_preference: number } }) => ({
    overall_score: 650,
    risk_preference: init.body.risk_preference,
  }));
});

describe("WhatIfLab risk tolerance", () => {
  it("uses the real score's tolerance unless changed, and can be saved", async () => {
    await runWith();
    expect(apiFetch.mock.calls[0][1].body.risk_preference).toBe(2);
    expect(screen.getByRole("button", { name: "Save as risk plan" })).toBeInTheDocument();
    expect(screen.queryByText(/different risk tolerance/)).not.toBeInTheDocument();
  });

  it("scores with the chosen tolerance, says so, and will not save it as the plan's effect", async () => {
    await runWith("5");
    expect(apiFetch.mock.calls[0][1].body.risk_preference).toBe(5);
    expect(screen.getByText(/different risk tolerance from your real score/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save as risk plan" })).not.toBeInTheDocument();
  });
});
