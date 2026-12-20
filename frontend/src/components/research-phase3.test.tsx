import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const useEarnings = vi.fn();
const useThesis = vi.fn();
const useAnalystReport = vi.fn();
vi.mock("@/lib/queries", () => ({
  useEarnings: () => useEarnings(),
  useThesis: () => useThesis(),
  useAnalystReport: () => useAnalystReport(),
}));

vi.mock("recharts", () => {
  const Pass = ({ children }: { children?: React.ReactNode }) => <div>{children}</div>;
  const Noop = () => null;
  return {
    ResponsiveContainer: Pass,
    BarChart: ({ data }: { data: unknown }) => (
      <div data-testid="chart" data-rows={JSON.stringify(data)} />
    ),
    Bar: Noop,
    Cell: Noop,
    Tooltip: Noop,
    XAxis: Noop,
    YAxis: Noop,
  };
});

import { EarningsComparison } from "./earnings-comparison";
import { ResearchThesis } from "./research-thesis";
import { AnalystReportView } from "./analyst-report";

const EARNINGS = {
  earnings: {
    ticker: "AAPL",
    as_of: "2024-12-28",
    periods: [
      {
        period: "2024-Q4",
        revenue: 120e9,
        revenue_yoy: 0.06,
        revenue_qoq: 0.02,
        eps: 2.4,
        eps_yoy: 0.1,
        revenue_beat: true,
        eps_beat: false,
      },
    ],
    transcript: { available: false, excerpt_length: 0 },
    summary: { headline: "Revenue +6% YoY", points: [], ai_generated: false },
    missing_data: [{ dataset: "earnings_estimates", reason: "actuals_only" }],
    disclaimer: "Educational only — not investment advice.",
  },
};

beforeEach(() => {
  useEarnings.mockReturnValue({ isLoading: false, isError: false, data: EARNINGS });
  useThesis.mockReturnValue({ data: undefined, mutate: vi.fn(), isPending: false, isError: false });
  useAnalystReport.mockReturnValue({ isLoading: false, isError: false, data: undefined });
});

describe("EarningsComparison", () => {
  it("renders the quarter comparison + beat/miss + missing data", () => {
    render(<EarningsComparison ticker="AAPL" />);
    expect(screen.getByText("Quarter comparison")).toBeInTheDocument();
    expect(screen.getByText("Beat")).toBeInTheDocument(); // revenue beat
    expect(screen.getByText("Miss")).toBeInTheDocument(); // eps miss
    expect(screen.getByText("earnings estimates: not available")).toBeInTheDocument();
  });

  it("draws the reported revenue, not whole billions", () => {
    const quarter = EARNINGS.earnings.periods[0];
    useEarnings.mockReturnValue({
      isLoading: false,
      isError: false,
      data: {
        earnings: {
          ...EARNINGS.earnings,
          periods: [
            { ...quarter, period: "2026-Q2", revenue: 3.5e9 },
            { ...quarter, period: "2026-Q1", revenue: 3.11e9 },
          ],
        },
      },
    });
    render(<EarningsComparison ticker="AAPL" />);
    const rows = JSON.parse(screen.getByTestId("chart").dataset.rows!);
    expect(rows.map((r: { revenue: number }) => r.revenue)).toEqual([3.11e9, 3.5e9]);
  });

  it("shows a loading skeleton", () => {
    useEarnings.mockReturnValue({ isLoading: true, isError: false, data: undefined });
    render(<EarningsComparison ticker="AAPL" />);
    expect(screen.queryByText("Quarter comparison")).not.toBeInTheDocument();
  });
});

const THESIS = {
  ticker: "AAPL",
  bull_case: ["Revenue grew 6%.", "Net margin is 25%."],
  bear_case: ["It trades on a P/E of 30."],
  key_debate: "Our base case is 10% below the price.",
  what_would_change_view: [],
  monitor_next_quarter: ["Operating margin, last reported at 30%."],
  questions_for_management: [],
  red_flags: [],
  ai_generated: false,
  flagged_numbers: [],
  warnings: [],
  disclaimer: "For education and research only.",
};
const answered = (thesis: unknown, extra = {}) => ({
  data: thesis ? { thesis } : undefined,
  mutate: vi.fn(),
  isPending: false,
  isError: false,
  ...extra,
});

describe("ResearchThesis", () => {
  it("shows the points at once and asks a model only on the button", async () => {
    const m = answered(null);
    useThesis.mockReturnValue(m);
    render(<ResearchThesis ticker="AAPL" initial={THESIS as never} />);
    expect(screen.getByText("Revenue grew 6%.")).toBeInTheDocument();
    expect(screen.getByText("It trades on a P/E of 30.")).toBeInTheDocument();
    expect(m.mutate).not.toHaveBeenCalled();
    await userEvent.setup().click(screen.getByRole("button", { name: /let ai pick/i }));
    expect(m.mutate).toHaveBeenCalledWith({ ticker: "AAPL" });
  });

  it("has nothing to order when no list has two points", () => {
    render(
      <ResearchThesis
        ticker="AAPL"
        initial={{ ...THESIS, bull_case: ["Revenue grew 6%."] } as never}
      />,
    );
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("credits AI with the order, never with the text", () => {
    useThesis.mockReturnValue(answered({ ...THESIS, ai_generated: true }));
    render(<ResearchThesis ticker="AAPL" initial={THESIS as never} />);
    expect(screen.getByText("Order picked by AI")).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/AI-generated|AI-written|deterministic|upgrade/i);
  });

  it("says so when AI gave no usable answer", () => {
    useThesis.mockReturnValue(answered(THESIS));
    render(<ResearchThesis ticker="AAPL" initial={THESIS as never} />);
    expect(
      screen.getByText("AI did not give a usable order, so the points are in our own order."),
    ).toBeInTheDocument();
    expect(screen.queryByText("Order picked by AI")).not.toBeInTheDocument();
  });
});

describe("AnalystReportView", () => {
  it("opens or downloads the page, with no empty frame in between", async () => {
    useAnalystReport.mockReturnValue({
      isLoading: false,
      isError: false,
      data: {
        report: {
          ticker: "AAPL",
          title: "Apple Inc. (AAPL) — Research report",
          as_of: "2024-12-28",
          html: "<html><body>report</body></html>",
          sections: [
            { key: "snapshot", title: "Company snapshot", included: true },
            { key: "peers", title: "Peers", included: false },
          ],
          disclaimer: "Not advice.",
        },
      },
    });
    URL.createObjectURL = vi.fn(() => "blob:report");
    const opened = vi.spyOn(window, "open").mockReturnValue(null);
    render(<AnalystReportView ticker="AAPL" />);
    expect(screen.getByText(/Apple Inc\. \(AAPL\)/)).toBeInTheDocument();
    expect(screen.getByText(/Company snapshot\.$/)).toBeInTheDocument();
    expect(document.querySelector("iframe")).toBeNull();
    expect(screen.getByRole("button", { name: "Download" })).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "Open" }));
    expect(opened).toHaveBeenCalledWith("blob:report", "_blank", "noopener");
  });

  it("shows a loading skeleton", () => {
    useAnalystReport.mockReturnValue({ isLoading: true, isError: false, data: undefined });
    render(<AnalystReportView ticker="AAPL" />);
    expect(screen.queryByText(/research report/i)).not.toBeInTheDocument();
  });
});
