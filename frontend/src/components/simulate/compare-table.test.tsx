/** The extra comparison numbers name what the largest-holding share is of:
 *  the server divides by everything held, coins included. */

import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { compareOf } from "../../../e2e/support/account-book";
import type { CompareSide } from "@/lib/account-schemas";
import { MoreNumbers } from "./compare-table";

const book = (values: Record<string, number>) => ({ values, cash: 2_000, loan: 0 });

function renderFor(values: Record<string, number>) {
  const result = compareOf(
    { expected_portfolio_id: "pf1", plans: [], shock_pct: -0.1, loss_limit_usd: null },
    book(values),
  );
  const side = result.baseline as unknown as CompareSide;
  render(<MoreNumbers columns={[{ key: "keep", title: "Keep current", side, showDifferences: false }]} />);
}

describe("the largest holding in the extra numbers", () => {
  it("is a share of stocks and funds when nothing else is held", () => {
    renderFor({ AAA: 10_000, BBB: 6_000 });
    expect(screen.getByText("Largest holding, share of your stocks and funds")).toBeInTheDocument();
    expect(screen.getByText("AAA 62.5%")).toBeInTheDocument();
  });

  it("includes coins in what it is a share of, and names a coin plainly", () => {
    renderFor({ "BTC-USD": 12_000, AAA: 8_000 });
    expect(
      screen.getByText("Largest holding, share of your stocks, funds and coins"),
    ).toBeInTheDocument();
    expect(screen.getByText("Bitcoin (BTC) 60.0%")).toBeInTheDocument();
  });
});
