"use client";

/**
 * Each reported quarter against the year before and the quarter before. A
 * quarter is called a beat or a miss only where there was an estimate.
 */

import { Bar, BarChart, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { MissingData, missingText } from "@/components/research-missing";
import { signedPct } from "@/lib/account-format";
import { useEarnings, type EarningsOutput } from "@/lib/queries";
import { axisMoney, money } from "@/lib/research-format";

export function EarningsComparison({
  ticker,
  data,
}: {
  ticker: string | null;
  data?: EarningsOutput;
}) {
  const q = useEarnings(data ? null : ticker);
  if (!ticker && !data) return null;
  if (!data) {
    if (q.isLoading) return <EarnSkeleton />;
    if (q.isError || !q.data) {
      return (
        <p className="text-sm text-muted-foreground">
          Earnings could not be loaded. Try again in a moment.
        </p>
      );
    }
  }
  const e = data ?? q.data!.earnings;
  return (
    <div className="space-y-5">
      <Timeline e={e} />
      <QuarterTable e={e} />
      <Transcript e={e} />
      <MissingData items={e.missing_data.map(missingText)} />
    </div>
  );
}

function Timeline({ e }: { e: EarningsOutput }) {
  const data = e.periods
    .filter((p) => p.revenue != null)
    .slice()
    .reverse()
    .map((p) => ({ period: p.period, revenue: p.revenue, beat: p.revenue_beat }));
  const judged = data.some((d) => d.beat != null);
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-base">Revenue by quarter</CardTitle>
        <CardDescription>
          Oldest first.{judged && " Green beat the analyst estimate, red missed it."}
        </CardDescription>
      </CardHeader>
      <CardContent>
        {data.length >= 2 ? (
          <div className="h-44 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={data} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
                <XAxis dataKey="period" tick={{ fontSize: 10, fill: "hsl(var(--muted-foreground))" }} />
                <YAxis
                  tick={{ fontSize: 10, fill: "hsl(var(--muted-foreground))" }}
                  tickFormatter={axisMoney}
                  width={48}
                />
                <Tooltip
                  contentStyle={{
                    background: "hsl(var(--card))",
                    border: "1px solid hsl(var(--border))",
                    borderRadius: 8,
                    fontSize: 12,
                  }}
                  formatter={(value) => [money(Number(value)), "Revenue"]}
                />
                <Bar dataKey="revenue" radius={[3, 3, 0, 0]}>
                  {data.map((d, i) => (
                    <Cell
                      key={i}
                      fill={
                        d.beat === true
                          ? "#16a34a"
                          : d.beat === false
                            ? "#dc2626"
                            : "hsl(var(--primary))"
                      }
                    />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        ) : (
          <p className="py-4 text-sm text-muted-foreground">Not enough quarters to draw.</p>
        )}
      </CardContent>
    </Card>
  );
}

function Beat({ beat }: { beat: boolean | null | undefined }) {
  if (beat == null) return <span className="text-muted-foreground">—</span>;
  return (
    <span
      className={`rounded px-1.5 py-px text-xs font-semibold ${beat ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300" : "bg-red-500/15 text-red-700 dark:text-red-300"}`}
    >
      {beat ? "Beat" : "Miss"}
    </span>
  );
}

function QuarterTable({ e }: { e: EarningsOutput }) {
  if (e.periods.length === 0) {
    return <p className="text-sm text-muted-foreground">No reported quarter was found.</p>;
  }
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-base">Quarter comparison</CardTitle>
        <CardDescription>A dash under an estimate means none was published.</CardDescription>
      </CardHeader>
      <CardContent className="overflow-x-auto">
        <table className="w-full min-w-[680px] text-right text-sm tabular-nums">
          <thead>
            <tr className="border-b border-border text-xs text-muted-foreground">
              <th scope="col" className="py-1.5 text-left font-medium">Quarter</th>
              <th scope="col" className="font-medium">Revenue</th>
              <th scope="col" className="font-medium">In a year</th>
              <th scope="col" className="font-medium">In a quarter</th>
              <th scope="col" className="font-medium">Revenue estimate</th>
              <th scope="col" className="font-medium">EPS</th>
              <th scope="col" className="font-medium">In a year</th>
              <th scope="col" className="font-medium">EPS estimate</th>
            </tr>
          </thead>
          <tbody>
            {e.periods.map((p) => (
              <tr key={p.period} className="border-b border-border/40">
                <td className="py-1.5 text-left font-medium">{p.period}</td>
                <td>{money(p.revenue)}</td>
                <td>{signedPct(p.revenue_yoy)}</td>
                <td>{signedPct(p.revenue_qoq)}</td>
                <td>
                  <Beat beat={p.revenue_beat} />
                </td>
                <td>{money(p.eps)}</td>
                <td>{signedPct(p.eps_yoy)}</td>
                <td>
                  <Beat beat={p.eps_beat} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </CardContent>
    </Card>
  );
}

function Transcript({ e }: { e: EarningsOutput }) {
  const t = e.transcript;
  if (!t.available) return null; // listed under what is missing
  return (
    <p className="text-sm text-muted-foreground">
      There is a transcript of the latest earnings call
      {t.fiscal_year ? ` (${t.fiscal_year} Q${t.quarter}${t.date ? `, ${t.date}` : ""})` : ""}. It is
      not shown here.
    </p>
  );
}

function EarnSkeleton() {
  return (
    <Card>
      <CardContent className="space-y-3 py-6">
        <Skeleton className="h-5 w-40" />
        <Skeleton className="h-32 w-full" />
        <Skeleton className="h-32 w-full" />
      </CardContent>
    </Card>
  );
}
