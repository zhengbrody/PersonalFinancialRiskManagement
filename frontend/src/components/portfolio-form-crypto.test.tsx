/**
 * A coin in the portfolio form: picked from the supported list, a quantity with
 * up to 8 decimals, saved under its pair (`BTC-USD`, asset_type "crypto") and
 * read back the same way. A stock row typed "BTC" is the fund and stays a stock.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderWithQuery } from "@/test-utils";
import {
  PortfolioForm,
  coinQuantityError,
  duplicateCoinKeys,
  rowsFromHoldings,
  valuesToCreateInput,
  type PortfolioFormValues,
} from "./portfolio-form";
import { positionToRow } from "./broker-import/apply";

type Row = PortfolioFormValues["rows"][number];

function priceJson(prices: { ticker: string; price: number }[]) {
  return new Response(
    JSON.stringify({
      data: { prices: prices.map((p) => ({ ...p, as_of: "2026-12-18" })), requested: prices.map((p) => p.ticker) },
      error: null,
      meta: { request_id: "p" },
    }),
    { status: 200, headers: { "Content-Type": "application/json" } },
  );
}

const values = (rows: Row[]): PortfolioFormValues => ({
  name: "Coins",
  rows,
  margin_loan: "0",
  contributed_capital: "0",
  cash_balance: "0",
  is_default: false,
});

function renderForm(rows: Row[]) {
  const onSubmit = vi.fn();
  renderWithQuery(
    <PortfolioForm initial={values(rows)} submitLabel="Save" busy={false} onSubmit={onSubmit} />,
  );
  return onSubmit;
}

let fetchMock: ReturnType<typeof vi.spyOn>;
beforeEach(() => {
  fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async () => priceJson([]));
});
afterEach(() => vi.restoreAllMocks());

describe("adding a coin", () => {
  it("adds a crypto row, picks a coin, takes a fractional quantity and saves it under its pair", async () => {
    const onSubmit = renderForm([]);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "+ add crypto" }));
    const picker = screen.getByLabelText("Coin 1");
    expect(picker).toHaveClass("min-h-11"); // a 44px target
    await user.selectOptions(picker, "Bitcoin (BTC)");
    await user.type(screen.getByLabelText("Coins 1"), "0.12345678");
    await user.type(screen.getByLabelText("Avg cost per coin 1"), "61000");
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(onSubmit).toHaveBeenCalledTimes(1);
    const input = valuesToCreateInput(onSubmit.mock.calls[0][0]);
    expect(input.holdings).toEqual({
      "BTC-USD": { shares: 0.12345678, asset_type: "crypto", avg_cost: 61000 },
    });
  });

  it("refuses more than 8 decimals, and says so", async () => {
    const onSubmit = renderForm([{ ticker: "ETH-USD", shares: "", avg_cost: "", kind: "crypto" }]);
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Coins 1"), "0.123456789");
    expect(screen.getByText("Use at most 8 decimal places.")).toBeInTheDocument();
    expect(screen.getByLabelText("Coins 1")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    await user.clear(screen.getByLabelText("Coins 1"));
    await user.type(screen.getByLabelText("Coins 1"), "0.12345678");
    expect(screen.getByRole("button", { name: "Save" })).toBeEnabled();
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("will not save the rest and silently drop a coin whose quantity is wrong", () => {
    renderForm([
      { ticker: "AAPL", shares: "10", avg_cost: "", kind: "equity" },
      { ticker: "ETH-USD", shares: "0.123456789", avg_cost: "", kind: "crypto" },
    ]);
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  });

  it.each([
    ["", null],
    ["0.00000001", null],
    ["12", null],
    [".5", null],
    ["0.000000001", "Use at most 8 decimal places."],
    ["1e-8", "Enter the number of coins, such as 0.25."],
    ["-1", "Enter the number of coins, such as 0.25."],
    ["0", "Enter more than zero coins."],
  ])("reads %j as %j", (text, error) => {
    expect(coinQuantityError(text)).toBe(error);
  });

  it("does not save a coin row without a coin chosen", () => {
    const input = valuesToCreateInput(values([{ ticker: "", shares: "1", avg_cost: "", kind: "crypto" }]));
    expect(input.holdings).toEqual({});
  });

  it("shows a fraction-of-a-cent price in full, never $0.00", async () => {
    fetchMock.mockImplementation(async () => priceJson([{ ticker: "SHIB-USD", price: 0.0000123 }]));
    renderForm([{ ticker: "SHIB-USD", shares: "10000000", avg_cost: "", kind: "crypto" }]);
    expect(await screen.findByText(/≈ \$123 at \$0\.0000123/)).toBeInTheDocument();
    expect(screen.queryByText(/\$0\.00\b/)).not.toBeInTheDocument();
  });
});

describe("editing a coin", () => {
  it("reads a stored coin back into a crypto row and saves it the same way", () => {
    const stored = {
      "BTC-USD": { shares: 0.00000001, asset_type: "crypto", avg_cost: 0.0000123 },
      "SHIB-USD": { shares: 15_000_000, asset_type: "crypto" },
    };
    const rows = rowsFromHoldings(stored);
    expect(rows[0]).toEqual({ kind: "crypto", ticker: "BTC-USD", shares: "0.00000001", avg_cost: "0.0000123" });
    expect(rows[1]).toEqual({ kind: "crypto", ticker: "SHIB-USD", shares: "15000000", avg_cost: "" });
    expect(valuesToCreateInput(values(rows)).holdings).toEqual(stored);
  });

  it("shows the stored coin in the picker", () => {
    renderForm(rowsFromHoldings({ "SOL-USD": { shares: 2.5, asset_type: "crypto" } }));
    expect(screen.getByLabelText("Kind 1")).toHaveValue("crypto");
    expect(screen.getByLabelText("Coin 1")).toHaveValue("SOL-USD");
    expect(screen.getByLabelText("Coins 1")).toHaveValue("2.5");
  });

  it("treats a pair key as a coin even when stored without a type", () => {
    const rows = rowsFromHoldings({ "ETH-USD": { shares: 1.25 } });
    expect(rows[0].kind).toBe("crypto");
    expect(valuesToCreateInput(values(rows)).holdings["ETH-USD"].asset_type).toBe("crypto");
  });

  it("keeps a coin the app does not support, so editing never drops it", () => {
    const rows = rowsFromHoldings({ "PEPE-USD": { shares: 1000, asset_type: "crypto" } });
    expect(rows[0]).toMatchObject({ kind: "crypto", ticker: "PEPE-USD" });
    expect(valuesToCreateInput(values(rows)).holdings).toEqual({
      "PEPE-USD": { shares: 1000, asset_type: "crypto" },
    });
    renderForm(rows);
    expect(screen.getByLabelText("Coin 1")).toHaveValue("PEPE-USD");
    expect(screen.getByText(/This coin isn't supported yet/)).toHaveTextContent("Supported: BTC, ETH");
  });
});

describe("one row per coin", () => {
  it("flags the same coin on two rows and will not save", () => {
    renderForm([
      { ticker: "BTC-USD", shares: "0.5", avg_cost: "", kind: "crypto" },
      { ticker: "BTC-USD", shares: "0.25", avg_cost: "", kind: "crypto" },
    ]);
    expect(screen.getAllByText("Bitcoin (BTC) is on more than one row. Put the total on one row.")).toHaveLength(2);
    expect(screen.getByLabelText("Coin 2")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  });

  it("counts a stock row typed as the pair as the same coin", () => {
    const dup = duplicateCoinKeys([
      { ticker: "btc-usd", shares: "1", avg_cost: "", kind: "equity" },
      { ticker: "BTC-USD", shares: "1", avg_cost: "", kind: "crypto" },
    ]);
    expect([...dup]).toEqual(["BTC-USD"]);
  });

  it("does not count the BTC fund and the Bitcoin coin as the same holding", () => {
    expect(
      duplicateCoinKeys([
        { ticker: "BTC", shares: "10", avg_cost: "", kind: "equity" },
        { ticker: "BTC-USD", shares: "0.1", avg_cost: "", kind: "crypto" },
      ]).size,
    ).toBe(0);
  });
});

describe("BTC as a stock", () => {
  it("stays a stock when saved and when read back", () => {
    const input = valuesToCreateInput(
      values([
        { ticker: "BTC", shares: "10", avg_cost: "40", kind: "equity" },
        { ticker: "BTC-USD", shares: "0.1", avg_cost: "", kind: "crypto" },
      ]),
    );
    expect(input.holdings.BTC).toEqual({ shares: 10, avg_cost: 40 });
    expect(input.holdings["BTC-USD"]).toEqual({ shares: 0.1, asset_type: "crypto" });
    const rows = rowsFromHoldings({ BTC: { shares: 10 } });
    expect(rows[0]).toMatchObject({ kind: "equity", ticker: "BTC" });
  });

  it("becomes the coin only when the user switches the row to Crypto", async () => {
    renderForm([{ ticker: "BTC", shares: "0.5", avg_cost: "", kind: "equity" }]);
    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText("Kind 1"), "Crypto");
    expect(screen.getByLabelText("Coin 1")).toHaveValue("BTC-USD");
    await user.selectOptions(screen.getByLabelText("Kind 1"), "Stock");
    // The coin's pair is never kept as a stock ticker.
    expect(screen.getByLabelText("Ticker 1")).toHaveValue("");
  });
});

describe("a broker file", () => {
  it("reads a pair as a coin with all 8 decimals, and a bare BTC as the fund", () => {
    const base = {
      cost_method: "diluted" as const, invested: 0, first_trade: null, last_trade: null, trades: 1,
      realized_pnl: null,
    };
    expect(positionToRow({ ...base, ticker: "btc-usd", shares: 0.12345678, avg_cost: 0.00001234 })).toEqual({
      kind: "crypto", ticker: "BTC-USD", shares: "0.12345678", avg_cost: "0.00001234",
    });
    expect(positionToRow({ ...base, ticker: "BTC", shares: 0.12345678, avg_cost: 40 })).toEqual({
      kind: "equity", ticker: "BTC", shares: "0.123457", avg_cost: "40",
    });
  });
});
