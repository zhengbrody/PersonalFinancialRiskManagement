/** The heavier tools: nothing runs until one is opened, and then only once. */

import { beforeEach, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const h = vi.hoisted(() => {
  const read = () => ({ data: undefined as unknown, isError: false, error: new Error("x"), reset: vi.fn(), mutate: vi.fn() });
  return { sweep: read(), frontier: read(), history: read(), book: "pf1", mounts: {} as Record<string, number> };
});
vi.mock("@/lib/portfolio-context", () => ({ usePortfolioContext: () => ({ activePortfolioId: h.book }) }));
vi.mock("@/lib/auth-context", () => ({ useAuth: () => ({ user: { id: "u1" } }) }));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));
vi.mock("@/lib/queries", () => ({
  useScenarios: () => h.sweep,
  useEfficientFrontier: () => h.frontier,
  useHistoricalScenarios: () => h.history,
}));
vi.mock("@/components/risk-report", () => ({ RiskErrorPanel: () => <div>error</div> }));
async function tool(name: string) {
  const { useEffect } = await import("react");
  return function Tool() {
    useEffect(() => {
      h.mounts[name] = (h.mounts[name] ?? 0) + 1;
    }, []);
    return <div>{name}</div>;
  };
}
vi.mock("@/components/factor-stress-lab", async () => ({ FactorStressLab: await tool("factors") }));
vi.mock("@/components/crisis-replay", async () => ({ CrisisReplayPanel: await tool("replay") }));
vi.mock("@/components/stress-validation", async () => ({ StressValidationPanel: await tool("accuracy") }));
vi.mock("@/components/historical-scenarios", async () => ({ HistoricalScenarios: await tool("history") }));
vi.mock("@/components/scenario-charts", async () => ({
  MarketMoveSweep: await tool("sweep"),
  EfficientFrontierChart: await tool("frontier"),
}));

import { track } from "@/lib/analytics";
import { StressTools } from "./stress-tools";

beforeEach(() => {
  h.book = "pf1";
  h.mounts = {};
  for (const read of [h.sweep, h.frontier, h.history]) {
    Object.assign(read, { data: undefined, isError: false });
    read.mutate.mockClear();
    read.reset.mockClear();
  }
  vi.mocked(track).mockClear();
});
const open = (name: RegExp) => userEvent.click(screen.getByRole("button", { name }));

it("computes nothing until a tool is opened, then only that one, once", async () => {
  render(<StressTools />);
  expect(h.mounts).toEqual({});
  for (const read of [h.sweep, h.frontier, h.history]) expect(read.mutate).not.toHaveBeenCalled();

  await open(/If the market index moves/);
  expect(h.sweep.mutate).toHaveBeenCalledTimes(1);
  expect(h.history.mutate).not.toHaveBeenCalled();
  expect(h.frontier.mutate).not.toHaveBeenCalled();

  await open(/Factor stress lab/);
  expect(await screen.findByText("factors")).toBeVisible();
  await open(/If the market index moves/);
  expect(h.sweep.mutate).toHaveBeenCalledTimes(1);
  expect(screen.getByText("factors")).not.toBeVisible();
  await open(/Factor stress lab/);
  expect(h.mounts).toEqual({ factors: 1 });
  expect(vi.mocked(track).mock.calls.map(([, p]) => p)).toEqual([
    { tool: "sweep" }, { tool: "factors" }, { tool: "sweep" }, { tool: "factors" },
  ]); // prettier-ignore
});

it("offers a retry after a failure", async () => {
  h.history.isError = true;
  render(<StressTools />);
  await open(/Past crises on your holdings/);
  expect(screen.getByText("error")).toBeInTheDocument();
  h.history.mutate.mockClear();
  await open(/^Try again$/);
  expect(h.history.reset).toHaveBeenCalledTimes(1);
  expect(h.history.mutate).toHaveBeenCalledTimes(1);
});

it("closes every tool when the portfolio changes, so nothing runs for the new one unasked", async () => {
  const { rerender } = render(<StressTools />);
  await open(/Crisis replay by holding/);
  expect(await screen.findByText("replay")).toBeVisible();
  h.book = "pf2";
  rerender(<StressTools />);
  expect(screen.queryByText("replay")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Crisis replay/ })).toHaveAttribute("aria-pressed", "false");
  expect(h.mounts).toEqual({ replay: 1 });
});
