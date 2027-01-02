/**
 * /portfolios/[id]/risk page contract.
 *
 *   1. Anonymous → redirected to /login.
 *   2. Authed, no report yet → "No report yet" + Run button.
 *   3. Run button → calls POST /api/v1/risk/report_from_active with the
 *      bearer token; renders KPIs + factor + component tables.
 *   4. Specific error codes show user-friendly copy
 *      (no_active_portfolio).
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderWithQuery } from "@/test-utils";

const replaceMock = vi.fn();
const pushMock = vi.fn();
vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "p-default" }),
  useRouter: () => ({ replace: replaceMock, push: pushMock }),
}));

const useAuthMock = vi.fn();
vi.mock("@/lib/auth-context", () => ({
  useAuth: () => useAuthMock(),
}));

const switchPortfolioMock = vi.fn();
const portfolioCtx = {
  activePortfolioId: "p-default" as string | null,
  switchPortfolio: switchPortfolioMock,
  switchingId: null as string | null,
};
vi.mock("@/lib/portfolio-context", () => ({
  usePortfolioContext: () => portfolioCtx,
}));

import PortfolioRiskPage from "./page";

function authed() {
  useAuthMock.mockReturnValue({
    user: { id: "u-1", email: "owner@mindmarket.test" },
    accessToken: "jwt-here",
    loading: false,
    configured: true,
    signIn: vi.fn(),
    signUp: vi.fn(),
    signOut: vi.fn(),
  });
}

function mockJson(body: unknown, init: { status?: number } = {}) {
  return new Response(JSON.stringify(body), {
    status: init.status ?? 200,
    headers: { "Content-Type": "application/json" },
  });
}

const PORTFOLIO_LIST = {
  data: {
    user_id: "u-1",
    email: "owner@mindmarket.test",
    portfolios: [
      {
        id: "p-default",
        user_id: "u-1",
        name: "Default",
        holdings: { SPY: { shares: 100 }, BND: { shares: 50 } },
        margin_loan: 0,
        contributed_capital: 40000,
        cash_balance: 0,
        is_default: true,
        created_at: null,
        updated_at: null,
      },
    ],
  },
  error: null,
  meta: { request_id: "r-list" },
};

const SAMPLE_REPORT = {
  data: {
    annual_return: 0.08,
    annual_volatility: 0.12,
    sharpe_ratio: 0.5,
    max_drawdown: -0.07,
    var_95: 0.012,
    var_99: 0.018,
    cvar_95: 0.017,
    risk_free_rate: 0.045,
    total_value: 52000,
    net_equity: 51000,
    cash_balance: 1000,
    margin_loan: 2000,
    contributed_capital: 40000,
    daily_pnl: 450,
    daily_return: 0.0089,
    total_pnl: 11000,
    total_return: 0.275,
    betas: { SPY: 0.96 },
    factor_betas: [
      {
        factor: "SPY",
        beta: 1.02,
        r_squared: 0.91,
        t_stat: 42,
        p_value: 0,
      },
      {
        factor: "QQQ",
        beta: 0.85,
        r_squared: 0.8,
        t_stat: 18,
        p_value: 0,
      },
    ],
    component_var_pct: [
      { ticker: "SPY", pct: 0.6 },
      { ticker: "BND", pct: 0.4 },
    ],
    component_return: [
      { ticker: "SPY", contribution: 0.071 },
      { ticker: "BND", contribution: 0.009 },
    ],
    stress_loss: 0.09,
    stress_market_shock: -0.1,
    stress_asset_losses: [
      { ticker: "SPY", loss_pct: 0.1 },
      { ticker: "BND", loss_pct: 0.02 },
    ],
    macro_betas: { rates: 0.4, usd: -0.1, oil: 0.05 },
    liquidity: [],
    drawdown_stats: null,
    concentration: {
      num_holdings: 2,
      top_holding_ticker: "SPY",
      top_holding_weight: 0.917,
      top5_weight: 1.0,
      hhi: 0.848,
      effective_holdings: 1.18,
    },
    data_quality_notes: [
      "Stress test assumed market beta (1.0) for BND — not enough overlapping history to estimate beta.",
    ],
  },
  error: null,
  meta: { request_id: "r-report" },
};

const SAMPLE_SCENARIOS = {
  data: {
    total_value: 100000,
    scenarios: [
      { shock_pct: -0.3, pnl_pct: -0.28, portfolio_value: 72000, asset_losses: [{ ticker: "SPY", loss_pct: -0.3 }, { ticker: "BND", loss_pct: -0.06 }] },
      { shock_pct: -0.2, pnl_pct: -0.19, portfolio_value: 81000, asset_losses: [{ ticker: "SPY", loss_pct: -0.2 }, { ticker: "BND", loss_pct: -0.04 }] },
      { shock_pct: -0.1, pnl_pct: -0.095, portfolio_value: 90500, asset_losses: [{ ticker: "SPY", loss_pct: -0.1 }, { ticker: "BND", loss_pct: -0.02 }] },
      { shock_pct: -0.05, pnl_pct: -0.047, portfolio_value: 95300, asset_losses: [{ ticker: "SPY", loss_pct: -0.05 }, { ticker: "BND", loss_pct: -0.01 }] },
      { shock_pct: 0, pnl_pct: 0, portfolio_value: 100000, asset_losses: [] },
    ],
  },
  error: null,
  meta: { request_id: "r-scen" },
};

const SAMPLE_EXPLAIN = {
  data: {
    severity: "elevated",
    headline: "Concentration in SPY is your main risk.",
    summary_bullets: ["SPY drives 60% of portfolio VaR."],
    primary_driver: "Concentration in SPY (60% of portfolio VaR)",
    watch_items: [],
    suggested_actions: [],
    caveats: ["Educational, not financial advice."],
    ai_generated: false,
  },
  error: null,
  meta: { request_id: "r-explain" },
};

const SAMPLE_SNAPSHOT_HISTORY = {
  data: {
    snapshots: [
      { as_of: "2026-05-20", overall_score: 540, net_equity: 48000 },
      { as_of: "2026-05-28", overall_score: 612, net_equity: 51000 },
    ],
  },
  error: null,
  meta: { request_id: "r-hist" },
};

const SAMPLE_VAR_BACKTEST = {
  data: {
    n_days: 252,
    mean_daily: 0.0004,
    vol_daily: 0.01,
    var_95: 0.015,
    var_99: 0.025,
    hist_var_95: 0.016,
    hist_var_99: 0.026,
    breaches_95: 10,
    expected_95: 12.6,
    breaches_99: 3,
    expected_99: 2.52,
    worst_day: -0.04,
    histogram: [],
  },
  error: null,
  meta: { request_id: "r-var" },
};

/** A fetch spy that routes by URL so the report page's several parallel calls
 * (portfolios, report, scenarios, explain) each get the right response. */
