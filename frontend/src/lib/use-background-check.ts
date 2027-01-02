"use client";

/**
 * Follows the risk check that runs in the background: starts it, shows the step
 * it has reached, and picks it up again on a later visit. Leaving, switching
 * portfolio or losing the connection stops the watching and never the check;
 * only `cancel` does that.
 */
import { useEffect } from "react";
import { z } from "@/lib/zod";
import { ApiError } from "./api";
import {
  cancelRun, isActive, resumeRun, RUN_STEPS, runOutcome, startInBackground, type SavedRun,
} from "./copilot-runs";
import { watchRun } from "./run-stream";
import type { CopilotTurn } from "./use-copilot-thread";

export const backgroundSchema = z.object({
  step: z.enum(RUN_STEPS).nullable(),
  revision: z.number().nullable(),
  watching: z.boolean(),
  /** Its request is not answered yet, so there is nothing to watch. */
  starting: z.boolean(),
  /** On the server, but nothing there has picked it up. */
  stalled: z.boolean(),
  cancelling: z.boolean(),
});
type Background = z.infer<typeof backgroundSchema>;
const WATCHING: Background = {
  step: null, revision: null, watching: true, starting: false, stalled: false, cancelling: false,
};

export function startingTurn(id: string, question: string): CopilotTurn {
  return {
    id, runId: id, question, kind: "check", status: "running",
    background: { ...WATCHING, starting: true },
  };
}

/** A running check left by an earlier visit: still running until told otherwise. */
export function pickedUp(turn: CopilotTurn): CopilotTurn {
  return { ...turn, background: { ...WATCHING, step: turn.background?.step ?? null, revision: turn.background?.revision ?? null } };
}

// The thread itself dies with its tab. Which check was running must not, so its
// id, and nothing else, is kept beside it until the check has ended.
const pointer = (threadKey: string) => threadKey.replace(":thread:", ":check:");

export function leftRunning(threadKey: string): string | null {
  try {
    const id = z.string().uuid().safeParse(localStorage.getItem(pointer(threadKey)));
    return id.success ? id.data : null;
  } catch {
    return null;
  }
}

function remember(threadKey: string, runId: string) {
  try {
    localStorage.setItem(pointer(threadKey), runId);
  } catch {
    /* without storage a closed tab cannot be picked up; the check still runs */
  }
}

/** Only its own id: another tab may have started the next check by now. */
function forget(threadKey: string, runId: string | undefined) {
  if (runId && leftRunning(threadKey) === runId) localStorage.removeItem(pointer(threadKey));
}

