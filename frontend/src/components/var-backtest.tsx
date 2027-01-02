"use client";

/**
 * Has the 1-day loss figure held up? First the check that can answer it: every day's
 * figure worked out from the year before it only, then compared with that day. Second,
 * folded, a description of one sample by a bell curve fitted to that same sample, which
 * cannot. Every number and every reading is the server's.
 */

import {
  Bar,
  BarChart,
  Cell,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { holdingName } from "@/components/account/names";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { DetailSection } from "@/components/ui/detail-section";
import { Skeleton } from "@/components/ui/skeleton";
import type { OutOfSampleCheck, VarBacktest as VarBacktestData } from "@/lib/queries";

const AXIS = "hsl(var(--muted-foreground))";
const USUAL_LEVEL = 0.05; // below it, chance alone is an unlikely explanation

function pct(v: number | null | undefined, d = 1): string {
  if (v == null || Number.isNaN(v)) return "—";
  return `${(v * 100).toFixed(d)}%`;
}
const days = (n: number) => `${n} ${n === 1 ? "day" : "days"}`;

export function VarBacktest({
  data,
  loading,
}: {
  data: VarBacktestData | undefined;
  loading: boolean;
}) {
  if (loading && !data) return <Skeleton className="h-64" />;
  if (!data) return null;
  const sample = data.n_days >= 60 && data.var_95 != null;
  if (!data.out_of_sample && !sample) return null;

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">The 1-day loss figure on past days</CardTitle>
        <CardDescription>
          For each past day, the figure is worked out from the year before it and then compared with
          what that day did.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {data.out_of_sample && <OutOfSample check={data.out_of_sample} />}
        {sample && (
          <DetailSection title="The recent sample" fact={`the last ${data.n_days} days against a bell curve`}>
            <InSample data={data} />
          </DetailSection>
        )}
      </CardContent>
    </Card>
  );
}

// ── on days the figure had not seen ──────────────────────────────────

type Figure = NonNullable<OutOfSampleCheck["shown"]>;

const METHOD: Record<Figure["method"], string> = {
  historical: "Worst 5% of the year before (the app's way)",
  normal: "Bell curve over the year before",
  fixed: "First year's figure, never updated",
};
const COUNT: Record<Figure["count"], string> = {
  in_line: "Chance alone can explain the difference.",
  too_many: "That is more than chance can explain: the figure was too low.",
  too_few: "That is fewer than chance can explain: the figure was higher than needed.",
};

function OutOfSample({ check }: { check: OutOfSampleCheck }) {
  const { shown } = check;
  return (
    <div className="space-y-3" data-testid="out-of-sample">
      {check.status === "checked" && shown ? (
        <Checked check={check} shown={shown} />
      ) : (
        <p className="text-sm">
          <strong>No result.</strong> {check.reason}
        </p>
      )}
      <NotCovered check={check} />
      <ul className="list-disc space-y-1 pl-4 text-xs text-muted-foreground">
        {check.notes.map((note) => (
          <li key={note}>{note}</li>
        ))}
      </ul>
    </div>
  );
}

