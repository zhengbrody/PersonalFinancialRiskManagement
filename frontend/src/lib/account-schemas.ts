/**
 * Runtime guards for the account overview and the keep-or-change comparison.
 * Mirrors backend/app/schemas/account_overview.py and account_compare.py.
 *
 * Money is signed USD (a loss is negative), percentages are fractions, and
 * null always means unknown: never render it as zero.
 */

import { z } from "@/lib/zod";

const num = z.number();
const maybe = z.number().nullish();

export const gapReasonSchema = z.enum([
  "no_price",
  "stale_price",
  "option_unpriced",
  "invalid_quantity",
  "unsupported_asset",
]);

export const valuationGapSchema = z.looseObject({
  ticker: z.string(),
  reason: gapReasonSchema,
  last_price_date: z.string().nullish(),
  fix: z.string(),
});

/** When the prices are from, apart from whether every holding has one. */
export const priceTimingSchema = z.looseObject({
  alignment: z.enum(["one_session", "mixed", "none"]),
  session: z.string().nullish(),
  oldest_session: z.string().nullish(),
  newest_session: z.string().nullish(),
  sessions_behind: maybe,
  freshness: z.enum(["current", "behind", "unknown"]),
  priced_count: num,
  same_session_count: num,
  /** Of the priced holdings' value; cash and the loan are not in it. */
  same_session_share: maybe,
  off_session: z.array(
    z.looseObject({ ticker: z.string(), session: z.string(), market_value: num }),
  ),
  untimed: z.array(z.string()),
});

export const accountValuationSchema = z.looseObject({
  status: z.enum(["complete", "partial", "unavailable"]),
  net_equity: maybe,
  gross_assets: maybe,
  known_value: num,
  cash: num,
  margin_loan: num,
  option_value: maybe,
  as_of: z.string().nullish(),
  price_basis: z.enum(["close", "intraday"]),
  // Optional: a server from before these fields sends none of them.
  valued_at: z.enum(["latest", "close"]).optional(),
  timing: priceTimingSchema.optional(),
  common_close: z
    .looseObject({ session: z.string().nullish(), missing: z.array(z.string()) })
    .optional(),
  quote_time: z.string().nullish(),
  holdings_count: num,
  valued_count: num,
  gaps: z.array(valuationGapSchema),
});

export const holdingsPriceChangeSchema = z.looseObject({
  amount_usd: maybe,
  pct: maybe,
  from_date: z.string().nullish(),
  to_date: z.string().nullish(),
  covered_count: num,
  total_count: num,
  excluded: z.array(z.string()),
  unavailable_reason: z.enum(["no_prior_close", "dates_differ", "incomplete"]).nullish(),
});

export const overviewPositionSchema = z.looseObject({
  ticker: z.string(),
  kind: z.enum(["equity", "option"]),
  // A coin is listed with kind "equity" and asset_class "crypto". A server from
  // before coins sends neither field, so both default to "a security, named by
  // its ticker".
  asset_class: z.enum(["security", "crypto"]).default("security"),
  display_name: z.string().nullish(),
  display_symbol: z.string().nullish(),
  quantity: maybe,
  price: maybe,
  price_as_of: z.string().nullish(),
  source: z.string().nullish(),
  market_value: maybe,
  weight: maybe,
  price_change_usd: maybe,
  price_change_pct: maybe,
  scenario_pnl_usd: maybe,
  gap: gapReasonSchema.nullish(),
});

export const parallelShockSchema = z.looseObject({
  shock_pct: num,
  covers_whole_account: z.boolean(),
  coverage: z.enum(["whole", "partial", "mixed_prices", "stale_prices"]).optional(),
  pnl_usd: num,
  pct_of_net_equity: maybe,
  net_equity_after: maybe,
  contributions: z.array(z.looseObject({ ticker: z.string(), pnl_usd: num })),
  other_usd: num,
  cash_usd: num,
  debt_usd: num,
  excluded: z.array(z.string()),
});

export const accountOverviewSchema = z.looseObject({
  portfolio_id: z.string(),
  currency: z.literal("USD"),
  generated_at: z.string(),
  valuation: accountValuationSchema,
  price_change: holdingsPriceChangeSchema,
  positions: z.array(overviewPositionSchema),
  snapshot_id: z.string().optional(),
  scenario: parallelShockSchema.nullish(),
  scenarios: z.array(parallelShockSchema).optional(),
  notes: z.array(z.string()),
});

export const accountValueHistorySchema = z.looseObject({
  portfolio_id: z.string(),
  points: z.array(
    z.looseObject({ at: z.string(), net_equity: num, net_flow_usd: maybe }),
  ),
  omitted_incomplete: num,
});

