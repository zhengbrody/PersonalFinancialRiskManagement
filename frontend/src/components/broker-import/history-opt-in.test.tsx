/** Saving an import's transactions is a separate, explicit, default-off choice.
 * All data here is synthetic. */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderWithQuery } from "@/test-utils";
import type { ImportResult, LedgerEvent } from "@/lib/broker-import";

const importBrokerFile = vi.hoisted(() => vi.fn());
vi.mock("@/lib/broker-import", () => ({ importBrokerFile }));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));

import { PortfolioForm, type PortfolioFormValues } from "@/components/portfolio-form";

const EVENT: LedgerEvent = {
  occurred_on: "2026-01-05",
  kind: "buy",
  ticker: "ZETA",
  quantity: 10,
  price: 100,
  amount: -1000,
  option_type: null,
  strike: null,
  expiry: null,
};
const result = (events: LedgerEvent[]): ImportResult => ({
  format: "robinhood_activity",
  broker: "Robinhood",
  positions: [
    { ticker: "ZETA", shares: 10, avg_cost: 100, cost_method: "diluted", invested: 1000,
      first_trade: "2026-01-05", last_trade: "2026-01-05", trades: 1, realized_pnl: 0 },
  ],
  options: [],
  summary: null,
  events,
  warnings: [],
}); // prettier-ignore

const BLANK: PortfolioFormValues = {
  name: "Imported",
  rows: [{ ticker: "", shares: "", avg_cost: "", kind: "equity" }],
  margin_loan: "",
  contributed_capital: "",
  cash_balance: "",
  is_default: false,
};

function renderForm() {
  const onSubmit = vi.fn();
  renderWithQuery(
    <PortfolioForm initial={BLANK} submitLabel="Create portfolio" busy={false} onSubmit={onSubmit} />,
  );
  return onSubmit;
}
async function upload(events: LedgerEvent[]) {
  importBrokerFile.mockReturnValue(result(events));
  fireEvent.change(screen.getByLabelText("Broker export file"), {
    target: { files: [new File(["synthetic"], "activity.csv", { type: "text/csv" })] },
  });
  return screen.findByTestId("broker-import-review");
}
const add = (review: HTMLElement) =>
  userEvent.click(within(review).getByRole("button", { name: /Add 1 position/ }));
const submit = () => userEvent.click(screen.getByRole("button", { name: "Create portfolio" }));
const optIn = () => screen.getByRole("checkbox", { name: /Also save this file's 2 transactions/ });

beforeEach(() => {
  vi.stubEnv("NEXT_PUBLIC_TRANSACTION_HISTORY_ENABLED", "true");
  vi.spyOn(globalThis, "fetch").mockImplementation(
    async () =>
      new Response(
        JSON.stringify({ data: { prices: [], requested: [] }, error: null, meta: { request_id: "p" } }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
  );
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
  importBrokerFile.mockReset();
});

describe("saving imported transactions", () => {
  it("is unticked by default, and an unticked import hands nothing over", async () => {
    const onSubmit = renderForm();
    const review = await upload([EVENT, EVENT]);
    expect(optIn()).not.toBeChecked();
    // Says plainly what ticking would send and store.
    const offer = within(review).getByTestId("broker-import-history");
    expect(offer).toHaveTextContent(
      /its date, type,\s+ticker, quantity, price and amount, plus the contract for an option\) is sent\s+to and stored in your account/,
    );
    // Holdings are still sent on Create, so the promise is about transactions only.
    expect(offer).toHaveTextContent(/Left unticked, no\s+transactions are sent\./);
    await add(review);
    expect(screen.queryByTestId("pending-history")).not.toBeInTheDocument();
    await submit();
    expect(onSubmit.mock.calls[0][1]).toBeNull();
  });

  it("ticked: the form says what will be saved and hands the events to the page on submit", async () => {
    const onSubmit = renderForm();
    const review = await upload([EVENT, EVENT]);
    await userEvent.click(optIn());
    await add(review);
    expect(screen.getByTestId("pending-history")).toHaveTextContent(
      "2 transactions from your import will be saved to your account when you press “Create portfolio”.",
    );
    await submit();
    expect(onSubmit.mock.calls[0][1]).toEqual({
      source: "robinhood_activity",
      events: [EVENT, EVENT],
    });
  });

  it("can be withdrawn before saving", async () => {
    const onSubmit = renderForm();
    const review = await upload([EVENT, EVENT]);
    await userEvent.click(optIn());
    await add(review);
    await userEvent.click(screen.getByRole("button", { name: "Don't save them" }));
    expect(screen.queryByTestId("pending-history")).not.toBeInTheDocument();
    await submit();
    expect(onSubmit.mock.calls[0][1]).toBeNull();
  });

  it("a later import without the tick clears an earlier choice, and the tick never carries over", async () => {
    const onSubmit = renderForm();
    let review = await upload([EVENT, EVENT]);
    await userEvent.click(optIn());
    await add(review);
    review = await upload([EVENT, EVENT]);
    expect(optIn()).not.toBeChecked();
    await add(review);
    expect(screen.queryByTestId("pending-history")).not.toBeInTheDocument();
    await submit();
    expect(onSubmit.mock.calls[0][1]).toBeNull();
  });

  it("is not offered when the feature is off, and nothing is handed over", async () => {
    vi.stubEnv("NEXT_PUBLIC_TRANSACTION_HISTORY_ENABLED", "false");
    const onSubmit = renderForm();
    const review = await upload([EVENT, EVENT]);
    expect(within(review).queryByTestId("broker-import-history")).not.toBeInTheDocument();
    await add(review);
    await submit();
    expect(onSubmit.mock.calls[0][1]).toBeNull();
  });

  it("is not offered for a file with no dated events (a holdings snapshot)", async () => {
    renderForm();
    const review = await upload([]);
    expect(within(review).queryByTestId("broker-import-history")).not.toBeInTheDocument();
  });

  it("says a file is too large to save rather than offering a choice that would fail", async () => {
    const onSubmit = renderForm();
    const review = await upload(Array.from({ length: 10001 }, () => EVENT));
    const block = within(review).getByTestId("broker-import-history");
    expect(block).toHaveTextContent(/10,001 transactions, more than the\s+10,000/);
    expect(within(block).queryByRole("checkbox")).not.toBeInTheDocument();
    await add(review); // positions still import
    await submit();
    expect(onSubmit.mock.calls[0][1]).toBeNull();
  });
});
