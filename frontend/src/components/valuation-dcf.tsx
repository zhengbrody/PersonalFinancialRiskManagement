"use client";

/**
 * What the shares would be worth if the assumptions held (a discounted cash flow
 * model). The server does all the arithmetic, also after an assumption changes.
 */

import { useEffect, useState } from "react";
import {
  Bar,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { DetailSection } from "@/components/ui/detail-section";
import { Skeleton } from "@/components/ui/skeleton";
import { MissingData, missingText } from "@/components/research-missing";
import { day, pct } from "@/lib/account-format";
import { useDcf, type DcfOutput } from "@/lib/queries";
import { axisMoney, money } from "@/lib/research-format";

// How an assumption was set, in the order a reader should trust it.
const BASIS: Record<string, { text: string; tone: string }> = {
  reported: { text: "reported", tone: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300" },
  derived: { text: "calculated", tone: "bg-sky-500/15 text-sky-700 dark:text-sky-300" },
  default: { text: "typical value", tone: "bg-amber-500/15 text-amber-700 dark:text-amber-300" },
  user_override: { text: "yours", tone: "bg-primary/15 text-primary" },
  unavailable: { text: "missing", tone: "bg-red-500/15 text-red-700 dark:text-red-300" },
};

function Basis({ type }: { type: string }) {
  const basis = BASIS[type];
  if (!basis) return null;
  return (
    <span className={`rounded px-1 py-px text-[0.6875rem] font-medium ${basis.tone}`}>
      {basis.text}
    </span>
  );
}

type Editor = {
  base_revenue: string;
  wacc: string;
  terminal_growth: string;
  tax_rate: string;
  revenue_growth: string;
  operating_margin: string;
  da_pct_revenue: string;
  capex_pct_revenue: string;
  nwc_pct_revenue: string;
  net_debt: string;
  diluted_shares: string;
  projection_years: string;
};

export function ValuationDcf({
  ticker,
  data,
}: {
  ticker: string | null;
  data?: DcfOutput;
}) {
  const dcf = useDcf();
  const { mutate } = dcf;
  const [edit, setEdit] = useState<Editor | null>(null);

  // The page's one fetch brings the first valuation; without it, ask for it.
  useEffect(() => {
    if (ticker && !data) mutate({ ticker });
    setEdit(null);
  }, [ticker, data, mutate]);

  // Fill the form once from the first assumptions. A recalculation wins over
  // the valuation that came with the page.
  const out = dcf.data?.dcf ?? data;
  useEffect(() => {
    if (out && edit === null) {
      const i = out.inputs;
      setEdit({
        base_revenue: whole(i.base_revenue.value),
        wacc: percent(i.wacc.value),
        terminal_growth: percent(i.terminal_growth.value),
        tax_rate: percent(i.tax_rate.value),
        revenue_growth: percent(i.revenue_growth[0]?.value),
        operating_margin: percent(i.operating_margin[0]?.value),
        da_pct_revenue: percent(i.da_pct_revenue.value),
        capex_pct_revenue: percent(i.capex_pct_revenue.value),
        nwc_pct_revenue: percent(i.nwc_pct_revenue.value),
        net_debt: whole(i.net_debt.value),
        diluted_shares: whole(i.diluted_shares.value),
        projection_years: String(i.projection_years),
      });
    }
  }, [out, edit]);

  if (!ticker) return null;
  if (dcf.isPending && !out) return <DcfSkeleton />;
  if (dcf.isError && !out) {
    return (
      <p className="text-sm text-muted-foreground">
        The valuation could not be loaded. Try again in a moment.
      </p>
    );
  }
  if (!out || !edit) return <DcfSkeleton />;

  function recalc() {
    if (!ticker || !edit) return;
    const growth = ratio(edit.revenue_growth);
    mutate({
      ticker,
      overrides: {
        base_revenue: entered(edit.base_revenue),
        wacc: ratio(edit.wacc),
        terminal_growth: ratio(edit.terminal_growth),
        tax_rate: ratio(edit.tax_rate),
        revenue_growth: growth === undefined ? undefined : [growth],
        operating_margin: ratio(edit.operating_margin),
        da_pct_revenue: ratio(edit.da_pct_revenue),
        capex_pct_revenue: ratio(edit.capex_pct_revenue),
        nwc_pct_revenue: ratio(edit.nwc_pct_revenue),
        net_debt: entered(edit.net_debt),
        diluted_shares: entered(edit.diluted_shares),
        projection_years: entered(edit.projection_years),
      },
    });
  }

  return (
    <div className="space-y-5">
      {out.valid ? (
        <>
          <ScenarioRange out={out} />
          <ProjectionChart out={out} />
        </>
      ) : (
        <div className="space-y-2 text-sm">
          <p className="font-medium">The model gives no value with these figures.</p>
          {out.warnings.map((w) => (
            <p key={w} className="text-muted-foreground">
              {w}
            </p>
          ))}
          <p className="text-muted-foreground">Change the assumptions below to get one.</p>
        </div>
      )}
      <MissingData items={out.inputs.missing_data.map(missingText)} />
      <div className="border-b border-border">
        <DetailSection title="Change the assumptions" fact={assumptionsFact(out)}>
          <AssumptionEditor
            out={out}
            edit={edit}
            setEdit={setEdit}
            onApply={recalc}
            pending={dcf.isPending}
            failed={dcf.isError}
          />
        </DetailSection>
        {out.valid && (
          <>
            <DetailSection title="From company value to share price" fact={money(out.implied_value_per_share)}>
              <EquityBridge out={out} />
            </DetailSection>
            {out.inputs.wacc_breakdown.length > 0 && (
              <DetailSection title="Discount rate" fact={pct(out.inputs.wacc.value)}>
                <DiscountRate out={out} />
              </DetailSection>
            )}
            {out.sensitivity.map((s) => (
              <DetailSection key={s.title} title={s.title} fact={rangeFact(s)}>
                <SensitivityTable s={s} />
              </DetailSection>
            ))}
          </>
        )}
        {out.historical.length > 0 && (
          <DetailSection
            title="Past results behind the forecast"
            fact={`${out.historical.length} ${out.historical.length === 1 ? "year" : "years"}`}
          >
            <PastResults out={out} />
          </DetailSection>
        )}
      </div>
    </div>
  );
}

// An unknown figure is an empty field, and an empty field is not sent.
const whole = (v: number | null | undefined) => (v == null ? "" : String(Math.round(v)));
const percent = (v: number | null | undefined) => (v == null ? "" : (v * 100).toFixed(1));

function entered(text: string): number | undefined {
  const n = Number(text);
  return text.trim() === "" || !Number.isFinite(n) ? undefined : n;
}

function ratio(text: string): number | undefined {
  const n = entered(text);
  return n === undefined ? undefined : n / 100;
}

function assumptionsFact(out: DcfOutput): string {
  const growth = out.inputs.revenue_growth[0]?.value;
  const margin = out.inputs.operating_margin[0]?.value;
  return `growth ${pct(growth)}, operating margin ${pct(margin)}`;
}

function rangeFact(s: DcfOutput["sensitivity"][number]): string {
  const all = s.values.flat().filter((v): v is number => v != null);
  return all.length > 0 ? `${money(Math.min(...all))} to ${money(Math.max(...all))}` : "no data";
}

function ScenarioRange({ out }: { out: DcfOutput }) {
  const by = Object.fromEntries(out.scenarios.map((s) => [s.name, s.implied_value_per_share]));
  const gap = out.upside_pct;
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-base">Value per share in our model</CardTitle>
        <CardDescription>
          {out.as_of ? `From results to ${day(out.as_of)}. ` : ""}
          It depends on the assumptions below.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Stat label="Price now" value={money(out.current_price)} />
          <Stat label="Low case" value={money(by.bear)} />
          <Stat label="Base case" value={money(by.base)} accent />
          <Stat label="High case" value={money(by.bull)} />
        </div>
        {gap != null && gap > -1 && (
          <p className="text-sm">
            The base case is {pct(Math.abs(gap))} {gap < 0 ? "below" : "above"} the price.
          </p>
        )}
      </CardContent>
    </Card>
  );
}

function AssumptionEditor({
  out,
  edit,
  setEdit,
  onApply,
  pending,
  failed,
}: {
  out: DcfOutput;
  edit: Editor;
  setEdit: (e: Editor) => void;
  onApply: () => void;
  pending: boolean;
  failed: boolean;
}) {
  const i = out.inputs;
  const field = (key: keyof Editor, label: string, basis: string | undefined, step = "0.1") => (
    <label className="flex flex-col justify-end gap-1 text-sm">
      <span className="text-xs text-muted-foreground">
        {label} {basis && <Basis type={basis} />}
      </span>
      <input
        type="number"
        inputMode="decimal"
        step={step}
        value={edit[key]}
        onChange={(e) => setEdit({ ...edit, [key]: e.target.value })}
        className="ui-control min-h-11 w-full rounded-md border border-border bg-background px-2 tabular-nums"
      />
    </label>
  );
  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        onApply();
      }}
    >
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
        {field("revenue_growth", "Revenue growth, % a year", i.revenue_growth[0]?.source_type)}
        {field("operating_margin", "Operating margin, %", i.operating_margin[0]?.source_type)}
        {field("tax_rate", "Tax rate, %", i.tax_rate.source_type)}
        {field("wacc", "Discount rate, %", i.wacc.source_type)}
        {field("terminal_growth", "Long-run growth, %", i.terminal_growth.source_type)}
        {field("projection_years", "Years to forecast", undefined, "1")}
        {field("base_revenue", "Latest revenue, $", i.base_revenue.source_type, "1000000")}
        {field("diluted_shares", "Number of shares", i.diluted_shares.source_type, "1000000")}
        {field("net_debt", "Debt minus cash, $", i.net_debt.source_type, "1000000")}
        {field("da_pct_revenue", "Depreciation, % of sales", i.da_pct_revenue.source_type)}
        {field("capex_pct_revenue", "Investment, % of sales", i.capex_pct_revenue.source_type)}
        {field("nwc_pct_revenue", "Working capital, % of sales", i.nwc_pct_revenue.source_type)}
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" disabled={pending}>
          {pending ? "Recalculating…" : "Recalculate"}
        </Button>
        {failed && (
          <p role="alert" className="text-sm text-muted-foreground">
            The valuation could not be recalculated. The figures shown are the earlier ones.
          </p>
        )}
      </div>
    </form>
  );
}