function routedFetch(report: Record<string, unknown> = {}) {
  return vi.spyOn(globalThis, "fetch").mockImplementation((input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/portfolios/me")) return Promise.resolve(mockJson(PORTFOLIO_LIST));
    if (url.includes("report_from_active")) return Promise.resolve(mockJson({ ...SAMPLE_REPORT, data: { ...SAMPLE_REPORT.data, ...report } }));
    if (url.includes("/risk/scenarios")) return Promise.resolve(mockJson(SAMPLE_SCENARIOS));
    if (url.includes("/risk/explain")) return Promise.resolve(mockJson(SAMPLE_EXPLAIN));
    if (url.includes("/risk/snapshot_history")) return Promise.resolve(mockJson(SAMPLE_SNAPSHOT_HISTORY));
    if (url.includes("/risk/var_backtest")) return Promise.resolve(mockJson(SAMPLE_VAR_BACKTEST));
    return Promise.resolve(mockJson({ data: null, error: { code: "unexpected", message: url }, meta: {} }, { status: 500 }));
  });
}

afterEach(() => {
  vi.clearAllMocks();
  vi.restoreAllMocks();
  // reset the portfolio-context mock to "this book is active"
  portfolioCtx.activePortfolioId = "p-default";
  portfolioCtx.switchingId = null;
});

async function openSections(...titles: string[]) {
  for (const title of titles) await userEvent.click(await screen.findByText(title));
}

