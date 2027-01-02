import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { CommonExposure as Data } from "@/lib/queries";
import { CommonExposure } from "./common-exposure";

const full: Data = {
  status: "measured",
  benchmark: "SPY",
  as_of: "2026-12-08",
  holdings: 4,
  measured: 3,
  measured_share: 0.83,
  not_measured: ["HALT"],
  market: {
    beta_now: 1.24,
    days_now: 60,
    beta_before: 0.98,
    days_before: 191,
    change: "more",
    explained: 0.62,
  },
  pairs: [
    { a: "AAA", b: "BBB", correlation: 0.91, days: 252, share_of_holdings: 0.45 },
    { a: "AAA", b: "BTC-USD", correlation: 0.4, days: 250, share_of_holdings: 0.3 },
  ],
  contributors: [{ ticker: "AAA", share_of_risk: 0.55, share_of_holdings: 0.3 }],
  correlation: {
    all_days: 0.62,
    down_days: 0.55,
    up_days: 0.4,
    days: 252,
    days_down: 108,
    days_up: 143,
    pairs: 3,
  },
};
const text = (data: Data | null) => {
  render(<CommonExposure data={data} />);
  return screen.getByTestId("common-exposure").textContent ?? "";
};

describe("CommonExposure", () => {
  it("answers the four questions with their sample, benchmark and denominator", () => {
    const said = text(full);
    expect(said).toContain("When the S&P 500 (SPY) moved 1%, the holdings measured here moved about 1.24%");
    expect(said).toContain("the last 60 trading days. That is more than in the 191 days before (0.98%)");
    expect(said).toContain("Over both periods, 62% of their day-to-day swings went along");
    expect(said).toContain("AAA and BBB moved together most closely: correlation 0.91 over 252 days");
    expect(said).toContain("Then AAA and Bitcoin (BTC) (0.40).");
    expect(said).toContain("AAA adds 55% of the 21-day loss estimate and is 30% of your holdings");
    expect(said).toContain("On the 108 days it fell, the holdings measured here moved together at 0.55");
    expect(said).toContain("On the 143 days it rose it was 0.40, and 0.62 over all 252 days");
    expect(said).toContain("lower than all days does not mean safer");
    expect(said).toContain("Measured on 3 of 4 holdings (83% of their value)");
    expect(said).toContain("Not measured: HALT.");
    expect(said).toContain("does not look inside funds");
  });

  it("speaks for the whole account only when all of it was measured", () => {
    expect(text({ ...full, not_measured: [], measured: 4, measured_share: 1 })).toContain(
      "moved 1%, your holdings moved about 1.24%",
    );
  });

  it("says what the shares are of when a value is unknown", () => {
    const said = text({ ...full, measured_share: null });
    expect(said).toContain("3 of 4 holdings (shares are of the holdings with a known value)");
  });

  it("explains a lower number on falling days only when it is lower", () => {
    const higher = { ...full.correlation!, down_days: 0.7 };
    expect(text({ ...full, correlation: higher })).not.toContain("does not mean safer");
  });

  it("leaves out a question without enough days", () => {
    const said = text({ ...full, market: null, correlation: null, pairs: [] });
    expect(said).not.toMatch(/With the market|When the market falls|Most alike/);
    expect(said).toContain("Most of the risk");
  });

  it("ranks nothing on too little data", () => {
    const said = text({
      ...full,
      status: "unavailable",
      reason: "Only 40 trading days of prices. 60 are needed.",
      market: null,
      correlation: null,
      pairs: [],
      contributors: [],
      measured_share: null,
    });
    expect(said).toContain("Too little data to say. Only 40 trading days of prices.");
    expect(said).not.toMatch(/Most alike|Most of the risk|% of their value|known value/);
  });

  it("is absent when the report has no such block", () => {
    const { container } = render(<CommonExposure data={null} />);
    expect(container).toBeEmptyDOMElement();
  });
});
