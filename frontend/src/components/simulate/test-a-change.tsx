"use client";

/**
 * Test a change: keep the account as it is, next to up to two changes the user
 * types. One server call per press of Run returns every side from one capture.
 * Used by Analyze and by the Research drawer; nothing here changes holdings.
 */

import { useEffect, useId, useMemo, useRef, useState } from "react";
import { holdingName, moveSubject } from "@/components/account/names";
import { shortfall } from "@/components/account/scenario-split";
import { CompareResult } from "@/components/simulate/compare-result";
import { type Gap, KnownParts } from "@/components/simulate/known-parts";
import { type Holding, MixEditor, OptionEditor } from "@/components/simulate/option-editor";
import { ChoiceGroup, moved, percentText, sameAmount, useMoney } from "@/components/simulate/parts";
import { isIncomplete, runErrorText, useSimulation } from "@/components/simulate/use-simulation";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { day, pct } from "@/lib/account-format";
import { limitRemaining, useAccountOverview } from "@/lib/account-queries";
import { type AccountOverview, type UserPlan, valuationGapSchema } from "@/lib/account-schemas";
import { useScenario } from "@/lib/account-session";
import { track } from "@/lib/analytics";
import { ApiError } from "@/lib/api";
import { usePortfolioContext } from "@/lib/portfolio-context";
import type { PortfolioRow } from "@/lib/queries";
import { RISK_TOLERANCES } from "@/lib/risk-fit";
import {
  type MixRow,
  type OptionDraft,
  type PlanDraftResult,
  type SavedSeed,
  emptyOption,
  equityTickersFromHoldings,
  isComparable,
  markOthers,
  nonEquitySummary,
  parseCents,
  planFromMix,
  planFromOption,
  toAmountText,
} from "@/lib/whatif";

export const TEST_A_CHANGE_ID = "test-a-change";

type Mode = "account" | "mix" | "tolerance";
const MODES: { value: Mode; label: string; hint: string }[] = [
  { value: "account", label: "My account", hint: "Your own cash, loan and holdings" },
  { value: "mix", label: "Practice mix", hint: "Any amounts you like" },
  { value: "tolerance", label: "Risk tolerance only", hint: "Same holdings, another target" },
];
const MOVES = [-0.05, -0.1, -0.2, -0.3];

type Props = {
  /** The holding or stock the user came from. Only the ticker is filled in. */
  ticker?: string | null;
  /** The user's own earlier change, to run again. */
  seed?: SavedSeed | null;
  /** The form on the Analyze page: links to #test-a-change land on it whenever
   *  its tab is the open one. */
  anchor?: { active: boolean };
  /** Keep the phone layout, for a narrow panel on a wide screen. */
  stacked?: boolean;
};

export function TestAChange(props: Props) {
  const { current, isLoading } = usePortfolioContext();
  if (!current) {
    return isLoading ? (
      <Skeleton className="h-64 w-full" />
    ) : (
      <p className="text-sm text-muted-foreground">Add a portfolio first, then test a change to it.</p>
    );
  }
  // A new portfolio starts from nothing: no typed amounts and no late answers.
  return <Simulation key={current.id} book={current} {...props} />;
}

