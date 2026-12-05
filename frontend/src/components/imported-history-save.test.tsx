/** After the portfolio saves: store the opted-in history, and never leave the
 * page as if it worked when it did not. */

import { afterEach, describe, expect, it, vi } from "vitest";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApiError } from "@/lib/api";
import type { PendingHistory } from "@/lib/ledger";

const mutateAsync = vi.fn();
vi.mock("@/lib/ledger", () => ({
  useImportLedger: () => ({ mutateAsync, isPending: false }),
}));

import { HistoryNotSaved, useImportedHistorySave } from "./imported-history-save";

const HISTORY = { source: "robinhood_activity", events: [] } as PendingHistory;
let api: ReturnType<typeof useImportedHistorySave>;
function Harness() {
  api = useImportedHistorySave();
  return <HistoryNotSaved state={api} />;
}
afterEach(() => vi.clearAllMocks());

describe("useImportedHistorySave", () => {
  it("with nothing to save, proceeds at once and sends no request", async () => {
    render(<Harness />);
    const proceed = vi.fn();
    await act(async () => api.saveThen("pf1", null, proceed));
    expect(proceed).toHaveBeenCalledTimes(1);
    expect(mutateAsync).not.toHaveBeenCalled();
  });

  it("saves for the given portfolio, then proceeds", async () => {
    mutateAsync.mockResolvedValue({});
    render(<Harness />);
    const proceed = vi.fn();
    await act(async () => api.saveThen("pf1", HISTORY, proceed));
    expect(mutateAsync).toHaveBeenCalledWith({ portfolioId: "pf1", history: HISTORY });
    expect(proceed).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("history-not-saved")).not.toBeInTheDocument();
  });

  it("on failure stays put, says holdings saved but history not, and a retry that works proceeds", async () => {
    mutateAsync.mockRejectedValueOnce(new Error("network"));
    render(<Harness />);
    const proceed = vi.fn();
    await act(async () => api.saveThen("pf1", HISTORY, proceed));
    expect(proceed).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Your holdings were saved. The transaction history was not saved.",
    );

    mutateAsync.mockResolvedValueOnce({});
    await userEvent.click(screen.getByRole("button", { name: "Try saving the history again" }));
    expect(mutateAsync).toHaveBeenLastCalledWith({ portfolioId: "pf1", history: HISTORY });
    expect(proceed).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("history-not-saved")).not.toBeInTheDocument();
  });

  it("lets the user continue without the history, without another request", async () => {
    mutateAsync.mockRejectedValueOnce(new Error("network"));
    render(<Harness />);
    const proceed = vi.fn();
    await act(async () => api.saveThen("pf1", HISTORY, proceed));
    await userEvent.click(screen.getByRole("button", { name: "Continue without it" }));
    expect(proceed).toHaveBeenCalledTimes(1);
    expect(mutateAsync).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("history-not-saved")).not.toBeInTheDocument();
  });

  it.each([
    ["ledger_full", /saved history is full/],
    ["invalid_transactions", /could not be saved as written, so none were saved/],
  ])("%s: explains why and offers no retry that cannot help", async (code, text) => {
    mutateAsync.mockRejectedValueOnce(new ApiError(409, code, "x"));
    render(<Harness />);
    await act(async () => api.saveThen("pf1", HISTORY, vi.fn()));
    expect(screen.getByRole("alert")).toHaveTextContent(text);
    expect(screen.queryByRole("button", { name: /Try saving/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Continue without it" })).toBeInTheDocument();
  });
});
