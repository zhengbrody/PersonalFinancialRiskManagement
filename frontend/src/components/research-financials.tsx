"use client";

/**
 * Reported results: how the last quarters moved, and each quarter as a table.
 * Every figure comes from the server.
 */

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { MissingData, missingText } from "@/components/research-missing";
import { pct, signedPct } from "@/lib/account-format";
import { useResearchFinancials, type ResearchFactPack } from "@/lib/queries";
import { money } from "@/lib/research-format";

export function ResearchFinancials({
  ticker,
  data,
}: {
  ticker: string | null;
  data?: ResearchFactPack;
}) {
  // `data` comes from the page's one fetch; without it this section asks itself.
  const q = useResearchFinancials(data ? null : ticker);

  if (!ticker && !data) return null;
  if (!data) {
    if (q.isLoading) {
      return (
        <Card>
          <CardContent className="space-y-3 py-6">
            <Skeleton className="h-5 w-48" />
            <Skeleton className="h-24 w-full" />
            <Skeleton className="h-40 w-full" />
          </CardContent>
        </Card>
      );
    }
    if (q.isError || !q.data) {
      return (
        <p className="text-sm text-muted-foreground">
          The company&apos;s results could not be loaded. Try again in a moment.
        </p>
      );
    }
  }

  const fp = data ?? q.data!.fact_pack;
  const short = fp.provenance.flatMap((p) => p.note ?? []);
  const gaps = fp.missing_data
    .filter((m) => m.reason !== "insufficient_history") // the note says it better
    .map(missingText);
  return (
    <div className="space-y-5">
      <Trend fp={fp} />
      <QuarterTable fp={fp} />
      <MissingData items={[...short, ...gaps]} />
    </div>
  );
}

function Trend({ fp }: { fp: ResearchFactPack }) {
  const t = fp.trend;
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-base">How results moved</CardTitle>
        <CardDescription>
          {fp.quarters.length > 0 ? `Latest quarter ${fp.quarters[0].period}` : "No quarter reported"}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="grid grid-cols-2 gap-x-6 gap-y-3 text-sm sm:grid-cols-4">
          <Field label="Revenue, last 12 months" value={money(t.ttm_revenue)} />
          <Field label="EPS, last 12 months" value={money(t.ttm_eps)} />
          <Field label="Revenue in a year" value={signedPct(t.revenue_yoy)} />
          <Field label="Revenue in a quarter" value={signedPct(t.revenue_qoq)} />
          <Field label="EPS in a year" value={signedPct(t.eps_yoy)} />
          <Field label="Net income in a year" value={signedPct(t.net_income_yoy)} />
          <Field label="Gross margin in a year" value={points(t.gross_margin_delta_yoy)} />
          <Field label="Net margin in a year" value={points(t.net_margin_delta_yoy)} />
        </div>
        {t.flags.length > 0 && (
          <ul className="list-disc space-y-1 pl-4 text-sm text-muted-foreground">
            {t.flags.map((f) => (
              <li key={f}>{f}</li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

function QuarterTable({ fp }: { fp: ResearchFactPack }) {
  if (fp.quarters.length === 0) return null;
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-base">Quarter by quarter</CardTitle>
        <CardDescription>Newest first</CardDescription>
      </CardHeader>
      <CardContent className="overflow-x-auto">
        <table className="w-full min-w-[560px] text-right text-sm tabular-nums">
          <thead>
            <tr className="border-b border-border text-xs text-muted-foreground">
              <th scope="col" className="py-1.5 text-left font-medium">Quarter</th>
              <th scope="col" className="font-medium">Revenue</th>
              <th scope="col" className="font-medium">Gross margin</th>
              <th scope="col" className="font-medium">Operating margin</th>
              <th scope="col" className="font-medium">Net margin</th>
              <th scope="col" className="font-medium">EPS</th>
            </tr>
          </thead>
          <tbody>
            {fp.quarters.map((q) => (
              <tr key={q.period} className="border-b border-border/40">
                <td className="py-1.5 text-left font-medium">{q.period}</td>
                <td>{money(q.revenue)}</td>
                <td>{pct(q.gross_margin)}</td>
                <td>{pct(q.operating_margin)}</td>
                <td>{pct(q.net_margin)}</td>
                <td>{money(q.eps)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </CardContent>
    </Card>
  );
}

/** A change between two percentages is in points, not percent. */
function points(change: number | null | undefined): string {
  return signedPct(change).replace("%", " pts");
}

function Field({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="font-medium tabular-nums">{value}</p>
    </div>
  );
}
