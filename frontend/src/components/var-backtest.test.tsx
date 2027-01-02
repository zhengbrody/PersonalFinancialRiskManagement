import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { OutOfSampleCheck, VarBacktest as VB } from "@/lib/queries";
import { VarBacktest } from "./var-backtest";

const figure = (over: Partial<NonNullable<OutOfSampleCheck["shown"]>> = {}) => ({
  method: "historical" as const,
  breaches: 31,
  breach_rate: 0.062,
  average_quantile_loss: 0.00112,
  p_count: 0.24,
  p_clustering: 0.6,
  count: "in_line" as const,
  ...over,
});

function check(over: Partial<OutOfSampleCheck> = {}): OutOfSampleCheck {
  return {
    status: "checked",
    training_days: 252,
    test_days_needed: 250,
    first_test_day: "2024-12-10",
    last_test_day: "2026-12-08",
    test_days: 500,
    days_left_out: 4,
    expected_breaches: 25,
    shown: figure(),
    compared_with: [
      figure({ method: "normal", breaches: 28, average_quantile_loss: 0.0011 }),
      figure({ method: "fixed", breaches: 60, average_quantile_loss: 0.00131, count: "too_many" }),
    ],
    not_covered: [],
    notes: ["It replays the share counts you hold now."],
    ...over,
  };
}

function base(over: Partial<VB> = {}): VB {
  return {
    out_of_sample: check(),
    n_days: 378,
    var_95: 0.019,
    var_99: 0.027,
    breaches_95: 27,
    expected_95: 18.9,
    breaches_99: 5,
    expected_99: 3.8,
    worst_day: 0.06,
    histogram: [
      { x: -0.03, count: 3 },
      { x: 0.0, count: 300 },
    ],
    ...over,
  };
}

const show = (over: Partial<VB> = {}) => render(<VarBacktest data={base(over)} loading={false} />);

describe("VarBacktest", () => {
  it("leads with the days the figure had not seen, and folds the sample", () => {
    show();
    const first = screen.getByTestId("out-of-sample");
    expect(first).toHaveTextContent(
      "With the shares you hold now, you would have lost more than the figure on 31 days out of 500. With a correct figure that happens about 1 day in 20, so about 25 here. Chance alone can explain the difference.",
    );
    expect(first).toHaveTextContent("Tested from 2024-12-10 to 2026-12-08, with 252 trading days");
    expect(first).toHaveTextContent("4 days left out because a holding had no price");
    expect(first).toHaveTextContent("It replays the share counts you hold now.");
    expect(screen.queryByText(/description, not a test/)).not.toBeInTheDocument();
    const folded = screen.getByText("The recent sample");
    expect(first.compareDocumentPosition(folded)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it("compares every way of working it out on the same days", () => {
    show();
    const rows = within(screen.getByRole("table")).getAllByRole("row").slice(1);
    expect(rows.map((r) => r.textContent)).toEqual([
      "Worst 5% of the year before (the app's way)310.112%",
      "Bell curve over the year before280.110%",
      "First year's figure, never updated600.131%",
    ]);
    expect(screen.getByText(/did better than one that is never updated/)).toBeInTheDocument();
  });

  it("says so when the figure was too low, slow, or no better than the fixed one", () => {
    show({
      out_of_sample: check({
        shown: figure({ count: "too_many", p_clustering: 0.01, average_quantile_loss: 0.0014 }),
      }),
    });
    const first = screen.getByTestId("out-of-sample");
    expect(first).toHaveTextContent("more than chance can explain: the figure was too low");
    expect(first).toHaveTextContent("came close together");
    expect(first).toHaveTextContent("did no better than one that is never updated");
  });

  it("gives a reason and no verdict when there are too few days", () => {
    show({
      out_of_sample: check({
        status: "unavailable",
        reason: "Trading days of prices so far: NEW (119). The check needs 502.",
        shown: null,
        compared_with: [],
        test_days: 0,
        expected_breaches: null,
      }),
    });
    const first = screen.getByTestId("out-of-sample");
    expect(first).toHaveTextContent("No result. Trading days of prices so far: NEW (119).");
    expect(first).not.toHaveTextContent(/1 day in 20|Chance|did better/);
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("names what the check does not cover, and never shows an unknown share as zero", () => {
    show({
      out_of_sample: check({
        not_covered: [
          { ticker: "NEW", reason: "short_history", trading_days: 119, share_of_priced: 0.12 },
          { ticker: "GONE", reason: "no_price", share_of_priced: null },
          { ticker: "AAA270319P00040000", reason: "option" },
        ],
      }),
    });
    const list = screen.getByText("Not in this check").parentElement!;
    expect(within(list).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "NEW: too few days of prices (119), 12.0% of your priced holdings",
      "GONE: no price history",
      expect.stringMatching(/^AAA \$40 put, .*: option$/),
    ]);
  });

  it("calls the sample a description and gives it no pass or fail", () => {
    show();
    const section = screen.getByText("The recent sample").closest("details")!;
    section.open = true;
    fireEvent(section, new Event("toggle"));
    expect(section).toHaveTextContent("This is a description, not a test.");
    expect(section).toHaveTextContent("same 378 days it is compared with");
    expect(section).toHaveTextContent("27 days were worse, and a bell curve would give about 19. Big losses were more common");
    expect(document.body).not.toHaveTextContent(/\bPASS\b|\bFAIL\b|held up over/);
  });

  it("shows the check alone when the sample is too short, and nothing when both are missing", () => {
    show({ n_days: 0, var_95: null });
    expect(screen.getByTestId("out-of-sample")).toBeInTheDocument();
    expect(screen.queryByText("The recent sample")).not.toBeInTheDocument();
    const { container } = show({ n_days: 20, out_of_sample: null });
    expect(container).toBeEmptyDOMElement();
  });
});
