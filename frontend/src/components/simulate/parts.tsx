"use client";

import { useId } from "react";
import { useAmounts } from "@/lib/account-session";
import { cn } from "@/lib/utils";

/** Money that shows cents only when there are some, so nothing is rounded away. */
export function useMoney() {
  const amounts = useAmounts();
  const cents = (v: number | null | undefined) =>
    v != null && Math.round(v * 100) % 100 !== 0;
  return {
    hidden: amounts.hidden,
    text: amounts.text,
    usd: (v: number | null | undefined) => amounts.usd(v, { cents: cents(v) }),
    signedUsd: (v: number | null | undefined) => amounts.signedUsd(v, { cents: cents(v) }),
  };
}

/** "fell 10%" or "rose 10%". */
export function moved(shockPct: number): string {
  return `${shockPct < 0 ? "fell" : "rose"} ${percentText(shockPct)}`;
}
export const percentText = (fraction: number) =>
  `${Number((Math.abs(fraction) * 100).toFixed(2))}%`;

export const sameAmount = (a: number, b: number) => Math.abs(a - b) < 0.005;

export function ChoiceGroup<T extends string>({
  legend,
  options,
  value,
  onChange,
  disabled,
  columns,
}: {
  legend: string;
  options: readonly { value: T; label: string; hint?: string }[];
  value: T | null;
  onChange: (value: T) => void;
  disabled?: boolean;
  /** Equal columns on wider screens, for choices that carry a hint. */
  columns?: boolean;
}) {
  const name = useId();
  return (
    <fieldset disabled={disabled} className="min-w-0">
      <legend className="mb-2 text-sm font-medium">{legend}</legend>
      <div className={columns ? "grid gap-2 sm:grid-cols-3" : "flex flex-wrap gap-2"}>
        {options.map((o) => (
          <label
            key={o.value}
            className={cn(
              // One grid cell, not positioned, so a sticky panel title stays on top of it.
              "grid min-h-11 cursor-pointer items-center rounded-xl border border-border px-4 py-2 text-sm",
              "has-[:checked]:border-primary has-[:checked]:bg-primary/10 has-[:checked]:text-primary",
              "has-[:focus-visible]:outline has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-[hsl(var(--ring))]",
            )}
          >
            <input
              type="radio"
              name={name}
              value={o.value}
              checked={value === o.value}
              onChange={() => onChange(o.value)}
              className="col-start-1 row-start-1 h-full w-full cursor-pointer appearance-none opacity-0"
            />
            <span className="col-start-1 row-start-1 flex flex-col">
              <span className="font-medium">{o.label}</span>
              {o.hint && <span className="text-xs text-muted-foreground">{o.hint}</span>}
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}
