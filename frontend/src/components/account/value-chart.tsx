"use client";

/**
 * Recorded account values over time. Drawn by hand (no chart library on the
 * home page): straight lines between nearby records, a gap where nothing was
 * recorded, and one point you can move with a finger, a mouse or the arrow keys.
 */

import { type KeyboardEvent, type PointerEvent, useState } from "react";
import { day } from "@/lib/account-format";
import type { AccountValueHistory } from "@/lib/account-schemas";
import { useAmounts } from "@/lib/account-session";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import {
  coveredRanges,
  inRange,
  RANGES,
  type RangeKey,
  toGaps,
  toPoints,
  toSegments,
  type ValuePoint,
} from "./value-series";

const MAX_DOTS = 40;

/** The same height as a drawn chart with its range buttons. */
export function ChartSkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading your account history" className="h-[13.5rem] sm:h-80">
      <Skeleton className="h-full w-full" />
    </div>
  );
}

export function ValueChart({ history }: { history: AccountValueHistory }) {
  const amounts = useAmounts();
  const all = toPoints(history);
  const ranges = coveredRanges(all);
  const [chosen, setChosen] = useState<RangeKey>("All");
  const range = ranges.includes(chosen) ? chosen : "All";
  const omitted = history.omitted_incomplete;
  const omittedNote =
    omitted > 0
      ? `${omitted} ${omitted === 1 ? "record is" : "records are"} left out because part of the account had no price.`
      : null;

  if (all.length < 2) {
    return (
      <div className="border-y border-border py-5 text-[0.9375rem]">
        <p className="font-medium">
          {all.length === 1 ? `Tracking started ${day(all[0].at)}` : "No recorded values yet"}
        </p>
        <p className="mt-1 text-sm text-muted-foreground">
          {all.length === 1
            ? `Net equity was ${amounts.usd(all[0].value)}. The chart appears once there is a second record.`
            : "We record your net equity when you visit and every holding has a price."}
          {omittedNote && ` ${omittedNote}`}
        </p>
      </div>
    );
  }

  const shown = inRange(all, range);
  return (
    <div>
      <Plot key={range} points={shown} />
      {ranges.length > 0 && (
        <div role="group" aria-label="Time range" className="-ml-3 flex gap-1">
          {ranges.map((key) => (
            <button
              key={key}
              type="button"
              aria-pressed={key === range}
              aria-label={RANGES.find((r) => r.key === key)?.label ?? "All records"}
              onClick={() => setChosen(key)}
              className={cn(
                "min-h-11 min-w-11 rounded-full px-3 text-sm font-medium",
                key === range
                  ? "bg-accent text-foreground"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              {key}
            </button>
          ))}
        </div>
      )}
      <p className="text-[0.8125rem] text-muted-foreground">
        Includes deposits and withdrawals, so it is not your return.{gapNote(shown)}
        {omittedNote && ` ${omittedNote}`}
      </p>
    </div>
  );
}

/** Why the line breaks. The newest two by date, the rest by number. */
function gapNote(points: ValuePoint[]): string {
  const gaps = toGaps(points);
  if (gaps.length === 0) return "";
  const named = gaps.slice(-2).map((g) => `between ${day(g.from)} and ${day(g.to)}`).join(" or ");
  const more = gaps.length - 2;
  return ` No values were recorded ${named}${
    more > 0 ? `, or in ${more} earlier ${more === 1 ? "stretch" : "stretches"}` : ""
  }. We record one when you visit and every holding has a price.`;
}

function Plot({ points }: { points: ValuePoint[] }) {
  const { hidden, usd } = useAmounts();
  const last = points.length - 1;
  const [index, setIndex] = useState(last);
  const at = Math.min(index, last);
  const picked = points[at];

  const values = points.map((p) => p.value);
  const low = Math.min(...values);
  const high = Math.max(...values);
  const start = points[0].t;
  const span = points[last].t - start || 1;
  const x = (p: ValuePoint) => ((p.t - start) / span) * 100;
  const y = (p: ValuePoint) => (high === low ? 50 : 8 + ((high - p.value) / (high - low)) * 84);
  const flows = points.filter((p) => p.flow);
  const dots = points.length <= MAX_DOTS;

  const flowText = (p: ValuePoint) =>
    p.flow
      ? `${p.flow > 0 ? "deposit" : "withdrawal"}${hidden ? "" : ` of ${usd(Math.abs(p.flow))}`} recorded`
      : "";
  const describe = (p: ValuePoint) =>
    [day(p.at), hidden ? "amount hidden" : usd(p.value), flowText(p)].filter(Boolean).join(", ");

  const onKeyDown = (e: KeyboardEvent) => {
    const next = {
      ArrowRight: at + 1,
      ArrowUp: at + 1,
      ArrowLeft: at - 1,
      ArrowDown: at - 1,
      Home: 0,
      End: last,
    }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    setIndex(Math.max(0, Math.min(last, next)));
  };
  const onPointer = (e: PointerEvent<HTMLDivElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    if (box.width === 0) return;
    const t = start + ((e.clientX - box.left) / box.width) * span;
    let nearest = 0;
    points.forEach((p, i) => {
      if (Math.abs(p.t - t) < Math.abs(points[nearest].t - t)) nearest = i;
    });
    setIndex(nearest);
  };

  return (
    <figure>
      <figcaption className="flex min-h-6 flex-wrap items-baseline gap-x-2 text-sm">
        <span className="text-muted-foreground">{day(picked.at)}</span>
        <span className="font-medium">{usd(picked.value)}</span>
        {picked.flow ? (
          <span className="text-muted-foreground first-letter:uppercase">{flowText(picked)}</span>
        ) : null}
      </figcaption>
      <div
        role="slider"
        tabIndex={0}
        aria-label="Recorded account value by date"
        aria-valuemin={0}
        aria-valuemax={last}
        aria-valuenow={at}
        aria-valuetext={describe(picked)}
        onKeyDown={onKeyDown}
        onPointerDown={onPointer}
        onPointerMove={onPointer}
        onPointerLeave={(e) => e.pointerType === "mouse" && setIndex(last)}
        className="relative mt-1 h-[6.5rem] cursor-crosshair touch-pan-y select-none rounded-sm sm:h-52"
      >
        <svg
          aria-hidden="true"
          viewBox="0 0 100 100"
          preserveAspectRatio="none"
          className="absolute inset-0 h-full w-full overflow-visible text-primary"
        >
          {toSegments(points).map((run) => (
            <polyline
              key={run[0].at}
              points={run.map((p) => `${x(p)},${y(p)}`).join(" ")}
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinejoin="round"
              strokeLinecap="round"
              vectorEffect="non-scaling-stroke"
            />
          ))}
        </svg>
        <span
          aria-hidden="true"
          className="absolute inset-y-0 w-px bg-border"
          style={{ left: `${x(picked)}%` }}
        />
        {points.map((p, i) =>
          i === at || dots ? (
            <span
              key={p.at}
              aria-hidden="true"
              className={cn(
                "absolute -translate-x-1/2 -translate-y-1/2 rounded-full bg-primary",
                i === at ? "h-2.5 w-2.5 ring-4 ring-primary/20" : "h-1.5 w-1.5",
              )}
              style={{ left: `${x(p)}%`, top: `${y(p)}%` }}
            />
          ) : null,
        )}
        {flows.map((p) => (
          <span
            key={`flow-${p.at}`}
            aria-hidden="true"
            data-testid="flow-mark"
            className="absolute bottom-0 -translate-x-1/2 text-[0.625rem] leading-none text-muted-foreground"
            style={{ left: `${x(p)}%` }}
          >
            {p.flow! > 0 ? "▲" : "▼"}
          </span>
        ))}
      </div>
      <div className="mt-1 flex justify-between gap-3 text-xs text-muted-foreground">
        <span>{day(points[0].at)}</span>
        {flows.length > 0 && <span>▲ deposit ▼ withdrawal</span>}
        <span>{day(points[last].at)}</span>
      </div>
      <p className="sr-only">
        {points.length} recorded values from {day(points[0].at)} to {day(points[last].at)}.
        {hidden
          ? " Amounts are hidden."
          : ` First ${usd(points[0].value)}, latest ${usd(points[last].value)}, lowest ${usd(low)}, highest ${usd(high)}.`}
        {flows.length > 0 && ` ${flows.map((p) => `${day(p.at)}: ${flowText(p)}`).join(". ")}.`}
      </p>
    </figure>
  );
}
