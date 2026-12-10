/** What-if lab: testing a different risk tolerance, and what that means for
 * saving the result as a plan. */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ScoreResponse } from "@/lib/schemas";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  apiFetch,
}));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));
const ctx = { current: { id: "pf1" } };
const registerUnsavedGuard = () => () => {};
vi.mock("@/lib/portfolio-context", () => ({
  usePortfolioContext: () => ({ ...ctx, registerUnsavedGuard }),
}));
vi.mock("@/lib/queries", () => ({
  useMyPortfolios: () => ({ data: undefined }),
  useMarketPrices: () => ({ data: undefined }),
  useCopilotPreferences: () => ({ data: undefined, isLoading: false, isError: false }),
}));
vi.mock("@/components/whatif-compare", () => ({ WhatIfCompare: () => <div>compare</div> }));
vi.mock("@/components/save-as-plan", () => ({ 
  SaveAsPlan: ({ proposedChanges }: { proposedChanges: unknown }) => (
    <div data-testid="save-form">{JSON.stringify(proposedChanges)}</div>
  ),
}));

import { WhatIfLab } from "./whatif-lab";

type Settle = { resolve: (v: unknown) => void; reject: (e: Error) => void };
const BASELINE = { overall_score: 700, risk_preference: 2 } as ScoreResponse;

const lab = (baseline = BASELINE) => (
  <WhatIfLab baseline={baseline} saveContext={{ portfolioId: "pf1", source: "scenario" }} />
);

async function runWith(tolerance?: string) {
  const user = userEvent.setup();
  const view = render(lab());
  await user.click(screen.getByRole("button", { name: "Add row" }));
  await user.type(screen.getByLabelText("Ticker"), "spy");
  await user.type(screen.getByLabelText("Market value"), "1000");
  if (tolerance) {
    await user.selectOptions(screen.getByLabelText("Risk tolerance for this test"), tolerance);
  }
  await user.click(screen.getByRole("button", { name: "Run what-if" }));
  await screen.findByText("compare");
  return { user, view };
}

beforeEach(() => {
  ctx.current = { id: "pf1" };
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

  it("closes a save form that is already open when the real score's tolerance moves away", async () => {
    const { user, view } = await runWith();
    await user.click(screen.getByRole("button", { name: "Save as risk plan" }));
    expect(screen.getByTestId("save-form")).toBeInTheDocument();
    view.rerender(lab({ ...BASELINE, risk_preference: 4 }));
    expect(screen.queryByTestId("save-form")).not.toBeInTheDocument();
  });

  it("forgets the chosen tolerance when the book changes", async () => {
    const { user, view } = await runWith("5");
    ctx.current = { id: "pf2" };
    view.rerender(lab());
    await user.click(screen.getByRole("button", { name: "Add row" }));
    expect(screen.getByLabelText("Risk tolerance for this test")).toHaveValue("2");
  });
});

describe("WhatIfLab results belong to the holdings that were scored", () => {
  it("will not save holdings that were edited after the run, until it is run again", async () => {
    const { user } = await runWith();
    await user.click(screen.getByRole("button", { name: "Save as risk plan" }));
    await user.click(screen.getByRole("button", { name: "+10%" }));
    expect(screen.queryByTestId("save-form")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save as risk plan" })).not.toBeInTheDocument();
    expect(screen.getByText(/You changed the holdings after this run/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Run what-if" }));
    await user.click(await screen.findByRole("button", { name: "Save as risk plan" }));
    expect(screen.getByTestId("save-form")).toHaveTextContent("1100");
  });

  it("holdings edited while a run is in flight count as edited", async () => {
    const { user, view } = await runWith();
    let land!: (v: unknown) => void;
    apiFetch.mockReturnValue(new Promise((resolve) => (land = resolve)));
    await user.click(screen.getByRole("button", { name: "Run what-if" }));
    await user.click(screen.getByRole("button", { name: "+10%" }));
    await act(async () => land({ overall_score: 600, risk_preference: 2 }));
    view.rerender(lab());
    expect(screen.getByText(/You changed the holdings after this run/)).toBeInTheDocument();
  });

  it.each([
    ["result", (land: Settle) => land.resolve({ overall_score: 600, risk_preference: 2 })],
    ["failure", (land: Settle) => land.reject(new Error("down"))],
  ])("drops a late %s from the book the user has left", async (_, settle) => {
    const { user, view } = await runWith();
    let land!: Settle;
    apiFetch.mockReturnValue(new Promise((resolve, reject) => (land = { resolve, reject })));
    await user.click(screen.getByRole("button", { name: "Run what-if" }));
    ctx.current = { id: "pf2" };
    view.rerender(lab());
    await act(async () => settle(land));
    expect(screen.queryByText("compare")).not.toBeInTheDocument();
    expect(screen.queryByText(/Could not score/)).not.toBeInTheDocument();
    // … and the new book can be tested straight away.
    await user.click(screen.getByRole("button", { name: "Add row" }));
    expect(screen.getByRole("button", { name: "Run what-if" })).toBeEnabled();
  });

  it("a late answer does not end the new book's own run", async () => {
    const { user, view } = await runWith();
    let land!: Settle;
    apiFetch.mockReturnValue(new Promise((resolve, reject) => (land = { resolve, reject })));
    await user.click(screen.getByRole("button", { name: "Run what-if" }));
    ctx.current = { id: "pf2" };
    view.rerender(lab());
    apiFetch.mockReturnValue(new Promise(() => {}));
    await user.click(screen.getByRole("button", { name: "Add row" }));
    await user.click(screen.getByRole("button", { name: "Run what-if" }));
    await act(async () => land.reject(new Error("down")));
    expect(screen.getByRole("button", { name: "Scoring…" })).toBeDisabled();
  });
});
