/**
 * Made-up accounts for the account endpoints, with the same signs, rounding and
 * labels as the real service. Specs check the results against figures worked
 * out by hand, not against this file.
 *
 * Book 1: AAA $10,000, BBB $6,000, CCC $4,000, cash $5,000, no loan.
 */

type Book = { values: Record<string, number>; cash: number; loan: number };

export const BOOK_1: Book = { values: { AAA: 10_000, BBB: 6_000, CCC: 4_000 }, cash: 5_000, loan: 0 };
const PRICE_DATE = "2026-12-17";
const cents = (n: number) => Math.round(n * 100) / 100 + 0;
const total = (xs: number[]) => xs.reduce((a, b) => a + b, 0);

/** Previous-close value of each Book 1 holding: +$120, -$30 and +$10 since. */
const PREVIOUS: Record<string, number> = { AAA: 9_880, BBB: 6_030, CCC: 3_990 };

export function overviewOf(portfolioId: string, shockPct: number, book: Book = BOOK_1) {
  const stocks = Object.entries(book.values);
  const invested = total(Object.values(book.values));
  const gross = invested + book.cash;
  const equity = gross - book.loan;
  const change = total(stocks.map(([t, v]) => v - PREVIOUS[t]));
  const pnl = cents(invested * shockPct);
  return {
    portfolio_id: portfolioId,
    currency: "USD",
    generated_at: "2026-12-18T15:00:00Z",
    valuation: {
      status: "complete", net_equity: equity, gross_assets: gross, known_value: gross,
      cash: book.cash, margin_loan: book.loan, option_value: null, as_of: PRICE_DATE,
      price_basis: "close", quote_time: null, holdings_count: stocks.length,
      valued_count: stocks.length, gaps: [],
    },
    price_change: {
      amount_usd: change, pct: change / total(Object.values(PREVIOUS)),
      from_date: "2026-12-16", to_date: PRICE_DATE, covered_count: stocks.length,
      total_count: stocks.length, excluded: [], unavailable_reason: null,
    },
    positions: stocks.map(([ticker, value]) => ({
      ticker, kind: "equity", quantity: value / 100, price: 100, price_as_of: PRICE_DATE,
      source: "massive", market_value: value, weight: value / gross,
      price_change_usd: value - PREVIOUS[ticker],
      price_change_pct: (value - PREVIOUS[ticker]) / PREVIOUS[ticker],
      scenario_pnl_usd: cents(value * shockPct), gap: null,
    })),
    scenario: {
      shock_pct: shockPct, covers_whole_account: true, pnl_usd: pnl,
      pct_of_net_equity: pnl / equity, net_equity_after: equity + pnl,
      contributions: stocks
        .map(([ticker, value]) => ({ ticker, pnl_usd: cents(value * shockPct) }))
        .sort((a, b) => a.pnl_usd - b.pnl_usd),
      other_usd: 0, cash_usd: 0, debt_usd: 0, excluded: [],
    },
    notes: [],
  };
}

/** Book 3: Book 1 plus an option and a stock nobody could price. */
export function partialOverview(portfolioId: string, shockPct: number) {
  const known = overviewOf(portfolioId, shockPct);
  const unpriced = (ticker: string, kind: string, gap: string) => ({
    ticker, kind, quantity: 1, price: null, price_as_of: null, source: null, market_value: null,
    weight: null, price_change_usd: null, price_change_pct: null, scenario_pnl_usd: null, gap,
  });
  return {
    ...known,
    valuation: {
      ...known.valuation, status: "partial", net_equity: null, gross_assets: null,
      holdings_count: 5, valued_count: 3,
      gaps: [
        {
          ticker: "AAA270115P00090000", reason: "option_unpriced", last_price_date: null,
          fix: "No market price was found for this contract. Check its strike and expiry, or try again later.",
        },
        {
          ticker: "DDD", reason: "no_price", last_price_date: null,
          fix: "No price was found. Check the ticker, or try again later.",
        },
      ],
    },
    price_change: {
      ...known.price_change, amount_usd: null, pct: null, covered_count: 3, total_count: 5,
      excluded: ["AAA270115P00090000", "DDD"], unavailable_reason: "incomplete",
    },
    positions: [
      ...known.positions.map((p) => ({ ...p, weight: null })),
      unpriced("AAA270115P00090000", "option", "option_unpriced"),
      unpriced("DDD", "equity", "no_price"),
    ],
    scenario: {
      ...known.scenario, covers_whole_account: false, pct_of_net_equity: null,
      net_equity_after: null, excluded: ["AAA270115P00090000", "DDD"],
    },
  };
}

/** Recorded visits: a two-week gap in October, a $2,000 deposit on Nov 12. At
 *  noon UTC, which is the same date for a reader in Los Angeles and in Tokyo. */
