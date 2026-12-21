"use client";

/** The account has holdings we cannot value: what is known, what is missing and
 *  how to fix it. Never a whole-account figure. */

import Link from "next/link";
import { holdingName, moveSubject } from "@/components/account/names";
import { moved, useMoney } from "@/components/simulate/parts";
import { day } from "@/lib/account-format";
import type { AccountOverview } from "@/lib/account-schemas";

export type Gap = AccountOverview["valuation"]["gaps"][number];

export function KnownParts({
  overview,
  gaps,
}: {
  overview: AccountOverview | undefined;
  gaps: Gap[];
}) {
  const money = useMoney();
  const scenario = overview?.scenario;
  const subject = moveSubject(overview?.positions);
  return (
    <div role="status" className="space-y-3 rounded-xl border border-warning/50 bg-warning/10 p-4 text-sm">
      <p className="font-medium">Some holdings have no usable value, so we cannot compare your whole account.</p>
      {overview && (
        <p>
          Known so far: {money.usd(overview.valuation.known_value)} across {overview.valuation.valued_count} of{" "}
          {overview.valuation.holdings_count} holdings and your cash, before the loan.
          {scenario &&
            ` If only the valued ${subject.plural} ${moved(scenario.shock_pct)}, that part would change by ${money.signedUsd(scenario.pnl_usd)}.`}
        </p>
      )}
      {gaps.length > 0 && (
        <ul className="space-y-2">
          {gaps.map((gap) => (
            <li key={gap.ticker}>
              <span className="break-words font-medium">{holdingName(gap.ticker)}</span>: {gap.fix}
              {gap.last_price_date ? ` Last price: ${day(gap.last_price_date)}.` : ""}
            </li>
          ))}
        </ul>
      )}
      <Link href="/portfolios" className="inline-flex min-h-11 items-center font-medium text-primary underline">
        Fix this in Holdings
      </Link>
    </div>
  );
}
