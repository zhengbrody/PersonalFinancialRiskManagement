import { describe, expect, it } from "vitest";
import { explainInputFromReport, explainInputFromScore } from "./risk-explain-input";
import type { RiskReport } from "@/lib/queries";
import type { ScoreResponse } from "@/lib/schemas";

const CONFIDENCE = {
  label: "medium" as const,
  confidence: 0.6,
  overall_coverage: 0.8,
  critical_coverage: 0.75,
  as_of: "2026-12-14",
  fetched_at: "2026-12-15T10:00:00Z",
  directional_allowed: true,
  missing: [{ field: "price (BBB)", source: "massive", coverage: 0, critical: true }],
};

const SCORE = {
  overall_score: 700,
  dimensions: {},
  metrics: { max_drawdown: 0.45, var_95_daily: 0.03, cvar_95_daily: 0.05 },
  data_confidence: CONFIDENCE,
} as unknown as ScoreResponse;

function report(over: Record<string, unknown> = {}): RiskReport {
  return {
    max_drawdown: -0.45,
    // 21-day figures: never a daily number.
    var_95: -0.18,
    cvar_95: -0.25,
    stress_loss: -0.2,
    stress_market_shock: -0.2,
    component_var_pct: [],
    factor_betas: [],
    liquidity: [],
    losses: {
      var_1d_95: { label: "1-day VaR", horizon: "1d", pct: 0.03 },
      cvar_1d_95: { label: "1-day CVaR", horizon: "1d", pct: 0.05 },
      var_21d_95: { label: "21-day VaR", horizon: "21d", pct: 0.18 },
    },
    data_confidence: CONFIDENCE,
    ...over,
  } as unknown as RiskReport;
}

describe("what the two pages tell the explainer", () => {
  it.each([
    ["score", explainInputFromScore(SCORE)],
    ["report", explainInputFromReport(report())],
  ])("%s sends the price date, coverage and gaps it was given", (_name, input) => {
    expect(input.data_confidence).toMatchObject({
      label: "medium",
      as_of: "2026-12-14",
      critical_coverage: 0.75,
      missing: [{ field: "price (BBB)" }],
    });
    // The fetch time changes on every load; it would make equal numbers look new.
    expect(JSON.stringify(input)).not.toContain("fetched_at");
  });

  it("sends unknown confidence as null, not as a good value", () => {
    expect(
      explainInputFromScore({ ...SCORE, data_confidence: undefined }).data_confidence,
    ).toBeNull();
    expect(explainInputFromReport(report({ data_confidence: undefined })).data_confidence).toBeNull();
  });

  it("sends the same daily losses in the sign each source uses", () => {
    expect(explainInputFromScore(SCORE).metrics).toMatchObject({
      var_95_daily: 0.03,
      cvar_95_daily: 0.05,
      var_horizon_days: 1,
    });
    expect(explainInputFromReport(report()).metrics).toMatchObject({
      var_95_daily: -0.03,
      cvar_95_daily: -0.05,
      var_horizon_days: 1,
    });
  });

  it("sends what the alerts beside it are built from, and the score with the report", () => {
    const concentration = { top_holding_ticker: "AAA", top_holding_weight: 0.5 };
    const score = {
      ...SCORE,
      metrics: { ...SCORE.metrics, leverage: 2.4 },
      concentration,
    } as unknown as ScoreResponse;
    expect(explainInputFromScore(score)).toMatchObject({
      overall_score: 700,
      metrics: { leverage: 2.4 },
      concentration,
    });
    expect(explainInputFromReport(report({ concentration }), 700.4)).toMatchObject({
      overall_score: 700,
      concentration,
    });
    expect(explainInputFromReport(report()).overall_score).toBeUndefined();
  });

  it("says when part of the account was not measured", () => {
    const approximations = { holdings: [], low_readings_withheld: true };
    expect(explainInputFromReport(report({ approximations })).low_readings_withheld).toBe(true);
    expect(explainInputFromReport(report()).low_readings_withheld).toBe(false);
  });

  it("never fills a daily field from a 21-day figure", () => {
    const without = explainInputFromReport(report({ losses: null })).metrics!;
    expect([without.var_95_daily, without.cvar_95_daily]).toEqual([null, null]);
    const wrong = explainInputFromReport(
      report({ losses: { var_1d_95: { horizon: "21d", pct: 0.18 }, cvar_1d_95: { pct: 0.25 } } }),
    ).metrics!;
    expect([wrong.var_95_daily, wrong.cvar_95_daily]).toEqual([null, null]);
  });
});
