/**
 * "Risk outlook": what a bad day, week or month could cost, and how far the
 * account is from a margin call. Every figure comes from the backend
 * (`risk_outlook`); this only words and formats it.
 */

import { Badge, type BadgeTone } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Kpi } from "@/components/ui/kpi";
import { LearnHint } from "@/components/learn-hint";
import type { RiskOutlook } from "@/lib/schemas";

type Swing = RiskOutlook["swings"][number];
type Margin = RiskOutlook["margin"];

const usd = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  maximumFractionDigits: 0,
});
const pct = (fraction: number) => `${(fraction * 100).toFixed(1)}%`;

const PERIOD: Record<Swing["horizon_days"], string> = { 1: "day", 5: "week", 21: "month" };

const NO_SWINGS: Record<NonNullable<RiskOutlook["swings_unavailable_reason"]>, string> = {
  missing_history:
    "Some holdings don't have enough price history, so an estimate would leave part of your portfolio out.",
  options:
    "Your options make up too much of this account for an estimate that can't include them.",
  thin_equity:
    "After your margin loan, too little of the account is your own money for this estimate to be reliable.",
  low_confidence: "There isn't enough reliable price history for your holdings to estimate this yet.",
};

const NO_MARGIN_ESTIMATE: Record<NonNullable<Margin["unavailable_reason"]>, string> = {
  options:
    "You hold option contracts, which follow their own margin rules, so we can't estimate this reliably. Check your broker's margin page.",
  unpriced_holdings:
    "Some holdings have no usable price, so we can't estimate this reliably. Check your broker's margin page.",
  not_marginable:
    "Some holdings, such as crypto or inverse funds, usually can't back a margin loan, so we can't estimate this reliably. Check your broker's margin page.",
};

const MARGIN_BADGE: Record<Margin["status"], { label: string; tone: BadgeTone }> = {
  none: { label: "No loan", tone: "neutral" },
  covered_by_cash: { label: "Covered by cash", tone: "success" },
  comfortable: { label: "Comfortable", tone: "success" },
  tight: { label: "Tight", tone: "warning" },
  call_risk: { label: "Close", tone: "danger" },
  bad_month_reaches: { label: "Within a bad month", tone: "danger" },
  below_line: { label: "Margin call likely", tone: "danger" },
  unavailable: { label: "Can't estimate", tone: "neutral" },
};

function marginText(margin: Margin): string {
  switch (margin.status) {
    case "none":
      return "This portfolio has no margin loan saved, so there is no loan for a broker to call.";
    case "covered_by_cash":
      return "Your cash covers your margin loan, so falling prices alone should not trigger a margin call on this estimate.";
    case "below_line":
      return "On this estimate the account is already at or past the point where a margin call is likely. Check your broker's margin page for the real figure.";
    case "unavailable":
      return margin.unavailable_reason
        ? NO_MARGIN_ESTIMATE[margin.unavailable_reason]
        : "We can't estimate this reliably right now.";
    default:
      return margin.decline_to_call_pct == null
        ? "We can't estimate this reliably right now."
        : `Your holdings could fall about ${pct(margin.decline_to_call_pct)} together before reaching the point where a margin call is likely.`;
  }
}

function badMonthText(margin: Margin): string | null {
  if (margin.bad_month_decline_pct == null || margin.bad_month_reaches_line == null) return null;
  const fall = `The bad month above is roughly a ${pct(margin.bad_month_decline_pct)} fall in your holdings.`;
  return margin.bad_month_reaches_line
    ? `${fall} On this estimate, that would reach that point.`
    : `${fall} On this estimate, that would not reach that point, but a worse month could.`;
}

export function RiskOutlookCard({ outlook }: { outlook: RiskOutlook | null | undefined }) {
  if (!outlook) return null;
  const { margin } = outlook;
  const badge = MARGIN_BADGE[margin.status];
  const badMonth = badMonthText(margin);
  return (
    <Card data-testid="risk-outlook">
      <CardHeader className="pb-3">
        <CardTitle className="text-base">Risk outlook</CardTitle>
        <CardDescription>
          Estimates of what could happen, based on how your current holdings have moved. Not a
          forecast.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        <section className="space-y-2">
          <h3 className="text-sm font-medium">What could a bad day, week or month cost me?</h3>
          {outlook.swings.length > 0 ? (
            <>
              {outlook.excludes_options && (
                <p className="text-sm font-medium text-warning">
                  Stocks, funds and cash only. Your options are not included, and can lose money
                  much faster.
                </p>
              )}
              <div className="grid gap-3 sm:grid-cols-3">
                {outlook.swings.map((s) => (
                  <Kpi
                    key={s.horizon_days}
                    label={`Bad ${PERIOD[s.horizon_days]}`}
                    value={`−${usd.format(s.bad_usd)}`}
                    tone="bad"
                    delta={`−${pct(s.bad_pct)} · typical ±${usd.format(s.typical_usd)} (±${pct(s.typical_pct)})`}
                  />
                ))}
              </div>
              <p className="text-xs leading-relaxed text-muted-foreground">
                <b>Bad</b>: about 1 time in 20, the loss could be bigger than this.{" "}
                <b>Typical</b>: about 2 times in 3, the move up or down stays within this range.
                {outlook.basis_value != null &&
                  ` Percentages are of your own money (after any loan): ${usd.format(outlook.basis_value)}.`}
              </p>
            </>
          ) : (
            <p className="text-sm text-muted-foreground">
              {outlook.swings_unavailable_reason
                ? NO_SWINGS[outlook.swings_unavailable_reason]
                : "We can't estimate this reliably right now."}
            </p>
          )}
        </section>

        <section className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-medium">How far am I from a margin call?</h3>
            <Badge tone={badge.tone}>{badge.label}</Badge>
          </div>
          <p className="text-sm text-muted-foreground">{marginText(margin)}</p>
          {badMonth && <p className="text-sm text-muted-foreground">{badMonth}</p>}
          <LearnHint topic="margin-risk" label="How margin calls work" />
        </section>

        {outlook.notes.length > 0 && (
          <ul className="space-y-1 border-t border-border pt-3 text-xs leading-relaxed text-muted-foreground">
            {outlook.notes.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