export function useBackgroundCheck({ threadKey, portfolioId, token, turns, read, patch }: {
  threadKey: string;
  portfolioId: string | null;
  token: string | null;
  turns: CopilotTurn[];
  /** The turn as it is now; nothing once the thread is no longer on screen. */
  read: (id: string) => CopilotTurn | undefined;
  patch: (id: string, fields: Partial<CopilotTurn>) => void;
}) {
  const running = turns.find((t) => t.status === "running" && t.background && !t.background.starting);
  const watched = running?.background?.watching ? running : undefined;
  const turnId = watched?.id;
  const runId = watched?.runId;

  function update(id: string, fields: Partial<Background>) {
    const background = read(id)?.background;
    if (background) patch(id, { background: { ...background, ...fields } });
  }

  function accept(id: string, run: SavedRun) {
    if (!read(id)) return; // gone meanwhile, perhaps signed out: leave no trace
    const active = isActive(run);
    if (active) remember(threadKey, run.id);
    else forget(threadKey, run.id);
    patch(id, {
      runId: run.id,
      ...(active
        ? { status: "running", error: undefined, background: { ...WATCHING, step: run.step, revision: run.revision } }
        : runOutcome(run)),
    });
  }

  function end(id: string, error: string) {
    forget(threadKey, read(id)?.runId);
    patch(id, { status: "failed", error });
  }

  useEffect(() => {
    if (!turnId || !runId || !portfolioId || !token) return;
    const ac = new AbortController();
    watchRun({
      runId, portfolioId, token, signal: ac.signal, revision: read(turnId)?.background?.revision,
      onStatus: ({ step, revision }) => update(turnId, { step, revision, stalled: false }),
    }).then(
      (result) => {
        if (ac.signal.aborted || result === "reauthenticate") return; // the new token watches on
        if (result !== "unreachable") return accept(turnId, result);
        update(turnId, { watching: false });
        patch(turnId, { error: "The connection is not working. The check may still be running." });
      },
      (error) => {
        if (ac.signal.aborted) return;
        end(turnId, error instanceof ApiError && error.status === 404
          ? "This check did not start. Please start it again."
          : message(error, "This check could not be read. Please start a new one."));
      },
    );
    return () => ac.abort();
    // The functions read the live thread; only these decide what is watched.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [turnId, runId, portfolioId, token]);

  /** False: the server has background checks switched off, and nothing began. */
  async function start(id: string, signal: AbortSignal): Promise<boolean> {
    if (!portfolioId) return false;
    remember(threadKey, id); // before asking: the tab may close during the request
    try {
      accept(id, await startInBackground(id, portfolioId, token, signal));
    } catch (error) {
      const { code = "", status = 0, details = {} } = error instanceof ApiError ? error : {};
      const other = typeof details.run_id === "string" ? details : null;
      if (code === "background_unavailable") {
        forget(threadKey, id);
        return false;
      }
      if (code === "too_many_active_runs" && other?.portfolio_id === portfolioId) {
        // Another tab or device started one for this portfolio. Watch that.
        if (read(id)) remember(threadKey, String(other.run_id));
        patch(id, { runId: String(other.run_id), background: WATCHING });
      } else if (code === "too_many_active_runs" && other) {
        end(id, "A check is still running for another portfolio. Switch to it to follow or cancel that check.");
      } else if (code === "analysis_queue_full" && details.saved === true) {
        update(id, { starting: false, step: "queued", stalled: true });
      } else if (code === "runs_unavailable" || (status >= 400 && status < 500)) {
        end(id, message(error, "The check did not start."));
      } else {
        // No answer, or one that settles nothing. Watching finds out, and
        // starting a second check to be sure would be worse.
        update(id, { starting: false });
      }
    }
    return true;
  }

  /** Runs an interrupted check again, or starts one that nobody picked up. */
  async function resume(turn: CopilotTurn) {
    if (!portfolioId || !turn.runId) return;
    const before = turn.status;
    patch(turn.id, { status: "running", error: undefined, background: { ...WATCHING, step: "queued", starting: true } });
    try {
      accept(turn.id, await resumeRun(turn.runId, portfolioId, token, AbortSignal.timeout(30_000)));
    } catch (error) {
      if (error instanceof ApiError && error.code === "run_not_resumable") return end(turn.id, error.message);
      patch(turn.id, { status: before, error: message(error, "It could not be started again. Please try once more.") });
      update(turn.id, { starting: false, stalled: before === "running" });
    }
  }

  async function cancel(turn: CopilotTurn) {
    if (!portfolioId || !turn.runId) return;
    patch(turn.id, { error: undefined });
    update(turn.id, { cancelling: true });
    try {
      accept(turn.id, await cancelRun(turn.runId, portfolioId, token, AbortSignal.timeout(30_000)));
    } catch {
      update(turn.id, { cancelling: false });
      patch(turn.id, { error: "Cancelling was not confirmed. The check may still be running." });
    }
  }

  return {
    running: !!running,
    start,
    resume,
    cancel,
    watch: (turn: CopilotTurn, watching: boolean) => {
      patch(turn.id, { error: undefined });
      update(turn.id, { watching });
    },
  };
}

/** The server's own words, unless the request never got an answer. */
function message(error: unknown, otherwise: string) {
  return error instanceof ApiError && error.status > 0 ? error.message : otherwise;
}
