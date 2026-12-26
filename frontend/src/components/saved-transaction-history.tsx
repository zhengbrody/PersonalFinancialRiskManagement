"use client";

/**
 * What the user chose to save from their broker imports: recorded cash activity
 * by year, and the imports it came from (each deletable).
 *
 * Every figure here is a plain sum of saved events, computed by the server.
 * Gains and returns are LedgerPerformanceCard's job.
 */

import { useState } from "react";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { LedgerPerformanceCard } from "@/components/ledger-performance";
import { Skeleton } from "@/components/ui/skeleton";
import {
  isTransactionHistoryEnabled,
  useDeleteLedgerBatch,
  useExportLedger,
  useLedgerOverview,
  type LedgerBatch,
  type LedgerYear,
} from "@/lib/ledger";

const usd = (v: number): string =>
  `${v < 0 ? "−" : ""}$${Math.abs(v).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;

type CashColumn = Exclude<keyof LedgerYear, "year" | "events">;
const COLUMNS: { key: CashColumn; label: string }[] = [
  { key: "deposits", label: "Deposits" },
  { key: "withdrawals", label: "Withdrawals" },
  { key: "net_contributions", label: "Net contributed" },
  { key: "dividends", label: "Dividends" },
  { key: "interest", label: "Interest" },
  { key: "margin_interest", label: "Margin interest" },
  { key: "bonuses", label: "Bonuses" },
  { key: "fees", label: "Fees" },
];

export function SavedTransactionHistory({ portfolioId }: { portfolioId: string | null }) {
  const overview = useLedgerOverview(portfolioId);
  const exporting = useExportLedger();
  if (!isTransactionHistoryEnabled() || !portfolioId) return null;
  // Not provisioned, or a failed read: show nothing rather than a guess.
  if (overview.isError) return null;

  const data = overview.data;
  return (
    <>
      {data && data.events > 0 && (
        <LedgerPerformanceCard portfolioId={portfolioId} through={data.last_on} />
      )}
      <Card data-testid="saved-transaction-history">
        <CardHeader className="pb-2">
          <CardTitle className="text-base">Recorded cash activity</CardTitle>
          <CardDescription>
            Totals from the transaction history you chose to save. They cover only the saved period
            and are not a return calculation.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {overview.isLoading || !data ? (
            <Skeleton className="h-24 w-full" />
          ) : data.events === 0 ? (
            <p className="text-sm text-muted-foreground">
              No transaction history is saved for this portfolio. You can choose to save it when you
              import a broker activity file in{" "}
              <Link href="/portfolios" className="font-medium text-primary hover:underline">
                Holdings
              </Link>
              .
            </p>
          ) : (
            <>
              <p className="font-mono text-xs text-muted-foreground">
                {data.events.toLocaleString("en-US")} transactions · {data.first_on} → {data.last_on}
              </p>
              <div className="max-w-full overflow-x-auto rounded-md border border-border">
                <table className="w-full min-w-[720px] text-sm">
                  <thead>
                    <tr className="text-left text-xs uppercase tracking-wide text-muted-foreground">
                      <th scope="col" className="px-3 py-2">
                        Year
                      </th>
                      {COLUMNS.map((c) => (
                        <th key={c.key} scope="col" className="px-3 py-2 text-right">
                          {c.label}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {data.years.map((y) => (
                      <tr key={y.year} className="border-t border-border">
                        <th scope="row" className="px-3 py-2 text-left font-medium">
                          {y.year}
                        </th>
                        {COLUMNS.map((c) => (
                          <td key={c.key} className="px-3 py-2 text-right font-mono tabular-nums">
                            {usd(y[c.key])}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="text-xs text-muted-foreground">
                Money into the account is positive and money out is negative. A transfer that
                was cancelled or returned is taken back off on the day that happened.
              </p>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={exporting.isPending}
                  onClick={() => exporting.mutate(portfolioId)}
                >
                  {exporting.isPending ? "Preparing…" : "Download as CSV"}
                </Button>
                {exporting.isError && (
                  <span role="alert" className="text-xs text-destructive">
                    The download did not work. Please try again.
                  </span>
                )}
              </div>
              <ul className="space-y-2" aria-label="Saved imports">
                {data.batches.map((b) => (
                  <BatchRow key={b.id} batch={b} portfolioId={portfolioId} />
                ))}
              </ul>
          </>
        )}
      </CardContent>
    </Card>
    </>
  );
}

function BatchRow({ batch, portfolioId }: { batch: LedgerBatch; portfolioId: string }) {
  const deletion = useDeleteLedgerBatch();
  const [confirming, setConfirming] = useState(false);
  return (
    <li className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border px-3 py-2 text-xs">
      <span className="font-mono">
        Imported {batch.created_at.slice(0, 10)} · {batch.rows_stored.toLocaleString("en-US")}{" "}
        transactions · {batch.date_from} → {batch.date_to}
      </span>
      {confirming ? (
        <span className="flex flex-wrap items-center gap-2">
          <span>Delete these transactions? This cannot be undone.</span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="border-destructive/60 text-destructive"
            disabled={deletion.isPending}
            onClick={() => deletion.mutate({ portfolioId, batchId: batch.id })}
          >
            {deletion.isPending ? "Deleting…" : "Delete"}
          </Button>
          <Button type="button" variant="outline" size="sm" onClick={() => setConfirming(false)}>
            Keep
          </Button>
        </span>
      ) : (
        <Button type="button" variant="outline" size="sm" onClick={() => setConfirming(true)}>
          Delete this import
        </Button>
      )}
      {deletion.isError && (
        <span role="alert" className="w-full text-destructive">
          Could not confirm the delete. The list above shows what is still saved.
        </span>
      )}
    </li>
  );
}
