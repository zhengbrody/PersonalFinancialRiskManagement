"use client";

/**
 * How the account has actually done, from the transactions the user saved:
 * the account's return, and the gains on what was sold.
 *
 * Both come from the server. When the saved history cannot support a return,
 * this says why and what would fix it, and shows no number.
 */

import type { ReactNode } from "react";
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

export function LedgerPerformanceCard({
  portfolioId,
  through,
}: {
  portfolioId: string;
  /** The last day the saved history covers. */
  through: string | null;
}) {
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
            <AccountReturn account={performance.data.account} through={through} />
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

function AccountReturn({ account, through }: { account: Account; through: string | null }) {
  const { gain, return_on_deposits: total, annualized_return: yearly, since } = account;
  if (!account.available || gain == null || total == null) {
    return (
      <section className="space-y-2">
        <h3 className="text-sm font-medium">Your return can&apos;t be worked out yet</h3>
        <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
          {account.reasons.map((reason) => (
            <li key={reason}>{explain(reason, account, through)}</li>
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
        on {money(account.deposited)} you put in since {since}
        {account.withdrawn > 0 && <> ({money(account.withdrawn)} taken out along the way)</>}
        {yearly != null && <> · about {signedPct(yearly)} a year</>}
      </p>
      <p className="text-xs text-muted-foreground">
        Includes gains you have not sold yet
        {account.includes_free_shares && " and shares you received for free"}. Assumes your saved
        history covers the whole life of the account, and that nothing was traded or moved after it
        ends{through && ` on ${through}`}.
      </p>
    </section>
  );
}

// Never "edit this to match": making the two agree does not make either right.
const CHECK_BROKER =
  "Check both against your broker. Crypto (and the money spent on it) and futures are not in the file, and it does not say enough about mergers or shares moved between brokers, so an account with any of those may not match.";

/** What stands in the way of a return, and what would fix it. */
function explain(reason: string, account: Account, through: string | null): ReactNode {
  switch (reason) {
    case "no_deposits":
      return "Your saved history shows no deposits, so there is no starting amount to measure from. Import your full activity history.";
    case "shares_transferred":
      return "Shares were moved in or out of this account, and the file does not say what they were worth.";
    case "change_not_applied":
      return "A holding went through a merger, conversion or similar change, and the file does not say enough to work out the result.";
    case "cash_not_stated":
      return "Some trades in the file do not state an amount.";
    case "holdings_differ":
      return (
        <>
          Your saved history and your holdings don&apos;t match for {shortList(account.mismatched)}.{" "}
          {CHECK_BROKER}
        </>
      );
    case "cash_differs":
      return (
        <>
          Your saved history ends{through && ` on ${through}`} with {balance(account.ledger_cash)} in
          cash, but this portfolio says {balance(account.saved_cash)} (a margin loan counts as
          negative). If you traded or moved money after that, import a newer file. {CHECK_BROKER}
        </>
      );
    case "not_priced":
      return "Not every holding has a reliable current price.";
    default:
      return "The saved history is not complete enough.";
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
          Not included, because the saved history is missing something about them:{" "}
          {shortList(excluded.map((row) => row.name))}.
        </p>
      )}
      <p className="text-xs text-muted-foreground">
        Covers only your saved history: anything bought before it starts can make these wrong.
        Oldest shares are counted as sold first, and shares you received for free as costing
        nothing. Dividends and interest are not included. This is not a tax figure — use your
        broker&apos;s tax form for that.
      </p>
    </section>
  );
}
