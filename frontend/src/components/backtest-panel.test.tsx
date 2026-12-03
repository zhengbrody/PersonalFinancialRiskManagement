/** BacktestPanel: a result belongs to the book it was run for. */

import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const book = { id: "pf1" };
vi.mock("@/lib/portfolio-context", () => ({
  usePortfolioContext: () => ({ activePortfolioId: book.id }),
}));

const reset = vi.fn();
const mutate = vi.fn();
vi.mock("@/lib/queries", () => ({
  useRunBacktest: () => ({ reset, mutate, isPending: false, data: undefined }),
}));
vi.mock("@/components/ui/chart-line", () => ({ TimeSeriesChart: () => null }));

import { BacktestPanel } from "./backtest-panel";

describe("BacktestPanel", () => {
  it("runs only on request and clears its result when the active book changes", async () => {
    const { rerender } = render(<BacktestPanel />);
    expect(mutate).not.toHaveBeenCalled();
    const resetsOnMount = reset.mock.calls.length;

    await userEvent.click(screen.getByRole("button", { name: "Run backtest" }));
    expect(mutate).toHaveBeenCalledTimes(1);
    expect(mutate.mock.calls[0][0]).toMatchObject({ strategy: "static", years: 3 });

    rerender(<BacktestPanel />);
    expect(reset.mock.calls.length).toBe(resetsOnMount); // same book: kept

    book.id = "pf2";
    rerender(<BacktestPanel />);
    expect(reset.mock.calls.length).toBe(resetsOnMount + 1);
  });
});
