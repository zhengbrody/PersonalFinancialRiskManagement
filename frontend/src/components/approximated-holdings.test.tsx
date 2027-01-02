import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { Approximations } from "@/lib/queries";
import { ApproximatedHoldings } from "./approximated-holdings";

const HALT = {
  ticker: "HALT",
  reason: "no_price" as const,
  treatment: "counted_as_cash",
  explanation: "No usable price history, so it is counted as cash here.",
  market_value: 15000,
  share_of_assets: 0.48,
};
const data = (over: Partial<Approximations> = {}): Approximations => ({
  holdings: [HALT],
  share_of_assets: 0.48,
  low_readings_withheld: true,
  ...over,
});

describe("ApproximatedHoldings", () => {
  it("names the holding, its value, its share and how it is treated", () => {
    render(<ApproximatedHoldings data={data()} />);
    const box = screen.getByRole("region", { name: "Approximated holdings" });
    expect(box).toHaveTextContent("One holding is only approximated");
    expect(box).toHaveTextContent("It is 48.0% of your assets, so these figures may look calmer");
    expect(box).toHaveTextContent("$15,000 · 48.0% of assets");
    expect(box).toHaveTextContent("it is counted as cash here");
    expect(box.closest("details")).toBeNull();
  });

  it("says an unknown value is unknown", () => {
    const gone = { ...HALT, ticker: "GONE", market_value: null, share_of_assets: null };
    render(<ApproximatedHoldings data={data({ holdings: [gone, HALT], share_of_assets: null })} />);
    const box = screen.getByRole("region", { name: "Approximated holdings" });
    expect(box).toHaveTextContent("2 holdings are only approximated");
    expect(box).toHaveTextContent("GONEValue unknown");
    expect(box).toHaveTextContent("is not known, so these figures may look calmer");
    expect(box).not.toHaveTextContent("$0");
  });

  it("does not warn about a part too small to matter, but still lists it", () => {
    const small = { ...HALT, market_value: 300, share_of_assets: 0.012 };
    render(
      <ApproximatedHoldings
        data={data({ holdings: [small], share_of_assets: 0.012, low_readings_withheld: false })}
      />,
    );
    expect(screen.getByText("It is 1.2% of your assets.")).toBeInTheDocument();
    expect(screen.queryByText(/calmer/)).not.toBeInTheDocument();
  });

  it("shows nothing when there is nothing to say", () => {
    const { container } = render(<ApproximatedHoldings data={null} />);
    expect(container).toBeEmptyDOMElement();
  });
});
