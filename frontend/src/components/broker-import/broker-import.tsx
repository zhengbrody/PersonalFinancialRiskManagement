"use client";

/**
 * "Import from your broker" — file picker + drag-and-drop, then a REVIEW step
 * before anything reaches the portfolio form.
 *
 * The file is read with `file.text()` in the browser and parsed locally
 * (`@/lib/broker-import`); the file itself is never uploaded. Confirming only
 * fills the form's rows — nothing is saved until the user presses the form's
 * own Create/Save button.
 *
 * Saving the file's transactions to the account is a separate, explicit
 * choice (unticked by default, and offered only when the feature is on).
 *
 * Deliberate limits:
 *   • cash balance and margin loan are NEVER taken from a file — an activity
 *     export cannot state either (money spent on crypto is not in it), so those
 *     stay user-entered, and a file that shows borrowing says so;
 *   • an unknown cost is shown as "Unknown" and stays blank in the form;
 *   • income is context only, shown exactly as parsed. Gains are not shown here:
 *     the saved history works them out, by one rule, in one place.
 */

import { useEffect, useId, useMemo, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { importBrokerFile } from "@/lib/broker-import";
import type { ImportedPosition, ImportResult } from "@/lib/broker-import";
import {
  MAX_LEDGER_EVENTS,
  isTransactionHistoryEnabled,
  type PendingHistory,
} from "@/lib/ledger";
import {
  costText,
  importToRows,
  isFilledRow,
  mergeRows,
  optionKey,
  positionKey,
  rowsNotInFile,
  type ImportRow,
  type MergeMode,
} from "./apply";

export type BrokerImportApply = {
  /** The form's complete new row list (merge/replace already resolved). */
  rows: ImportRow[];
  /** How many positions + option legs were added. */
  added: number;
  /** Set only when the user opted in to the file's net deposits. */
  contributedCapital: string | null;
  /** Set only when the user ticked "save this file's transactions". */
  history: PendingHistory | null;
};

const money = (v: number): string =>
  `${v < 0 ? "−" : ""}$${Math.abs(v).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
const qty = (v: number): string => v.toLocaleString("en-US", { maximumFractionDigits: 6 });

const COST_METHOD_LABEL: Record<ImportedPosition["cost_method"], string> = {
  diluted: "diluted cost",
  reported: "as reported in file",
  unknown: "method unknown",
};

/** From this age on, a file is called out as possibly missing recent trades. */
const STALE_DAYS = 7;

/** Tickers whose share count the file cannot establish. */
function incompleteTickers(result: ImportResult): Set<string> {
  const out = new Set<string>();
  for (const w of result.warnings) {
    if (["history_incomplete", "row_unparsed", "conversion_review"].includes(w.code)) {
      for (const t of w.tickers ?? []) out.add(t);
    }
  }
  return out;
}

function detectedLine(result: ImportResult): string {
  const s = result.summary;
  const what =
    result.format === "robinhood_activity"
      ? `${result.broker ?? "Broker"} account activity`
      : `${result.broker ? `${result.broker} ` : ""}holdings snapshot`;
  const parts = [what];
  if (s?.date_from && s?.date_to) parts.push(`${s.date_from} → ${s.date_to}`);
  if (s) parts.push(`${s.rows_used} of ${s.rows_total} rows used`);
  return parts.join(" · ");
}

export function BrokerImport({
  emphasize = false,
  existingRows,
  submitLabel,
  onApply,
  onTypeInstead,
}: {
  /** New-user creation: lead with the import card. */
  emphasize?: boolean;
  /** When set, typing holdings by hand is offered as an equal second choice. */
  onTypeInstead?: () => void;
  existingRows: ImportRow[];
  /** The form's submit button label, quoted in the "not saved yet" copy. */
  submitLabel: string;
  onApply: (applied: BrokerImportApply) => void;
}) {
  const [result, setResult] = useState<ImportResult | null>(null);
  const [fileName, setFileName] = useState<string>("");
  const [excluded, setExcluded] = useState<Set<string>>(new Set());
  const [mode, setMode] = useState<MergeMode>("replace");
  const [useDeposits, setUseDeposits] = useState(false);
  const [saveHistory, setSaveHistory] = useState(false);
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);
  const [dragging, setDragging] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const reviewRef = useRef<HTMLHeadingElement>(null);
  const uid = useId();

  const formHasRows = existingRows.some(isFilledRow);

  // Move focus to the review heading when it appears, so keyboard and
  // screen-reader users land on what just changed.
  useEffect(() => {
    if (result) reviewRef.current?.focus();
  }, [result]);

  async function onFile(file: File | undefined) {
    if (!file) return;
    setNote(null);
    try {
      const parsed = importBrokerFile(await file.text());
      setResult(parsed);
      setFileName(file.name);
      // A ticker whose history starts mid-position may have an understated share
      // count. It is shown, marked, and left for the user to opt in.
      setExcluded(new Set(parsed.positions.filter((x) => incompleteTickers(parsed).has(x.ticker)).map(positionKey)));
      setUseDeposits(false);
      setSaveHistory(false); // a choice made for one file never carries to the next
      // Merge is the non-destructive default once the form already has rows.
      setMode(formHasRows ? "merge" : "replace");
    } catch {
      setResult(null);
      setNote({ ok: false, text: "Could not read that file. Is it a .csv export from your broker?" });
    } finally {
      if (fileRef.current) fileRef.current.value = ""; // allow re-picking the same file
    }
  }

  function toggle(key: string) {
    setExcluded((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }

  const incoming = useMemo(() => (result ? importToRows(result, excluded) : []), [result, excluded]);
  const recognised = result != null && result.format !== "unknown";
  const hasAnything = recognised && result.positions.length + result.options.length > 0;
  const netDeposits = result?.summary?.net_deposits ?? null;
  const depositsUsable = netDeposits != null && Number.isFinite(netDeposits) && netDeposits > 0;
  const eventCount = result?.events.length ?? 0;
  const historyOffered = isTransactionHistoryEnabled() && eventCount > 0;
  const historyFits = eventCount <= MAX_LEDGER_EVENTS;
  const lastDay = result?.summary?.date_to ?? null;
  // Counted in the reader's own days: a date alone would be read as UTC.
  const daysOld = lastDay
    ? Math.floor((Date.now() - Date.parse(`${lastDay}T00:00`)) / 86_400_000)
    : 0;
  const borrowed = (result?.summary?.margin_interest ?? 0) > 0;
  const keptByMerge = result && mode === "merge" ? rowsNotInFile(existingRows, result) : [];

  function apply() {
    if (!result || incoming.length === 0) return;
    onApply({
      rows: mergeRows(existingRows, incoming, formHasRows ? mode : "replace"),
      added: incoming.length,
      contributedCapital:
        useDeposits && depositsUsable ? String(Number(netDeposits!.toFixed(2))) : null,
      history:
        saveHistory && historyOffered && historyFits
          ? { source: "robinhood_activity", events: result.events }
          : null,
    });
    setNote({
      ok: true,
      text:
        `Added ${incoming.length} ${incoming.length === 1 ? "position" : "positions"} to the form below — review them, then press “${submitLabel}” to save. Nothing is saved yet.` +
        (borrowed ? " Your file shows margin interest: if you still owe your broker, fill in “Margin loan” before you save." : ""),
    });
    setResult(null);
  }

  const picker = (
    <input
      ref={fileRef}
      type="file"
      accept=".csv,text/csv"
      className="sr-only"
      tabIndex={-1}
      aria-label="Broker export file"
      onChange={(e) => void onFile(e.target.files?.[0])}
    />
  );

  return (
    <div className="space-y-3" data-testid="broker-import">
      {picker}

      {!result && (
        <div className={onTypeInstead ? "grid gap-3 sm:grid-cols-2" : undefined}>
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              void onFile(e.dataTransfer.files?.[0]);
            }}
            data-testid="broker-import-dropzone"
            className={`rounded-lg border border-dashed p-4 transition-colors ${
              dragging
                ? "border-primary bg-primary/10"
                : emphasize
                  ? "border-primary/40 bg-primary/5"
                  : "border-border bg-muted/20"
            }`}
          >
            <p className="text-sm font-medium">Import from your broker</p>
            <p className="mt-1 text-xs text-muted-foreground">
              Drop a CSV export here or choose a file — an account-activity export (Robinhood) or a
              holdings export with Symbol / Quantity / Avg Cost columns. For an activity export, choose
              the day you opened the account through today, so no trade is missing. You review
              everything before it is added.{onTypeInstead ? "" : " Or add tickers by hand below."}
            </p>
            <Button
              type="button"
              variant={emphasize ? "default" : "outline"}
              size={emphasize ? "default" : "sm"}
              className="mt-3 w-full sm:w-auto"
              onClick={() => fileRef.current?.click()}
            >
              Choose a file
            </Button>
            <p className="mt-2 text-[11px] text-muted-foreground">
              The file is read on this device, in your browser. It is not uploaded.
            </p>
          </div>
          {onTypeInstead && (
            <div className="rounded-lg border border-border bg-muted/20 p-4">
              <p className="text-sm font-medium">Type your holdings</p>
              <p className="mt-1 text-xs text-muted-foreground">
                One line per stock or fund: its ticker (the short code, like SPY) and how many shares
                you own. What you paid is optional.
              </p>
              <Button
                type="button"
                variant="outline"
                className="mt-3 w-full sm:w-auto"
                onClick={onTypeInstead}
              >
                Type them in
              </Button>
            </div>
          )}
        </div>
      )}

      {note && (
        <p
          role="status"
          aria-live="polite"
          className={`rounded-md border px-3 py-2 text-xs ${
            note.ok
              ? "border-success/40 bg-success/10 text-foreground"
              : "border-warning/40 bg-warning/10 text-foreground"
          }`}
        >
          {note.text}
        </p>
      )}

      {result && (
        <section
          aria-labelledby={`${uid}-review`}
          data-testid="broker-import-review"
          className="space-y-4 rounded-lg border border-border bg-card p-4"
        >
          <div className="space-y-1">
            <h3
              id={`${uid}-review`}
              ref={reviewRef}
              tabIndex={-1}
              className="text-sm font-semibold outline-none"
            >
              Review your import
            </h3>
            <p className="break-words text-xs text-muted-foreground">
              {fileName} — read on this device, not uploaded. Nothing is added until you confirm,
              and nothing is saved until you press “{submitLabel}”.
            </p>
            {recognised ? (
              <p className="break-words font-mono text-xs" data-testid="broker-import-detected">
                {detectedLine(result)}
              </p>
            ) : (
              <p className="text-sm" data-testid="broker-import-unrecognised">
                We could not recognise this file, so nothing was added.
              </p>
            )}
            {recognised && lastDay && daysOld >= STALE_DAYS && (
              <p className="text-xs" data-testid="broker-import-stale">
                The last transaction in this file was on {lastDay}, {daysOld} days ago. If you have
                traded since, export again through today.
              </p>
            )}
            {recognised && result.summary && result.summary.rows_skipped > 0 && (
              <p className="text-xs text-muted-foreground">
                {result.summary.rows_skipped} rows were skipped — see the notes below.
              </p>
            )}
          </div>

          {result.warnings.length > 0 && (
            <ul
              aria-label="Import warnings"
              className="space-y-1 rounded-md border border-warning/40 bg-warning/10 px-3 py-2 text-xs text-foreground"
            >
              {result.warnings.map((w, i) => (
                <li key={`${w.code}-${i}`} className="break-words">
                  <span aria-hidden="true">⚠ </span>
                  {w.message}
                  {w.tickers && w.tickers.length > 0 && (
                    <span className="block font-mono text-[11px] text-muted-foreground">
                      {w.tickers.join(", ")}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}

          {recognised && !hasAnything && (
            <p className="text-sm">No open positions were found in this file.</p>
          )}

          {recognised && result.positions.length > 0 && (
            <div className="space-y-1">
              <h4 className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                Open positions ({result.positions.length})
              </h4>
              <div
                className="max-w-full overflow-x-auto rounded-md border border-border"
                role="region"
                aria-label="Imported positions"
                tabIndex={0}
              >
                <table className="w-full min-w-[34rem] text-left text-xs">
                  <thead className="bg-muted/40 text-[10px] uppercase tracking-wide text-muted-foreground">
                    <tr>
                      <th scope="col" className="px-2 py-1.5 font-medium">Include</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">Ticker</th>
                      <th scope="col" className="px-2 py-1.5 text-right font-medium">Shares</th>
                      <th scope="col" className="px-2 py-1.5 text-right font-medium">Avg cost</th>
                      <th scope="col" className="px-2 py-1.5 text-right font-medium">Trades</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">First → last trade</th>
                    </tr>
                  </thead>
                  <tbody className="font-mono tabular-nums">
                    {result.positions.map((p) => {
                      const key = positionKey(p);
                      const usable = costText(p.avg_cost) !== "";
                      return (
                        <tr key={key} className="border-t border-border" data-testid={`import-row-${p.ticker}`}>
                          <td className="px-2 py-1.5">
                            <input
                              type="checkbox"
                              className="h-4 w-4"
                              aria-label={`Include ${p.ticker}`}
                              checked={!excluded.has(key)}
                              onChange={() => toggle(key)}
                            />
                          </td>
                          <td className="px-2 py-1.5 font-semibold">
                            {p.ticker}
                            {incompleteTickers(result).has(p.ticker) && (
                              <span className="block font-sans text-[10px] font-normal text-warning">
                                history incomplete — share count may be wrong; check it against your broker
                              </span>
                            )}
                          </td>
                          <td className="px-2 py-1.5 text-right">{qty(p.shares)}</td>
                          <td className="px-2 py-1.5 text-right">
                            {usable ? (
                              <>
                                {money(p.avg_cost!)}
                                <span className="block font-sans text-[10px] text-muted-foreground">
                                  {COST_METHOD_LABEL[p.cost_method]}
                                </span>
                              </>
                            ) : (
                              <>
                                <span className="font-sans">Unknown</span>
                                <span className="block font-sans text-[10px] text-muted-foreground">
                                  {p.avg_cost == null ? "not in this file" : "no usable cost"} — left blank
                                </span>
                              </>
                            )}
                          </td>
                          <td className="px-2 py-1.5 text-right">{p.trades}</td>
                          <td className="px-2 py-1.5">
                            {p.first_trade && p.last_trade
                              ? `${p.first_trade} → ${p.last_trade}`
                              : (p.first_trade ?? p.last_trade ?? "not in file")}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              {result.positions.some((p) => p.cost_method === "diluted") && (
                <p className="text-[11px] text-muted-foreground">
                  <span className="font-medium text-foreground">Diluted cost</span> = (what you paid
                  for buys − what you received from sells) ÷ the shares you still hold. Gains you
                  already took lower it and losses raise it, so it can differ from the average cost
                  your broker shows.
                </p>
              )}
              <p className="text-[11px] text-muted-foreground">
                A position with an unknown cost is added with the cost left blank and is excluded
                from P&amp;L until you enter one.
              </p>
            </div>
          )}

          {recognised && result.options.length > 0 && (
            <div className="space-y-1">
              <h4 className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                Open option legs ({result.options.length})
              </h4>
              <div
                className="max-w-full overflow-x-auto rounded-md border border-border"
                role="region"
                aria-label="Imported option legs"
                tabIndex={0}
              >
                <table className="w-full min-w-[34rem] text-left text-xs">
                  <thead className="bg-muted/40 text-[10px] uppercase tracking-wide text-muted-foreground">
                    <tr>
                      <th scope="col" className="px-2 py-1.5 font-medium">Include</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">Underlying</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">Type</th>
                      <th scope="col" className="px-2 py-1.5 text-right font-medium">Strike</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">Expiry</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">Side</th>
                      <th scope="col" className="px-2 py-1.5 text-right font-medium">Contracts</th>
                      <th scope="col" className="px-2 py-1.5 text-right font-medium">Avg premium</th>
                    </tr>
                  </thead>
                  <tbody className="font-mono tabular-nums">
                    {result.options.map((o) => {
                      const key = optionKey(o);
                      const label = `${o.underlying} ${o.expiry} ${o.strike} ${o.option_type}`;
                      return (
                        <tr key={key} className="border-t border-border" data-testid="import-option-row">
                          <td className="px-2 py-1.5">
                            <input
                              type="checkbox"
                              className="h-4 w-4"
                              aria-label={`Include ${label}`}
                              checked={!excluded.has(key)}
                              onChange={() => toggle(key)}
                            />
                          </td>
                          <td className="px-2 py-1.5 font-semibold">{o.underlying}</td>
                          <td className="px-2 py-1.5 font-sans">{o.option_type === "put" ? "Put" : "Call"}</td>
                          <td className="px-2 py-1.5 text-right">{qty(o.strike)}</td>
                          <td className="px-2 py-1.5">{o.expiry}</td>
                          <td className="px-2 py-1.5 font-sans">
                            <Badge tone={o.side === "short" ? "warning" : "neutral"}>
                              {o.side === "short" ? "Sell" : "Buy"}
                            </Badge>
                          </td>
                          <td className="px-2 py-1.5 text-right">{qty(Math.abs(o.contracts))}</td>
                          <td className="px-2 py-1.5 text-right">
                            {costText(o.avg_premium) !== "" ? (
                              money(o.avg_premium!)
                            ) : (
                              <span className="font-sans">Unknown</span>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              <p className="text-[11px] text-muted-foreground">
                Premium is per share, for the contracts still open (the oldest are counted as closed
                first). One contract covers 100 shares.
              </p>
            </div>
          )}

          {recognised && result.summary && (
            <div className="space-y-1">
              <h4 className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                Also found in this file — for context, not added
              </h4>
              <dl className="grid grid-cols-2 gap-x-4 gap-y-2 rounded-md border border-border bg-muted/20 p-3 text-xs sm:grid-cols-3">
                <Fact label="Dividends" value={money(result.summary.dividends)} />
                <Fact label="Interest" value={money(result.summary.interest)} />
                <Fact label="Margin interest" value={money(result.summary.margin_interest)} />
                <Fact label="Bonuses" value={money(result.summary.bonuses)} />
                <Fact label="Fees" value={money(result.summary.fees)} />
              </dl>
              <p className="break-words text-[11px] text-muted-foreground">
                {result.summary.closed_tickers.length > 0 ? (
                  <>
                    Closed positions ({result.summary.closed_tickers.length}):{" "}
                    <span className="font-mono">{result.summary.closed_tickers.join(", ")}</span>.
                  </>
                ) : (
                  "No fully closed positions in this file."
                )}{" "}
                Figures cover only the dates in this file.
              </p>
            </div>
          )}

          {recognised && (
            <div
              className="rounded-md border border-primary/30 bg-primary/5 px-3 py-2 text-xs"
              data-testid="broker-import-cash-note"
            >
              <p className="font-medium">
                An activity file can&apos;t tell us your current cash or margin loan — enter those
                from your broker&apos;s account page.
              </p>
              <p className="mt-1 text-muted-foreground">
                The “Settled cash” and “Margin loan” fields below are never filled from a file.
              </p>
              {borrowed && (
                <p className="mt-1" data-testid="broker-import-borrowed">
                  This file shows margin interest, so you have borrowed from your broker. If you
                  still owe it, enter the loan: left at zero, your risk will look too low.
                </p>
              )}
              {result.format === "robinhood_activity" && (
                <p className="mt-1 text-muted-foreground">
                  Coins you hold at Robinhood are not in this file, and neither is the money you
                  spent on them. Add them with “+ add crypto” below.
                </p>
              )}
              {netDeposits != null && Number.isFinite(netDeposits) && (
                <div className="mt-2 border-t border-primary/20 pt-2">
                  {depositsUsable ? (
                    <label className="flex items-start gap-2">
                      <input
                        type="checkbox"
                        className="mt-0.5 h-4 w-4 shrink-0"
                        checked={useDeposits}
                        onChange={(e) => setUseDeposits(e.target.checked)}
                      />
                      <span>
                        Use <span className="font-mono">{money(netDeposits)}</span> as “Net
                        contributed capital” — deposits minus withdrawals found in this file. Leave
                        unchecked if the file does not cover your whole account history.
                      </span>
                    </label>
                  ) : (
                    <p>
                      Deposits minus withdrawals found in this file:{" "}
                      <span className="font-mono">{money(netDeposits)}</span> (information only).
                    </p>
                  )}
                </div>
              )}
            </div>
          )}

          {hasAnything && historyOffered && (
            <div
              className="rounded-md border border-border px-3 py-2 text-xs"
              data-testid="broker-import-history"
            >
              {historyFits ? (
                <label className="flex items-start gap-2">
                  <input
                    type="checkbox"
                    className="mt-0.5 h-4 w-4 shrink-0"
                    checked={saveHistory}
                    onChange={(e) => setSaveHistory(e.target.checked)}
                  />
                  <span>
                    <span className="font-medium">
                      Also save this file&apos;s {eventCount.toLocaleString("en-US")} transactions
                      to my account
                    </span>
                    <span className="mt-1 block text-muted-foreground">
                      Optional. If you tick this, each transaction in the file (its date, type,
                      ticker, quantity, price and amount, plus the contract for an option) is sent
                      to and stored in your account when you press “{submitLabel}”. It is used to
                      show your deposits, dividends, interest, fees and gains by year, and your
                      account&apos;s return when the history is complete. You will find it under
                      Analyze → History. The file itself is not stored, and you can delete saved
                      history at any time. Left unticked, no transactions are sent.
                    </span>
                  </span>
                </label>
              ) : (
                <p>
                  This file has {eventCount.toLocaleString("en-US")} transactions, more than the{" "}
                  {MAX_LEDGER_EVENTS.toLocaleString("en-US")} that can be saved from one file, so
                  its history cannot be saved. Your positions can still be added. To save history,
                  export a shorter date range.
                </p>
              )}
            </div>
          )}

          {hasAnything && formHasRows && (
            <fieldset className="space-y-1 text-xs">
              <legend className="font-medium">This portfolio already has holdings in the form</legend>
              <label className="flex items-start gap-2">
                <input
                  type="radio"
                  name={`${uid}-mode`}
                  className="mt-0.5"
                  checked={mode === "merge"}
                  onChange={() => setMode("merge")}
                />
                <span>Merge by ticker — update matching rows, keep the others</span>
              </label>
              <label className="flex items-start gap-2">
                <input
                  type="radio"
                  name={`${uid}-mode`}
                  className="mt-0.5"
                  checked={mode === "replace"}
                  onChange={() => setMode("replace")}
                />
                <span>Replace all — remove the current rows and use only this import</span>
              </label>
              {keptByMerge.length > 0 && (
                <p data-testid="broker-import-kept">
                  Merging keeps what this file does not show as open:{" "}
                  <span className="font-mono">{keptByMerge.join(", ")}</span>. Delete any you no
                  longer hold below.
                </p>
              )}
            </fieldset>
          )}

          <div className="flex flex-wrap gap-2">
            {hasAnything && (
              <Button
                type="button"
                className="w-full sm:w-auto"
                disabled={incoming.length === 0}
                onClick={apply}
              >
                Add {incoming.length} {incoming.length === 1 ? "position" : "positions"} to this
                portfolio
              </Button>
            )}
            <Button
              type="button"
              variant="outline"
              className="w-full sm:w-auto"
              onClick={() => fileRef.current?.click()}
            >
              Choose a different file
            </Button>
            <Button
              type="button"
              variant="ghost"
              className="w-full sm:w-auto"
              onClick={() => setResult(null)}
            >
              Cancel import
            </Button>
          </div>
        </section>
      )}
    </div>
  );
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-[10px] uppercase tracking-wide text-muted-foreground">{label}</dt>
      <dd className="font-mono tabular-nums">{value}</dd>
    </div>
  );
}
