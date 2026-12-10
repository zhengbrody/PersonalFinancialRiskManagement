/** AnalyzeWorkspace — URL-driven tabs, lazy stage mounting, and the visited
 * panels staying rendered. Heavy children + data hooks are stubbed so this
 * isolates the workspace SHELL logic. */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const pushMock = vi.fn();
const searchState = { view: "overview" as string | null };
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(searchState.view ? `view=${searchState.view}` : ""),
}));
vi.mock("@/lib/auth-context", () => ({
  useAuth: () => ({ user: { id: "u1" }, loading: false, configured: true }),
}));
const bookState = { id: "pf1" as string | null, isLoading: false };
vi.mock("@/lib/portfolio-context", () => ({
  usePortfolioContext: () => ({
    current: bookState.id ? { id: bookState.id, name: "Book A" } : null,
    activePortfolioId: bookState.id,
    isLoading: bookState.isLoading,
  }),
}));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));
vi.mock("@/lib/risk-explain-input", () => ({ explainInputFromScore: () => ({}) }));
// The key builder is real; only the effect is captured, so tests can see both
// which key a stage runs under and what it runs.
vi.mock("@/lib/use-run-once-per-user", async (importOriginal) => ({
  runKeyForActivePortfolio: (
    await importOriginal<typeof import("@/lib/use-run-once-per-user")>()
  ).runKeyForActivePortfolio,
  useRunOncePerUser: (key: string | undefined, run: () => void) => {
    runOnceKey = key;
    runOnceCallback = run;
  },
}));

const recordMutate = vi.fn();
const historicalMutate = vi.fn();
const reportReset = vi.fn();
const reportMutate = vi.fn();
const sweepMutate = vi.fn();
const sweepReset = vi.fn();
const frontierMutate = vi.fn();
const frontierReset = vi.fn();
const reportState: { data: unknown } = { data: undefined };
const frontierState: { data: unknown; isError: boolean } = { data: undefined, isError: false };
const optionsProps = vi.fn();
const OPTION_HOLDINGS = {
  AAPL: { shares: 10 },
  AAPL270115C00200000: {
    asset_type: "option",
    option_type: "call",
    underlying: "AAPL",
    strike: 200,
    expiry: "2027-01-15",
    shares: 1,
    option_side: "long",
  },
};
let runOnceCallback: (() => void) | null = null;
let runOnceKey: string | undefined;
const toolMounts = { factors: 0, replay: 0 };
const sweepState: { data: unknown; isError: boolean } = { data: undefined, isError: false };
const reportError = { on: false };
let whatIfSuccess: (() => void) | undefined;
const SCORE = {
  overall_score: 720,
  metrics: {},
  data_confidence: null,
  dimensions: { risk_match: { name: "Risk match", score: 2, status: "weak", detail: "" } },
};
const refetchScore = vi.fn();
const scoreState = {
  data: SCORE as unknown,
  isFetching: false,
  refetch: refetchScore,
  isLoading: false,
  isError: false,
  error: new Error("x"),
};
const BOOKS = [
  { id: "other", is_default: false, holdings: {} },
  { id: "pf1", is_default: true, holdings: OPTION_HOLDINGS },
];
const booksState: { data: { portfolios: unknown[] } | undefined; isFetching: boolean } = {
  data: { portfolios: BOOKS },
  isFetching: false,
};
vi.mock("@/lib/queries", async (importOriginal) => ({
  // The real contract extraction runs, so the test covers which book it reads.
  activePortfolioOptionContracts: (
    await importOriginal<typeof import("@/lib/queries")>()
  ).activePortfolioOptionContracts,
  useActiveScore: () => scoreState,
  useLastSnapshot: () => ({ data: undefined }),
  useRiskExplain: () => ({ data: undefined, isLoading: false }),
  useRiskReport: () => ({
    data: reportState.data,
    isPending: false,
    isError: reportError.on,
    error: new Error("x"),
    reset: reportReset,
    mutate: reportMutate,
  }),
  useScenarios: () => ({
    data: sweepState.data,
    isPending: false,
    isError: sweepState.isError,
    error: new Error("x"),
    reset: sweepReset,
    mutate: sweepMutate,
  }),
  useEfficientFrontier: () => ({
    data: frontierState.data,
    isPending: false,
    isError: frontierState.isError,
    error: new Error("x"),
    reset: frontierReset,
    mutate: frontierMutate,
  }),
  useMyPortfolios: () => booksState,
  useHistoricalScenarios: () => ({ data: undefined, isPending: false, isError: false, reset: vi.fn(), mutate: historicalMutate }),
  useRecordMilestone: () => ({ mutate: recordMutate }),
}));

