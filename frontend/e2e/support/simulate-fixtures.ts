/**
 * A stand-in for the account endpoints, for made-up accounts AAA / BBB / CCC.
 * It follows the contract's rules (every stock moves by the same percentage,
 * money is neither created nor lost) so a test can type any amount. Tests check
 * the screen against figures worked out by hand, never against this file.
 */

export type Book = {
  id: string;
  name: string;
  stocks: Record<string, number>;
  cash: number;
  loan: number;
  gaps?: { ticker: string; reason: string; last_price_date: string | null; fix: string }[];
};

const STOCKS = { AAA: 10000, BBB: 6000, CCC: 4000 };
export const BOOK: Book = { id: "11111111-1111-4111-8111-111111111111", name: "My Portfolio", stocks: STOCKS, cash: 5000, loan: 0 };
export const LOAN_BOOK: Book = { ...BOOK, id: "22222222-2222-4222-8222-222222222222", name: "With a loan", loan: 3000 };
export const GAP_BOOK: Book = {
  ...BOOK,
  id: "33333333-3333-4333-8333-333333333333",
  name: "With gaps",
  stocks: { AAA: 10000, BBB: 6000 },
  gaps: [
    { ticker: "AAA270115P00090000", reason: "option_unpriced", last_price_date: null, fix: "We have no price for this option. Add its current price in Holdings." },
    { ticker: "ZZZ", reason: "no_price", last_price_date: "2026-11-30", fix: "We found no price. Check the ticker in Holdings." },
  ],
};

export type Plan = { changes: { ticker: string; amount_usd: number }[]; funding: "cash" | "margin" | "external" };
export type CompareBody = {
  expected_portfolio_id: string;
  plans: Plan[];
  shock_pct: number;
  loss_limit_usd: number | null;
  risk_preference: number | null;
};

const cents = (v: number) => Math.round(v * 100) / 100;
const total = (stocks: Record<string, number>) => Object.values(stocks).reduce((a, b) => a + b, 0);

export function side(book: Pick<Book, "stocks" | "cash" | "loan">, shock: number, limit: number | null) {
  const stocks = total(book.stocks);
  const equity = cents(stocks + book.cash - book.loan);
  const pnl = cents(stocks * shock);
  const [largest, value] = Object.entries(book.stocks).sort((a, b) => b[1] - a[1])[0];
  return {
    net_equity: equity,
    gross_assets: cents(stocks + book.cash),
    cash: cents(book.cash),
    margin_loan: cents(book.loan),
    leverage: (stocks + book.cash) / equity,
    largest_position: largest,
    largest_position_weight: value / stocks,
    positions: Object.entries(book.stocks).map(([ticker, v]) => ({ ticker, market_value: v, scenario_pnl_usd: cents(v * shock) })),
    scenario_pnl_usd: pnl,
    scenario_pct_of_net_equity: pnl / equity,
    net_equity_after_scenario: cents(equity + pnl),
    opposite_pnl_usd: cents(-pnl),
    limit_remaining_usd: limit == null ? null : cents(limit - Math.max(0, -pnl)),
    historical: {
      annual_volatility: 0.18, var_95_1d_pct: 0.0168, var_95_1d_usd: 420,
      cvar_95_1d_pct: 0.0228, cvar_95_1d_usd: 570, health_score: 705,
    }, // prettier-ignore
  };
}

const SNAPSHOT = {
  captured_at: "2026-12-15T21:30:00Z",
  input_digest: "digest",
  methodology_version: "account-compare-v1",
  price_as_of: "2026-12-14",
  history_start: "2025-12-15",
  observations: 249,
  window_limited_by: [] as string[],
  stood_in_for: [] as string[],
  price_basis: "adjusted_close",
  sources: { AAA: "fixture", BBB: "fixture", CCC: "fixture" },
  risk_preference: 3,
  plan_risk_preference: 3,
  borrowing_rate_known: false,
};

