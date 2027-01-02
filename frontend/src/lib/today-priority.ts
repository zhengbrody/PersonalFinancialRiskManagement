/**
 * Today's deterministic priority engine. Given the user's state, it picks the
 * ONE next action plus other urgent items: pure logic, NEVER an LLM. Problems
 * (data gaps, a passed limit, due reviews, high risk, a
 * score drop) come before setup steps.
 *
 * `null` means "not loaded". A known problem is shown even while other answers
 * are missing, but nothing is ever concluded FROM a missing answer.
 */

type Known = boolean | null;

export type TodayInputs = {
  /** Score data quality is low / stale, so its figures can't be trusted yet. */
  dataStale: Known;
  /** State of the newest unread check of the watched limit, or false when none. */
  limitNotice: "ok" | "at_limit" | "over" | "unknown" | false | null;
  /** Risk plans past their review_at (not resolved/archived). */
  dueReviewCount: number | null;
  /** What the first high-severity alert says, or false when there is none. */
  highRisk: string | false | null;
  /** Health score dropped meaningfully since the last snapshot. */
  scoreDropped: Known;
  /** An explicitly confirmed Risk Fit profile exists. */
  hasRiskFit: Known;
  /** The user has reviewed a score. */
  hasScore: Known;
  hasDriverView: Known;
  hasStressTest: Known;
  hasPlan: Known;
};

export type TodayActionKind =
  | "create_portfolio"
  | "add_holdings"
  | "fix_data"
  | "limit_notice"
  | "confirm_risk_fit"
  | "review_score"
  | "first_driver_view"
  | "review_plan"
  | "investigate_insight"
  | "explain_change"
  | "first_stress_test"
  | "first_plan"
  | "review_changes";

export type TodayAction = {
  kind: TodayActionKind;
  title: string;
  description: string;
  href: string;
};

const LIMIT_NOTICE = {
  over: ["Over your watched limit", "The last check after a market close passed the limit you set."],
  at_limit: ["At your watched limit", "The last check after a market close came to exactly your limit."],
  unknown: ["Your watched limit could not be checked", "Something is missing. See what, and how to fix it."],
} as const;

/** Known problems, most important first. */
function urgentActions(i: TodayInputs): TodayAction[] {
  const due = i.dueReviewCount ?? 0;
  const out: TodayAction[] = [];
  if (i.dataStale) {
    out.push({
      kind: "fix_data",
      title: "Your data needs attention",
      description: "Prices are missing or their history is too short.",
      href: "/analyze?view=overview",
    });
  }
  if (i.limitNotice && i.limitNotice !== "ok") {
    const [title, description] = LIMIT_NOTICE[i.limitNotice];
    out.push({ kind: "limit_notice", title, description, href: "#watched-limit" });
  }
  if (due > 0) {
    out.push({
      kind: "review_plan",
      title: `Review ${due} saved plan${due === 1 ? "" : "s"}`,
      description: "The review date you set has arrived.",
      href: "/analyze?view=plan",
    });
  }
  if (i.highRisk) {
    out.push({
      kind: "investigate_insight",
      title: "A high risk to look at",
      description: i.highRisk,
      href: "/analyze?view=drivers",
    });
  }
  if (i.scoreDropped) {
    out.push({
      kind: "explain_change",
      title: "Your Health Score dropped",
      description: "See if it was the market or your own changes.",
      href: "/analyze?view=history",
    });
  }
  return out;
}

/** Where an account without holdings starts: the broker import and manual entry
 *  are both on the linked page. */
export function startAction(portfolioId: string | null): TodayAction {
  return portfolioId === null
    ? {
        kind: "create_portfolio",
        title: "Add your first portfolio",
        description:
          "Bring in a file from your broker or type your holdings in. Nothing is saved until you confirm it.",
        href: "/portfolios/new",
      }
    : {
        kind: "add_holdings",
        title: "Add holdings to your portfolio",
        description:
          "This portfolio has no positions yet. Bring in a file from your broker or type them in.",
        href: `/portfolios/${portfolioId}/edit`,
      };
}

