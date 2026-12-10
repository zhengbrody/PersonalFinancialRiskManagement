"use client";

/**
 * How the account has actually done, from the transactions the user saved:
 * the account's return, and the gains on what was sold.
 *
 * Both come from the server. When the saved history cannot support a return,
 * this says why and what would fix it, and shows no number.
 */

import type { ReactNode } from "react";
import Link from "next/link";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { useLedgerPerformance, type LedgerPerformance } from "@/lib/ledger";

type Account = LedgerPerformance["account"];
type Realized = LedgerPerformance["realized"];

const money = (v: number): string =>
  `$${Math.abs(v).toLocaleString("en-US", { maximumFractionDigits: 0 })}`;
const signedMoney = (v: number): string => `${v < 0 ? "−" : "+"}${money(v)}`;
const balance = (v: number): string => `${v < 0 ? "−" : ""}${money(v)}`;
const signedPct = (v: number): string =>
  `${v < 0 ? "−" : "+"}${Math.abs(v * 100).toFixed(1)}%`;

export function LedgerPerformanceCard({ portfolioId }: { portfolioId: string }) {
  const performance = useLedgerPerformance(portfolioId);
  return (
    <Card data-testid="ledger-performance">
      <CardHeader className="pb-2">
        <CardTitle className="text-base">How your account has done</CardTitle>
        <CardDescription>
          Worked out from the transactions you saved and today&apos;s prices.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        {performance.isLoading ? (
          <Skeleton className="h-28 w-full" />
        ) : performance.data ? (
          <>
            <AccountReturn account={performance.data.account} />
            <RealizedGains realized={performance.data.realized} />
          </>
        ) : (
          <p role="alert" className="text-sm text-muted-foreground">
            This could not be worked out right now. Your saved transactions are not affected.
          </p>
        )}
      </CardContent>
    </Card>
  );
}

function AccountReturn({ account }: { account: Account }) {
  const { gain, period_return: total, annualized_return: yearly, since } = account;
  if (!account.available || gain == null || total == null) {
    return (
      <section className="space-y-2">
        <h3 className="text-sm font-medium">Your return can&apos;t be worked out yet</h3>
        <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
          {account.reasons.map((reason) => (
            <li key={reason}>{explain(reason, account)}</li>
          ))}
        </ul>
      </section>
    );
  }
  return (
    <section className="space-y-1">
      <p className="text-2xl font-semibold tabular-nums">
        {signedMoney(gain)} <span className="text-base">({signedPct(total)})</span>
      </p>
      <p className="text-sm text-muted-foreground">
        since {since}, after {money(account.net_contributions)} of your own money{" "}
        {account.net_contributions < 0 ? "taken out" : "put in"}
        {yearly != null && <> · about {signedPct(yearly)} a year</>}
      </p>
      <p className="text-xs text-muted-foreground">
        The percentage accounts for when you added or took out money. It includes gains you have
        not sold yet, and assumes your saved history covers the whole life of the account.
      </p>
    </section>
  );
}

/** What stands in the way of a return, and what would fix it. */
function explain(reason: string, account: Account): ReactNode {
  switch (reason) {
    case "no_deposits":
      return "Your saved history shows no deposits, so there is no starting amount to measure from. Import your full activity history.";
    case "shares_transferred":
      return "Shares were moved in or out of this account, and the file does not say what they were worth.";
    case "cash_not_stated":
      return "Some trades in the file do not state an amount.";
    case "holdings_differ":
      return (
        <>
          Your saved history and your holdings don&apos;t match for {shortList(account.mismatched)}.
          Import the missing activity, or{" "}
          <Link href="/portfolios" className="font-medium text-primary hover:underline">
            update your holdings
          </Link>
          .
        </>
      );
    case "cash_differs":
      return (
        <>
          Your saved history ends with {balance(account.ledger_cash)} in cash, but this portfolio
          says {balance(account.saved_cash)} (a margin loan counts as negative). Import the missing
          activity, or{" "}
          <Link href="/portfolios" className="font-medium text-primary hover:underline">
            update your cash
          </Link>
          .
        </>
      );
    case "not_priced":
      return "Some holdings could not be priced right now.";
    case "no_equity":
      return "The account currently owes as much as it holds.";
    case "too_short":
      return "The history covers less than a month.";
    default:
      return "The deposits and withdrawals do not give one clear answer.";
  }
}

function shortList(names: string[]): string {
  const shown = names.slice(0, 5).join(", ");
  return names.length > 5 ? `${shown} and ${names.length - 5} more` : shown;
}

function RealizedGains({ realized }: { realized: Realized }) {
  const { years, excluded } = realized;
  return (
    <section className="space-y-2">
      <h3 className="text-sm font-medium">Gains on what you sold</h3>
      {years.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          {excluded.length === 0
            ? "Nothing in your saved history has been sold yet."
            : "None of your sales could be worked out."}
        </p>
      ) : (
        <div className="max-w-full overflow-x-auto rounded-md border border-border">
          <table className="w-full min-w-[320px] text-sm">
            <thead>
              <tr className="text-left text-xs uppercase tracking-wide text-muted-foreground">
                <th scope="col" className="px-3 py-2">Year</th>
                <th scope="col" className="px-3 py-2 text-right">Stocks &amp; funds</th>
                <th scope="col" className="px-3 py-2 text-right">Options</th>
                <th scope="col" className="px-3 py-2 text-right">Total</th>
              </tr>
            </thead>
            <tbody>
              {years.map((y) => (
                <tr key={y.year} className="border-t border-border">
                  <th scope="row" className="px-3 py-2 text-left font-medium">{y.year}</th>
                  {[y.stocks, y.options, y.total].map((value, i) => (
                    <td key={i} className="px-3 py-2 text-right font-mono tabular-nums">
                      {value === 0 ? "$0" : signedMoney(value)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {excluded.length > 0 && (
        <p className="text-sm text-muted-foreground">
          Not included, because the saved history does not show what was paid or received:{" "}
          {shortList(excluded.map((row) => row.name))}.
        </p>
      )}
      <p className="text-xs text-muted-foreground">
        Oldest shares are counted as sold first. Dividends and interest are not included. This is
        not a tax figure — use your broker&apos;s tax form for that.
      </p>
    </section>
  );
}
