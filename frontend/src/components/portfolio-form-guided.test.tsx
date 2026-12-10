/** The first-portfolio form: two clear ways in, and nothing a first score does
 * not need. */

import { describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderWithQuery } from "@/test-utils";
import { PortfolioForm, type PortfolioFormValues } from "./portfolio-form";

const row = { ticker: "", shares: "", avg_cost: "" };
const BLANK: PortfolioFormValues = {
  name: "My portfolio",
  rows: [row, row],
  margin_loan: "0",
  contributed_capital: "0",
  cash_balance: "0",
  is_default: false,
};

function renderGuided(initial = BLANK) {
  const onSubmit = vi.fn();
  renderWithQuery(
    <PortfolioForm initial={initial} submitLabel="Create portfolio" busy={false} onSubmit={onSubmit} emphasizeCsv guided />,
  );
  return onSubmit;
}

describe("guided PortfolioForm", () => {
  it("'Type them in' puts the cursor in the first ticker box", async () => {
    renderGuided();
    await userEvent.click(screen.getByRole("button", { name: "Type them in" }));
    expect(screen.getByLabelText("Ticker 1")).toHaveFocus();
  });

  it("'Type them in' still works after every row was removed", async () => {
    renderGuided({ ...BLANK, rows: [] });
    await userEvent.click(screen.getByRole("button", { name: "Type them in" }));
    expect(screen.getByLabelText("Ticker 1")).toHaveFocus();
  });

  it("says what is missing until the form can be sent", async () => {
    renderGuided();
    const user = userEvent.setup();
    const button = screen.getByRole("button", { name: "Create portfolio" });
    expect(button).toBeDisabled();
    expect(screen.getByText(/Add at least one ticker and its number of shares/)).toBeInTheDocument();

    await user.clear(screen.getByLabelText("Portfolio name"));
    expect(screen.getByText(/Give your portfolio a name/)).toBeInTheDocument();

    await user.type(screen.getByLabelText("Portfolio name"), "Mine");
    await user.type(screen.getByLabelText("Ticker 1"), "SPY");
    await user.type(screen.getByLabelText("Shares 1"), "3");
    expect(button).toBeEnabled();
    expect(screen.queryByText(/to continue/)).not.toBeInTheDocument();
  });

  it("opens cash and borrowing after an import, which cannot state either", async () => {
    renderGuided();
    expect(screen.getByLabelText("Margin loan")).not.toBeVisible();
    const file = new File(["Symbol,Quantity,Avg Cost\nSPY,3,400\n"], "holdings.csv", { type: "text/csv" });
    fireEvent.change(screen.getByLabelText("Broker export file"), { target: { files: [file] } });
    await userEvent.click(await screen.findByRole("button", { name: /^Add .*(holding|position|row)/i }));
    expect(screen.getByLabelText("Ticker 1")).toHaveValue("SPY");
    expect(screen.getByLabelText("Margin loan")).toBeVisible();
  });

  it("asks about the financing role only once there is a margin loan to finance", async () => {
    renderGuided({ ...BLANK, margin_loan: "500" });
    expect(screen.getByLabelText("Financing role 1")).toBeInTheDocument();
  });
});
