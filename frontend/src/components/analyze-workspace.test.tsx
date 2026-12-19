/** AnalyzeWorkspace — URL-driven tabs, lazy stage mounting, and the visited
 * panels staying rendered. Heavy children + data hooks are stubbed so this
 * isolates the workspace SHELL logic. */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const pushMock = vi.fn();
const searchState = { view: "overview" as string | null, ticker: null as string | null };
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock, replace: vi.fn() }),
  useSearchParams: () =>
    new URLSearchParams(Object.entries(searchState).filter((e): e is [string, string] => e[1] != null)),
}));
vi.mock("@/lib/auth-context", () => ({
  useAuth: () => ({ user: { id: "u1" }, loading: false, configured: true }),
}));
const bookState = { id: "pf1" as string | null, isLoading: false };
vi.mock("@/lib/portfolio-context", () => ({
  usePortfolioContext: () => ({
    current: bookState.id ? { id: bookState.id, name: "Book A", holdings: OPTION_HOLDINGS } : null,
    activePortfolioId: bookState.id,
    isLoading: bookState.isLoading,
  }),
}));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));
vi.mock("@/lib/risk-explain-input", () => ({ explainInputFromScore: () => ({}) }));
// The key builder is real; only the effect is captured, so tests can see both
// which key a stage runs under.
vi.mock("@/lib/use-run-once-per-user", async (importOriginal) => ({
  runKeyForActivePortfolio: (
    await importOriginal<typeof import("@/lib/use-run-once-per-user")>()
  ).runKeyForActivePortfolio,
  useRunOncePerUser: (key: string | undefined) => {
    runOnceKey = key;
  },
}));

const recordMutate = vi.fn();
const reportReset = vi.fn();
const reportMutate = vi.fn();
const reportState: { data: unknown } = { data: undefined };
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
let runOnceKey: string | undefined;
const testProps = vi.fn();
let mounts = 0;
const reportError = { on: false };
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
  useMyPortfolios: () => booksState,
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
vi.mock("@/components/options-analysis", () => ({
  OptionsAnalysis: (props: { contracts: unknown[] }) => {
    optionsProps(props.contracts);
    return <div>options-analysis</div>;
  },
}));
vi.mock("@/components/backtest-panel", () => ({ BacktestPanel: () => <div>backtest-panel</div> }));
vi.mock("@/components/saved-transaction-history", () => ({
  SavedTransactionHistory: ({ portfolioId }: { portfolioId: string | null }) => (
    <div>saved-history:{portfolioId}</div>
  ),
}));
vi.mock("@/components/quant-attribution", () => ({ QuantAttribution: () => <div>quant-attribution</div> }));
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
vi.mock("@/components/simulate/account-summary", () => ({
  AccountSummary: ({ portfolioId }: { portfolioId: string }) => <div>account-summary:{portfolioId}</div>,
}));
vi.mock("@/components/simulate/stress-tools", () => ({ StressTools: () => <div>stress-tools</div> }));
vi.mock("@/components/simulate/test-a-change", async () => {
  const { useState } = await import("react");
  return {
    TestAChange: (props: { ticker?: string | null; seed?: unknown; anchor?: { active: boolean } }) => {
      testProps(props);
      const [mount] = useState(() => ++mounts);
      return <div>test-a-change:{mount}</div>;
    },
  };
});
vi.mock("@/components/risk-plans-panel", () => ({
  RiskPlansPanel: ({ onRunAgain }: { onRunAgain: (seed: unknown) => void }) => (
    <button type="button" onClick={() => onRunAgain({ mode: "account", option: { rows: [], funding: null } })}>
      risk-plans-panel
    </button>
  ),
}));

import { AnalyzeWorkspace, weakestDimension } from "./analyze-workspace";

beforeEach(() => {
  Object.assign(searchState, { view: "overview", ticker: null });
  pushMock.mockClear();
  recordMutate.mockClear();
  mounts = 0;
  reportState.data = undefined;
  reportError.on = false;
  Object.assign(scoreState, { data: SCORE, isLoading: false, isError: false });
  Object.assign(booksState, { data: { portfolios: BOOKS }, isFetching: false });
  bookState.id = "pf1";
  bookState.isLoading = false;
  runOnceKey = undefined;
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

  it("leads the Overview with the account, then the score, what it assumes, what to watch and where to look", () => {
    render(<AnalyzeWorkspace />);
    const order = [
      screen.getByText("account-summary:pf1"),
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

  it("keys the Drivers auto-run to the active book and waits for the book list", () => {
      searchState.view = "drivers";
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
  });



  it("opens Stress with the test first, and the heavier tools after it", () => {
    searchState.view = "stress";
    render(<AnalyzeWorkspace />);
    expect(
      screen.getByText(/^test-a-change/).compareDocumentPosition(screen.getByText("stress-tools")) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(testProps.mock.calls.at(-1)?.[0]).toMatchObject({ anchor: { active: true }, ticker: null });
    expect(recordMutate).not.toHaveBeenCalledWith("first_stress_test_at");
  });

  it.each([
    ["aapl", "AAPL"], // the holding the user came from
    ["NVDA", null], // not held here
    ["AAPL270115C00200000", null], // an option, not something this test can sell
    ["<b>AAPL", null],
  ])("a link naming %s opens the test for %s", (ticker, expected) => {
    Object.assign(searchState, { view: "stress", ticker });
    render(<AnalyzeWorkspace />);
    expect(testProps.mock.calls.at(-1)?.[0].ticker).toBe(expected);
  });

  it("runs a saved change again in a fresh test, and not for another portfolio", async () => {
    searchState.view = "stress";
    const { rerender } = render(<AnalyzeWorkspace />);
    expect(screen.getByText("test-a-change:1")).toBeInTheDocument();
    searchState.view = "plan";
    rerender(<AnalyzeWorkspace />);
    await userEvent.click(screen.getByRole("button", { name: "risk-plans-panel" }));
    expect(pushMock).toHaveBeenCalledWith("/analyze?view=stress");
    expect(screen.getByText("test-a-change:2")).toBeInTheDocument();
    expect(testProps.mock.calls.at(-1)?.[0].seed).toEqual({ mode: "account", option: { rows: [], funding: null } });

    bookState.id = "pf2";
    rerender(<AnalyzeWorkspace />);
    expect(testProps.mock.calls.at(-1)?.[0].seed).toBeUndefined();
  });

  it("puts the backtest and attribution in History", async () => {
    searchState.view = "history";
    render(<AnalyzeWorkspace />);
    expect(await screen.findByText("backtest-panel")).toBeInTheDocument();
    expect(await screen.findByText("quant-attribution")).toBeInTheDocument();
    // Saved history is read for the ACTIVE book.
    expect(screen.getByText("saved-history:pf1")).toBeInTheDocument();
  });



  it("does not show the options section before the report has loaded", () => {
    searchState.view = "drivers";
    render(<AnalyzeWorkspace />);
    expect(screen.queryByText("options-analysis")).not.toBeInTheDocument();
  });



});