export function apply(book: Book, plan: Plan): Book {
  const stocks = { ...book.stocks };
  for (const c of plan.changes) stocks[c.ticker] = cents((stocks[c.ticker] ?? 0) + c.amount_usd);
  const net = plan.changes.reduce((sum, c) => sum + c.amount_usd, 0);
  return {
    ...book,
    stocks,
    cash: plan.funding === "cash" ? book.cash - net : book.cash,
    loan: plan.funding === "margin" ? book.loan + net : book.loan,
  };
}

let runs = 0;

export function compare(book: Book, body: CompareBody, saveAvailable = true) {
  runs += 1;
  const at = (b: Book) => side(b, body.shock_pct, body.loss_limit_usd);
  return {
    portfolio_id: book.id,
    snapshot: { ...SNAPSHOT, plan_risk_preference: body.risk_preference ?? 3 },
    shock_pct: body.shock_pct,
    loss_limit_usd: body.loss_limit_usd,
    baseline: at(book),
    plans: body.plans.map((plan, i) => {
      const kind = plan.funding === "external" ? "hypothetical_mix" : plan.changes.length > 0 ? "same_account" : "preference_only";
      const comparable = kind === "same_account";
      const after = at(apply(book, plan));
      if (kind === "preference_only") after.historical.health_score = 640;
      return {
        result_id: `${String(runs).padStart(8, "0")}-0000-4000-8000-00000000000${i}`,
        plan,
        kind,
        comparable,
        not_comparable_reason: comparable ? null : "The two sides do not hold the same amount of money.",
        side: after,
        receipt: comparable ? { record: `record-${runs}-${i}`, signature: "s".repeat(64), save_available: saveAvailable } : null,
      };
    }),
    limitations: ["This is a calculation on paper. Nothing was bought, sold or moved."],
    save_available: saveAvailable,
  };
}

/** What the 422 for an account with gaps carries. */
export function incompleteError(book: Book) {
  return {
    code: "account_incomplete",
    message: "Part of this account can't be valued here.",
    details: { gaps: book.gaps, cash: book.cash, margin_loan: book.loan },
  };
}

/** At the last close every holding has, which is what the comparison uses. */
export function overview(book: Book, shock: number, close = "2026-12-14") {
  const gaps = book.gaps ?? [];
  const partial = gaps.length > 0;
  const move = (size: number) => {
    const { scenario_pnl_usd: pnl, scenario_pct_of_net_equity: pct, net_equity_after_scenario: after } = side(book, size, null);
    return {
      shock_pct: size,
      covers_whole_account: !partial,
      coverage: partial ? "partial" : "whole",
      pnl_usd: pnl,
      pct_of_net_equity: partial ? null : pct,
      net_equity_after: partial ? null : after,
      contributions: Object.entries(book.stocks).map(([ticker, v]) => ({ ticker, pnl_usd: cents(v * size) })),
      other_usd: 0,
      cash_usd: 0,
      debt_usd: 0,
      excluded: gaps.map((g) => g.ticker),
    };
  };
  const now = side(book, shock, null);
  const names = Object.entries(book.stocks);
  return {
    portfolio_id: book.id,
    currency: "USD",
    generated_at: "2026-12-15T21:30:00Z",
    valuation: {
      status: partial ? "partial" : "complete",
      net_equity: partial ? null : now.net_equity,
      gross_assets: partial ? null : now.gross_assets,
      known_value: now.gross_assets,
      cash: book.cash,
      margin_loan: book.loan,
      option_value: null,
      as_of: close,
      price_basis: "close",
      valued_at: "close",
      timing: {
        alignment: "one_session", session: close, oldest_session: close, newest_session: close,
        sessions_behind: 0, freshness: "current", priced_count: names.length, same_session_count: names.length,
        same_session_share: partial ? null : 1, off_session: [], untimed: [],
      }, // prettier-ignore
      common_close: partial ? { session: null, missing: ["ZZZ"] } : { session: close, missing: [] as string[] },
      quote_time: null,
      holdings_count: names.length + gaps.length,
      valued_count: names.length,
      gaps,
    },
    price_change: {
      amount_usd: null, pct: null, from_date: null, to_date: null, covered_count: 0,
      total_count: names.length + gaps.length, excluded: [], unavailable_reason: "no_prior_close",
    }, // prettier-ignore
    positions: names.map(([ticker, v]) => ({
      ticker, kind: "equity", quantity: v / 100, price: 100, price_as_of: close, source: "fixture",
      market_value: v, weight: partial ? null : v / now.gross_assets, price_change_usd: null, price_change_pct: null,
      scenario_pnl_usd: cents(v * shock), gap: null,
    })), // prettier-ignore
    scenario: move(shock),
    scenarios: [-0.05, -0.1, -0.15, -0.2, -0.3, -0.4, -0.5].map(move),
    notes: [],
  };
}

