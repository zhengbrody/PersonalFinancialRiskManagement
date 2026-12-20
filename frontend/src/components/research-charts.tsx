"use client";

/**
 * Quarterly revenue with the three margins over it, as reported. Renders nothing
 * with fewer than two quarters.
 */

import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Legend,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import type { ResearchFactPack } from "@/lib/queries";
import { axisMoney, money } from "@/lib/research-format";

export function ResearchCharts({ financials }: { financials?: ResearchFactPack }) {
  const quarters = financials?.quarters ?? [];
  // oldest → newest reads left→right like a time series.
  const data = quarters
    .slice()
    .reverse()
    .filter((q) => q.revenue != null)
    .map((q) => ({
      period: q.period,
      revenue: q.revenue,
      gross: q.gross_margin != null ? +(q.gross_margin * 100).toFixed(1) : null,
      operating: q.operating_margin != null ? +(q.operating_margin * 100).toFixed(1) : null,
      net: q.net_margin != null ? +(q.net_margin * 100).toFixed(1) : null,
    }));

  if (data.length < 2) return null;

  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-base">Revenue &amp; margin trend</CardTitle>
        <CardDescription>
          Bars are quarterly revenue, lines are margins. Oldest first.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <div className="h-64 w-full">
          <ResponsiveContainer width="100%" height="100%">
            <ComposedChart data={data} margin={{ top: 8, right: 0, bottom: 0, left: 0 }}>
              <CartesianGrid stroke="hsl(var(--border))" strokeDasharray="3 3" vertical={false} />
              <XAxis dataKey="period" tick={{ fontSize: 10, fill: "hsl(var(--muted-foreground))" }} />
              <YAxis
                yAxisId="rev"
                tick={{ fontSize: 10, fill: "hsl(var(--muted-foreground))" }}
                tickFormatter={axisMoney}
                width={48}
              />
              <YAxis
                yAxisId="mgn"
                orientation="right"
                unit="%"
                tick={{ fontSize: 10, fill: "hsl(var(--muted-foreground))" }}
                width={40}
              />
              <Tooltip
                contentStyle={{
                  background: "hsl(var(--card))",
                  border: "1px solid hsl(var(--border))",
                  borderRadius: 8,
                  fontSize: 12,
                }}
                formatter={(value, name) =>
                  name === "Revenue" ? [money(Number(value)), name] : [`${Number(value)}%`, name]
                }
              />
              <Legend wrapperStyle={{ fontSize: 11 }} />
              <Bar
                yAxisId="rev"
                dataKey="revenue"
                name="Revenue"
                fill="hsl(var(--primary))"
                radius={[3, 3, 0, 0]}
                opacity={0.85}
              />
              <Line yAxisId="mgn" dataKey="gross" name="Gross margin" stroke="#10b981" strokeWidth={2} dot={false} />
              <Line yAxisId="mgn" dataKey="operating" name="Operating margin" stroke="#3b82f6" strokeWidth={2} dot={false} />
              <Line yAxisId="mgn" dataKey="net" name="Net margin" stroke="#D4A017" strokeWidth={2} dot={false} />
            </ComposedChart>
          </ResponsiveContainer>
        </div>
      </CardContent>
    </Card>
  );
}