function Simulation({
  book,
  ticker,
  seed,
  anchor,
  stacked = false,
}: Props & { book: PortfolioRow }) {
  const money = useMoney();
  const scenario = useScenario(book.id);
  const overview = useAccountOverview(book.id, scenario.shockPct, "close");
  const account = overview.data;
  const close = account?.valuation.common_close;
  const tickers = useMemo(() => equityTickersFromHoldings(book.holdings), [book.holdings]);
  const holdings: Holding[] = tickers.map((t) => {
    const value = account?.positions.find((p) => p.kind === "equity" && p.ticker === t)?.market_value;
    return { ticker: t, value: value == null || money.hidden ? null : money.usd(value) };
  });
  const heldMix: MixRow[] = (account?.positions ?? [])
    .filter((p) => p.kind === "equity" && p.market_value != null)
    .map((p) => ({ ticker: p.ticker, value: toAmountText(p.market_value!) }));

  const [mode, setMode] = useState<Mode>(seed?.mode ?? "account");
  const [options, setOptions] = useState<OptionDraft[]>(() => [
    markOthers(seed?.mode === "account" ? seed.option : emptyOption(ticker ?? ""), tickers),
  ]);
  const [mix, setMix] = useState<MixRow[]>(seed?.mode === "mix" ? seed.rows : []);
  const [tolerance, setTolerance] = useState<string | null>(null);
  const [limitText, setLimitText] = useState<LimitText | null>(null);
  const [showErrors, setShowErrors] = useState(false);
  const [savedIds, setSavedIds] = useState<string[]>([]);

  // What the user typed for this move; otherwise the limit set on Today.
  const limit = readLimit(
    limitText?.shockPct === scenario.shockPct ? limitText.text : limitToText(scenario.limitUsd),
  );
  const drafts: PlanDraftResult[] =
    mode === "account"
      ? options.map(planFromOption)
      : mode === "mix"
        ? [
            account
              ? planFromMix(mix, heldMix)
              : { ok: false, error: "We need your current holdings before we can compare this mix. Load them again above." },
          ]
        : [
            tolerance
              ? { ok: true, plan: { changes: [], funding: "cash" } }
              : { ok: false, error: "Choose a risk tolerance to try." },
          ];
  const plans = drafts.flatMap((d): UserPlan[] => (d.ok ? [d.plan] : []));
  const ready = plans.length === drafts.length && limit.ok;
  const inputKey = ready
    ? JSON.stringify([
        book.updated_at, book.holdings, book.cash_balance, book.margin_loan,
        mode, plans, tolerance, scenario.shockPct, limit.usd,
      ]) // prettier-ignore
    : null;
  const { run, error, result, changed, expired, running } = useSimulation(inputKey);
  const outdated =
    result == null
      ? null
      : changed
        ? "You changed something since this was run. These figures are out of date. Run it again."
        : close?.session && close.session > result.snapshot.price_as_of
          ? "There are newer closing prices than the ones used here. Run it again."
          : expired
            ? "This was worked out more than 15 minutes ago. Run it again for current figures."
            : null;

  const gaps = isIncomplete(error) ? gapsFrom(error) : [];
  const partial = account != null && account.valuation.status !== "complete";
  const incomplete = partial || isIncomplete(error);
  // Every side is valued on one shared close. Without one there is nothing to run on.
  const noSharedClose = !partial && close?.session === null;

  // Switching portfolio would drop a result the user has not saved yet.
  const { registerUnsavedGuard } = usePortfolioContext();
  const guardId = useId();
  const unsaved =
    result != null &&
    !outdated &&
    result.save_available &&
    result.plans.some((p) => p.receipt && isComparable(result, p) && !savedIds.includes(p.result_id));
  useEffect(() => registerUnsavedGuard(guardId, () => unsaved), [registerUnsavedGuard, guardId, unsaved]);

  const headingRef = useRef<HTMLHeadingElement>(null);
  const resultRef = useRef<HTMLHeadingElement>(null);
  const fromLink = anchor?.active ?? false;
  const fromSeed = seed != null;
  useEffect(() => {
    if (!fromSeed && !(fromLink && window.location.hash === `#${TEST_A_CHANGE_ID}`)) return;
    bringUp(headingRef.current);
  }, [fromLink, fromSeed]);
  useEffect(() => {
    if (result) bringUp(resultRef.current);
  }, [result]);

  function submit() {
    setShowErrors(true);
    if (!inputKey || !limit.ok) return;
    track("stress_test_started", { source: mode });
    run(
      {
        portfolioId: book.id,
        plans,
        shockPct: scenario.shockPct,
        lossLimitUsd: limit.usd,
        riskPreference: mode === "tolerance" ? Number(tolerance) : null,
      },
      inputKey,
    );
  }

  const hasLoan = account == null || account.valuation.margin_loan > 0;
  const moves = MOVES.includes(scenario.shockPct) ? MOVES : [...MOVES, scenario.shockPct];

  return (
    <div id={anchor ? TEST_A_CHANGE_ID : undefined} className="scroll-mt-24 space-y-6">
      <div className="space-y-1">
        <h3 ref={headingRef} tabIndex={-1} className="scroll-mt-24 text-xl font-semibold tracking-tight outline-none">
          Test a change
        </h3>
        <p className="text-sm text-muted-foreground">
          See what a change of your own would do before you make it. Nothing is traded and your holdings stay as they are.
        </p>
        {account?.valuation.net_equity != null && !noSharedClose && (
          <p className="text-sm" data-testid="starting-value">
            It starts from <span className="font-semibold">{money.usd(account.valuation.net_equity)}</span>, your net
            equity at the {day(account.valuation.as_of)} close. Today uses the latest price of each holding, so its
            amount can differ.
          </p>
        )}
      </div>

      <div className="space-y-4">
        <ChoiceGroup
          legend={`If ${moveSubject(account?.positions).every} you hold moved at once by`}
          options={moves.map((m) => ({ value: String(m), label: `${m < 0 ? "−" : "+"}${percentText(m)}` }))}
          value={String(scenario.shockPct)}
          onChange={(m) => scenario.setShock(Number(m))}
        />
        {money.hidden ? (
          <p className="text-sm text-muted-foreground">
            {scenario.limitUsd == null ? "No loss limit set." : "A loss limit is set."} Show amounts to change it.
          </p>
        ) : (
          <label className="block max-w-sm space-y-1 text-sm">
            <span className="font-medium">The most you would accept losing in that case (optional)</span>
            <Input
              inputMode="decimal"
              autoComplete="off"
              value={limit.text}
              aria-invalid={showErrors && !limit.ok}
              onChange={(e) => {
                setLimitText({ shockPct: scenario.shockPct, text: e.target.value });
                const next = readLimit(e.target.value);
                if (next.ok) scenario.setLimit(next.usd);
              }}
              className="h-11 text-base tabular-nums"
            />
            {showErrors && !limit.ok && <span className="block text-destructive">{limit.error}</span>}
          </label>
        )}
        {incomplete ? (
          <KnownParts overview={account} gaps={partial ? account.valuation.gaps : gaps} />
        ) : noSharedClose ? (
          <p role="status" className="text-sm text-warning">
            A change is tested on one closing day for every holding, and the past week has none. Missing:{" "}
            {close.missing.map(holdingName).join(", ")}.
          </p>
        ) : account?.scenario !== undefined ? (
          <KeepCurrent overview={account} limitUsd={limit.ok ? limit.usd : null} />
        ) : overview.isLoading || overview.isFetching ? (
          <Skeleton className="h-16 w-full" />
        ) : (
          <p className="text-sm text-muted-foreground">
            We could not load your account summary.{" "}
            <button type="button" className="min-h-11 font-medium text-primary underline" onClick={overview.refetch}>
              Load it again
            </button>
          </p>
        )}
      </div>

      <ChoiceGroup legend="What would you like to test?" options={MODES} value={mode} onChange={setMode} columns={!stacked} />

      {mode === "account" && (
        <div className="space-y-3">
          {options.map((draft, i) => (
            <div key={i} className="space-y-2">
              <OptionEditor
                title={options.length > 1 ? `Option ${i + 1}` : "Your change"}
                draft={draft}
                holdings={holdings}
                hasLoan={hasLoan}
                onChange={(next) => setOptions((all) => all.map((o, j) => (j === i ? next : o)))}
                onRemove={
                  options.length > 1 ? () => setOptions((all) => all.filter((_, j) => j !== i)) : undefined
                }
              />
              {showErrors && <DraftError result={drafts[i]} />}
            </div>
          ))}
          {options.length < 2 && (
            <Button type="button" variant="outline" className="h-11" onClick={() => setOptions((all) => [...all, emptyOption()])}>
              Compare a second option
            </Button>
          )}
          <NotEditable book={book} />
        </div>
      )}
      {mode === "mix" &&
        (money.hidden ? (
          <p className="text-sm text-muted-foreground">Show amounts to edit a practice mix.</p>
        ) : (
          <div className="space-y-2">
            <MixEditor rows={mix} canLoad={heldMix.length > 0} onLoad={() => setMix(heldMix)} onChange={setMix} />
            {showErrors && <DraftError result={drafts[0]} />}
            <NotEditable book={book} />
          </div>
        ))}
      {mode === "tolerance" && (
        <div className="space-y-2">
          <ChoiceGroup
            legend="Risk tolerance to try"
            options={RISK_TOLERANCES.map((t) => ({ value: String(t.value), label: t.label.replace(/^\d+\s*\S\s*/, "") }))}
            value={tolerance}
            onChange={setTolerance}
          />
          {showErrors && <DraftError result={drafts[0]} />}
        </div>
      )}

      <div className="space-y-3">
        <Button type="button" className="h-11 w-full sm:w-auto sm:px-8" disabled={running || partial || noSharedClose} onClick={submit}>
          {running ? "Working it out…" : "Run"}
        </Button>
        {partial && <p className="text-sm text-muted-foreground">Fix the missing values above to run this.</p>}
        {error && !isIncomplete(error) && (
          <p role="alert" className="text-sm text-destructive">
            {money.text(runErrorText(error))}
          </p>
        )}
      </div>

      {result && (
        <section aria-label="Result" className="space-y-4 border-t border-border pt-6">
          <h4 ref={resultRef} tabIndex={-1} className="scroll-mt-24 text-lg font-semibold outline-none">
            Keep it, or change it
          </h4>
          {outdated && (
            <p role="status" className="rounded-xl border border-warning/50 bg-warning/10 p-3 text-sm">
              {outdated}
            </p>
          )}
          <div className={outdated ? "opacity-60" : undefined}>
            <CompareResult
              key={result.plans.map((p) => p.result_id).join()}
              comparison={result}
              outdated={outdated !== null}
              stacked={stacked}
              onSaved={(id) => setSavedIds((ids) => [...ids, id])}
            />
          </div>
        </section>
      )}
    </div>
  );
}