export function portfolioRow(book: Book, active = true) {
  const shares = (v: number) => ({ shares: v / 100, asset_type: "public_security" });
  return {
    id: book.id,
    user_id: "e2e",
    name: book.name,
    holdings: {
      ...Object.fromEntries(Object.entries(book.stocks).map(([t, v]) => [t, shares(v)])),
      ...(book.gaps
        ? {
            AAA270115P00090000: { shares: 1, asset_type: "option", option_type: "put", underlying: "AAA", strike: 90, expiry: "2027-01-15", option_side: "long" },
            ZZZ: { shares: 5, asset_type: "public_security" },
          }
        : {}),
    },
    is_default: active,
    margin_loan: book.loan,
    contributed_capital: 20000,
    cash_balance: book.cash,
    created_at: null,
    updated_at: "2026-12-10T00:00:00Z",
  };
}

type Comparison = ReturnType<typeof compare>;

export function savedPlan(result: Comparison, index = 0, reviewAt: string | null = null, title = "Sell $2,000 of AAA") {
  return {
    plan_id: result.plans[index].result_id,
    portfolio_id: result.portfolio_id,
    title,
    confirmed_at: "2026-12-15T21:35:00Z",
    review_at: reviewAt,
    watch_metric: "scenario_loss",
    snapshot: result.snapshot,
    shock_pct: result.shock_pct,
    loss_limit_usd: result.loss_limit_usd,
    baseline: result.baseline,
    plan: result.plans[index],
  };
}

/** The plan list row the server writes for a saved account plan. */
export function savedPlanRow(saved: ReturnType<typeof savedPlan>) {
  return {
    id: saved.plan_id,
    portfolio_id: saved.portfolio_id,
    title: saved.title,
    status: "draft",
    source: "copilot",
    hypothesis: null,
    baseline: {},
    proposed_changes: { kind: "account_compare", ticker: "AAA", ...saved.plan.plan },
    expected_impact: {},
    data_confidence: { calculation_id: saved.plan_id },
    review_at: saved.review_at,
    created_at: saved.confirmed_at,
    provenance: "evidence_not_checked",
  };
}

/** A later look: AAA rose $1,000 and the account is otherwise the same. */
export function review(saved: ReturnType<typeof savedPlan>, over: Record<string, unknown> = {}) {
  return {
    saved,
    reviewed_at: "2027-01-15T15:00:00Z",
    status: "comparable",
    status_detail: "The loss in your scenario was $2,000 and is now $2,100.",
    now: side({ stocks: { ...STOCKS, AAA: 11000 }, cash: 5000, loan: 0 }, saved.shock_pct, saved.loss_limit_usd),
    now_price_as_of: "2027-01-14",
    net_equity_change: { price_effect_usd: 1000, holdings_effect_usd: 0, cash_and_loan_effect_usd: 0, unexplained_usd: 0 },
    execution_evidence: "none",
    stale_assumptions: ["AAA is up 10.0% since the plan."],
    material_change: true,
    ...over,
  };
}
