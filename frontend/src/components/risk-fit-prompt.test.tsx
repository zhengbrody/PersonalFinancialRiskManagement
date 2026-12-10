/** The inline Risk Fit question on the Overview: shown only while it is really
 * unanswered, and it confirms the save to the person who made it. */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";

const prefs: { data: unknown; isError: boolean; isLoading: boolean } = {
  data: undefined,
  isError: false,
  isLoading: false,
};
const mutate = vi.fn();
const saveFailed = { on: false };
vi.mock("@/lib/queries", () => ({
  useCopilotPreferences: () => prefs,
  useSaveCopilotPreferences: () => ({ mutate, isPending: false, isError: saveFailed.on }),
  useClearCopilotPreferences: () => ({ mutate: vi.fn(), isPending: false }),
}));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));

import { track } from "@/lib/analytics";
import { RiskFitPrompt } from "./risk-fit-prompt";

beforeEach(() => {
  vi.clearAllMocks();
  saveFailed.on = false;
  Object.assign(prefs, { data: { confirmed: false, risk_tolerance: null }, isError: false });
});

describe("RiskFitPrompt", () => {
  it.each([
    ["loading", { data: undefined, isError: false }],
    ["unavailable", { data: undefined, isError: true }],
    ["unavailable after a read", { data: { confirmed: false }, isError: true }],
    ["already answered", { data: { confirmed: true, risk_tolerance: 2 }, isError: false }],
  ])("stays away when preferences are %s", (_, state) => {
    Object.assign(prefs, state);
    const { container } = render(<RiskFitPrompt />);
    expect(container).toBeEmptyDOMElement();
  });

  it("still asks when a record exists without a tolerance", () => {
    prefs.data = { confirmed: true, risk_tolerance: null };
    render(<RiskFitPrompt />);
    expect(screen.getByText("Set your Risk Fit")).toBeInTheDocument();
  });

  it("asks one required question and keeps the rest folded", () => {
    render(<RiskFitPrompt />);
    expect(screen.getByLabelText("Risk tolerance")).toBeVisible();
    expect(screen.getByLabelText("Investment horizon")).not.toBeVisible();
    expect(screen.getByRole("button", { name: "Confirm preferences" })).toBeDisabled();
  });

  it("confirms the save even though the saved answer arrives before the form hears back", () => {
    const { rerender } = render(<RiskFitPrompt />);
    fireEvent.change(screen.getByLabelText("Risk tolerance"), { target: { value: "4" } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm preferences" }));
    const [body, options] = mutate.mock.calls[0];
    expect(body).toMatchObject({ risk_tolerance: 4, concentration_limit: null });

    // The cache is updated first …
    prefs.data = { confirmed: true, risk_tolerance: 4 };
    rerender(<RiskFitPrompt />);
    expect(screen.getByLabelText("Risk tolerance")).toBeInTheDocument();
    // … and only then does the form's own success handler run.
    act(() => options.onSuccess());
    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("Risk Fit saved.");
    expect(status).toHaveFocus();
    expect(screen.queryByLabelText("Risk tolerance")).not.toBeInTheDocument();
    // No preference value reaches analytics.
    expect(track).toHaveBeenCalledWith("copilot_prefs_confirmed", {});
  });

  it("keeps an answer in progress when a background refresh fails", () => {
    const { rerender } = render(<RiskFitPrompt />);
    fireEvent.change(screen.getByLabelText("Risk tolerance"), { target: { value: "4" } });
    prefs.isError = true;
    rerender(<RiskFitPrompt />);
    expect(screen.getByLabelText("Risk tolerance")).toHaveValue("4");
  });

  it("says the save failed, and never that it worked", () => {
    saveFailed.on = true;
    render(<RiskFitPrompt />);
    fireEvent.change(screen.getByLabelText("Risk tolerance"), { target: { value: "4" } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm preferences" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Could not save");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });
});
