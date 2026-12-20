"use client";

/** One company beside similar ones: where it ranks, every figure, and the charts. */

import {
  Bar,
  BarChart,
  Cell,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
  ZAxis,
} from "recharts";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { DataTable, type Column } from "@/components/ui/data-table";
import { Skeleton } from "@/components/ui/skeleton";
import { pct } from "@/lib/account-format";
import { usePeers, type PeerRow, type PeersOutput } from "@/lib/queries";
import { money } from "@/lib/research-format";

const times = (v: number | null | undefined) =>
  v == null || !Number.isFinite(v) ? "—" : `${v.toFixed(1)}×`;

const FIGURES: Array<[keyof PeerRow & string, string, (v: number | null | undefined) => string]> = [
  ["market_cap", "Market value", money],
  ["revenue_growth", "Revenue growth", pct],
  ["gross_margin", "Gross margin", pct],
  ["operating_margin", "Operating margin", pct],
  ["net_margin", "Net margin", pct],
  ["fcf_margin", "Cash flow margin", pct],
  ["roe", "Return on equity", pct],
  ["pe", "P/E", times],
  ["forward_pe", "Forward P/E", times],
  ["ev_sales", "EV/Sales", times],
  ["ev_ebitda", "EV/EBITDA", times],
  ["ps", "P/S", times],
  ["debt_to_equity", "Debt to equity", times],
];

const COLUMNS: Column<PeerRow>[] = [
  {
    key: "ticker",
    header: "Company",
    render: (r) => (
      <span className={r.is_subject ? "font-semibold text-primary" : ""}>{r.ticker}</span>
    ),
    sortValue: (r) => r.ticker,
  },
  ...FIGURES.map(
    ([key, header, show]): Column<PeerRow> => ({
      key,
      header,
      align: "right",
      render: (r) => show(r[key] as number | null | undefined),
      sortValue: (r) => (r[key] as number | null | undefined) ?? -Infinity,
    }),
  ),
];

const RANKED = ["revenue_growth", "operating_margin", "net_margin", "pe"];

const CHOSEN_BY: Record<string, string> = {
  user: "The companies you picked.",
  fmp: "Companies that FMP lists as similar.",
  curated: "Similar companies from our own list.",
  sector: "Large companies in the same sector.",
};

export function PeersComparison({
  ticker,
  data,
}: {
  ticker: string | null;
  data?: PeersOutput;
}) {
  const q = usePeers(data ? null : ticker);
  if (!ticker && !data) return null;
  if (!data) {
    if (q.isLoading) return <PeersSkeleton />;
    if (q.isError || !q.data) {
      return (
        <p className="text-sm text-muted-foreground">
          Similar companies could not be loaded. Try again in a moment.
        </p>
      );
    }
  }
  const out = data ?? q.data!.peers;
  if (out.rows.length < 2) {
    return <p className="text-sm text-muted-foreground">No similar companies were found.</p>;
  }
  return (
    <div className="space-y-5">
      <p className="text-sm text-muted-foreground">
        {CHOSEN_BY[out.peer_source]} {out.ticker} is in the group too.
      </p>
      <Rank out={out} />
      <DataTable
        rows={out.rows}
        columns={COLUMNS}
        rowKey={(r) => r.ticker}
        initialSort={{ key: "market_cap", dir: "desc" }}
        minWidth={1100}
      />
      <ValuationScatter out={out} />
      <div className="grid gap-5 lg:grid-cols-2">
        <MetricBars out={out} metric="revenue_growth" title="Revenue growth" asPct />
        <MetricBars out={out} metric="operating_margin" title="Operating margin" asPct />
        <MetricBars out={out} metric="ev_sales" title="EV/Sales" />
        <MetricBars out={out} metric="pe" title="P/E" />
      </div>
    </div>
  );
}

/** One value alone is no comparison, so a rank needs at least two. */
function Rank({ out }: { out: PeersOutput }) {
  const ranked = RANKED.flatMap((metric) => {
    const p = out.percentiles.find((x) => x.metric === metric);
    const figure = FIGURES.find(([key]) => key === metric);
    return p && figure && p.percentile != null ? [{ p, figure }] : [];
  });
  if (ranked.length === 0) {
    return (
      <p className="text-sm text-muted-foreground">
        The figures of the other companies are not available, so there is nothing to compare.
      </p>
    );
  }
  return (
    <div className="grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-4">
      {ranked.map(({ p, figure: [key, label, show] }) => (
        <div key={key}>
          <p className="text-xs text-muted-foreground">{label}</p>
          <p className="font-semibold tabular-nums">{show(p.subject_value)}</p>
          <p className="text-xs text-muted-foreground">
            median {show(p.peer_median)}, higher than {Math.round(p.percentile! * 100)}% of the others
          </p>
        </div>
      ))}
    </div>
  );
}

