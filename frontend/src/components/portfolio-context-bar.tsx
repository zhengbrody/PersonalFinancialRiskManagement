"use client";

/**
 * The portfolio switcher in the header. Every analysis reads the same active
 * book, and this is where the user sees and changes it. It reads only the
 * already loaded portfolio list, so it adds no request to any page.
 */

import Link from "next/link";
import { type KeyboardEvent, useCallback, useRef, useState } from "react";
import { WorkspaceIcon } from "@/components/ui/workspace-icon";
import { useAuth } from "@/lib/auth-context";
import { usePortfolioContext } from "@/lib/portfolio-context";
import type { PortfolioRow } from "@/lib/queries";
import { useDismiss } from "@/lib/use-dismiss";

function holdingsText(p: PortfolioRow): string {
  const n = Object.keys(p.holdings ?? {}).length;
  return `${n} holding${n === 1 ? "" : "s"}`;
}

export function PortfolioSwitcher() {
  const { user } = useAuth();
  const { current, list, isLoading, switchingId, switchPortfolio } = usePortfolioContext();
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const ref = useDismiss<HTMLDivElement>(open, () => setOpen(false), triggerRef);

  // Focus the active option when the list opens; arrows, Home and End move it.
  const onListboxMount = useCallback((el: HTMLDivElement | null) => {
    if (!el) return;
    const opts = [...el.querySelectorAll<HTMLButtonElement>('[role="option"]')];
    (opts.find((o) => o.getAttribute("aria-selected") === "true") ?? opts[0])?.focus();
  }, []);
  const onListboxKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const opts = [...e.currentTarget.querySelectorAll<HTMLButtonElement>('[role="option"]')];
    const at = opts.indexOf(document.activeElement as HTMLButtonElement);
    const next = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: opts.length - 1 }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    opts[Math.max(0, Math.min(opts.length - 1, next))]?.focus();
  };

  // With no portfolio yet, the page itself says how to add one.
  if (!user || isLoading || list.length === 0) return null;
  const name = current?.name ?? "Select a portfolio";

  return (
    <div ref={ref} className="relative min-w-0">
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-haspopup="listbox"
        aria-expanded={open}
        title={name}
        className="flex min-h-11 max-w-full items-center gap-1.5 rounded-full px-3 text-[0.9375rem] font-medium hover:bg-accent lg:max-w-[16rem]"
      >
        <span className="truncate">{name}</span>
        {switchingId ? (
          <span className="text-muted-foreground" aria-label="switching">
            …
          </span>
        ) : (
          <WorkspaceIcon name="chevron" className="h-4 w-4 shrink-0 text-muted-foreground" />
        )}
      </button>
      {open && (
        <div className="absolute left-0 z-40 mt-2 max-h-[min(24rem,calc(100dvh-9rem-env(safe-area-inset-bottom)))] w-72 max-w-[calc(100vw-5rem)] overflow-auto overscroll-contain rounded-xl border border-border bg-card p-2 shadow-lg">
          <div
            role="listbox"
            aria-label="Switch portfolio"
            ref={onListboxMount}
            onKeyDown={onListboxKeyDown}
          >
            {list.map((p) => {
              const active = p.id === current?.id;
              return (
                <button
                  key={p.id}
                  type="button"
                  role="option"
                  aria-selected={active}
                  disabled={Boolean(switchingId)}
                  onClick={() => {
                    setOpen(false);
                    triggerRef.current?.focus();
                    if (!active) void switchPortfolio(p.id);
                  }}
                  className="flex min-h-12 w-full items-center justify-between gap-2 rounded-lg px-3 py-2 text-left hover:bg-accent disabled:opacity-60"
                >
                  <span className="min-w-0">
                    {/* The full name, however long. */}
                    <span className="block break-words text-[0.9375rem] font-medium">{p.name}</span>
                    <span className="block text-[0.8125rem] text-muted-foreground">
                      {holdingsText(p)}
                    </span>
                  </span>
                  {active && (
                    <span className="shrink-0 text-[0.8125rem] font-medium text-primary">
                      Active
                    </span>
                  )}
                </button>
              );
            })}
          </div>
          <Link
            href="/portfolios"
            onClick={() => setOpen(false)}
            className="mt-1 flex min-h-11 items-center border-t border-border px-3 text-sm font-medium text-muted-foreground hover:text-foreground"
          >
            Manage portfolios
          </Link>
        </div>
      )}
    </div>
  );
}

/** A page with unsaved analysis asked to be warned before a switch. */
export function UnsavedSwitchNotice() {
  const { pendingSwitchId, confirmDiscardAndSwitch, cancelSwitch } = usePortfolioContext();
  if (!pendingSwitchId) return null;
  return (
    <div role="alert" className="border-t border-border">
      <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-x-3 px-4 py-1 text-sm lg:px-8">
        <span className="text-warning">You have unsaved analysis on this portfolio.</span>
        <button
          type="button"
          onClick={() => void confirmDiscardAndSwitch()}
          className="min-h-11 rounded px-2 font-medium hover:underline"
        >
          Discard and switch
        </button>
        <button
          type="button"
          onClick={cancelSwitch}
          className="min-h-11 rounded px-2 font-medium text-muted-foreground hover:text-foreground"
        >
          Stay
        </button>
      </div>
    </div>
  );
}