function ProjectionChart({ out }: { out: DcfOutput }) {
  const data = out.projections.map((p) => ({
    year: `Year ${p.year}`,
    revenue: p.revenue,
    fcf: p.fcf,
  }));
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-base">Projected revenue and free cash flow</CardTitle>
      </CardHeader>
      <CardContent>
        <div className="h-56 w-full">
          <ResponsiveContainer width="100%" height="100%">
            <ComposedChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
              <XAxis dataKey="year" tick={{ fontSize: 11, fill: "hsl(var(--muted-foreground))" }} />
              <YAxis
                tick={{ fontSize: 11, fill: "hsl(var(--muted-foreground))" }}
                tickFormatter={axisMoney}
                width={52}
              />
              <Tooltip
                contentStyle={{
                  background: "hsl(var(--card))",
                  border: "1px solid hsl(var(--border))",
                  borderRadius: 8,
                  fontSize: 12,
                }}
                formatter={(value, name) => [money(Number(value)), name]}
              />
              <Bar dataKey="revenue" name="Revenue" fill="hsl(var(--primary))" radius={[3, 3, 0, 0]} opacity={0.85} />
              <Line dataKey="fcf" name="Free cash flow" stroke="#D4A017" strokeWidth={2} dot={false} />
            </ComposedChart>
          </ResponsiveContainer>
        </div>
      </CardContent>
    </Card>
  );
}

