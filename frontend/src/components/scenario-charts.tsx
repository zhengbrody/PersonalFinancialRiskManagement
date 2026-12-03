"use client";

/**
 * The two deterministic "what could happen" reads, shared by the Analyze
 * workspace and the legacy /scenarios route so there is one copy of each:
 *
 *   - MarketMoveSweep: projected portfolio P&L across a −30%…+30% market move
 *     (first-order, from each holding's market beta).
 *   - EfficientFrontierChart: the book plotted against the best historical
 *     risk/return trade-offs available from its own holdings.
 *
 * Neither involves an LLM. Both describe a model over price history, so each
 * carries its own provenance line.
 */

import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ReferenceLine,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { DataProvenance } from "@/components/data-provenance";
import type { EfficientFrontier, Scenarios } from "@/lib/queries";

const AXIS = "hsl(var(--muted-foreground))";
const GRID = "hsl(var(--border))";

export function MarketMoveSweep({ data }: { data: Scenarios }) {
  const rows = data.scenarios.map((s) => ({
    label: `${s.shock_pct > 0 ? "+" : ""}${Math.round(s.shock_pct * 100)}%`,
    pnl: s.pnl_pct * 100,
    value: s.portfolio_value,
  }));
  const crash = data.scenarios.find(
    (s) => Math.round(s.shock_pct * 100) === -30,
  );

  return (
    <div className="space-y-4">
      {crash && (
        <div className="rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm">
          In a <span className="font-medium">−30% market crash</span>, this
          model projects your portfolio at{" "}
          <span className="font-semibold text-destructive">
            {(crash.pnl_pct * 100).toFixed(1)}%
          </span>{" "}
          (≈ {money(crash.portfolio_value)} from {money(data.total_value)}).
          The estimate scales each holding by its market beta, assuming a
          beta of one where it cannot be estimated; it is not a forecast.
        </div>
      )}
      <div
        style={{ width: "100%", height: 260 }}
        role="img"
        aria-label="Scenario P&L"
        data-testid="scenario-chart"
      >
        <ResponsiveContainer width="100%" height="100%">
          <BarChart
            data={rows}
            margin={{ top: 8, right: 8, left: 0, bottom: 0 }}
          >
            <CartesianGrid
              stroke={GRID}
              strokeDasharray="3 3"
              vertical={false}
            />
            <XAxis
              dataKey="label"
              stroke={AXIS}
              tick={{ fontSize: 11, fill: AXIS }}
              tickLine={false}
              axisLine={{ stroke: GRID }}
            />
            <YAxis
              stroke={AXIS}
              tick={{ fontSize: 11, fill: AXIS }}
              width={44}
              tickFormatter={(v) => `${v}%`}
              tickLine={false}
              axisLine={false}
            />
            <ReferenceLine y={0} stroke={GRID} />
            <Tooltip
              content={ScenarioTip}
              cursor={{ fill: "hsl(var(--muted))" }}
            />
            <Bar dataKey="pnl" radius={[3, 3, 0, 0]} isAnimationActive={false}>
              {rows.map((r, i) => (
                <Cell
                  key={i}
                  fill={r.pnl >= 0 ? "hsl(142 71% 45%)" : "hsl(0 72% 51%)"}
                />
              ))}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
      <DataProvenance
        asOf={data.as_of}
        source="Beta-scaled stress on price history"
        observations={data.observations}
      />
    </div>
  );
}

type TipProps = {
  active?: boolean;
  payload?: ReadonlyArray<{
    payload?: { label?: string; pnl?: number; value?: number };
  }>;
};

function ScenarioTip(props: TipProps) {
  const p = props.payload?.[0]?.payload;
  if (!props.active || !p) return null;
  return (
    <div className="rounded-md border border-border bg-card px-3 py-2 text-xs shadow-sm">
      <p className="text-muted-foreground">Market {p.label}</p>
      <p className="font-mono text-foreground">
        P&amp;L {p.pnl != null ? `${p.pnl.toFixed(1)}%` : "—"}
      </p>
      {p.value != null && (
        <p className="font-mono text-foreground">{money(p.value)}</p>
      )}
    </div>
  );
}

export function EfficientFrontierChart({ data }: { data: EfficientFrontier }) {
  const curve = data.frontier.map((p) => ({ x: p.vol * 100, y: p.ret * 100 }));
  const mine = [{ x: data.current.vol * 100, y: data.current.ret * 100 }];
  return (
    <div className="space-y-2">
      <div
        style={{ width: "100%", height: 280 }}
        role="img"
        aria-label="Efficient frontier"
        data-testid="frontier-chart"
      >
        <ResponsiveContainer width="100%" height="100%">
          <ScatterChart margin={{ top: 8, right: 12, left: 0, bottom: 8 }}>
            <CartesianGrid stroke={GRID} strokeDasharray="3 3" />
            <XAxis
              type="number"
              dataKey="x"
              name="Volatility"
              stroke={AXIS}
              tick={{ fontSize: 11, fill: AXIS }}
              tickFormatter={(v) => `${v.toFixed(0)}%`}
              tickLine={false}
              axisLine={{ stroke: GRID }}
              label={{
                value: "Risk (annual vol)",
                position: "insideBottom",
                offset: -4,
                fontSize: 11,
                fill: AXIS,
              }}
            />
            <YAxis
              type="number"
              dataKey="y"
              name="Return"
              stroke={AXIS}
              tick={{ fontSize: 11, fill: AXIS }}
              tickFormatter={(v) => `${v.toFixed(0)}%`}
              width={44}
              tickLine={false}
              axisLine={false}
            />
            <Tooltip cursor={{ strokeDasharray: "3 3" }} />
            <Scatter
              name="Frontier"
              data={curve}
              fill="hsl(var(--primary))"
              line
              isAnimationActive={false}
            />
            <Scatter
              name="Your portfolio"
              data={mine}
              fill="hsl(var(--foreground))"
              shape="diamond"
              isAnimationActive={false}
            />
          </ScatterChart>
        </ResponsiveContainer>
      </div>
      <p className="text-xs leading-relaxed text-muted-foreground">
        The curve is built from how these holdings behaved in the sampled
        history. Past trade-offs do not carry forward reliably, so read it as a
        description of the past, not a target.
      </p>
      <DataProvenance
        asOf={data.as_of}
        source="Mean-variance optimization on price history"
        observations={data.observations}
      />
    </div>
  );
}

function money(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return "—";
  const abs = Math.abs(v);
  if (abs >= 1e9) return `$${(v / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `$${(v / 1e6).toFixed(2)}M`;
  return `$${v.toLocaleString(undefined, { maximumFractionDigits: 0 })}`;
}
