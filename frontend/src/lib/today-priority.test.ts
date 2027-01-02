import { describe, expect, it } from "vitest";
import {
  computePrimaryAction, computeSecondary, journeySteps, startAction, type TodayInputs,
} from "./today-priority";

const base: TodayInputs = {
  dataStale: false,
  limitNotice: false,
  dueReviewCount: 0,
  highRisk: false,
  scoreDropped: false,
  hasRiskFit: true,
  hasScore: true,
  hasDriverView: true,
  hasStressTest: true,
  hasPlan: true,
};

describe("computePrimaryAction — fixed priority order", () => {
  it("an account without holdings starts at the import page of the right book", () => {
    expect(startAction(null)).toMatchObject({ kind: "create_portfolio", href: "/portfolios/new" });
    expect(startAction("pf1")).toMatchObject({ kind: "add_holdings", href: "/portfolios/pf1/edit" });
  });
  it("stale data outranks a due review", () => {
    expect(computePrimaryAction({ ...base, dataStale: true, dueReviewCount: 3 })?.kind).toBe("fix_data");
  });
  it("a passed limit comes after bad data and before everything else", () => {
    const over = { ...base, limitNotice: "over", dueReviewCount: 3, highRisk: "x", scoreDropped: true } as const;
    expect(computePrimaryAction(over)?.kind).toBe("limit_notice");
    expect(computePrimaryAction({ ...over, dataStale: true })?.kind).toBe("fix_data");
    expect(computePrimaryAction({ ...base, limitNotice: "ok" })?.kind).toBe("review_changes");
  });
  it("every real problem outranks setup steps the user has not done", () => {
    const fresh = {
      ...base, hasScore: false, hasRiskFit: false, hasDriverView: false, hasStressTest: false, hasPlan: false,
    };
    expect(computePrimaryAction({ ...fresh, dataStale: true })?.kind).toBe("fix_data");
    expect(computePrimaryAction({ ...fresh, dueReviewCount: 1 })?.kind).toBe("review_plan");
    expect(computePrimaryAction({ ...fresh, highRisk: "AAA is 50.0% of your invested money." })?.kind).toBe("investigate_insight");
    expect(computePrimaryAction({ ...fresh, scoreDropped: true })?.kind).toBe("explain_change");
  });
  it("concludes nothing from an answer that has not loaded", () => {
    for (const unknown of [
      { dataStale: null }, { limitNotice: null }, { dueReviewCount: null }, { highRisk: null }, { scoreDropped: null },
      { hasScore: null }, { hasRiskFit: null }, { hasDriverView: null }, { hasStressTest: null }, { hasPlan: null },
    ]) {
      expect(computePrimaryAction({ ...base, ...unknown })).toBeNull();
    }
  });
  it("still shows a known high risk while another answer is missing", () => {
    expect(
      computePrimaryAction({ ...base, dueReviewCount: null, highRisk: "AAA is 50.0% of your invested money." })?.kind,
    ).toBe("investigate_insight");
  });
  it("a missing later step does not hold back an earlier one", () => {
    expect(computePrimaryAction({ ...base, hasScore: false, hasPlan: null })?.kind).toBe("review_score");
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
    expect(computePrimaryAction({ ...scored, hasRiskFit: true })?.kind).toBe("first_driver_view");
  });
  it("due review outranks a material insight", () => {
    expect(
      computePrimaryAction({ ...base, dueReviewCount: 2, highRisk: "AAA is 50.0% of your invested money." })?.kind,
    ).toBe("review_plan");
  });
  it("material insight outranks a score drop", () => {
    expect(
      computePrimaryAction({ ...base, highRisk: "AAA is 50.0% of your invested money.", scoreDropped: true })?.kind,
    ).toBe("investigate_insight");
  });
  it("score drop outranks the first-stress-test nudge", () => {
    expect(computePrimaryAction({ ...base, scoreDropped: true, hasStressTest: false })?.kind).toBe(
      "explain_change",
    );
  });
  it("no stress test → first stress test", () => {
    expect(computePrimaryAction({ ...base, hasStressTest: false })?.kind).toBe("first_stress_test");
  });
  it("no plan → first plan", () => {
    expect(computePrimaryAction({ ...base, hasPlan: false })?.kind).toBe("first_plan");
  });
  it("all done → review changes", () => {
    expect(computePrimaryAction(base)?.kind).toBe("review_changes");
  });
});

describe("computeSecondary", () => {
  it("lists the other known problems, at most two, never the primary again", () => {
    const i = { ...base, dataStale: true, dueReviewCount: 1, highRisk: "AAA is 50.0% of your invested money.", scoreDropped: true };
    expect(computeSecondary(i, "fix_data").map((a) => a.kind)).toEqual(["review_plan", "investigate_insight"]);
  });
  it("has no filler when nothing else is wrong", () => {
    expect(computeSecondary(base, "review_changes")).toEqual([]);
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