// Stub heavy children so the shell renders without their data plumbing.
// Only the presentational gauge is stubbed — `scoreBand` stays real so the
// band label the Overview renders is actually exercised.
vi.mock("@/components/score-gauge", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/components/score-gauge")>()),
  ScoreGauge: () => <div>score-gauge</div>,
}));
vi.mock("@/components/risk-diagnosis", () => ({
  RiskDiagnosis: () => <div>diagnosis</div>,
  ActionCards: () => <div>action-cards</div>,
}));
vi.mock("@/components/risk-alerts-card", () => ({
  RiskAlertsCard: ({ input, source }: { input: unknown; source: string }) =>
    input ? <div>what-to-watch:{source}</div> : null,
}));
vi.mock("@/components/risk-fit-prompt", () => ({ RiskFitPrompt: () => <div>risk-fit-prompt</div> }));
vi.mock("@/components/score-details", () => ({ ScoreDetails: () => <div>score-details</div> }));
vi.mock("@/components/score-drivers", () => ({ ScoreDrivers: () => <div>score-drivers</div> }));
vi.mock("@/components/improve-score", () => ({ ImproveScore: () => <div>improve-score</div> }));
vi.mock("@/components/share-risk-card-button", () => ({
  ShareRiskCardButton: () => <div>share-button</div>,
}));
vi.mock("@/components/data-confidence", () => ({ DataConfidence: () => <div>confidence</div> }));
vi.mock("@/components/risk-report", () => ({
  ReportSections: () => <div>report-sections</div>,
  ResultSkeleton: () => <div>skeleton</div>,
  RiskErrorPanel: () => <div>error</div>,
}));
vi.mock("@/components/historical-scenarios", () => ({ HistoricalScenarios: () => <div>historical</div> }));
vi.mock("@/components/options-analysis", () => ({
  OptionsAnalysis: (props: { contracts: unknown[] }) => {
    optionsProps(props.contracts);
    return <div>options-analysis</div>;
  },
}));
// Count MOUNTS (effects with no deps), not renders.
vi.mock("@/components/factor-stress-lab", async () => {
  const { useEffect } = await import("react");
  return {
    FactorStressLab: () => {
      useEffect(() => {
        toolMounts.factors += 1;
      }, []);
      return <div>factor-stress-lab</div>;
    },
  };
});
vi.mock("@/components/crisis-replay", async () => {
  const { useEffect } = await import("react");
  return {
    CrisisReplayPanel: () => {
      useEffect(() => {
        toolMounts.replay += 1;
      }, []);
      return <div>crisis-replay</div>;
    },
  };
});
vi.mock("@/components/stress-validation", () => ({
  StressValidationPanel: () => <div>stress-validation</div>,
}));
vi.mock("@/components/backtest-panel", () => ({ BacktestPanel: () => <div>backtest-panel</div> }));
vi.mock("@/components/saved-transaction-history", () => ({
  SavedTransactionHistory: ({ portfolioId }: { portfolioId: string | null }) => (
    <div>saved-history:{portfolioId}</div>
  ),
}));
vi.mock("@/components/quant-attribution", () => ({ QuantAttribution: () => <div>quant-attribution</div> }));
vi.mock("@/components/scenario-charts", () => ({
  MarketMoveSweep: () => <div>market-move-sweep</div>,
  EfficientFrontierChart: () => <div>frontier-chart</div>,
}));
vi.mock("@/components/metric-trend", () => ({ MetricTrend: ({ metric }: { metric: string }) => <div>trend:{metric}</div> }));
vi.mock("@/components/score-change-report", () => ({ ScoreChangeReport: () => <div>score-change</div> }));
vi.mock("@/components/action-simulate", () => ({ 
  ActionSimulate: ({ fallback }: { fallback?: React.ReactNode }) => (
    <div>
      <div>action-simulate</div>
      {fallback}
    </div>
  ),
 }));
