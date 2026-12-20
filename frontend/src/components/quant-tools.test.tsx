/**
 * The backtest and attribution tools, driven through their real data hooks.
 * (These ran under the old `/quant` page; the tools now live in Analyze.)
 *
 * recharts is mocked: its ResponsiveContainer needs a sized parent that jsdom
 * never provides, so the wrapper is a plain element that echoes the point
 * count. Tests assert on data and labels, not SVG pixels.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderWithQuery } from "@/test-utils";

vi.mock("@/lib/portfolio-context", () => ({
  usePortfolioContext: () => ({ activePortfolioId: "p-1" }),
}));

const useAuthMock = vi.fn();
vi.mock("@/lib/auth-context", () => ({
  useAuth: () => useAuthMock(),
}));

// Stub the chart wrapper: recharts' ResponsiveContainer renders nothing
// without a measured parent in jsdom. We expose the point count via a
// test id so we can assert the data reached the chart without touching
// chart internals.
vi.mock("@/components/ui/chart-line", () => ({
  TimeSeriesChart: ({
    data,
    ariaLabel,
  }: {
    data: unknown[];
    ariaLabel?: string;
  }) => (
    <div data-testid="time-series-chart" aria-label={ariaLabel}>
      {data.length} points
    </div>
  ),
}));

import { BacktestPanel } from "./backtest-panel";
import { QuantAttribution } from "./quant-attribution";

function renderBacktest() {
  const user = userEvent.setup();
  renderWithQuery(<BacktestPanel />);
  return user;
}

function authed() {
  useAuthMock.mockReturnValue({
    user: { id: "u-1", email: "owner@mindmarket.test" },
    accessToken: "test-jwt",
    loading: false,
    configured: true,
    signIn: vi.fn(),
    signOut: vi.fn(),
  });
}

function envelope(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function routeFetch(backtest: { body: unknown; status?: number }) {
  return vi
    .spyOn(globalThis, "fetch")
    .mockImplementation(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/quant/backtest")) {
        return envelope(backtest.body, backtest.status ?? 200);
      }
      return envelope({ data: {}, error: null, meta: { request_id: "r" } });
    });
}

const successBody = {
  data: {
    strategy: "static",
    start_date: "2022-05-01",
    end_date: "2025-05-01",
    benchmark: "SPY",
    stats: {
      total_return: 0.42,
      annual_return: 0.124,
      annual_volatility: 0.18,
      sharpe_ratio: 1.3,
      sortino_ratio: 1.8,
      calmar_ratio: 0.9,
      max_drawdown: -0.22,
      win_rate: 0.55,
      alpha: 0.03,
      beta: 1.05,
    },
    equity_curve: [
      { date: "2022-05-01", value: 1.0 },
      { date: "2023-05-01", value: 1.2 },
      { date: "2025-05-01", value: 1.42 },
    ],
    drawdown_series: [
      { date: "2022-05-01", value: 0 },
      { date: "2023-01-01", value: -0.22 },
    ],
    benchmark_total_return: 0.3,
    notes: ["Starts on May 1, 2022, when BBB's prices begin."],
  },
  error: null,
  meta: { request_id: "r-bt" },
};

beforeEach(() => {
  authed();
});

afterEach(() => {
  vi.clearAllMocks();
  vi.restoreAllMocks();
});

describe("backtest and attribution", () => {
  it("renders the controls and the run button", async () => {
    routeFetch({ body: { data: {}, error: null, meta: { request_id: "r" } } });
    renderBacktest();

    expect(
      screen.getByRole("combobox", { name: /strategy/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("combobox", { name: /time period/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("combobox", { name: /rebalance/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /run backtest/i }),
    ).toBeInTheDocument();
  });

  it("renders KPIs and the equity curve after running a backtest", async () => {
    routeFetch({ body: successBody });
    const user = renderBacktest();

    await user.click(screen.getByRole("button", { name: /run backtest/i }));

    // Friendly KPI labels + translated values.
    expect(await screen.findByText(/total return/i)).toBeInTheDocument();
    expect(screen.getByText("42.0%")).toBeInTheDocument();
    expect(screen.getByText(/worst drop/i)).toBeInTheDocument();
    expect(screen.getByText("-22.0%")).toBeInTheDocument();
    expect(screen.getByText(/risk-adjusted return/i)).toBeInTheDocument();
    expect(screen.getByText("1.30")).toBeInTheDocument();

    // vs-benchmark chip: 0.42 - 0.30 = +12.0%.
    expect(screen.getByText(/vs SPY/i)).toBeInTheDocument();

    // Both charts received their data (equity + drawdown).
    const charts = screen.getAllByTestId("time-series-chart");
    expect(charts).toHaveLength(2);
    expect(
      screen.getByLabelText(/portfolio value over time/i),
    ).toHaveTextContent("3 points");
    expect(screen.getByLabelText(/drawdown over time/i)).toHaveTextContent(
      "2 points",
    );

    // The days it covers, and why it starts there.
    expect(screen.getByText(/May 1, 2022 → May 1, 2025/)).toBeInTheDocument();
    expect(
      screen.getByText("Starts on May 1, 2022, when BBB's prices begin."),
    ).toBeInTheDocument();
  });

  it.each([
    [
      "not_enough_history",
      "Not enough shared price history",
      "BBB's prices begin on Nov 12, 2026. That leaves 24 trading days to measure, and at least 60 are needed.",
    ],
    [
      "not_enough_holdings",
      "Too few holdings for momentum",
      "Momentum picks the 5 strongest holdings, and this portfolio has 2 with prices.",
    ],
  ])("explains %s instead of showing numbers", async (code, title, message) => {
    routeFetch({
      body: { data: null, error: { code, message }, meta: { request_id: "r-short" } },
      status: 422,
    });
    const user = renderBacktest();
    await user.click(screen.getByRole("button", { name: /run backtest/i }));

    expect(await screen.findByText(title)).toBeInTheDocument();
    expect(screen.getByText(message)).toBeInTheDocument();
    expect(screen.queryByText(/total return/i)).not.toBeInTheDocument();
    expect(screen.queryByText("Something went wrong")).not.toBeInTheDocument();
  });

  it("shows the create-a-portfolio CTA on no_active_portfolio", async () => {
    routeFetch({
      body: {
        data: null,
        error: {
          code: "no_active_portfolio",
          message: "No active portfolio.",
        },
        meta: { request_id: "r-none" },
      },
      status: 422,
    });

    const user = renderBacktest();

    await user.click(screen.getByRole("button", { name: /run backtest/i }));

    expect(
      await screen.findByText(/create a portfolio first/i),
    ).toBeInTheDocument();
    const link = screen.getByRole("link", { name: /create a portfolio/i });
    expect(link).toHaveAttribute("href", "/portfolios/new");
    // No raw error code leaks to the user.
    expect(screen.queryByText(/no_active_portfolio/i)).not.toBeInTheDocument();
  });

  it("attribution runs on request and renders KPIs", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/quant/attribution")) {
        return envelope({
          data: {
            tracking_error: 0.04,
            information_ratio: 0.6,
            hit_ratio: 0.55,
            active_return_annual: 0.03,
            portfolio_return: 0.125,
            benchmark_return: 0.1,
            holdings: [
              { ticker: "BBB", weight: 0.25, period_return: -0.1, ahead: -0.05 },
              { ticker: "AAA", weight: 0.75, period_return: 0.2, ahead: 0.075 },
            ],
            start_date: "2024-03-07",
            as_of: "2024-12-18",
            factor: { alpha: 0.02, r_squared: 0.88, residual_return: 0.005, factor_betas: { SPY: 1.05 }, factor_contributions: { SPY: 0.04 } },
          },
          error: null,
          meta: { request_id: "r-attr" },
        });
      }
      return envelope({ data: {}, error: null, meta: { request_id: "r" } });
    });

    const user = userEvent.setup();
    renderWithQuery(<QuantAttribution />);
    await user.click(screen.getByRole("button", { name: /run attribution/i }));

    expect(await screen.findByText("Information ratio")).toBeInTheDocument();
    expect(screen.getByText("0.60")).toBeInTheDocument(); // IR
    expect(screen.getByText("2.5 points ahead of the S&P 500")).toBeInTheDocument();
    expect(screen.getByText(/Today's holdings \+12\.5%, the S&P 500 \+10\.0%/)).toBeInTheDocument();
    const rows = screen.getAllByRole("row").slice(1).map((r) => r.textContent);
    expect(rows).toEqual(["AAA75%+20.0%+7.5", "BBB25%−10.0%−5.0"]);
  });

  it("attribution says which period it covers and what it leaves out", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      envelope({
        data: {
          active_return_annual: 0.18,
          portfolio_return: null,
          holdings: [],
          factor: null,
          notes: ["Starts on Mar 12, 2024, when BBB's prices begin.", "Your options are left out."],
        },
        error: null,
        meta: { request_id: "r" },
      }),
    );
    renderWithQuery(<QuantAttribution />);
    await userEvent.click(screen.getByRole("button", { name: "Run attribution" }));
    expect(await screen.findByText(/when BBB's prices begin/)).toBeInTheDocument();
    expect(screen.getByText("Your options are left out.")).toBeInTheDocument();
  });
});
