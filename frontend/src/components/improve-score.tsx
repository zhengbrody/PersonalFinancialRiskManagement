"use client";

/**
 * What weighs on the score, taken from the score response the page already
 * holds. No model and no new numbers: each row quotes a real gap and links to
 * Copilot (question ready, not sent), Holdings or the stress test. The rows are
 * ranked only when the data is good enough to rank them.
 */

import Link from "next/link";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import type { ScoreResponse } from "@/lib/schemas";
import { tickerLabel } from "@/lib/crypto-assets";

type Lever = { key: string; sev: number; title: string; detail: string; q: string };

const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : undefined);
const pct0 = (v: number) => `${(v * 100).toFixed(0)}%`;

/** Build the ranked levers from real gaps. Pure + deterministic. */
export function buildLevers(score: ScoreResponse): Lever[] {
  const m = score.metrics;
  const c = score.concentration;
  const rt = (score.risk_target ?? {}) as Record<string, unknown>;
  const targetVol = num(rt.annual_volatility);
  const targetBeta = num(rt.beta);
  const profile = typeof rt.label === "string" ? rt.label : "your profile";

  const vol = num(m.annual_volatility);
  const beta = num(m.beta_to_benchmark);
  const sharpe = num(m.sharpe_ratio);
  const leverage = num(m.leverage);
  const topName = num(c?.top_holding_weight) ?? 0;
  const topSector = num(c?.top_sector_weight) ?? 0;

  const levers: Lever[] = [];

  if (c?.top_holding_ticker && topName > 0.25) {
    levers.push({
      key: "concentration",
      sev: topName > 0.45 ? 3 : topName > 0.35 ? 2 : 1,
      title: "One holding is a large share",
      detail: `${tickerLabel(c.top_holding_ticker)} is ${pct0(topName)} of your holdings, so a bad day for it is a bad day for the whole account. Test a change of your own to see how much holding less would matter.`,
      q: `How does holding this much ${c.top_holding_ticker} affect my risk?`,
    });
  }
  if (c?.top_sector && topSector > 0.5) {
    levers.push({
      key: "sector",
      sev: topSector > 0.65 ? 3 : 2,
      title: "One sector is more than half",
      detail: `${c.top_sector} is ${pct0(topSector)} of your holdings. Stocks in one sector often fall together.`,
      q: `How does having this much in ${c.top_sector} affect my risk?`,
    });
  }
  if (vol != null && targetVol && vol > targetVol * 1.15) {
    levers.push({
      key: "vol",
      sev: vol > targetVol * 1.5 ? 3 : 2,
      title: "Your account swings more than you planned",
      detail: `Yearly swings of about ${pct0(vol)} (volatility) are above the ${pct0(targetVol)} target for "${profile}".`,
      q: "What makes my portfolio swing so much?",
    });
  }
  if (beta != null && targetBeta && beta > targetBeta * 1.2) {
    levers.push({
      key: "beta",
      sev: 1,
      title: "It moves more with the market than you planned",
      detail: `A beta of ${beta.toFixed(2)} against your ${targetBeta.toFixed(2)} target: when the market moves 1%, your holdings have moved about ${beta.toFixed(2)}%.`,
      q: "What does my portfolio's beta mean for me?",
    });
  }
  if (sharpe != null && sharpe < 0.5) {
    levers.push({
      key: "sharpe",
      sev: sharpe < 0 ? 2 : 1,
      title: "Little return for the risk",
      detail: `Today's mix has a Sharpe ratio of ${sharpe.toFixed(2)} over the past prices we used: it swung a lot for what it returned.`,
      q: "Why is my Sharpe ratio low?",
    });
  }
  if (leverage != null && leverage > 1.05) {
    levers.push({
      key: "margin",
      sev: leverage > 1.5 ? 3 : 2,
      title: "Your loan makes every move bigger",
      detail: `You hold ${leverage.toFixed(2)} times your own money, so each 1% move in your holdings is about ${leverage.toFixed(2)}% of what is yours. The loan also costs interest.`,
      q: "How does my margin affect my risk?",
    });
  }
  if (score.options?.flags?.length) {
    levers.push({
      key: "options",
      sev: 2,
      title: "Your options carry a warning",
      detail: `For example: ${score.options.flags[0].code.replaceAll("_", " ")}. Check the shares or cash behind what you sold.`,
      q: "What are the risks in my current option positions?",
    });
  }

  return levers.sort((a, b) => b.sev - a.sev).slice(0, 3);
}

export function ImproveScore({ score }: { score: ScoreResponse }) {
  const levers = buildLevers(score);
  if (levers.length === 0) return null;
  // No confidence block means unknown, and unknown is not good enough to rank.
  const ranked = score.data_confidence?.directional_allowed === true;

  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-base">What weighs on this score</CardTitle>
        <CardDescription>
          {ranked
            ? "Biggest first, calculated from your own numbers."
            : "Not ranked: some data is missing, so we cannot say which matters most. Check your holdings first."}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {levers.map((l, i) => (
          <div key={l.key} className="rounded-lg border border-border bg-muted/20 p-3">
            <div className="flex items-baseline gap-2">
              {ranked && (
                <span className="font-mono text-xs text-muted-foreground">{i + 1}</span>
              )}
              <p className="font-medium">{l.title}</p>
            </div>
            <p className="mt-1 text-sm text-muted-foreground">{l.detail}</p>
            <div className="mt-2 flex flex-wrap gap-3 text-sm">
              <Link
                href={`/copilot?q=${encodeURIComponent(l.q)}`}
                className="ui-link text-primary hover:underline"
              >
                Ask Copilot
              </Link>
              <Link href="/portfolios" className="ui-link text-muted-foreground hover:underline">
                Edit holdings
              </Link>
              <Link href="/analyze?view=stress#test-a-change" className="ui-link text-muted-foreground hover:underline">
                Test a change
              </Link>
            </div>
          </div>
        ))}
        <p className="text-xs text-muted-foreground">
          Educational, not a recommendation to buy or sell.
        </p>
      </CardContent>
    </Card>
  );
}
