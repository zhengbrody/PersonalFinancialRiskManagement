/** The inline Risk Fit question on the Overview: shown only while it is really
 * unanswered, and it confirms the save to the person who made it. */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";

const prefs: { data: unknown; isError: boolean; isLoading: boolean } = {
  data: undefined,
  isError: false,
  isLoading: false,
};
const mutateAsync = vi.fn();
const saveFailed = { on: false };
vi.mock("@/lib/queries", () => ({
  useCopilotPreferences: () => prefs,
  useSaveCopilotPreferences: () => ({ mutateAsync, isPending: false, isError: saveFailed.on }),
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

  /** Answer, press Confirm, and return the function that lands the save. */
  function confirmRisk() {
    let land!: () => void;
    mutateAsync.mockReturnValue(new Promise<void>((resolve) => (land = resolve)));
    const button = screen.getByRole("button", { name: "Confirm preferences" });
    fireEvent.change(screen.getByLabelText("Risk tolerance"), { target: { value: "4" } });
    button.focus();
    fireEvent.click(button);
    return async (rerender: () => void) => {
      // The cached answer updates first, which removes the form …
      prefs.data = { confirmed: true, risk_tolerance: 4 };
      rerender();
      // … and only then does the save report back.
      await act(async () => land());
    };
  }

  it("confirms the save even though the form is gone by the time it lands", async () => {
    const view = render(<RiskFitPrompt />);
    const land = confirmRisk();
    expect(mutateAsync.mock.calls[0][0]).toMatchObject({ risk_tolerance: 4, concentration_limit: null });
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    await land(() => view.rerender(<RiskFitPrompt />));
    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("Risk Fit saved.");
    expect(status).toHaveFocus();
    expect(screen.queryByLabelText("Risk tolerance")).not.toBeInTheDocument();
    // No preference value reaches analytics.
    expect(track).toHaveBeenCalledWith("copilot_prefs_confirmed", {});
  });

  it("does not pull focus back from someone who has moved on", async () => {
    const ui = (
      <>
        <RiskFitPrompt />
        <input aria-label="elsewhere" />
      </>
    );
    const view = render(ui);
    const land = confirmRisk();
    screen.getByLabelText("elsewhere").focus();
    await land(() => view.rerender(ui));
    expect(screen.getByRole("status")).toBeInTheDocument();
    expect(screen.getByLabelText("elsewhere")).toHaveFocus();
  });

  it("goes away when the question was answered somewhere else", () => {
    const { rerender, container } = render(<RiskFitPrompt />);
    prefs.data = { confirmed: true, risk_tolerance: 2 };
    rerender(<RiskFitPrompt />);
    expect(container).toBeEmptyDOMElement();
  });

  it.each([
    ["#risk-fit", true],
    ["", false],
  ])("a link to '%s' puts the cursor on the question: %s", (hash, focused) => {
    window.location.hash = hash;
    render(<RiskFitPrompt />);
    expect(document.activeElement === screen.getByLabelText("Risk tolerance")).toBe(focused);
    window.location.hash = "";
  });

  it("keeps an answer in progress when a background refresh fails", () => {
    const { rerender } = render(<RiskFitPrompt />);
    fireEvent.change(screen.getByLabelText("Risk tolerance"), { target: { value: "4" } });
    prefs.isError = true;
    rerender(<RiskFitPrompt />);
    expect(screen.getByLabelText("Risk tolerance")).toHaveValue("4");
  });

  it("says the save failed, and never that it worked", async () => {
    saveFailed.on = true;
    mutateAsync.mockRejectedValue(new Error("down"));
    render(<RiskFitPrompt />);
    fireEvent.change(screen.getByLabelText("Risk tolerance"), { target: { value: "4" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Confirm preferences" }));
    });
    expect(screen.getByRole("alert")).toHaveTextContent("Could not save");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });
});
