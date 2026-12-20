import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import fixture from "@/app/research/__fixtures__/bundle.json";

vi.mock("recharts", () => {
  const Pass = ({ children }: { children?: React.ReactNode }) => <div>{children}</div>;
  const Noop = () => null;
  return {
    ResponsiveContainer: Pass,
    BarChart: Noop,
    ScatterChart: Noop,
    Bar: Noop,
    Cell: Noop,
    Scatter: Noop,
    XAxis: Noop,
    YAxis: Noop,
    ZAxis: Noop,
    CartesianGrid: Noop,
    Tooltip: Noop,
  };
});
vi.mock("@/lib/queries", () => ({ usePeers: () => ({}) }));

import { PeersComparison } from "./peers-comparison";

const PEERS = fixture.peers;
const show = (over: object) =>
  render(<PeersComparison ticker="AAA" data={{ ...PEERS, ...over } as never} />);

describe("PeersComparison", () => {
  it("ranks the company in words", () => {
    show({
      percentiles: [
        { metric: "pe", subject_value: 29.8, peer_median: 24, percentile: 0.75, n: 5 },
      ],
    });
    expect(screen.getByText("median 24.0×, higher than 75% of the others")).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/percentile|\dth\b/);
  });

  it("does not rank a company against itself", () => {
    show({}); // only the company's own figures came back
    expect(screen.getByText(/there is nothing to compare/)).toBeInTheDocument();
    expect(screen.queryByText(/higher than/)).not.toBeInTheDocument();
  });

  it("says when no similar companies were found", () => {
    show({ rows: PEERS.rows.slice(0, 1), peer_source: "none" });
    expect(screen.getByText("No similar companies were found.")).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });
});
