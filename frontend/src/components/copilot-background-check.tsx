"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import type { CopilotTurn } from "@/lib/use-copilot-thread";

const STEPS = {
  queued: "Waiting for its turn",
  capturing: "Reading prices",
  evaluating: "Calculating",
  done: "Finishing",
};
/** The server gives up on its queue after two minutes. */
const QUEUED_TOO_LONG_MS = 150_000;

/** A check the server is working on: the step it has reached, in words. */
export function CopilotBackgroundCheck({
  background,
  error,
  onWatch,
  onCancel,
  onStartAgain,
}: {
  background: NonNullable<CopilotTurn["background"]>;
  error?: string;
  onWatch: (watching: boolean) => void;
  onCancel: () => void;
  onStartAgain: () => void;
}) {
  const { step, starting, watching, cancelling } = background;
  const queued = step === "queued" && !starting;
  const [waitedLong, setWaitedLong] = useState(false);
  useEffect(() => {
    setWaitedLong(false);
    if (!queued) return;
    const timer = setTimeout(() => setWaitedLong(true), QUEUED_TOO_LONG_MS);
    return () => clearTimeout(timer);
  }, [queued]);
  const stuck = queued && watching && (background.stalled || waitedLong);

  return (
    <div className="space-y-3 rounded-xl border border-border p-4 text-sm">
      <div role="status">
        <p className="font-medium">
          {!watching
            ? "Not watching"
            : starting || !step
              ? "Starting your check"
              : stuck
                ? "Saved, but not started yet"
                : STEPS[step]}
        </p>
        <p className="mt-1 text-xs text-muted-foreground">
          {!watching
            ? "The check goes on without this page. Watch again to see its result."
            : stuck
              ? "The server has not picked it up. You can start it again; it stays the same check."
              : "You can ask something else or leave. The check goes on, and its result appears here."}
        </p>
      </div>
      {error && <p role="alert" className="text-xs">{error}</p>}
      {!starting && (
        <div className="flex flex-wrap gap-2">
          {stuck && (
            <Button type="button" size="sm" onClick={onStartAgain}>
              Start it again
            </Button>
          )}
          <Button type="button" size="sm" variant="outline" onClick={() => onWatch(!watching)}>
            {watching ? "Stop watching" : "Watch again"}
          </Button>
          <Button type="button" size="sm" variant="ghost" disabled={cancelling} onClick={onCancel}>
            {cancelling ? "Cancelling…" : "Cancel check"}
          </Button>
        </div>
      )}
    </div>
  );
}