vi.mock("@/components/whatif-lab", () => ({
  WhatIfLab: ({ onRunSuccess }: { onRunSuccess?: () => void }) => {
    whatIfSuccess = onRunSuccess;
    return <div>whatif-lab</div>;
  },
}));
vi.mock("@/components/save-as-plan", () => ({ SaveAsPlan: () => <div>save-as-plan</div> }));
vi.mock("@/components/risk-plans-panel", () => ({ RiskPlansPanel: () => <div>risk-plans-panel</div> }));

import { AnalyzeWorkspace, weakestDimension } from "./analyze-workspace";

beforeEach(() => {
  searchState.view = "overview";
  pushMock.mockClear();
  recordMutate.mockClear();
  historicalMutate.mockClear();
  reportState.data = undefined;
  frontierState.data = undefined;
  frontierState.isError = false;
  sweepState.data = undefined;
  sweepState.isError = false;
  reportError.on = false;
  Object.assign(scoreState, { data: SCORE, isLoading: false, isError: false });
  Object.assign(booksState, { data: { portfolios: BOOKS }, isFetching: false });
  bookState.id = "pf1";
  bookState.isLoading = false;
  runOnceKey = undefined;
  toolMounts.factors = 0;
  toolMounts.replay = 0;
  runOnceCallback = null;
  whatIfSuccess = undefined;
});
afterEach(() => vi.clearAllMocks());

