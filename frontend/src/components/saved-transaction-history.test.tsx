/** The History card: shows only saved facts, hides when unavailable, and
 * deletes an import only after a second, explicit click. */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const overview: { data: unknown; isLoading: boolean; isError: boolean } = {
  data: undefined,
  isLoading: false,
  isError: false,
};
const deletion = { mutate: vi.fn(), isPending: false, isError: false };
const enabled = { on: true };
vi.mock("@/lib/ledger", () => ({
  isTransactionHistoryEnabled: () => enabled.on,
  useLedgerOverview: (id: string | null) => {
    readFor.push(id);
    return overview;
  },
  useDeleteLedgerBatch: () => deletion,
  useExportLedger: () => exporting,
}));
vi.mock("@/components/ledger-performance", () => ({
  LedgerPerformanceCard: (props: { portfolioId: string; through: string }) => (
    <div data-testid="performance">{`${props.portfolioId} through ${props.through}`}</div>
  ),
}));
const exporting = { mutate: vi.fn(), isPending: false, isError: false };
const readFor: (string | null)[] = [];

import { SavedTransactionHistory } from "./saved-transaction-history";

const DATA = {
  events: 12,
  first_on: "2024-12-10",
  last_on: "2025-08-01",
  years: [
    { year: 2025, deposits: 1500, withdrawals: -200, net_contributions: 1300, dividends: 1.25,
      interest: 0, margin_interest: -12.5, bonuses: 7.25, fees: 0, events: 11 },
    { year: 2024, deposits: 0, withdrawals: 0, net_contributions: 0, dividends: 0.75,
      interest: 0, margin_interest: 0, bonuses: 0, fees: 0, events: 1 },
  ],
  batches: [
    { id: "b1", source: "robinhood_activity", date_from: "2024-12-10", date_to: "2025-08-01",
      rows_received: 13, rows_stored: 12, created_at: "2025-09-01T10:00:00+00:00" },
  ],
}; // prettier-ignore

beforeEach(() => {
  overview.data = DATA;
  overview.isLoading = false;
  overview.isError = false;
  deletion.isError = false;
  enabled.on = true;
  readFor.length = 0;
});
afterEach(() => vi.clearAllMocks());

describe("SavedTransactionHistory", () => {
  it("shows per-year totals exactly as returned, signed, with the saved period", () => {
    render(<SavedTransactionHistory portfolioId="pf1" />);
    expect(readFor).toContain("pf1");
    expect(screen.getByText("12 transactions · 2024-12-10 → 2025-08-01")).toBeInTheDocument();
    const row = within(screen.getByRole("row", { name: /^2025/ }));
    expect(row.getByText("$1,500.00")).toBeInTheDocument();
    expect(row.getByText("−$200.00")).toBeInTheDocument();
    expect(row.getByText("$1,300.00")).toBeInTheDocument();
    expect(row.getByText("−$12.50")).toBeInTheDocument();
    expect(row.getByText("$7.25")).toBeInTheDocument();
    expect(screen.getByTestId("performance")).toHaveTextContent("pf1 through 2025-08-01");
    // Says what these numbers are not.
    expect(screen.getByText(/are not a return calculation/)).toBeInTheDocument();
  });

  it.each([
    ["the feature is off", () => (enabled.on = false)],
    ["the read failed or the table is not there", () => (overview.isError = true)],
  ])("renders nothing when %s", (_, arrange) => {
    arrange();
    const { container } = render(<SavedTransactionHistory portfolioId="pf1" />);
    expect(container).toBeEmptyDOMElement();
  });

  it("renders nothing without a portfolio", () => {
    const { container } = render(<SavedTransactionHistory portfolioId={null} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("with nothing saved, says so and points to where saving is offered", () => {
    overview.data = { events: 0, first_on: null, last_on: null, years: [], batches: [] };
    render(<SavedTransactionHistory portfolioId="pf1" />);
    expect(screen.getByText(/No transaction history is saved for this portfolio/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Holdings" })).toHaveAttribute("href", "/portfolios");
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(screen.queryByTestId("performance")).not.toBeInTheDocument();
  });

  it("deletes an import only after a second, explicit confirmation", async () => {
    render(<SavedTransactionHistory portfolioId="pf1" />);
    expect(screen.getByText(/Imported 2025-09-01 · 12\s+transactions/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Delete this import" }));
    expect(deletion.mutate).not.toHaveBeenCalled();
    expect(screen.getByText(/This cannot be undone/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Keep" }));
    expect(deletion.mutate).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole("button", { name: "Delete this import" }));
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(deletion.mutate).toHaveBeenCalledWith({ portfolioId: "pf1", batchId: "b1" });
  });

  it("downloads this portfolio's transactions, and says when it could not", async () => {
    exporting.isError = true;
    render(<SavedTransactionHistory portfolioId="pf1" />);
    await userEvent.click(screen.getByRole("button", { name: "Download as CSV" }));
    expect(exporting.mutate).toHaveBeenCalledWith("pf1");
    expect(screen.getByRole("alert")).toHaveTextContent("did not work");
    exporting.isError = false;
  });

  it("does not claim a delete it could not confirm", () => {
    deletion.isError = true;
    render(<SavedTransactionHistory portfolioId="pf1" />);
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Could not confirm the delete. The list above shows what is still saved.",
    );
  });
});
