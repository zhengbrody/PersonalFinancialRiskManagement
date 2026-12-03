/** Regime reads: missing data is stated, never left as an empty section. */

import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";

const state: { data: unknown; isLoading: boolean; isError: boolean } = {
  data: undefined,
  isLoading: false,
  isError: false,
};
vi.mock("@/lib/queries", () => ({ useRegimeDetail: () => state }));

import { QuantRegime, RegimeTransitions } from "./quant-regime";

const DETAIL = {
  current_regime: "Bull",
  history: [
    { date: "2026-01-01", regime: "Bull" },
    { date: "2026-01-02", regime: "Bull" },
    { date: "2026-01-03", regime: "Bear" },
    { date: "2026-01-04", regime: "Bull" },
  ],
};

describe("RegimeTransitions", () => {
  it("shows only the transition matrix, row-normalised from the history", () => {
    state.data = DETAIL;
    state.isError = false;
    render(<RegimeTransitions />);
    expect(screen.getByText("Regime transitions")).toBeInTheDocument();
    expect(screen.queryByText(/Current regime/i)).not.toBeInTheDocument();
    // From Bull: Bull→Bull once, Bull→Bear once → 50% / 50%.
    expect(screen.getAllByText("50%")).toHaveLength(2);
  });

  it.each([QuantRegime, RegimeTransitions])("states a failed load", (Component) => {
    state.data = undefined;
    state.isError = true;
    render(<Component />);
    expect(screen.getByText(/could not be loaded right now/)).toBeInTheDocument();
  });
});
