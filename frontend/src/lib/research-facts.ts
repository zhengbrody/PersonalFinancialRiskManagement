/**
 * The one fact each closed section of the research page shows. It is always a
 * figure from inside that section, or "no data".
 */

import { day, pct, signedPct } from "@/lib/account-format";
import type { ResearchBundle, ResearchCoverage } from "@/lib/queries";

type Figure = number | null | undefined;

const known = (value: Figure): value is number => value != null && Number.isFinite(value);
const fact = (...parts: (string | null)[]) => parts.filter(Boolean).join(", ") || "no data";

export function valuationFact(b: ResearchBundle): string {
  const pe = b.fact_pack?.valuation.pe;
  return fact(known(pe) ? `P/E ${pe.toFixed(1)}` : null, baseCase(b));
}

function baseCase(b: ResearchBundle): string | null {
  const gap = b.dcf?.valid ? b.dcf.upside_pct : null;
  if (!known(gap)) return null;
  if (gap <= -1) return "no positive value in the base case";
  if (Math.abs(gap) < 0.005) return "base case close to the price";
  return `base case ${pct(Math.abs(gap), 0)} ${gap < 0 ? "below" : "above"} the price`;
}

export function financialsFact(b: ResearchBundle): string {
  const growth = b.financials?.trend.revenue_yoy ?? b.fact_pack?.growth.revenue_growth_yoy;
  const margin = b.fact_pack?.quality.net_margin;
  return fact(
    known(growth) ? `revenue ${signedPct(growth)} in a year` : null,
    known(margin) ? `net margin ${pct(margin)}` : null,
  );
}

export function earningsFact(b: ResearchBundle): string {
  const latest = b.earnings?.periods[0];
  if (!latest) return fact();
  const surprise = latest.eps_beat == null ? null : latest.eps_surprise_pct;
  if (known(surprise)) {
    const missed = surprise < 0 ? "missed" : "beat";
    const by = pct(Math.abs(surprise));
    return fact(
      latest.period,
      by === "0.0%" ? "EPS met the estimate" : `EPS ${missed} the estimate by ${by}`,
    );
  }
  return fact(
    latest.period,
    known(latest.eps_yoy) ? `EPS ${signedPct(latest.eps_yoy)} in a year` : null,
  );
}

export function peersFact(b: ResearchBundle): string {
  // The group includes the company itself, so one value is no comparison.
  const measured = (b.peers?.percentiles ?? []).filter((p) => p.n > 1);
  const pe = measured.find((p) => p.metric === "pe");
  if (pe && known(pe.subject_value) && known(pe.peer_median)) {
    return `P/E ${pe.subject_value.toFixed(1)} against a median of ${pe.peer_median.toFixed(1)}`;
  }
  const peers = (b.peers?.rows ?? []).filter((r) => !r.is_subject).length;
  return fact(measured.length > 0 ? `${peers} similar companies` : null);
}

export function momentumFact(b: ResearchBundle): string {
  const m = b.fact_pack?.momentum;
  const gap = m?.pct_from_52w_high;
  const held = b.fact_pack?.ownership?.institutional_pct;
  return fact(
    m?.trend ?? null,
    known(gap)
      ? pct(gap) === "0.0%"
        ? "at its 52-week high"
        : `${pct(Math.abs(gap))} below its 52-week high`
      : known(held)
        ? `${pct(held, 0)} held by institutions`
        : null,
  );
}

export function newsFact(b: ResearchBundle): string {
  const items = b.news?.items ?? [];
  const latest = items
    .map((i) => i.published?.slice(0, 10) ?? "")
    .filter((d) => /^\d{4}-\d{2}-\d{2}$/.test(d))
    .sort()
    .at(-1);
  return fact(
    items.length > 0 ? `${items.length} ${items.length === 1 ? "item" : "items"}` : null,
    latest ? `latest ${day(latest)}` : null,
  );
}

export function pointsFact(b: ResearchBundle): string {
  const bull = b.thesis?.bull_case.length ?? 0;
  const bear = b.thesis?.bear_case.length ?? 0;
  return fact(bull + bear > 0 ? `${bull} for, ${bear} against` : null);
}

export function sourcesFact(coverage: ResearchCoverage): string {
  const { label, confidence } = coverage.data_confidence;
  const gaps = coverage.missing.length;
  return fact(
    `${label} confidence`,
    known(confidence) ? pct(confidence, 0) : null,
    gaps === 0 ? "nothing missing" : `${gaps} ${gaps === 1 ? "gap" : "gaps"}`,
  );
}
