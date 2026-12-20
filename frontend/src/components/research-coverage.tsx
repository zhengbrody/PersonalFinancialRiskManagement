"use client";

/**
 * Where every figure on the research page came from, how recent it is, and why
 * any of them is missing. The page shows its one confidence above this list.
 */

import { Skeleton } from "@/components/ui/skeleton";
import { type CoverageField, type ResearchCoverage, useResearchCoverage } from "@/lib/queries";

const FIELD_LABEL: Record<string, string> = {
  company_profile: "Company profile",
  price: "Price",
  technicals: "Price momentum",
  profit_margins: "Profit margins",
  return_on_equity: "Return on equity",
  revenue_growth: "Revenue growth",
  valuation_pe: "P/E",
  forward_pe: "Forward P/E",
  analyst_estimates: "Analyst targets",
  institutional_ownership: "Institutional ownership",
  insider_activity: "Insider trades",
  news: "News",
  income_statement_quarterly: "Quarterly income statement",
  balance_sheet_quarterly: "Quarterly balance sheet",
  cashflow_statement_quarterly: "Quarterly cash flow",
  earnings_history: "Past earnings",
  earnings_estimates: "Earnings estimates",
  transcripts: "Earnings call transcripts",
  dcf_assumptions: "Valuation assumptions",
};

const REASON_TEXT: Record<string, string> = {
  provider_error: "could not be loaded, try again later",
  rate_limited: "could not be loaded, try again later",
  insufficient_history: "not enough history",
  not_applicable: "does not apply to this security",
  synthetic_demo: "sample input",
};

export function ResearchCoverageList({ ticker }: { ticker: string }) {
  const coverage = useResearchCoverage(ticker);
  if (coverage.isLoading) return <Skeleton className="h-24 w-full" />;
  if (!coverage.data) {
    return (
      <p className="text-sm text-muted-foreground">
        The list of sources could not be loaded. Try again in a moment.
      </p>
    );
  }
  return (
    <div className="space-y-4">
      <p className="text-sm text-muted-foreground">
        Figures marked &ldquo;key&rdquo; matter most.
      </p>
      {groupRows(coverage.data).map(([group, rows]) => (
        <div key={group}>
          <h3 className="mb-1 text-sm font-semibold">{group}</h3>
          <ul className="divide-y divide-border overflow-hidden rounded-md border border-border">
            {rows.map((r) => (
              <CoverageRow key={r.field} row={r} />
            ))}
          </ul>
        </div>
      ))}
    </div>
  );
}

function groupRows(data: ResearchCoverage): Array<[string, CoverageField[]]> {
  const by = new Map<string, CoverageField[]>();
  for (const row of [...data.fields, ...data.missing]) {
    const group = row.group ?? "Other";
    by.set(group, [...(by.get(group) ?? []), row]);
  }
  return [...by];
}

function CoverageRow({ row }: { row: CoverageField }) {
  const present = (row.coverage ?? 0) > 0;
  const from = row.source_type === "derived" ? "Calculated" : (row.label ?? row.source);
  return (
    <li className="flex flex-wrap items-center gap-x-2 gap-y-1 px-3 py-2 text-sm">
      <span className={present ? "font-medium" : "text-muted-foreground"}>
        {FIELD_LABEL[row.field] ?? row.field.replace(/_/g, " ")}
      </span>
      {row.critical && (
        <span className="rounded border border-border px-1 text-xs text-muted-foreground">key</span>
      )}
      <span className="ml-auto text-xs text-muted-foreground">
        {present ? (
          <>
            {from}
            {row.as_of && `, to ${row.as_of.slice(0, 10)}`}
            {row.stale && (
              <span className="text-amber-700 dark:text-amber-300">, not refreshed yet</span>
            )}
          </>
        ) : (
          <span className="text-amber-700 dark:text-amber-300">
            Missing: {REASON_TEXT[row.missing_reason ?? ""] ?? "not available"}
          </span>
        )}
      </span>
    </li>
  );
}
