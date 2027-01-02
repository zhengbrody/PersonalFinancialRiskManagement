/**
 * What the holdings have in common, in four plain sentences. Everything comes from the
 * report's `common_exposure`; a question without enough days is left out, and with too
 * little data nothing is ranked.
 */

import type { ReactNode } from "react";

import { holdingName } from "@/components/account/names";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import type { CommonExposure as Data } from "@/lib/queries";

const INDEX_NAME: Record<string, string> = { SPY: "the S&P 500 (SPY)" };
const CHANGE = {
  more: "more than",
  less: "less than",
  about_the_same: "about the same as",
};
const pct = (v: number) => `${Math.round(v * 100)}%`;
const num = (v: number) => v.toFixed(2);

function Row({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="py-3 first:pt-0 last:pb-0 sm:grid sm:grid-cols-[11rem_minmax(0,1fr)] sm:gap-4">
      <dt className="text-sm font-medium">{title}</dt>
      <dd className="mt-0.5 space-y-1 text-sm text-muted-foreground sm:mt-0">{children}</dd>
    </div>
  );
}

const Strong = ({ children }: { children: ReactNode }) => (
  <strong className="font-semibold tabular-nums text-foreground">{children}</strong>
);

function Market({
  data,
  index,
  who,
}: {
  data: NonNullable<Data["market"]>;
  index: string;
  who: string;
}) {
  return (
    <Row title="With the market">
      <p>
        When {index} moved 1%, {who} moved about <Strong>{num(data.beta_now)}%</Strong> over the
        last {data.days_now} trading days. That is {CHANGE[data.change]} in the{" "}
        {data.days_before} days before ({num(data.beta_before)}%).
      </p>
      <p>
        Over both periods, {pct(data.explained)} of their day-to-day swings went along with the
        market.
      </p>
    </Row>
  );
}

function Pairs({ data }: { data: Data }) {
  const [first, ...rest] = data.pairs;
  if (!first) return null;
  const pair = (p: typeof first) => `${holdingName(p.a)} and ${holdingName(p.b)}`;
  return (
    <Row title="Most alike">
      <p>
        <Strong>{pair(first)}</Strong> moved together most closely: correlation{" "}
        <Strong>{num(first.correlation)}</Strong> over {first.days} days. They are{" "}
        {pct(first.share_of_holdings)} of your holdings.
      </p>
      {rest.length > 0 && (
        <p>Then {rest.map((p) => `${pair(p)} (${num(p.correlation)})`).join(", ")}.</p>
      )}
    </Row>
  );
}

function Contributors({ rows }: { rows: Data["contributors"] }) {
  if (rows.length === 0) return null;
  return (
    <Row title="Most of the risk">
      <ul className="space-y-1">
        {rows.map((r) => (
          <li key={r.ticker}>
            <Strong>{holdingName(r.ticker)}</Strong> adds <Strong>{pct(r.share_of_risk)}</Strong> of
            the 21-day loss estimate and is {pct(r.share_of_holdings)} of your holdings.
          </li>
        ))}
      </ul>
    </Row>
  );
}

function FallingDays({ data, who }: { data: NonNullable<Data["correlation"]>; who: string }) {
  return (
    <Row title="When the market falls">
      <p>
        On the {data.days_down} days it fell, {who} moved together at{" "}
        <Strong>{num(data.down_days)}</Strong> on average. On the {data.days_up} days it rose it was{" "}
        {num(data.up_days)}, and {num(data.all_days)} over all {data.days} days.
      </p>
      <p className="text-xs">
        Average correlation of {data.pairs} {data.pairs === 1 ? "pair" : "pairs"}.
        {data.down_days < data.all_days &&
          " Compare falling with rising days. Looking at falling days alone lowers the number by itself, so lower than all days does not mean safer."}
      </p>
    </Row>
  );
}

function coverage(d: Data): string {
  const counted = `Measured on ${d.measured} of ${d.holdings} ${d.holdings === 1 ? "holding" : "holdings"}`;
  let share = "";
  if (d.measured_share != null) share = ` (${pct(d.measured_share)} of their value)`;
  else if (d.status === "measured") share = " (shares are of the holdings with a known value)";
  const left = d.not_measured.length ? ` Not measured: ${d.not_measured.map(holdingName).join(", ")}.` : "";
  return `${counted}${share}, before any loan or cash${d.as_of ? `, up to ${d.as_of}` : ""}.${left}`;
}

export function CommonExposure({ data }: { data: Data | null | undefined }) {
  if (!data) return null;
  // What was not measured may have moved very differently.
  const who = data.not_measured.length > 0 ? "the holdings measured here" : "your holdings";
  return (
    <Card data-testid="common-exposure">
      <CardHeader className="p-4 pb-3 sm:p-6 sm:pb-3">
        <CardTitle className="text-base">What your holdings have in common</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3 p-4 pt-0 sm:p-6 sm:pt-0">
        {data.status === "unavailable" ? (
          <p className="text-sm text-muted-foreground">Too little data to say. {data.reason}</p>
        ) : (
          <dl className="divide-y divide-border">
            {data.market && (
              <Market
                data={data.market}
                index={INDEX_NAME[data.benchmark] ?? data.benchmark}
                who={who}
              />
            )}
            <Pairs data={data} />
            <Contributors rows={data.contributors} />
            {data.correlation && <FallingDays data={data.correlation} who={who} />}
          </dl>
        )}
        <p className="text-xs text-muted-foreground">
          {coverage(data)} From price moves only: it does not look inside funds.
        </p>
      </CardContent>
    </Card>
  );
}
