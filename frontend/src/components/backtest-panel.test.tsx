/** BacktestPanel: a result or error belongs to the book it was run for. */

import { describe, expect, it, vi } from "vitest";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApiError } from "@/lib/api";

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
  it("says a backtest replays prices and is not the account's record", () => {
    render(<BacktestPanel />);
    expect(screen.getByText(/it is not your account.s record/)).toBeInTheDocument();
  });

  it("runs only on request, and clears its result and error when the active book changes", async () => {
    book.id = "pf1";
    const { rerender } = render(<BacktestPanel />);
    expect(mutate).not.toHaveBeenCalled();
    const resetsOnMount = reset.mock.calls.length;

    await userEvent.click(screen.getByRole("button", { name: "Run backtest" }));
    expect(mutate).toHaveBeenCalledTimes(1);
    expect(mutate.mock.calls[0][0]).toMatchObject({ strategy: "static", years: 3 });

    // The run fails for book A.
    const { onError } = mutate.mock.calls[0][1] as { onError: (e: Error) => void };
    act(() => onError(new ApiError(500, "server_error", "boom")));
    expect(screen.getByText("Something went wrong")).toBeInTheDocument();

    rerender(<BacktestPanel />);
    expect(reset.mock.calls.length).toBe(resetsOnMount); // same book: kept
    expect(screen.getByText("Something went wrong")).toBeInTheDocument();

    book.id = "pf2";
    rerender(<BacktestPanel />);
    expect(reset.mock.calls.length).toBe(resetsOnMount + 1);
    expect(screen.queryByText("Something went wrong")).not.toBeInTheDocument();
  });
});
