/** The shared scenario charts: what the crash callout says, and what it must
 * never say. recharts is stubbed (no layout in jsdom). */

import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("recharts", () => {
  const Pass = ({ children }: { children?: React.ReactNode }) => <div>{children}</div>;
  const Noop = () => null;
  return {
    ResponsiveContainer: Pass,
    BarChart: Pass,
    ScatterChart: Pass,
    Bar: Pass,
    Scatter: Noop,
    Cell: Noop,
    XAxis: Noop,
    YAxis: Noop,
    CartesianGrid: Noop,
    Tooltip: Noop,
    ReferenceLine: Noop,
  };
});

import { EfficientFrontierChart, MarketMoveSweep } from "./scenario-charts";

const SWEEP = {
  total_value: 100000,
  scenarios: [
    { shock_pct: -0.3, pnl_pct: -0.27, portfolio_value: 73000 },
    { shock_pct: 0, pnl_pct: 0, portfolio_value: 100000 },
    { shock_pct: 0.3, pnl_pct: 0.27, portfolio_value: 127000 },
  ],
} as never;

describe("MarketMoveSweep", () => {
  it("states the modelled crash result with both dollar figures", () => {
    const { container } = render(<MarketMoveSweep data={SWEEP} />);
    const text = container.textContent ?? "";
    expect(text).toContain("-27.0%");
    expect(text).toContain("$73,000");
    expect(text).toContain("$100,000");
    expect(text).toMatch(/not a\s+forecast/);
    expect(text).toMatch(/beta of one where it cannot be estimated/);
  });

  it("names no security and suggests no trade", () => {
    const { container } = render(<MarketMoveSweep data={SWEEP} />);
    const text = container.textContent ?? "";
    expect(text).not.toMatch(/SGOV|trimming|\bbuy\b|\bsell\b|ballast/i);
  });

  it("omits the callout when the sweep has no −30% point", () => {
    render(
      <MarketMoveSweep
        data={{ total_value: 1, scenarios: [{ shock_pct: -0.1, pnl_pct: -0.1, portfolio_value: 0.9 }] } as never}
      />,
    );
    expect(screen.queryByText(/market crash/)).not.toBeInTheDocument();
    expect(screen.getByTestId("scenario-chart")).toBeInTheDocument();
  });
});

describe("EfficientFrontierChart", () => {
  it("says the curve describes the past rather than a target", () => {
    render(
      <EfficientFrontierChart
        data={{ frontier: [{ vol: 0.1, ret: 0.05 }], current: { vol: 0.14, ret: 0.06 } } as never}
      />,
    );
    expect(screen.getByTestId("frontier-chart")).toBeInTheDocument();
    expect(screen.getByText(/description of the past, not a target/)).toBeInTheDocument();
  });
});