describe("AnalyzeWorkspace", () => {
  it("reads the weakest dimension from the current API contract", () => {
    expect(weakestDimension({ dimensions: {
      risk_match: { name: "Risk match", score: 7, status: "ok", detail: "" },
      concentration: { name: "Concentration", score: 2, status: "poor", detail: "" },
    } })).toBe("Concentration");
    expect(weakestDimension({ dimensions: {} })).toBeNull();
  });
  it("offers the next stage without claiming an analysis was completed", async () => {
    render(<AnalyzeWorkspace />);
    await userEvent.click(screen.getByRole("button", { name: "Explore risk drivers" }));
    expect(pushMock).toHaveBeenCalledWith("/analyze?view=drivers");
    expect(recordMutate).not.toHaveBeenCalledWith("first_stress_test_at");
  });
  it("renders the 5 stage tabs and shows the active book name", () => {
    render(<AnalyzeWorkspace />);
    for (const label of ["Overview", "Drivers", "Stress Test", "Action Plan", "History"]) {
      expect(screen.getByRole("tab", { name: label })).toBeInTheDocument();
    }
    expect(screen.getByRole("heading", { name: "Book A" })).toBeInTheDocument();
  });

  it("shows the Overview stage by default and drives the tab from ?view=", () => {
    render(<AnalyzeWorkspace />);
    // Overview stage content (score gauge) is visible.
    expect(screen.getByText("score-gauge")).toBeInTheDocument();
    // The gauge only draws the band — the headline number must be rendered too.
    expect(screen.getByTestId("analyze-overall-score")).toHaveTextContent("720");
    expect(screen.getByText("Healthy")).toBeInTheDocument();
    // Unvisited stages have NOT mounted yet (lazy).
    expect(screen.queryByText("report-sections")).not.toBeInTheDocument();
    expect(recordMutate).toHaveBeenCalledWith("first_score_at");
  });

  it("leads the Overview with the score, what it assumes, what to watch and where to look", () => {
    render(<AnalyzeWorkspace />);
    const order = [
      screen.getByTestId("analyze-overall-score"),
      screen.getByText("share-button"),
      screen.getByText("risk-fit-prompt"),
      screen.getByText("diagnosis"),
      screen.getByText("what-to-watch:score"),
      screen.getByText("Focus first"),
      screen.getByText("score-details"),
    ];
    for (let i = 1; i < order.length; i++) {
      expect(
        order[i - 1].compareDocumentPosition(order[i]) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();
    }
  });

  it("counts the first score a user sees here, not only on Today", async () => {
    const { track } = await import("@/lib/analytics");
    render(<AnalyzeWorkspace />);
    expect(track).toHaveBeenCalledWith("score_viewed", { overall_score: 720 });
  });

  it("invites a user with no portfolio to add one, instead of showing an error", () => {
    Object.assign(scoreState, { data: undefined, isError: true });
    booksState.data = { portfolios: [] };
    render(<AnalyzeWorkspace />);
    expect(screen.getByText("No portfolio yet")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Create your first portfolio/ })).toHaveAttribute(
      "href",
      "/portfolios/new",
    );
    expect(screen.queryByText("error")).not.toBeInTheDocument();
  });

  it("does not claim there is no portfolio while the list is still catching up", () => {
    Object.assign(scoreState, { data: undefined, isError: true });
    Object.assign(booksState, { data: { portfolios: [] }, isFetching: true });
    render(<AnalyzeWorkspace />);
    expect(screen.queryByText("No portfolio yet")).not.toBeInTheDocument();
    expect(screen.queryByText("error")).not.toBeInTheDocument();
  });

  it.each([
    ["a book exists", { portfolios: BOOKS }],
    ["the book list is unknown", undefined],
  ])("shows the score error when %s", (_, data) => {
    Object.assign(scoreState, { data: undefined, isError: true });
    booksState.data = data;
    render(<AnalyzeWorkspace />);
    expect(screen.getByText("error")).toBeInTheDocument();
    expect(screen.queryByText("No portfolio yet")).not.toBeInTheDocument();
  });

  it("keeps the score on screen when it cannot be updated, says so, and offers a retry", async () => {
    scoreState.isError = true;
    render(<AnalyzeWorkspace />);
    expect(screen.getByTestId("analyze-overall-score")).toHaveTextContent("720");
    expect(screen.getByText("score-details")).toBeInTheDocument();
    expect(screen.queryByText("error")).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("We could not update your score");
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(refetchScore).toHaveBeenCalledTimes(1);
  });

  it("says nothing about updating when the score is current", () => {
    render(<AnalyzeWorkspace />);
    expect(screen.queryByText(/could not update/)).not.toBeInTheDocument();
  });

  it("does not keep the score of a book that is gone", () => {
    scoreState.isError = true;
    booksState.data = { portfolios: [] };
    render(<AnalyzeWorkspace />);
    expect(screen.getByText("No portfolio yet")).toBeInTheDocument();
    expect(screen.queryByTestId("analyze-overall-score")).not.toBeInTheDocument();
  });

  it.each([
    ["loading", { isLoading: true, isError: false }],
    ["unavailable", { isLoading: false, isError: true }],
  ])("asks about Risk Fit even while the score is %s", (_, state) => {
    Object.assign(scoreState, { data: undefined, ...state });
    render(<AnalyzeWorkspace />);
    expect(screen.getByText("risk-fit-prompt")).toBeInTheDocument();
  });

  it("shows borrowing under the score", () => {
    scoreState.data = { ...SCORE, metrics: { leverage: 1.5 } };
    render(<AnalyzeWorkspace />);
    expect(screen.getByText("1.50× gross financing")).toBeInTheDocument();
  });

  it("explains the score's dimensions in Drivers, above the report", () => {
    searchState.view = "drivers";
    reportState.data = { any: "report" };
    render(<AnalyzeWorkspace />);
    expect(
      screen.getByText("score-drivers").compareDocumentPosition(
        screen.getByText("report-sections"),
      ) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it("puts how to improve in Action Plan, with suggestions when no lever can be simulated", () => {
    searchState.view = "plan";
    render(<AnalyzeWorkspace />);
    expect(screen.getByText("improve-score")).toBeInTheDocument();
    expect(screen.getByText("action-cards")).toBeInTheDocument();
  });

  it("shows total value over time in History", () => {
    searchState.view = "history";
    render(<AnalyzeWorkspace />);
    expect(screen.getByText("trend:net_equity")).toBeInTheDocument();
  });

  it("switching a tab pushes the new view to the URL", async () => {
    render(<AnalyzeWorkspace />);
    await userEvent.click(screen.getByRole("tab", { name: "Drivers" }));
    expect(pushMock).toHaveBeenCalledWith(expect.stringContaining("view=drivers"));
  });

  it("renders the correct stage when ?view targets it", () => {
    searchState.view = "plan";
    render(<AnalyzeWorkspace />);
    expect(screen.getByText("action-simulate")).toBeInTheDocument();
    expect(screen.getByText("risk-plans-panel")).toBeInTheDocument();
  });

  it("records stress only after an explicit what-if succeeds", () => {
    searchState.view = "stress";
    render(<AnalyzeWorkspace />);

    act(() => runOnceCallback?.());
    const options = historicalMutate.mock.calls[0]?.[1] as
      | { onSuccess?: () => void }
      | undefined;
    act(() => options?.onSuccess?.());
    expect(recordMutate).not.toHaveBeenCalledWith("first_stress_test_at");

    act(() => whatIfSuccess?.());
    expect(recordMutate).toHaveBeenCalledWith("first_stress_test_at");
  });

  it("puts the options section under the report, fed by the active book", () => {
    searchState.view = "drivers";
    reportState.data = { any: "report" };
    render(<AnalyzeWorkspace />);
    expect(screen.getByText("report-sections")).toBeInTheDocument();
    expect(screen.getByText("options-analysis")).toBeInTheDocument();
    const contracts = optionsProps.mock.calls.at(-1)?.[0] as Array<{
      underlying: string;
      strike: number;
    }>;
    // One contract from the default-flagged book; the stock row is not one.
    expect(contracts).toHaveLength(1);
    expect(contracts[0]).toMatchObject({ underlying: "AAPL", strike: 200 });
  });

  it("lets the report be re-run, and retried after a failure, without reloading", async () => {
    searchState.view = "drivers";
    reportState.data = { any: "report" };
    const ok = render(<AnalyzeWorkspace />);
    await userEvent.click(screen.getByRole("button", { name: "Re-run risk report" }));
    expect(reportReset).toHaveBeenCalledTimes(1);
    expect(reportMutate).toHaveBeenCalledTimes(1);
    ok.unmount();

    reportState.data = undefined;
    reportError.on = true;
    render(<AnalyzeWorkspace />);
    await userEvent.click(
      screen.getByRole("button", { name: "Try the risk report again" }),
    );
    expect(reportMutate).toHaveBeenCalledTimes(2);
  });

  it("still shows the options section when the report could not run", () => {
    searchState.view = "drivers";
    reportError.on = true;
    render(<AnalyzeWorkspace />);
    expect(screen.getByText("error")).toBeInTheDocument();
    expect(screen.queryByText("report-sections")).not.toBeInTheDocument();
    expect(screen.getByText("options-analysis")).toBeInTheDocument();
  });

  it.each(["drivers", "stress"])(
    "keys the %s auto-run to the active book and waits for the book list",
    (view) => {
      searchState.view = view;
      const first = render(<AnalyzeWorkspace />);
      expect(runOnceKey).toBe("u1:pf1");
      first.unmount();

      bookState.id = "pf2";
      const second = render(<AnalyzeWorkspace />);
      expect(runOnceKey).toBe("u1:pf2");
      second.unmount();

      // Unknown book while the list loads: do not run yet.
      bookState.id = null;
      bookState.isLoading = true;
      render(<AnalyzeWorkspace />);
      expect(runOnceKey).toBeUndefined();
    },
  );

  it("shows the sweep when it arrives, and a working retry when it fails", async () => {
    searchState.view = "stress";
    sweepState.data = { total_value: 1, scenarios: [] };
    const ok = render(<AnalyzeWorkspace />);
    expect(screen.getByText("market-move-sweep")).toBeInTheDocument();
    ok.unmount();

    sweepState.data = undefined;
    sweepState.isError = true;
    render(<AnalyzeWorkspace />);
    expect(screen.queryByText("market-move-sweep")).not.toBeInTheDocument();
    expect(screen.getByText("error")).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", { name: "Try the market-move sweep again" }),
    );
    expect(sweepReset).toHaveBeenCalledTimes(1);
    expect(sweepMutate).toHaveBeenCalledTimes(1);
  });

  it("mounts a deeper stress tool only when it is picked, and keeps it", async () => {
    searchState.view = "stress";
    render(<AnalyzeWorkspace />);
    for (const name of ["factor-stress-lab", "crisis-replay", "stress-validation"]) {
      expect(screen.queryByText(name)).not.toBeInTheDocument();
    }
    const factors = screen.getByRole("button", { name: /Factor stress lab/ });
    const replay = screen.getByRole("button", { name: /Crisis replay by holding/ });
    expect(factors).toHaveAttribute("aria-pressed", "false");

    await userEvent.click(factors);
    expect(factors).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("factor-stress-lab")).toBeVisible();
    expect(screen.queryByText("crisis-replay")).not.toBeInTheDocument();

    await userEvent.click(replay);
    expect(screen.getByText("crisis-replay")).toBeVisible();
    // The first tool stays mounted (hidden) so going back does not recompute.
    expect(screen.getByText("factor-stress-lab")).not.toBeVisible();
    await userEvent.click(factors);
    expect(screen.getByText("factor-stress-lab")).toBeVisible();
    expect(screen.getByText("crisis-replay")).not.toBeVisible();
    // Each tool mounted exactly once across all that switching.
    expect(toolMounts).toEqual({ factors: 1, replay: 1 });
    expect(screen.queryByText("stress-validation")).not.toBeInTheDocument();
  });

  it("puts the backtest and attribution in History", () => {
    searchState.view = "history";
    render(<AnalyzeWorkspace />);
    expect(screen.getByText("backtest-panel")).toBeInTheDocument();
    expect(screen.getByText("quant-attribution")).toBeInTheDocument();
    // Saved history is read for the ACTIVE book.
    expect(screen.getByText("saved-history:pf1")).toBeInTheDocument();
  });

  it("drops opened stress tools when the active book changes, so nothing runs for the new book unasked", async () => {
    searchState.view = "stress";
    const { rerender } = render(<AnalyzeWorkspace />);
    const factors = screen.getByRole("button", { name: /Factor stress lab/ });
    await userEvent.click(factors);
    expect(screen.getByText("factor-stress-lab")).toBeVisible();
    expect(toolMounts.factors).toBe(1);

    bookState.id = "pf2";
    rerender(<AnalyzeWorkspace />);
    expect(screen.queryByText("factor-stress-lab")).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Factor stress lab/ }),
    ).toHaveAttribute("aria-pressed", "false");
    // Never mounted for the new book.
    expect(toolMounts.factors).toBe(1);

    await userEvent.click(screen.getByRole("button", { name: /Factor stress lab/ }));
    expect(toolMounts.factors).toBe(2);
  });

  it("counts a tool as opened once, not on every click", async () => {
    const { track } = await import("@/lib/analytics");
    searchState.view = "stress";
    render(<AnalyzeWorkspace />);
    const factors = screen.getByRole("button", { name: /Factor stress lab/ });
    await userEvent.click(factors);
    await userEvent.click(factors);
    const opens = vi
      .mocked(track)
      .mock.calls.filter(([name]) => name === "analyze_stress_tool_opened");
    expect(opens).toEqual([["analyze_stress_tool_opened", { tool: "factors" }]]);
  });

  it("does not show the options section before the report has loaded", () => {
    searchState.view = "drivers";
    render(<AnalyzeWorkspace />);
    expect(screen.queryByText("options-analysis")).not.toBeInTheDocument();
  });

  it("runs the market-move sweep with the stage but the frontier only on request", async () => {
    searchState.view = "stress";
    render(<AnalyzeWorkspace />);
    act(() => runOnceCallback?.());
    expect(sweepMutate).toHaveBeenCalledTimes(1);
    expect(historicalMutate).toHaveBeenCalledTimes(1);
    expect(frontierMutate).not.toHaveBeenCalled();
    // Opening the stage must not count as running a stress test.
    expect(recordMutate).not.toHaveBeenCalledWith("first_stress_test_at");

    await userEvent.click(
      screen.getByRole("button", { name: "Show the efficient frontier" }),
    );
    expect(frontierMutate).toHaveBeenCalledTimes(1);
  });

  it("clears a frontier computed for the previous book when the book changes", () => {
    searchState.view = "stress";
    render(<AnalyzeWorkspace />);
    act(() => runOnceCallback?.());
    expect(frontierReset).toHaveBeenCalledTimes(1);
    expect(sweepReset).toHaveBeenCalledTimes(1);
  });

  it("shows the frontier once computed and offers a retry after a failure", () => {
    searchState.view = "stress";
    frontierState.data = { frontier: [], current: { vol: 0, ret: 0 } };
    const { unmount } = render(<AnalyzeWorkspace />);
    expect(screen.getByText("frontier-chart")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Show the efficient frontier" }),
    ).not.toBeInTheDocument();
    unmount();

    frontierState.data = undefined;
    frontierState.isError = true;
    render(<AnalyzeWorkspace />);
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });
});