const RECORDED: [string, number, number][] = [
  ["2026-09-14", 21_480, 0], ["2026-09-17", 21_610, 0], ["2026-09-21", 21_350, 0],
  ["2026-09-25", 21_820, 0], ["2026-09-29", 22_040, 0], ["2026-10-02", 21_930, 0],
  ["2026-10-06", 22_190, 0], ["2026-10-20", 22_460, 0], ["2026-10-23", 22_310, 0],
  ["2026-10-27", 22_080, 0], ["2026-10-30", 22_520, 0], ["2026-11-03", 22_690, 0],
  ["2026-11-06", 22_410, 0], ["2026-11-12", 24_530, 2_000], ["2026-11-16", 24_380, 0],
  ["2026-11-19", 24_160, 0], ["2026-11-24", 24_620, 0], ["2026-11-30", 24_870, 0],
  ["2026-12-03", 24_590, 0], ["2026-12-07", 24_710, 0], ["2026-12-10", 24_520, 0],
  ["2026-12-14", 24_780, 0], ["2026-12-16", 24_900, 0], ["2026-12-17", 25_000, 0],
];

export function historyOf(portfolioId: string) {
  return {
    portfolio_id: portfolioId,
    points: RECORDED.map(([date, net_equity, flow], i) => ({
      at: `${date}T12:00:00Z`, net_equity, net_flow_usd: i === 0 ? null : flow,
    })),
    omitted_incomplete: 0,
  };
}

type Plan = { changes: { ticker: string; amount_usd: number }[]; funding: "cash" | "margin" | "external" };

function sideOf(book: Book, shockPct: number, limit: number | null) {
  const ordered = Object.entries(book.values).sort(([a, x], [b, y]) => y - x || a.localeCompare(b));
  const invested = total(Object.values(book.values));
  const gross = invested + book.cash;
  const equity = gross - book.loan;
  const pnl = cents(invested * shockPct);
  return {
    net_equity: equity, gross_assets: gross, cash: book.cash, margin_loan: book.loan,
    leverage: gross / equity, largest_position: ordered[0]?.[0] ?? null,
    largest_position_weight: ordered[0] ? ordered[0][1] / invested : null,
    positions: ordered.map(([ticker, value]) => ({
      ticker, market_value: value, scenario_pnl_usd: cents(value * shockPct),
    })),
    scenario_pnl_usd: pnl, scenario_pct_of_net_equity: pnl / equity,
    net_equity_after_scenario: equity + pnl, opposite_pnl_usd: -pnl,
    limit_remaining_usd: limit === null ? null : limit - Math.max(0, -pnl), historical: null,
  };
}

function apply(book: Book, plan: Plan): Book {
  const values = { ...book.values };
  for (const c of plan.changes) values[c.ticker] = (values[c.ticker] ?? 0) + c.amount_usd;
  const spent = total(plan.changes.map((c) => c.amount_usd));
  return {
    values: Object.fromEntries(Object.entries(values).filter(([, v]) => v !== 0)),
    cash: plan.funding === "cash" ? book.cash - spent : book.cash,
    loan: plan.funding === "margin" ? book.loan + spent : book.loan,
  };
}

/** Answers POST /account/compare the way the service does, without the price
 *  history and without a receipt, so nothing can be saved from it. */
export function compareOf(
  body: {
    expected_portfolio_id: string; plans: Plan[]; shock_pct: number; loss_limit_usd: number | null;
  },
  book: Book = BOOK_1,
) {
  const { shock_pct: shock, loss_limit_usd: limit } = body;
  return {
    portfolio_id: body.expected_portfolio_id,
    snapshot: {
      captured_at: "2026-12-18T15:00:00Z", input_digest: "0".repeat(64),
      methodology_version: "account-compare-v1", price_as_of: PRICE_DATE,
      history_start: "2024-12-17", observations: 0, window_limited_by: [], stood_in_for: [],
      price_basis: "split_adjusted_price", sources: { AAA: "massive", BBB: "massive", CCC: "massive" },
      risk_preference: 3, plan_risk_preference: 3, borrowing_rate_known: false,
    },
    shock_pct: shock,
    loss_limit_usd: limit,
    baseline: sideOf(book, shock, limit),
    plans: body.plans.map((plan, i) => {
      const external = plan.funding === "external" && plan.changes.length > 0;
      return {
        result_id: `00000000-0000-4000-8000-00000000000${i + 1}`,
        plan,
        kind: plan.changes.length === 0 ? "no_change" : external ? "hypothetical_mix" : "same_account",
        comparable: !external,
        not_comparable_reason: external
          ? "Money enters or leaves the account, so the two sides hold different amounts."
          : null,
        side: sideOf(apply(book, plan), shock, limit),
        receipt: null,
      };
    }),
    limitations: [],
    save_available: false,
  };
}
