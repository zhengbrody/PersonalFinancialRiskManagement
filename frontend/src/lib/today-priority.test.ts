import { describe, expect, it } from "vitest";
import { computePrimaryAction, computeSecondary, journeySteps, type TodayInputs } from "./today-priority";

const base: TodayInputs = {
  hasPortfolio: true,
  hasHoldings: true,
  dataStale: false,
  dueReviewCount: 0,
  hasMaterialInsight: false,
  scoreDropped: false,
  hasRiskFit: true,
  hasScore: true,
  hasDriverView: true,
  hasStressTest: true,
  hasPlan: true,
  activePortfolioId: "pf1",
};

describe("computePrimaryAction — fixed priority order", () => {
  it("no portfolio → create", () => {
    expect(computePrimaryAction({ ...base, hasPortfolio: false }).kind).toBe("create_portfolio");
  });
  it("no holdings → add holdings (deep-links to the active book edit)", () => {
    const a = computePrimaryAction({ ...base, hasHoldings: false });
    expect(a.kind).toBe("add_holdings");
    expect(a.href).toBe("/portfolios/pf1/edit");
  });
  it("stale data outranks a due review", () => {
    expect(computePrimaryAction({ ...base, dataStale: true, dueReviewCount: 3 }).kind).toBe("fix_data");
  });
  it("score, then Risk Fit, then drivers: the score does not wait for Risk Fit", () => {
    const fresh = { ...base, hasScore: false, hasRiskFit: false, hasDriverView: false };
    expect(computePrimaryAction(fresh)).toMatchObject({
      kind: "review_score",
      href: "/analyze?view=overview",
    });
    const scored = { ...fresh, hasScore: true };
    expect(computePrimaryAction(scored)).toMatchObject({
      kind: "confirm_risk_fit",
      href: "/analyze?view=overview#risk-fit", // asked inline, next to the score
    });
    expect(computePrimaryAction({ ...scored, hasRiskFit: true }).kind).toBe("first_driver_view");
  });
  it("due review outranks a material insight", () => {
    expect(
      computePrimaryAction({ ...base, dueReviewCount: 2, hasMaterialInsight: true }).kind,
    ).toBe("review_plan");
  });
  it("material insight outranks a score drop", () => {
    expect(
      computePrimaryAction({ ...base, hasMaterialInsight: true, scoreDropped: true }).kind,
    ).toBe("investigate_insight");
  });
  it("score drop outranks the first-stress-test nudge", () => {
    expect(computePrimaryAction({ ...base, scoreDropped: true, hasStressTest: false }).kind).toBe(
      "explain_change",
    );
  });
  it("no stress test → first stress test", () => {
    expect(computePrimaryAction({ ...base, hasStressTest: false }).kind).toBe("first_stress_test");
  });
  it("no plan → first plan", () => {
    expect(computePrimaryAction({ ...base, hasPlan: false }).kind).toBe("first_plan");
  });
  it("all done → review changes", () => {
    expect(computePrimaryAction(base).kind).toBe("review_changes");
  });
});

describe("computeSecondary", () => {
  it("never duplicates the primary and caps at 2", () => {
    const s = computeSecondary(base, "review_changes");
    expect(s.length).toBeLessThanOrEqual(2);
    expect(s.every((a) => a.kind !== "review_changes")).toBe(true);
  });
  it("is empty when there's no portfolio (the primary is create)", () => {
    expect(computeSecondary({ ...base, hasPortfolio: false }, "create_portfolio")).toEqual([]);
  });
});

describe("journeySteps", () => {
  it("marks the next incomplete step and reports allDone", () => {
    const r = journeySteps({ hasPortfolio: true, hasRiskFit: true, hasScore: true, hasDriverView: false, hasStressTest: false, hasPlan: false, hasPlanReviewed: false });
    expect(r.steps[3].done).toBe(false);
    expect(r.nextIndex).toBe(3);
    expect(r.allDone).toBe(false);
  });
  it("lists the score before Risk Fit, so a new user's next step is the score", () => {
    const r = journeySteps({ hasPortfolio: true, hasRiskFit: false, hasScore: false, hasDriverView: false, hasStressTest: false, hasPlan: false, hasPlanReviewed: false });
    expect(r.steps.map((s) => s.key)).toEqual(["portfolio", "score", "risk-fit", "drivers", "stress", "plan", "review"]);
    expect(r.steps[r.nextIndex].key).toBe("score");
    expect(r.steps[2].href).toBe("/analyze?view=overview#risk-fit");
  });
  it("has seven steps ending with 'Review a saved plan'", () => {
    const r = journeySteps({ hasPortfolio: true, hasRiskFit: true, hasScore: true, hasDriverView: true, hasStressTest: true, hasPlan: true, hasPlanReviewed: false });
    expect(r.steps).toHaveLength(7);
    expect(r.steps[6]).toMatchObject({ key: "review", done: false, href: "/analyze?view=plan" });
    expect(r.nextIndex).toBe(6);
    expect(r.allDone).toBe(false);
  });
  it("allDone when every step is complete", () => {
    const r = journeySteps({ hasPortfolio: true, hasRiskFit: true, hasScore: true, hasDriverView: true, hasStressTest: true, hasPlan: true, hasPlanReviewed: true });
    expect(r.allDone).toBe(true);
    expect(r.nextIndex).toBe(-1);
  });
});