/** Focus alone scrolls only until the heading shows at the bottom edge. */
function bringUp(heading: HTMLElement | null) {
  heading?.scrollIntoView?.({ block: "start" });
  heading?.focus({ preventScroll: true });
}

function DraftError({ result }: { result: PlanDraftResult }) {
  return result.ok ? null : (
    <p role="alert" className="text-sm text-destructive">
      {result.error}
    </p>
  );
}

/** Says what this form leaves alone, by name. */
function NotEditable({ book }: { book: PortfolioRow }) {
  const { optionCount } = nonEquitySummary(book.holdings);
  if (optionCount === 0) return null;
  return (
    <p className="text-sm text-muted-foreground">
      Not changed here: your {optionCount} option position{optionCount === 1 ? "" : "s"}. Selling stock that covers
      an option you sold can leave it uncovered.
    </p>
  );
}

/** The account as it is now, for the same move. Values come from the server. */
export function KeepCurrent({ overview, limitUsd }: { overview: AccountOverview; limitUsd: number | null }) {
  const money = useMoney();
  const move = overview.scenario;
  if (!move) return null;
  const problem = shortfall(move);
  const left = problem ? null : limitRemaining(move.pnl_usd, limitUsd);
  return (
    <p className="text-sm leading-relaxed" data-testid="keep-current">
      <span className="font-medium">Keep current:</span> if {moveSubject(overview.positions).every}{" "}
      {moved(move.shock_pct)}, {move.excluded.length > 0 ? "they" : "you"} would{" "}
      {move.pnl_usd < 0 ? "lose" : "gain"}{" "}
      <span className="font-semibold tabular-nums">{money.usd(Math.abs(move.pnl_usd))}</span>
      {move.pct_of_net_equity != null && ` (${pct(Math.abs(move.pct_of_net_equity))} of your net equity)`}.
      {left != null && limitUsd != null && (
        <>
          {" "}
          {sameAmount(left, 0)
            ? `That is exactly at your ${money.usd(limitUsd)} limit.`
            : left > 0
              ? `That is ${money.usd(left)} inside your ${money.usd(limitUsd)} limit.`
              : `That is ${money.usd(-left)} over your ${money.usd(limitUsd)} limit.`}
        </>
      )}
      {problem && (
        <span className="text-muted-foreground">
          {" "}
          {problem}
          {limitUsd != null && ` Not checked against your ${money.usd(limitUsd)} limit.`}
        </span>
      )}
    </p>
  );
}

type LimitText = { shockPct: number; text: string };
type Limit = { text: string } & ({ ok: true; usd: number | null } | { ok: false; error: string });

const limitToText = (usd: number | null) => (usd == null ? "" : String(usd));

/** Empty means no limit. Zero is not a limit. */
function readLimit(text: string): Limit {
  if (text.trim() === "") return { text, ok: true, usd: null };
  const typed = parseCents(text, { allowZero: false });
  return typed.ok ? { text, ok: true, usd: typed.cents / 100 } : { text, ...typed };
}

/** The holdings the server could not value, when the overview did not load. */
function gapsFrom(error: ApiError): Gap[] {
  const parsed = valuationGapSchema.array().safeParse(error.details.gaps);
  return parsed.success ? parsed.data : [];
}