function Checked({ check, shown }: { check: OutOfSampleCheck; shown: Figure }) {
  const fixed = check.compared_with.find((f) => f.method === "fixed");
  return (
    <>
      <p className="text-sm">
        With the shares you hold now, you would have lost more than the figure on{" "}
        <strong>{days(shown.breaches)}</strong> out of <strong>{check.test_days}</strong>. With a
        correct figure that happens about 1 day in 20, so about{" "}
        {Math.round(check.expected_breaches ?? 0)} here. {COUNT[shown.count]}
        {shown.p_clustering < USUAL_LEVEL &&
          " Those days came close together, so the figure was slow to react."}
      </p>
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-border text-left text-xs text-muted-foreground">
            <th className="py-2 pr-2 font-medium">Way to work it out</th>
            <th className="px-2 py-2 text-right font-medium">Worse days</th>
            <th className="py-2 pl-2 text-right font-medium">Average miss</th>
          </tr>
        </thead>
        <tbody>
          {[shown, ...check.compared_with].map((f) => (
            <tr key={f.method} className="border-b border-border/40 align-top">
              <td className={`py-2 pr-2 ${f === shown ? "font-medium" : "text-muted-foreground"}`}>
                {METHOD[f.method]}
              </td>
              <td className="px-2 py-2 text-right tabular-nums">{f.breaches}</td>
              <td className="py-2 pl-2 text-right tabular-nums">{pct(f.average_quantile_loss, 3)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="text-xs text-muted-foreground">
        Average miss is the quantile loss per day. Lower is better: a figure that is too low or far
        too high scores worse.{" "}
        {fixed &&
          (shown.average_quantile_loss < fixed.average_quantile_loss
            ? "The app's figure did better than one that is never updated."
            : "The app's figure did no better than one that is never updated.")}
      </p>
      <p className="text-xs text-muted-foreground">
        Tested from {check.first_test_day} to {check.last_test_day}, with {check.training_days}{" "}
        trading days behind every figure.
        {check.days_left_out > 0 &&
          ` ${days(check.days_left_out)} left out because a holding had no price.`}
      </p>
    </>
  );
}

const NOT_COVERED: Record<OutOfSampleCheck["not_covered"][number]["reason"], string> = {
  option: "option",
  unsupported_asset: "not supported",
  no_shares: "no share count",
  no_price: "no price history",
  short_history: "too few days of prices",
};

function NotCovered({ check }: { check: OutOfSampleCheck }) {
  if (check.not_covered.length === 0) return null;
  return (
    <div className="rounded-lg border border-warning/50 bg-warning/5 px-3 py-2 text-sm">
      <p className="font-medium">Not in this check</p>
      <ul className="mt-1 space-y-0.5 text-muted-foreground">
        {check.not_covered.map((h) => (
          <li key={h.ticker}>
            {holdingName(h.ticker)}: {NOT_COVERED[h.reason]}
            {h.trading_days != null && ` (${h.trading_days})`}
            {h.share_of_priced != null && `, ${pct(h.share_of_priced)} of your priced holdings`}
          </li>
        ))}
      </ul>
    </div>
  );
}

// ── one sample, described by itself ──────────────────────────────────

function InSample({ data }: { data: VarBacktestData }) {
  const var95 = data.var_95 as number;
  const var99 = data.var_99 ?? 0;
  const expected = data.expected_95 ?? 0.05 * data.n_days;
  const ratio = expected > 0 ? data.breaches_95 / expected : 1;
  const read =
    ratio >= 1.3
      ? "Big losses were more common than it assumes."
      : ratio <= 0.7
        ? "Big losses were rarer than it assumes."
        : "That is close to what it assumes.";

  return (
    <div className="space-y-4">
      <p className="text-sm text-muted-foreground">
        This is a description, not a test. The bell curve is fitted to the same {data.n_days} days
        it is compared with, so it cannot show that a loss figure works.
      </p>
      <p className="text-sm">
        The curve puts a bad day at a loss of <strong>{pct(var95)}</strong> (95%).{" "}
        <strong>{days(data.breaches_95)}</strong> were worse, and a bell curve would give about{" "}
        {Math.round(expected)}. {read}
      </p>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Stat label="95% (1 day)" value={pct(var95)} />
        <Stat label="99% (1 day)" value={pct(var99)} />
        <Stat label="Worse days (95%)" value={`${data.breaches_95} / ~${Math.round(expected)}`} />
        <Stat label="Worst day" value={pct(data.worst_day)} />
      </div>

      <div style={{ width: "100%", height: 220 }} data-testid="var-histogram">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={data.histogram} margin={{ top: 8, right: 8, left: 0, bottom: 4 }}>
            <XAxis
              dataKey="x"
              type="number"
              domain={["dataMin", "dataMax"]}
              tickFormatter={(v: number) => `${(v * 100).toFixed(0)}%`}
              stroke={AXIS}
              tick={{ fontSize: 11, fill: AXIS }}
              tickLine={false}
              axisLine={false}
            />
            <YAxis stroke={AXIS} tick={{ fontSize: 11, fill: AXIS }} width={28} tickLine={false} axisLine={false} />
            <Tooltip
              cursor={{ fill: "hsl(var(--muted) / 0.4)" }}
              formatter={(v) => [`${v} days`, "Count"]}
              labelFormatter={(v) => `Daily return ${(Number(v) * 100).toFixed(1)}%`}
              contentStyle={{
                background: "hsl(var(--card))",
                border: "1px solid hsl(var(--border))",
                borderRadius: 8,
                fontSize: 12,
              }}
              itemStyle={{ color: "hsl(var(--foreground))" }}
            />
            {/* VaR thresholds sit on the LOSS side (negative returns). */}
            <ReferenceLine x={-var95} stroke="hsl(var(--destructive))" strokeDasharray="4 2" />
            {var99 > 0 && (
              <ReferenceLine x={-var99} stroke="hsl(var(--destructive))" strokeOpacity={0.6} strokeDasharray="2 2" />
            )}
            <Bar dataKey="count" isAnimationActive={false}>
              {data.histogram.map((b, i) => (
                <Cell
                  key={i}
                  fill={(b.x ?? 0) <= -var95 ? "hsl(var(--destructive))" : "hsl(var(--primary) / 0.6)"}
                />
              ))}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
      <p className="text-[11px] text-muted-foreground">
        Red bars are days worse than the 95% line. The dashed lines mark 95% and 99%.
      </p>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-md border border-border p-2.5">
      <div className="text-[10px] uppercase tracking-wide text-muted-foreground">{label}</div>
      <div className="mt-0.5 font-mono text-lg">{value}</div>
    </div>
  );
}
