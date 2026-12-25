/** A coin pair reads by name in every table chip; other tickers are untouched. */

import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { TickerBadge } from "./ticker-badge";

describe("TickerBadge", () => {
  it("shows a coin by name, with the pair in its tooltip", () => {
    render(<TickerBadge ticker="BTC-USD" />);
    const chip = screen.getByText("Bitcoin (BTC)");
    expect(chip).toHaveAttribute("title", "BTC-USD");
  });

  it("shows any other ticker as it is, with no tooltip", () => {
    render(<TickerBadge ticker="BTC" />);
    const chip = screen.getByText("BTC");
    expect(chip).not.toHaveAttribute("title");
  });
});