export const fundingSchema = z.enum(["cash", "margin", "external"]);

export const userPlanSchema = z.looseObject({
  changes: z.array(z.looseObject({ ticker: z.string(), amount_usd: num })),
  funding: fundingSchema,
});

export const compareSideSchema = z.looseObject({
  net_equity: num,
  gross_assets: num,
  cash: num,
  margin_loan: num,
  leverage: num,
  largest_position: z.string().nullish(),
  largest_position_weight: maybe,
  positions: z.array(
    z.looseObject({ ticker: z.string(), market_value: num, scenario_pnl_usd: num }),
  ),
  scenario_pnl_usd: num,
  scenario_pct_of_net_equity: num,
  net_equity_after_scenario: num,
  opposite_pnl_usd: num,
  limit_remaining_usd: maybe,
  historical: z
    .looseObject({
      annual_volatility: num,
      var_95_1d_pct: num,
      var_95_1d_usd: num,
      cvar_95_1d_pct: num,
      cvar_95_1d_usd: num,
      health_score: num,
    })
    .nullish(),
});

export const comparisonReceiptSchema = z.looseObject({
  record: z.string(),
  signature: z.string(),
  save_available: z.boolean(),
});

export const planResultSchema = z.looseObject({
  result_id: z.string(),
  plan: userPlanSchema,
  kind: z.enum(["no_change", "same_account", "hypothetical_mix", "preference_only"]),
  comparable: z.boolean(),
  not_comparable_reason: z.string().nullish(),
  side: compareSideSchema,
  receipt: comparisonReceiptSchema.nullish(),
});

export const compareSnapshotSchema = z.looseObject({
  captured_at: z.string(),
  input_digest: z.string(),
  methodology_version: z.string(),
  price_as_of: z.string(),
  history_start: z.string(),
  observations: num,
  window_limited_by: z.array(z.string()),
  stood_in_for: z.array(z.string()).optional().default([]),
  price_basis: z.enum(["split_adjusted_price", "adjusted_close", "mixed"]),
  sources: z.record(z.string(), z.string()),
  risk_preference: num,
  plan_risk_preference: num,
  borrowing_rate_known: z.boolean(),
});

export const accountComparisonSchema = z.looseObject({
  portfolio_id: z.string(),
  snapshot: compareSnapshotSchema,
  shock_pct: num,
  loss_limit_usd: maybe,
  baseline: compareSideSchema,
  plans: z.array(planResultSchema),
  limitations: z.array(z.string()),
  save_available: z.boolean(),
});

export const savedAccountPlanSchema = z.looseObject({
  plan_id: z.string(),
  portfolio_id: z.string(),
  title: z.string(),
  confirmed_at: z.string(),
  review_at: z.string().nullish(),
  watch_metric: z.string(),
  snapshot: compareSnapshotSchema,
  shock_pct: num,
  loss_limit_usd: maybe,
  baseline: compareSideSchema,
  plan: planResultSchema,
});

export const accountPlanReviewSchema = z.looseObject({
  saved: savedAccountPlanSchema,
  reviewed_at: z.string(),
  status: z.enum(["comparable", "version_changed", "account_incomplete"]),
  status_detail: z.string().nullish(),
  now: compareSideSchema.nullish(),
  now_price_as_of: z.string().nullish(),
  net_equity_change: z
    .looseObject({
      price_effect_usd: maybe,
      holdings_effect_usd: maybe,
      cash_and_loan_effect_usd: maybe,
      unexplained_usd: maybe,
    })
    .nullish(),
  execution_evidence: z.enum(["none", "ledger_matches_direction"]),
  stale_assumptions: z.array(z.string()),
  material_change: z.boolean().nullish(),
});

export type GapReason = z.infer<typeof gapReasonSchema>;
export type AccountOverview = z.infer<typeof accountOverviewSchema>;
export type AccountValueHistory = z.infer<typeof accountValueHistorySchema>;
export type ParallelShock = z.infer<typeof parallelShockSchema>;
export type Funding = z.infer<typeof fundingSchema>;
export type UserPlan = z.infer<typeof userPlanSchema>;
export type CompareSide = z.infer<typeof compareSideSchema>;
export type PlanResult = z.infer<typeof planResultSchema>;
export type AccountComparison = z.infer<typeof accountComparisonSchema>;
export type SavedAccountPlan = z.infer<typeof savedAccountPlanSchema>;
export type AccountPlanReview = z.infer<typeof accountPlanReviewSchema>;
