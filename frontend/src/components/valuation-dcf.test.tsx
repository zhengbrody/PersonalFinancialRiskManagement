import { beforeEach, describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

// recharts needs a sized parent jsdom lacks — the real ResponsiveContainer never
// resolves dimensions and leaks its worker (OOM / "Timeout terminating forks
// worker"). Stub the chart primitives, exactly as research-charts.test does.
vi.mock("recharts", () => {
  const Pass = ({ children }: { children?: React.ReactNode }) => <div>{children}</div>;
  const Chart = ({ data, children }: { data: unknown; children?: React.ReactNode }) => (
    <div data-testid="chart" data-rows={JSON.stringify(data)}>
      {children}
    </div>
  );
  const Noop = () => null;
  return {
    ResponsiveContainer: Pass,
    ComposedChart: Chart,
    Bar: Noop,
    Line: Noop,
    XAxis: Noop,
    YAxis: Noop,
    CartesianGrid: Noop,
    Tooltip: Noop,
    Legend: Noop,
  };
});

// Stub ONLY what the component needs. CRITICAL: return a STABLE object/`mutate`
// every call — the component's effect depends on `mutate` and calls setEdit, so a
// fresh `vi.fn()` per render causes an infinite render loop → OOM / "Timeout
// terminating forks worker". (Also avoids importing the real queries module.)
const dcf = vi.hoisted(() => ({
  mutate: vi.fn(),
  isPending: false,
  isError: false,
  data: undefined,
}));
vi.mock("@/lib/queries", () => ({ useDcf: () => dcf }));

beforeEach(() => {
  dcf.mutate.mockClear();
  dcf.isError = false;
});

import { ValuationDcf } from "./valuation-dcf";

const asm = (value: number, source_type = "derived") => ({ name: "x", value, source_type });

// A minimal but valid DCF (the consolidated bundle's `dcf` block) exercising the
// WACC build-up, equity bridge, and historical-basis sections.
const DCF = {
  ticker: "AAPL",
  currency: "USD",
  valuation_date: "2024-09-28",
  inputs: {
    ticker: "AAPL",
    projection_years: 5,
    base_revenue: asm(1000),
    revenue_growth: [asm(0.1)],
    operating_margin: [asm(0.3)],
    tax_rate: asm(0.18),
    da_pct_revenue: asm(0.05),
    capex_pct_revenue: asm(0.06),
    nwc_pct_revenue: asm(-0.01),
    wacc: asm(0.09),
    wacc_breakdown: [
      { name: "risk_free_rate", value: 0.04, source_type: "derived" },
      { name: "beta", value: 1.2, source_type: "reported" },
      { name: "cost_of_equity", value: 0.1, source_type: "derived" },
      { name: "cost_of_debt", value: 0.045, source_type: "default" },
      { name: "wacc", value: 0.09, source_type: "derived" },
    ],
    terminal_growth: asm(0.025),
    net_debt: asm(170),
    diluted_shares: asm(1000),
    missing_data: [],
  },
  historical: [
    {
      fiscal_year: "2023",
      revenue: 900,
      revenue_growth: 0.1,
      ebit: 270,
      ebit_margin: 0.3,
      tax_pct_ebit: 0.18,
      da_pct_sales: 0.05,
      capex_pct_sales: 0.06,
      nwc_pct_sales: -0.01,
    },
  ],
  projections: [
    {
      year: 1,
      revenue: 1100,
      revenue_growth: 0.1,
      operating_margin: 0.3,
      ebit: 330,
      nopat: 270,
      da: 55,
      capex: 66,
      change_nwc: -11,
      fcf: 270,
      discount_factor: 0.92,
      pv_fcf: 248,
    },
  ],
  terminal_value: 5000,
  pv_terminal_value: 3200,
  enterprise_value: 3448,
  cash: 100,
  short_term_investments: 50,
  total_debt: 300,
  minority_interest: 20,
  diluted_shares: 1000,
  equity_value: 3278,
  implied_value_per_share: 3.28,
  current_price: 3.0,
  upside_pct: 0.093,
  scenarios: [
    { name: "bear", implied_value_per_share: 2.5 },
    { name: "base", implied_value_per_share: 3.28 },
    { name: "bull", implied_value_per_share: 4.1 },
  ],
  sensitivity: [],
  valid: true,
  warnings: [],
  disclaimer: "Educational only.",
};

const open = (title: string) => userEvent.setup().click(screen.getByText(title));

describe("ValuationDcf", () => {
  it("shows the value first and each table on request", async () => {
    render(<ValuationDcf ticker="AAPL" data={DCF as never} />);
    expect(screen.getByText("The base case is 9.3% above the price.")).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();

    await open("From company value to share price");
    expect(await screen.findByText("Value per share")).toBeInTheDocument();
    await open("Discount rate");
    expect(await screen.findByText("Return shareholders expect")).toBeInTheDocument();
    await open("Past results behind the forecast");
    expect(await screen.findByText("2023")).toBeInTheDocument();
  });

  it("draws the projected figures, not whole billions", () => {
    const projections = [
      { ...DCF.projections[0], revenue: 3.54e9, fcf: 0.42e9 },
      { ...DCF.projections[0], year: 2, revenue: 3.91e9, fcf: 0.47e9 },
    ];
    render(<ValuationDcf ticker="AAPL" data={{ ...DCF, projections } as never} />);
    expect(JSON.parse(screen.getByTestId("chart").dataset.rows!)).toEqual([
      { year: "Year 1", revenue: 3.54e9, fcf: 0.42e9 },
      { year: "Year 2", revenue: 3.91e9, fcf: 0.47e9 },
    ]);
  });

  it("renders nothing for a null ticker", () => {
    const { container } = render(<ValuationDcf ticker={null} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("says how each assumption was set", async () => {
    render(<ValuationDcf ticker="AAPL" data={DCF as never} />);
    await open("Change the assumptions");
    expect((await screen.findAllByText("calculated")).length).toBeGreaterThan(0);
  });

  it("leaves an unknown figure empty, and does not send it as zero", async () => {
    const unknown = { name: "x", value: null, source_type: "unavailable" };
    const gaps = {
      ...DCF,
      valid: false,
      implied_value_per_share: null,
      warnings: ["The valuation model cannot run without these figures: latest revenue."],
      inputs: {
        ...DCF.inputs,
        base_revenue: unknown,
        net_debt: unknown,
        tax_rate: unknown,
        missing_data: [
          { dataset: "base_revenue", reason: "empty", text: "Latest revenue: not available" },
        ],
      },
    };
    render(<ValuationDcf ticker="ZZZ" data={gaps as never} />);
    expect(screen.getByText("The model gives no value with these figures.")).toBeInTheDocument();
    expect(screen.getByText("Latest revenue: not available")).toBeInTheDocument();
    expect(screen.queryByText("Value per share in our model")).not.toBeInTheDocument();

    await open("Change the assumptions");
    expect(await screen.findByLabelText(/Latest revenue/)).toHaveValue(null);
    expect(screen.getByLabelText(/Tax rate/)).toHaveValue(null);
    await userEvent.setup().click(screen.getByRole("button", { name: "Recalculate" }));
    const { overrides } = dcf.mutate.mock.lastCall![0];
    expect(overrides).toMatchObject({ wacc: 0.09, diluted_shares: 1000 });
    expect(overrides.base_revenue).toBeUndefined();
    expect(overrides.net_debt).toBeUndefined();
    expect(overrides.tax_rate).toBeUndefined();
  });

  it("keeps the earlier figures when a recalculation fails, and says so", async () => {
    dcf.isError = true;
    render(<ValuationDcf ticker="AAPL" data={DCF as never} />);
    await open("Change the assumptions");
    expect(await screen.findByRole("alert")).toHaveTextContent(/figures shown are the earlier ones/);
    expect(screen.getAllByText("$3.28").length).toBeGreaterThan(0);
  });
});

import type { DcfOverrides } from "@/lib/queries";

describe("DcfOverrides type", () => {
  it("accepts every backend-supported editable field", () => {
    const o: DcfOverrides = {
      base_revenue: 1_000,
      revenue_growth: [0.1],
      operating_margin: 0.2,
      tax_rate: 0.21,
      wacc: 0.09,
      terminal_growth: 0.025,
      da_pct_revenue: 0.04,
      capex_pct_revenue: 0.04,
      nwc_pct_revenue: 0.02,
      net_debt: 100,
      diluted_shares: 1_000,
      projection_years: 5,
    };
    // If any field were missing from the type, this file would not compile.
    expect(Object.keys(o)).toHaveLength(12);
  });
});
