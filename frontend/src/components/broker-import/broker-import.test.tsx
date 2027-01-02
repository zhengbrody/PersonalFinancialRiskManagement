/**
 * Import review step, exercised through the real PortfolioForm so every
 * assertion is about what actually lands in (or stays out of) the form.
 * The parsing engine is mocked here — it has its own tests; the Playwright
 * spec runs the real one end to end.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderWithQuery } from "@/test-utils";
import type { ImportResult } from "@/lib/broker-import";
import { PortfolioForm, valuesToCreateInput, type PortfolioFormValues } from "../portfolio-form";

const { importBrokerFile, track } = vi.hoisted(() => ({
  importBrokerFile: vi.fn(),
  track: vi.fn(),
}));
vi.mock("@/lib/broker-import", () => ({ importBrokerFile }));
vi.mock("@/lib/analytics", () => ({ track }));

const ACTIVITY: ImportResult = {
  format: "robinhood_activity",
  broker: "Robinhood",
  positions: [
    {
      ticker: "ZZTA",
      shares: 12.5,
      avg_cost: 41.2,
      cost_method: "diluted",
      invested: 515,
      first_trade: "2025-01-02",
      last_trade: "2025-06-03",
      trades: 4,
    },
    {
      ticker: "QQXB",
      shares: 3,
      avg_cost: null,
      cost_method: "unknown",
      invested: null,
      first_trade: null,
      last_trade: "2025-04-01",
      trades: 1,
    },
  ],
  options: [
    {
      underlying: "ZZTA",
      option_type: "put",
      strike: 35,
      expiry: "2027-01-15",
      side: "short",
      contracts: 2,
      avg_premium: 1.85,
      opened: "2025-05-01",
    },
  ],
  summary: {
    net_deposits: 9000,
    dividends: 14.2,
    interest: 3.1,
    margin_interest: 27.45,
    bonuses: 6.05,
    fees: 0.4,
    closed_tickers: ["OLDX"],
    date_from: "2024-10-23",
    date_to: "2026-11-30",
    rows_total: 840,
    rows_used: 812,
    rows_skipped: 28,
  },
  events: [],
  warnings: [{ code: "transfer_in", message: "QQXB arrived by transfer, so its cost is not in this file." }],
};

const BLANK: PortfolioFormValues = {
  name: "Imported",
  rows: [{ ticker: "", shares: "", avg_cost: "", kind: "equity" }],
  margin_loan: "",
  contributed_capital: "",
  cash_balance: "",
  is_default: false,
};

function renderForm(initial: PortfolioFormValues = BLANK, onSubmit = vi.fn()) {
  renderWithQuery(
    <PortfolioForm initial={initial} submitLabel="Create portfolio" busy={false} onSubmit={onSubmit} emphasizeCsv />,
  );
  return onSubmit;
}

async function upload(result: ImportResult) {
  importBrokerFile.mockReturnValue(result);
  const file = new File(["synthetic"], "activity.csv", { type: "text/csv" });
  fireEvent.change(screen.getByLabelText("Broker export file"), { target: { files: [file] } });
  return screen.findByTestId("broker-import-review");
}

const val = (label: string) => (screen.getByLabelText(label) as HTMLInputElement).value;

beforeEach(() => {
  vi.spyOn(globalThis, "fetch").mockImplementation(
    async () =>
      new Response(JSON.stringify({ data: { prices: [], requested: [] }, error: null, meta: { request_id: "p" } }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
  );
});
afterEach(() => {
  vi.restoreAllMocks();
  importBrokerFile.mockReset();
  track.mockReset();
});

describe("broker import review", () => {
  it("states that the file stays on this device", () => {
    renderForm();
    expect(screen.getByText(/read on this device, in your browser\. It is not uploaded/i)).toBeInTheDocument();
  });

  it("shows what was detected and touches nothing before confirmation", async () => {
    renderForm();
    const review = await upload(ACTIVITY);
    expect(importBrokerFile).toHaveBeenCalledWith("synthetic");
    expect(within(review).getByTestId("broker-import-detected")).toHaveTextContent(
      "Robinhood account activity · 2024-10-23 → 2026-11-30 · 812 of 840 rows used",
    );
    expect(within(review).getByText(/Diluted cost/)).toBeInTheDocument();
    expect(within(review).getByText(/what you paid\s+for buys − what you received from sells/)).toBeInTheDocument();
    // warnings verbatim
    expect(within(review).getByText("QQXB arrived by transfer, so its cost is not in this file.")).toBeInTheDocument();
    // context figures exactly as parsed
    expect(within(review).getByText("$27.45")).toBeInTheDocument();
    expect(within(review).getByText("$6.05")).toBeInTheDocument();
    expect(within(review).getByText("OLDX")).toBeInTheDocument();
    // review only — the form is still the blank starter row
    expect(val("Ticker 1")).toBe("");
    expect(screen.queryByLabelText("Ticker 2")).not.toBeInTheDocument();
  });

  it.each([
    ["2026-12-05", true],
    ["2026-12-06", false],
  ])("a file that stops on %s is called old on 12-12: %s", async (date_to, stale) => {
    // The reader's own 12 December, whichever time zone runs this.
    vi.spyOn(Date, "now").mockReturnValue(Date.parse("2026-12-12T12:00"));
    renderForm();
    const review = await upload({ ...ACTIVITY, summary: { ...ACTIVITY.summary!, date_to } });
    const note = within(review).queryByTestId("broker-import-stale");
    if (stale) expect(note).toHaveTextContent("The last transaction in this file was on 2026-12-05, 7 days ago.");
    else expect(note).not.toBeInTheDocument();
  });

  it("a file with margin interest asks for the loan, before and after adding", async () => {
    renderForm();
    const review = await upload(ACTIVITY);
    expect(within(review).getByTestId("broker-import-borrowed")).toHaveTextContent(/enter the loan/);
    expect(within(review).getByText(/Coins you hold at Robinhood are not in this file/)).toBeInTheDocument();
    fireEvent.click(within(review).getByRole("button", { name: /Add 3 positions/ }));
    expect(screen.getByRole("status")).toHaveTextContent("if you still owe your broker, fill in “Margin loan” before you save");
    expect(val("Margin loan")).toBe(""); // asked for, never filled in
  });

  it("does not say so when the file shows no borrowing", async () => {
    renderForm();
    const review = await upload({ ...ACTIVITY, summary: { ...ACTIVITY.summary!, margin_interest: 0 } });
    expect(within(review).queryByTestId("broker-import-borrowed")).not.toBeInTheDocument();
    fireEvent.click(within(review).getByRole("button", { name: /Add 3 positions/ }));
    expect(screen.getByRole("status")).not.toHaveTextContent("Margin loan");
  });

  it("adds the included rows; an unknown cost stays blank, never 0", async () => {
    const onSubmit = renderForm();
    const review = await upload(ACTIVITY);
    // unknown cost is said to be unknown, not shown as a number
    expect(within(within(review).getByTestId("import-row-QQXB")).getByText("Unknown")).toBeInTheDocument();
    fireEvent.click(within(review).getByRole("button", { name: /Add 3 positions to this portfolio/ }));

    expect(val("Ticker 1")).toBe("ZZTA");
    expect(val("Shares 1")).toBe("12.5");
    expect(val("Avg cost 1")).toBe("41.2");
    expect(val("Ticker 2")).toBe("QQXB");
    expect(val("Avg cost 2")).toBe("");
    expect(screen.getByRole("status")).toHaveTextContent(/Nothing is saved yet/);
    expect(onSubmit).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Create portfolio" }));
    const input = valuesToCreateInput(onSubmit.mock.calls[0][0]);
    expect(input.holdings.QQXB).toEqual({ shares: 3 });
    expect("avg_cost" in input.holdings.QQXB).toBe(false);
    expect(input.holdings.ZZTA.avg_cost).toBe(41.2);
  });

  it("maps an option leg to an option row with the right side", async () => {
    const onSubmit = renderForm();
    const review = await upload(ACTIVITY);
    expect(within(within(review).getByTestId("import-option-row")).getByText("Sell")).toBeInTheDocument();
    fireEvent.click(within(review).getByRole("button", { name: /Add 3 positions/ }));

    expect(val("Underlying 3")).toBe("ZZTA");
    expect(val("Contracts 3")).toBe("2");
    expect(val("Premium 3")).toBe("1.85");
    expect(val("Side 3")).toBe("short");
    expect(val("Option type 3")).toBe("put");
    expect(val("Strike 3")).toBe("35");
    expect(val("Expiry 3")).toBe("2027-01-15");

    fireEvent.click(screen.getByRole("button", { name: "Create portfolio" }));
    const leg = valuesToCreateInput(onSubmit.mock.calls[0][0]).holdings.ZZTA270115P00035000;
    expect(leg.option_side).toBe("short");
    expect(leg.shares).toBe(2);
    expect(leg.avg_cost).toBe(1.85);
  });

  it("a bought leg maps to Buy", async () => {
    renderForm();
    const review = await upload({ ...ACTIVITY, options: [{ ...ACTIVITY.options[0], side: "long" }] });
    fireEvent.click(within(review).getByRole("button", { name: /Add 3 positions/ }));
    expect(val("Side 3")).toBe("long");
  });

  it.each(["history_incomplete", "row_unparsed", "conversion_review"])("a holding whose share count the file cannot establish (%s) is marked and left out until the user opts in", async (code) => {
    renderForm();
    const review = await upload({
      ...ACTIVITY,
      warnings: [
        { code, message: "Check this holding.", count: 1, tickers: ["QQXB"] },
      ],
    });
    const row = within(review).getByTestId("import-row-QQXB");
    expect(within(row).getByText(/history incomplete/)).toBeInTheDocument();
    expect(within(row).getByRole("checkbox", { name: "Include QQXB" })).not.toBeChecked();
    expect(within(review).getByRole("checkbox", { name: "Include ZZTA" })).toBeChecked();
    fireEvent.click(within(review).getByRole("button", { name: /Add 2 positions to this portfolio/ }));
    expect(val("Ticker 1")).toBe("ZZTA");
    expect(screen.queryByDisplayValue("QQXB")).not.toBeInTheDocument();
  });

  it("excluded rows are not added", async () => {
    renderForm();
    const review = await upload(ACTIVITY);
    fireEvent.click(within(review).getByLabelText("Include QQXB"));
    fireEvent.click(within(review).getByLabelText(/Include ZZTA 2027-01-15/));
    fireEvent.click(within(review).getByRole("button", { name: /Add 1 position to this portfolio/ }));
    expect(val("Ticker 1")).toBe("ZZTA");
    expect(screen.queryByLabelText("Ticker 2")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Underlying 2")).not.toBeInTheDocument();
  });

  it("cannot confirm with everything excluded", async () => {
    renderForm();
    const review = await upload({ ...ACTIVITY, positions: [ACTIVITY.positions[0]], options: [] });
    fireEvent.click(within(review).getByLabelText("Include ZZTA"));
    expect(within(review).getByRole("button", { name: /Add 0 positions/ })).toBeDisabled();
  });

  it("never prefills cash or margin loan, and net deposits only on opt-in", async () => {
    renderForm({ ...BLANK, margin_loan: "", cash_balance: "", contributed_capital: "" });
    const review = await upload(ACTIVITY);
    expect(within(review).getByTestId("broker-import-cash-note")).toHaveTextContent(
      "An activity file can't tell us your current cash or margin loan — enter those from your broker's account page.",
    );
    expect(within(review).getByText(/deposits minus withdrawals found in this file/)).toBeInTheDocument();
    fireEvent.click(within(review).getByRole("button", { name: /Add 3 positions/ }));
    expect(val("Margin loan")).toBe("");
    expect(val("Settled cash (not buying power)")).toBe("");
    expect(val("Net contributed capital")).toBe(""); // not opted in
  });

  it("uses net deposits for contributed capital only when the box is ticked", async () => {
    renderForm();
    const review = await upload(ACTIVITY);
    fireEvent.click(within(review).getByRole("checkbox", { name: /Net\s+contributed capital/ }));
    fireEvent.click(within(review).getByRole("button", { name: /Add 3 positions/ }));
    expect(val("Net contributed capital")).toBe("9000");
    expect(val("Margin loan")).toBe("");
    expect(val("Settled cash (not buying power)")).toBe("");
  });

  it("does not offer non-positive net deposits as a value", async () => {
    renderForm();
    const review = await upload({ ...ACTIVITY, summary: { ...ACTIVITY.summary!, net_deposits: -250 } });
    expect(within(review).queryByRole("checkbox", { name: /contributed capital/ })).not.toBeInTheDocument();
    expect(within(review).getByText(/information only/)).toBeInTheDocument();
  });

  const WITH_ROWS: PortfolioFormValues = {
    ...BLANK,
    rows: [
      { ticker: "ZZTA", shares: "1", avg_cost: "10", kind: "equity" },
      { ticker: "KEEP", shares: "5", avg_cost: "20", kind: "equity" },
    ],
  };

  it("merges by ticker by default when the form already has rows", async () => {
    renderForm(WITH_ROWS);
    const review = await upload({ ...ACTIVITY, options: [] });
    expect(within(review).getByRole("radio", { name: /Merge by ticker/ })).toBeChecked();
    fireEvent.click(within(review).getByRole("button", { name: /Add 2 positions/ }));
    expect(val("Ticker 1")).toBe("ZZTA");
    expect(val("Shares 1")).toBe("12.5"); // updated in place
    expect(val("Ticker 2")).toBe("KEEP"); // untouched
    expect(val("Shares 2")).toBe("5");
    expect(val("Ticker 3")).toBe("QQXB"); // appended
  });

  it("a merge names what it keeps that the file does not show as open", async () => {
    const option = { kind: "option", ticker: "ZZTA", shares: "2", avg_cost: "", option_type: "put", strike: "35", expiry: "2027-01-15" } as const;
    renderForm({
      ...WITH_ROWS,
      rows: [
        ...WITH_ROWS.rows, // ZZTA is in the file; KEEP is not
        { ...option, option_side: "short" }, // open in the file
        { ...option, option_side: "long" }, // the other side is not
        { kind: "crypto", ticker: "BTC-USD", shares: "0.1", avg_cost: "" }, // never in such a file
        { ticker: "BLANK", shares: "", avg_cost: "", kind: "equity" },
      ],
    });
    const review = await upload(ACTIVITY);
    const note = () => within(review).queryByTestId("broker-import-kept");
    expect(note()).toHaveTextContent("does not show as open: KEEP, ZZTA 35 put 2027-01-15. Delete any");
    // Leaving a row of the file out does not make it "not in the file".
    fireEvent.click(within(review).getByRole("checkbox", { name: "Include ZZTA" }));
    expect(note()).toHaveTextContent("open: KEEP, ZZTA 35 put");
    fireEvent.click(within(review).getByRole("radio", { name: /Replace all/ }));
    expect(note()).not.toBeInTheDocument();
  });

  it("replace-all drops the rows that were in the form", async () => {
    renderForm(WITH_ROWS);
    const review = await upload({ ...ACTIVITY, options: [] });
    fireEvent.click(within(review).getByRole("radio", { name: /Replace all/ }));
    fireEvent.click(within(review).getByRole("button", { name: /Add 2 positions/ }));
    expect(val("Ticker 1")).toBe("ZZTA");
    expect(val("Ticker 2")).toBe("QQXB");
    expect(screen.queryByLabelText("Ticker 3")).not.toBeInTheDocument();
  });

  it("offers no merge choice on an empty form (replace)", async () => {
    renderForm();
    const review = await upload(ACTIVITY);
    expect(within(review).queryByRole("radio")).not.toBeInTheDocument();
  });

  it("placeholder tickers with no shares do not count as existing holdings", async () => {
    renderForm({
      ...BLANK,
      rows: [
        { ticker: "SPY", shares: "", avg_cost: "" },
        { ticker: "BND", shares: "", avg_cost: "" },
      ],
    });
    const review = await upload({ ...ACTIVITY, options: [] });
    expect(within(review).queryByRole("radio")).not.toBeInTheDocument();
    fireEvent.click(within(review).getByRole("button", { name: /Add 2 positions/ }));
    expect(val("Ticker 1")).toBe("ZZTA");
    expect(val("Ticker 2")).toBe("QQXB");
    expect(screen.queryByLabelText("Ticker 3")).not.toBeInTheDocument();
  });

  it("an unknown format shows the warning and adds nothing", async () => {
    renderForm();
    const review = await upload({
      format: "unknown",
      broker: null,
      positions: [],
      options: [],
      summary: null,
      events: [],
      warnings: [{ code: "unknown_format", message: "This does not look like a broker export we can read." }],
    });
    expect(within(review).getByText("This does not look like a broker export we can read.")).toBeInTheDocument();
    expect(within(review).getByTestId("broker-import-unrecognised")).toBeInTheDocument();
    expect(within(review).queryByRole("button", { name: /^Add/ })).not.toBeInTheDocument();
    expect(val("Ticker 1")).toBe("");
    expect(track).not.toHaveBeenCalled();
  });

  it("a holdings snapshot (no summary) still reviews and imports", async () => {
    renderForm();
    const review = await upload({
      format: "holdings_snapshot",
      broker: null,
      positions: [{ ...ACTIVITY.positions[0], cost_method: "reported" }],
      options: [],
      summary: null,
      events: [],
      warnings: [],
    });
    expect(within(review).getByTestId("broker-import-detected")).toHaveTextContent("holdings snapshot");
    expect(within(review).getByText("as reported in file")).toBeInTheDocument();
    // A snapshot has no dates, borrowing or missing coins to talk about.
    for (const note of [/Coins you hold/, /last transaction in this file/, /margin interest/]) {
      expect(within(review).queryByText(note)).not.toBeInTheDocument();
    }
    fireEvent.click(within(review).getByRole("button", { name: /Add 1 position/ }));
    expect(val("Avg cost 1")).toBe("41.2");
  });

  it("an unreadable file reports the failure and adds nothing", async () => {
    renderForm();
    importBrokerFile.mockImplementation(() => {
      throw new Error("boom");
    });
    fireEvent.change(screen.getByLabelText("Broker export file"), {
      target: { files: [new File(["x"], "x.csv", { type: "text/csv" })] },
    });
    expect(await screen.findByText(/Could not read that file/)).toBeInTheDocument();
    expect(screen.queryByTestId("broker-import-review")).not.toBeInTheDocument();
  });

  it("accepts a dropped file", async () => {
    renderForm();
    importBrokerFile.mockReturnValue(ACTIVITY);
    fireEvent.drop(screen.getByTestId("broker-import-dropzone"), {
      dataTransfer: { files: [new File(["synthetic"], "a.csv", { type: "text/csv" })] },
    });
    expect(await screen.findByTestId("broker-import-review")).toBeInTheDocument();
  });

  it("analytics carries a size band only — no tickers, no amounts", async () => {
    renderForm();
    const review = await upload(ACTIVITY);
    fireEvent.click(within(review).getByRole("button", { name: /Add 3 positions/ }));
    await waitFor(() => expect(track).toHaveBeenCalledTimes(1));
    expect(track).toHaveBeenCalledWith("csv_imported", { holdings_band: "1-5" });
  });
});