function ValuationScatter({ out }: { out: PeersOutput }) {
  const data = out.rows
    .filter((r) => r.revenue_growth != null && r.ev_sales != null)
    .map((r) => ({
      ticker: r.ticker,
      x: (r.revenue_growth as number) * 100,
      y: r.ev_sales as number,
      subject: r.is_subject,
    }));
  if (data.length < 2) return null;
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-base">Growth and price</CardTitle>
        <CardDescription>
          Revenue growth across, EV/Sales up. {out.ticker} is highlighted.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <div className="h-64 w-full">
          <ResponsiveContainer width="100%" height="100%">
            <ScatterChart margin={{ top: 8, right: 12, bottom: 16, left: -6 }}>
              <XAxis
                type="number"
                dataKey="x"
                name="Revenue growth"
                unit="%"
                tick={{ fontSize: 11, fill: "hsl(var(--muted-foreground))" }}
              />
              <YAxis
                type="number"
                dataKey="y"
                name="EV/Sales"
                tick={{ fontSize: 11, fill: "hsl(var(--muted-foreground))" }}
              />
              <ZAxis range={[60, 60]} />
              <Tooltip
                cursor={{ strokeDasharray: "3 3" }}
                contentStyle={{
                  background: "hsl(var(--card))",
                  border: "1px solid hsl(var(--border))",
                  borderRadius: 8,
                  fontSize: 12,
                }}
                formatter={(value, name) => {
                  const v = Number(value);
                  const isPrice = name === "EV/Sales";
                  return [isPrice ? `${v.toFixed(1)}×` : `${v.toFixed(1)}%`, String(name)];
                }}
                labelFormatter={() => ""}
              />
              <Scatter data={data}>
                {data.map((d) => (
                  <Cell key={d.ticker} fill={d.subject ? "hsl(var(--primary))" : "hsl(var(--muted-foreground))"} />
                ))}
              </Scatter>
            </ScatterChart>
          </ResponsiveContainer>
        </div>
      </CardContent>
    </Card>
  );
}

function MetricBars({
  out,
  metric,
  title,
  asPct,
}: {
  out: PeersOutput;
  metric: keyof PeerRow;
  title: string;
  asPct?: boolean;
}) {
  const data = out.rows
    .filter((r) => r[metric] != null)
    .map((r) => ({
      ticker: r.ticker,
      v: asPct ? (r[metric] as number) * 100 : (r[metric] as number),
      subject: r.is_subject,
    }));
  if (data.length < 2) return null;
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-sm">{title}</CardTitle>
      </CardHeader>
      <CardContent>
        <div className="h-44 w-full">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={data} margin={{ top: 4, right: 8, bottom: 0, left: -10 }}>
              <XAxis dataKey="ticker" tick={{ fontSize: 10, fill: "hsl(var(--muted-foreground))" }} />
              <YAxis tick={{ fontSize: 10, fill: "hsl(var(--muted-foreground))" }} unit={asPct ? "%" : ""} />
              <Tooltip
                contentStyle={{
                  background: "hsl(var(--card))",
                  border: "1px solid hsl(var(--border))",
                  borderRadius: 8,
                  fontSize: 12,
                }}
                formatter={(value) => {
                  const v = Number(value);
                  return [asPct ? `${v.toFixed(1)}%` : `${v.toFixed(1)}×`, ""];
                }}
              />
              <Bar dataKey="v" radius={[3, 3, 0, 0]}>
                {data.map((d) => (
                  <Cell key={d.ticker} fill={d.subject ? "hsl(var(--primary))" : "hsl(var(--muted-foreground))"} />
                ))}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </div>
      </CardContent>
    </Card>
  );
}

function PeersSkeleton() {
  return (
    <Card>
      <CardContent className="space-y-3 py-6">
        <Skeleton className="h-5 w-40" />
        <Skeleton className="h-32 w-full" />
        <Skeleton className="h-40 w-full" />
      </CardContent>
    </Card>
  );
}