function SensitivityTable({ s }: { s: DcfOutput["sensitivity"][number] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[460px] text-right text-sm tabular-nums">
        <thead>
          <tr className="text-xs text-muted-foreground">
            <th scope="col" className="py-1.5 text-left font-medium">
              {s.row_label} down, {s.col_label.toLowerCase()} across
            </th>
            {s.cols.map((c) => (
              <th key={c} scope="col" className="pl-3 font-medium">
                {pct(c)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {s.rows.map((r, i) => (
            <tr key={r} className="border-t border-border/40">
              <th scope="row" className="py-1.5 text-left font-medium">
                {pct(r)}
              </th>
              {s.values[i].map((v, j) => (
                <td key={j} className="pl-3">{money(v)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const num = (v: number | null | undefined, d = 0) =>
  v == null || !Number.isFinite(v) ? "—" : v.toLocaleString(undefined, { maximumFractionDigits: d });

function EquityBridge({ out }: { out: DcfOutput }) {
  const rows: Array<[string, string]> = [
    ["Value of the whole company", money(out.enterprise_value)],
    ["Plus cash", money(out.cash)],
    ["Plus short-term investments", money(out.short_term_investments)],
    ["Minus debt", money(out.total_debt)],
    ["Minus minority interest", money(out.minority_interest)],
    ["Value of the shares", money(out.equity_value)],
    ["Divided by the number of shares", num(out.diluted_shares)],
  ];
  return (
    <table className="w-full text-sm tabular-nums">
      <tbody>
        {rows.map(([label, value]) => (
          <tr key={label} className="border-b border-border/40">
            <td className="py-1.5 text-muted-foreground">{label}</td>
            <td className="py-1.5 text-right font-medium">{value}</td>
          </tr>
        ))}
        <tr>
          <td className="py-1.5 font-semibold">Value per share</td>
          <td className="py-1.5 text-right font-semibold">{money(out.implied_value_per_share)}</td>
        </tr>
      </tbody>
    </table>
  );
}

const RATE_PARTS: Record<string, { label: string; show: (v: number | null | undefined) => string }> = {
  risk_free_rate: { label: "10-year Treasury yield", show: pct },
  beta: { label: "Beta", show: (v) => num(v, 2) },
  market_risk_premium: { label: "Extra return expected from stocks", show: pct },
  cost_of_equity: { label: "Return shareholders expect", show: pct },
  cost_of_debt: { label: "Interest rate on the debt", show: pct },
  equity_value: { label: "Market value of the shares", show: money },
  total_debt: { label: "Debt", show: money },
  pct_equity: { label: "Part funded by shareholders", show: pct },
  pct_debt: { label: "Part funded by debt", show: pct },
  tax_rate: { label: "Tax rate", show: pct },
  wacc: { label: "Discount rate (WACC)", show: pct },
};

/** The parts of the discount rate, each with where it came from. */
function DiscountRate({ out }: { out: DcfOutput }) {
  return (
    <table className="w-full text-sm tabular-nums">
      <tbody>
        {out.inputs.wacc_breakdown.map((a) => {
          const part = RATE_PARTS[a.name];
          if (!part) return null;
          return (
            <tr
              key={a.name}
              className={`border-b border-border/40 ${a.name === "wacc" ? "font-semibold" : ""}`}
            >
              <td className="py-1.5">
                {part.label} <Basis type={a.source_type} />
              </td>
              <td className="py-1.5 text-right font-medium">{part.show(a.value)}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

/** The reported years the forecast starts from, oldest first. */
function PastResults({ out }: { out: DcfOutput }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[680px] text-right text-sm tabular-nums">
        <thead>
          <tr className="text-xs text-muted-foreground">
            <th scope="col" className="py-1.5 text-left font-medium">Year</th>
            <th scope="col" className="font-medium">Revenue</th>
            <th scope="col" className="font-medium">Growth</th>
            <th scope="col" className="font-medium">Operating profit</th>
            <th scope="col" className="font-medium">Margin</th>
            <th scope="col" className="font-medium">Tax rate</th>
            <th scope="col" className="font-medium">Depreciation</th>
            <th scope="col" className="font-medium">Investment</th>
            <th scope="col" className="font-medium">Working capital</th>
          </tr>
        </thead>
        <tbody>
          {out.historical.map((r) => (
            <tr key={r.fiscal_year ?? r.fiscal_date} className="border-t border-border/40">
              <td className="py-1.5 text-left font-medium">{r.fiscal_year ?? "—"}</td>
              <td>{money(r.revenue)}</td>
              <td>{pct(r.revenue_growth)}</td>
              <td>{money(r.ebit)}</td>
              <td>{pct(r.ebit_margin)}</td>
              <td>{pct(r.tax_pct_ebit)}</td>
              <td>{pct(r.da_pct_sales)}</td>
              <td>{pct(r.capex_pct_sales)}</td>
              <td>{pct(r.nwc_pct_sales)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Stat({ label, value, accent }: { label: string; value: string; accent?: boolean }) {
  return (
    <div>
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className={`font-semibold tabular-nums ${accent ? "text-primary" : ""}`}>{value}</p>
    </div>
  );
}

function DcfSkeleton() {
  return (
    <Card>
      <CardContent className="space-y-3 py-6">
        <Skeleton className="h-5 w-40" />
        <Skeleton className="h-20 w-full" />
        <Skeleton className="h-40 w-full" />
      </CardContent>
    </Card>
  );
}
