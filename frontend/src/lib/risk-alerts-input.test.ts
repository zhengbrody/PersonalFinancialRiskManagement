import { describe, expect, it } from "vitest";
import type { RiskReport } from "@/lib/queries";
import type { ScoreResponse } from "@/lib/schemas";
import { alertsInputFromReport, alertsInputFromScore } from "./risk-alerts-input";

const concentration = {
  num_holdings: 2,
  top_holding_ticker: "AAA",
  top_holding_weight: 0.6,
  top5_weight: 1,
  hhi: 0.5,
  sectors: [],
};
const expected = {
  top_holding_ticker: "AAA",
  top_holding_weight: 0.6,
  top5_weight: 1,
  top_sector: null,
  top_sector_weight: null,
};

describe("risk alert inputs", () => {
  it("a score carries its concentration, leverage and option flags", () => {
    const input = alertsInputFromScore({
      metrics: { leverage: 1.4, beta_to_benchmark: 1.2 },
      concentration,
      options: { flags: [{ code: "short_gamma" }] },
    } as unknown as ScoreResponse);
    expect(input).toMatchObject({
      leverage: 1.4,
      beta_to_benchmark: 1.2,
      concentration: expected,
      option_flags: ["short_gamma"],
    });
  });

  it("missing blocks stay missing", () => {
    const input = alertsInputFromScore({ metrics: {} } as unknown as ScoreResponse);
    expect(input.concentration).toBeNull();
    expect(input.option_flags).toEqual([]);
  });

  it("a report carries its concentration and stress", () => {
    const input = alertsInputFromReport({
      concentration,
      stress_loss: -0.2,
      stress_market_shock: -0.1,
      stress_asset_losses: [],
      component_var_pct: [],
    } as unknown as RiskReport);
    expect(input).toMatchObject({ concentration: expected, stress_loss: -0.2 });
  });
});
