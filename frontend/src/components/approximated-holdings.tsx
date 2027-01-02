/**
 * The holdings the risk report could not measure from their own prices, with what it
 * did instead. Shown open, above every figure they touch. All of it is the server's
 * `approximations`; nothing here is worked out again.
 */

import { holdingName } from "@/components/account/names";
import type { Approximations } from "@/lib/queries";

const percent = (v: number) => (v < 0.001 ? "under 0.1%" : `${(v * 100).toFixed(1)}%`);
const dollars = (v: number) => `$${Math.round(Math.abs(v)).toLocaleString("en-US")}`;

function summary({ share_of_assets: share, low_readings_withheld: withheld, holdings }: Approximations) {
  const they = holdings.length === 1 ? "It is" : "Together they are";
  if (share == null) {
    return "What your account is worth in full is not known, so these figures may look calmer than your account is.";
  }
  return withheld
    ? `${they} ${percent(share)} of your assets, so these figures may look calmer than your account is.`
    : `${they} ${percent(share)} of your assets.`;
}

export function ApproximatedHoldings({ data }: { data: Approximations | null | undefined }) {
  if (!data || data.holdings.length === 0) return null;
  return (
    <section
      aria-label="Approximated holdings"
      className="min-w-0 rounded-2xl border border-warning/50 bg-warning/5 p-4 sm:p-5"
    >
      <h3 className="text-base font-semibold">
        {data.holdings.length === 1
          ? "One holding is only approximated"
          : `${data.holdings.length} holdings are only approximated`}
      </h3>
      <p className="mt-1 text-sm text-muted-foreground">{summary(data)}</p>
      <ul className="mt-3 divide-y divide-border">
        {data.holdings.map((h) => (
          <li key={h.ticker} className="py-2.5 text-sm">
            <div className="flex flex-wrap items-baseline justify-between gap-x-4">
              <span className="font-medium">{holdingName(h.ticker)}</span>
              <span className="tabular-nums text-muted-foreground">
                {h.market_value == null ? "Value unknown" : dollars(h.market_value)}
                {h.share_of_assets != null && ` · ${percent(h.share_of_assets)} of assets`}
              </span>
            </div>
            <p className="mt-0.5 text-muted-foreground">{h.explanation}</p>
          </li>
        ))}
      </ul>
    </section>
  );
}