/** The next action, or null when the answer it depends on has not loaded. */
export function computePrimaryAction(i: TodayInputs): TodayAction | null {
  const urgent = urgentActions(i);
  if (urgent.length > 0) return urgent[0];
  if (
    i.dataStale === null ||
    i.limitNotice === null ||
    i.dueReviewCount === null ||
    i.highRisk === null ||
    i.scoreDropped === null
  ) {
    return null;
  }
  // The score comes first: it is usable straight away, measured against a
  // labelled neutral baseline until Risk Fit is confirmed.
  const setup: [Known, TodayAction][] = [
    [
      i.hasScore,
      {
        kind: "review_score",
        title: "See your Health Score",
        description: "One number for your risk, and what to look at first.",
        href: "/analyze?view=overview",
      },
    ],
    [
      i.hasRiskFit,
      {
        kind: "confirm_risk_fit",
        title: "Set Risk Fit",
        description: "Your score assumes a balanced risk level for now.",
        // The Overview asks for it inline, next to the score.
        href: "/analyze?view=overview#risk-fit",
      },
    ],
    [
      i.hasDriverView,
      {
        kind: "first_driver_view",
        title: "See what drives your risk",
        description: "Which holdings move your account the most.",
        href: "/analyze?view=drivers",
      },
    ],
    [
      i.hasStressTest,
      {
        kind: "first_stress_test",
        title: "Run your first stress test",
        description: "Try a change of your own and see what a fall in prices would cost.",
        href: "/analyze?view=stress#test-a-change",
      },
    ],
    [
      i.hasPlan,
      {
        kind: "first_plan",
        title: "Save your first risk plan",
        description: "Try a change and save it to look at again later.",
        href: "/analyze?view=stress",
      },
    ],
  ];
  for (const [done, action] of setup) {
    if (done === null) return null;
    if (!done) return action;
  }
  return {
    kind: "review_changes",
    title: "Review what changed",
    description: "See your latest trends and what moved since last time.",
    href: "/analyze?view=history",
  };
}

/** The other known problems, at most two, never the primary again. */
export function computeSecondary(i: TodayInputs, primary: TodayActionKind | null): TodayAction[] {
  return urgentActions(i)
    .filter((a) => a.kind !== primary)
    .slice(0, 2);
}

/** The onboarding journey checklist — ordered steps + which is next. Hidden
 * once every step is done. */
export type JourneyStep = { key: string; label: string; done: boolean; href: string };

export function journeySteps(i: {
  hasPortfolio: boolean;
  hasRiskFit: boolean;
  hasScore: boolean;
  hasDriverView: boolean;
  hasStressTest: boolean;
  hasPlan: boolean;
  hasPlanReviewed: boolean;
}): { steps: JourneyStep[]; nextIndex: number; allDone: boolean } {
  const steps: JourneyStep[] = [
    { key: "portfolio", label: "Add your portfolio", done: i.hasPortfolio, href: "/portfolios/new" },
    { key: "score", label: "See your health score", done: i.hasScore, href: "/analyze?view=overview" },
    { key: "risk-fit", label: "Set your Risk Fit", done: i.hasRiskFit, href: "/analyze?view=overview#risk-fit" },
    { key: "drivers", label: "See your risk drivers", done: i.hasDriverView, href: "/analyze?view=drivers" },
    { key: "stress", label: "Run a stress test", done: i.hasStressTest, href: "/analyze?view=stress" },
    // A FIRST plan is saved from a what-if in the Stress stage (the Plan stage
    // only lists existing plans) — send the user where they can actually create one.
    { key: "plan", label: "Save a risk plan", done: i.hasPlan, href: "/analyze?view=stress" },
    // The loop closes when a saved plan is REVIEWED against current metrics.
    { key: "review", label: "Review a saved plan", done: i.hasPlanReviewed, href: "/analyze?view=plan" },
  ];
  const nextIndex = steps.findIndex((s) => !s.done);
  return { steps, nextIndex, allDone: nextIndex === -1 };
}