describe("PortfolioRiskPage", () => {
  it("redirects anonymous users to /login", () => {
    useAuthMock.mockReturnValue({
      user: null,
      accessToken: null,
      loading: false,
      configured: true,
      signIn: vi.fn(),
      signUp: vi.fn(),
      signOut: vi.fn(),
    });
    renderWithQuery(<PortfolioRiskPage />);
    expect(replaceMock).toHaveBeenCalledWith("/login?next=%2Fportfolios");
  });

  it("when [id] is NOT active, shows a Switch CTA and runs no report", async () => {
    authed();
    portfolioCtx.activePortfolioId = "some-other-book"; // [id] p-default is inactive
    const fetchSpy = routedFetch();

    renderWithQuery(<PortfolioRiskPage />);

    // The primary action switches; there is NO auto-run for an inactive book.
    expect(
      await screen.findByRole("button", { name: /switch to this portfolio & analyze/i }),
    ).toBeInTheDocument();
    expect(screen.getByText(/isn.t your active portfolio/i)).toBeInTheDocument();
    // Report was never fetched (we don't analyze a book that isn't active).
    expect(
      fetchSpy.mock.calls.filter((c) => String(c[0]).includes("report_from_active")).length,
    ).toBe(0);
  });

  it("clicking Switch calls switchPortfolio with [id]", async () => {
    authed();
    portfolioCtx.activePortfolioId = "some-other-book";
    routedFetch();
    const user = userEvent.setup();
    renderWithQuery(<PortfolioRiskPage />);
    await user.click(
      await screen.findByRole("button", { name: /switch to this portfolio & analyze/i }),
    );
    expect(switchPortfolioMock).toHaveBeenCalledWith("p-default");
  });

  it("auto-runs and renders the full report when [id] IS the active book", async () => {
    authed();
    const fetchSpy = routedFetch();

    renderWithQuery(<PortfolioRiskPage />);

    // No click needed — an ACTIVE book auto-runs its report on mount.
    // KPI tiles: VaR / CVaR / Sharpe values.
    // The professional tables are closed until asked for, and each says its main fact.
    expect(await screen.findByText("All risk figures")).toBeInTheDocument();
    expect(screen.getByText("market beta 1.02, before loan and cash")).toBeInTheDocument();
    expect(screen.queryByText("1.20%")).not.toBeInTheDocument();
    // What had to be assumed is never behind a closed section.
    expect(screen.getByText(/assumed market beta \(1\.0\) for BND/i)).toBeInTheDocument();
    await openSections("All risk figures", "What your holdings follow", "Risk against return");
    expect(await screen.findByText("1.20%")).toBeInTheDocument(); // var_95
    expect(screen.getByText("1.70%")).toBeInTheDocument(); // cvar_95
    // Sharpe appears in the KPI tile AND the new desk stat strip.
    expect(screen.getAllByText("0.50").length).toBeGreaterThan(0); // sharpe
    expect(screen.getAllByText("$51,000").length).toBeGreaterThan(0); // net equity
    expect(screen.getByText("+$450")).toBeInTheDocument(); // today P&L

    // Factor betas table rows.
    expect(screen.getByText("1.020")).toBeInTheDocument();
    expect(screen.getByText("0.850")).toBeInTheDocument();

    // Component VaR rendered with tickers.
    const componentVarMatches = screen.getAllByText("SPY");
    expect(componentVarMatches.length).toBeGreaterThan(0);

    // Risk-vs-return table: VaR share and return contribution side by side.
    expect(screen.getByText(/risk vs return per holding/i)).toBeInTheDocument();
    expect(screen.getByText("7.10%")).toBeInTheDocument(); // SPY return contribution

    // Concentration card: top holding flagged (>25% of book) + effective N.
    expect(screen.getByText(/^concentration$/i)).toBeInTheDocument();
    expect(screen.getByText("SPY 91.70%")).toBeInTheDocument();
    expect(screen.getByText("1.2")).toBeInTheDocument(); // effective holdings
    expect(
      screen.getByText(/single-name news moves your whole portfolio/i),
    ).toBeInTheDocument();

    // Data-quality note from the backend is rendered verbatim.
    expect(
      screen.getByText(/assumed market beta \(1\.0\) for BND/i),
    ).toBeInTheDocument();

    // After success the button becomes Re-run.
    expect(
      screen.getByRole("button", { name: /re-?run/i }),
    ).toBeInTheDocument();

    // The mutation must have used the bearer token.
    const reportCall = fetchSpy.mock.calls.find(
      (c) => String(c[0]).includes("report_from_active"),
    );
    expect(reportCall).toBeDefined();
    const init = reportCall![1] as RequestInit;
    const headers = init.headers as Record<string, string>;
    expect(headers.Authorization).toBe("Bearer jwt-here");
    expect(init.method).toBe("POST");
  });

  const dimension = (key: string, status: string) => ({
    key,
    name: key,
    display: "1",
    status,
    explanation: "",
    measurable: true,
  });

  it("puts what it only approximated above every figure, and counts no such level as normal", async () => {
    authed();
    const fetchSpy = routedFetch({
      approximations: {
        holdings: [
          {
            ticker: "HALT",
            reason: "no_price",
            treatment: "counted_as_cash",
            explanation: "No usable price history, so it is counted as cash here.",
            market_value: 15000,
            share_of_assets: 0.28,
          },
        ],
        share_of_assets: 0.28,
        low_readings_withheld: true,
      },
      dimensions: [dimension("volatility", "n/a"), dimension("concentration", "high")],
      correlation: { tickers: ["SPY", "BND"], matrix: [[1, 0.1], [0.1, 1]], avg_pairwise: 0.1, truncated: false, total_tickers: 2 },
    });
    renderWithQuery(<PortfolioRiskPage />);

    const box = await screen.findByRole("region", { name: "Approximated holdings" });
    expect(box).toHaveTextContent("$15,000");
    const diagnosis = await screen.findByText("Concentration in SPY is your main risk.");
    expect(box.compareDocumentPosition(diagnosis)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(screen.getByText("1 of 1 above normal, 1 cannot be judged")).toBeInTheDocument();
    await openSections("Each kind of risk");
    expect(await screen.findByText("Can't tell")).toBeInTheDocument();

    const explain = fetchSpy.mock.calls.find((c) => String(c[0]).includes("/risk/explain"))!;
    expect(JSON.parse(String((explain[1] as RequestInit).body)).low_readings_withheld).toBe(true);
  });

  it("shows what the holdings have in common without asking for anything more", async () => {
    authed();
    const fetchSpy = routedFetch({
      common_exposure: {
        status: "measured",
        benchmark: "SPY",
        holdings: 2,
        measured: 2,
        measured_share: 1,
        not_measured: [],
        pairs: [],
        contributors: [{ ticker: "SPY", share_of_risk: 0.9, share_of_holdings: 0.7 }],
      },
    });
    renderWithQuery(<PortfolioRiskPage />);
    const card = await screen.findByTestId("common-exposure");
    expect(within(card).getByText(/adds/)).toHaveTextContent("SPY adds 90% of the 21-day loss estimate");
    expect(fetchSpy.mock.calls.some((c) => String(c[0]).includes("var_backtest"))).toBe(false);
  });

  it("says so when the model check could not run", async () => {
    authed();
    const routed = routedFetch().getMockImplementation()!;
    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) =>
      String(input).includes("/risk/var_backtest")
        ? Promise.resolve(
            mockJson(
              { data: null, error: { code: "no_market_data", message: "No prices just now." }, meta: { request_id: "r" } },
              { status: 422 },
            ),
          )
        : routed(input, init),
    );
    renderWithQuery(<PortfolioRiskPage />);
    await openSections("Has the loss estimate held up");
    expect(await screen.findByText(/The check could not run\. No prices just now\./)).toBeInTheDocument();
  });

  it("scenario explorer switches shocks WITHOUT refetching", async () => {
    authed();
    const fetchSpy = routedFetch();

    const user = userEvent.setup();
    renderWithQuery(<PortfolioRiskPage />); // active book → report auto-runs

    // Nothing is asked for until the section is opened.
    expect(await screen.findByText("If the whole market falls")).toBeInTheDocument();
    expect(fetchSpy.mock.calls.some((c) => String(c[0]).includes("/risk/scenarios"))).toBe(false);
    await openSections("If the whole market falls");
    expect(await screen.findByText(/scenario explorer/i)).toBeInTheDocument();
    const scenarioCallsBefore = fetchSpy.mock.calls.filter((c) =>
      String(c[0]).includes("/risk/scenarios"),
    ).length;
    expect(scenarioCallsBefore).toBe(1);

    // Switch to the −30% button.
    await user.click(screen.getByRole("button", { name: "-30.00%" }));
    // Projected P&L for −30% (pnl_pct −0.28) appears.
    expect(await screen.findByText("-28.00%")).toBeInTheDocument();

    // No new scenarios fetch — selection is pure client state.
    const scenarioCallsAfter = fetchSpy.mock.calls.filter((c) =>
      String(c[0]).includes("/risk/scenarios"),
    ).length;
    expect(scenarioCallsAfter).toBe(1);
  });

  it("renders the no_active_portfolio specific copy", async () => {
    authed();
    vi.spyOn(globalThis, "fetch").mockImplementation((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/portfolios/me")) return Promise.resolve(mockJson(PORTFOLIO_LIST));
      if (url.includes("report_from_active"))
        return Promise.resolve(
          mockJson(
            {
              data: null,
              error: { code: "no_active_portfolio", message: "No active portfolio." },
              meta: { request_id: "r" },
            },
            { status: 422 },
          ),
        );
      return Promise.resolve(mockJson({ data: null, error: null, meta: {} }, { status: 500 }));
    });

    renderWithQuery(<PortfolioRiskPage />); // active book → report auto-runs, then errors

    expect(await screen.findByText(/no holdings found to analyze/i)).toBeInTheDocument();
    // The fix lives on another screen, so the panel links to it.
    expect(screen.getByRole("link", { name: "Open Holdings" })).toHaveAttribute("href", "/portfolios");
    // The structured code shows in the small caption too.
    expect(screen.getByText(/no_active_portfolio/i)).toBeInTheDocument();
  });
});
