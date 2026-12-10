import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { RiskOutlookCard } from "./risk-outlook";
import { riskOutlookSchema, type RiskOutlook } from "@/lib/schemas";

const base: RiskOutlook = riskOutlookSchema.parse({
  basis_value: 100000,
  swings: [
    { horizon_days: 1, typical_pct: 0.01, typical_usd: 1000, bad_pct: 0.01645, bad_usd: 1645 },
    { horizon_days: 5, typical_pct: 0.0224, typical_usd: 2236, bad_pct: 0.0368, bad_usd: 3678 },
    { horizon_days: 21, typical_pct: 0.0458, typical_usd: 4583, bad_pct: 0.0754, bad_usd: 7538 },
  ],
  swings_unavailable_reason: null,
  margin: { status: "none" },
  notes: ["Real markets have fatter tails."],
});

const show = (over: Partial<RiskOutlook> = {}) =>
  render(<RiskOutlookCard outlook={{ ...base, ...over }} />);

describe("RiskOutlookCard", () => {
  it("renders nothing when the backend sent no outlook", () => {
    const { container, rerender } = render(<RiskOutlookCard outlook={null} />);
    expect(container).toBeEmptyDOMElement();
    rerender(<RiskOutlookCard outlook={undefined} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("shows the bad and typical case in dollars and percent for each period", () => {
    show();
    for (const [label, bad, detail] of [
      ["Bad day", "−$1,645", "−1.6% · typical ±$1,000 (±1.0%)"],
      ["Bad week", "−$3,678", "−3.7% · typical ±$2,236 (±2.2%)"],
      ["Bad month", "−$7,538", "−7.5% · typical ±$4,583 (±4.6%)"],
    ]) {
      const tile = screen.getByText(label).parentElement!;
      expect(tile).toHaveTextContent(bad);
      expect(tile).toHaveTextContent(detail);
    }
    expect(screen.getByText(/about 1 time in 20/)).toHaveTextContent(
      "Percentages are of your $100,000 net equity.",
    );
    expect(screen.getByText("Real markets have fatter tails.")).toBeInTheDocument();
  });

  it.each([
    ["unpriced_holdings", /no usable price. With a margin loan/],
    ["thin_equity", /too little of the account is your own money/],
    ["low_confidence", /not enough price history/],
  ] as const)("explains missing swings: %s", (reason, text) => {
    show({ swings: [], swings_unavailable_reason: reason, basis_value: null, notes: [] });
    expect(screen.getByText(text)).toBeInTheDocument();
    expect(screen.queryByText("Bad day")).not.toBeInTheDocument();
    expect(screen.queryByRole("list")).not.toBeInTheDocument();
  });

  it.each([
    [{ status: "none" }, "No loan", /no margin loan saved/],
    [{ status: "covered_by_cash" }, "Covered by cash", /cash covers your margin loan/],
    [{ status: "comfortable", decline_to_call_pct: 0.5556 }, "Comfortable", /fall about 55.6% together/],
    [{ status: "tight", decline_to_call_pct: 0.2 }, "Tight", /fall about 20.0% together/],
    [{ status: "call_risk", decline_to_call_pct: 0.0667 }, "Close", /fall about 6.7% together/],
    [{ status: "below_line", decline_to_call_pct: 0 }, "Past the line", /already at or past the margin line/],
    [{ status: "unavailable", unavailable_reason: "options" }, "Can't estimate", /their own margin rules/],
    [{ status: "unavailable", unavailable_reason: "unpriced_holdings" }, "Can't estimate", /no usable price, so/],
  ] as const)("words the margin distance: %o", (margin, label, text) => {
    show({ margin });
    expect(screen.getByText(label)).toBeInTheDocument();
    expect(screen.getByText(text)).toBeInTheDocument();
  });

  it("says whether the bad month would reach the line, never as a certainty", () => {
    const margin = { status: "tight" as const, decline_to_call_pct: 0.2, bad_month_decline_pct: 0.1206 };
    const { unmount } = show({ margin: { ...margin, bad_month_reaches_line: false } });
    expect(
      screen.getByText(/12.1% fall in your holdings. On this estimate, that would not reach the line, but a worse month could/),
    ).toBeInTheDocument();
    unmount();
    show({ margin: { ...margin, bad_month_decline_pct: 0.25, bad_month_reaches_line: true } });
    expect(screen.getByText(/25.0% fall.*On this estimate, that would reach the line/)).toBeInTheDocument();
  });

  it("omits the bad-month comparison when the backend has none", () => {
    show({ margin: { status: "tight", decline_to_call_pct: 0.2 } });
    expect(screen.queryByText(/The bad month above/)).not.toBeInTheDocument();
  });

  it("says the dollar base leaves options out when the book holds them", () => {
    show({ margin: { status: "unavailable", unavailable_reason: "options" } });
    expect(screen.getByText(/net equity excluding options/)).toBeInTheDocument();
  });
});
