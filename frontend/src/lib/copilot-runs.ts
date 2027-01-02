/** Saved risk checks. Reading one never starts another analysis. */
import { z } from "@/lib/zod";
import { apiFetch, ApiError } from "./api";
import { riskCheckSchema } from "./risk-check";

export const RUN_STATES = ["queued", "running", "completed", "failed", "cancelled", "interrupted"] as const;
export const RUN_STEPS = ["queued", "capturing", "evaluating", "done"] as const;

export const savedRunSchema = z.object({
  id: z.string().uuid(),
  portfolio_id: z.string().uuid(),
  state: z.enum(RUN_STATES),
  // Only a background check has these.
  step: z.enum(RUN_STEPS).nullish().default(null),
  revision: z.number().int().nonnegative().nullish().default(null),
  created_at: z.string().datetime({ offset: true }),
  expires_at: z.string().datetime({ offset: true }),
  updated_at: z.string().datetime({ offset: true }),
  result: riskCheckSchema.nullable(),
  error_code: z.string().nullable(),
}).refine((run) => (run.state === "completed") === (run.result !== null), {
  message: "Completed runs must carry a result",
});
export type SavedRun = z.infer<typeof savedRunSchema>;

export const isActive = (run: SavedRun) => run.state === "queued" || run.state === "running";

const FAILURES: Record<string, string> = {
  portfolio_changed: "Your holdings changed while this check was running, so its result was dropped. Start a new check.",
  no_market_data: "No prices could be read for your holdings. Nothing was calculated. Try again later.",
  no_priced_holdings: "None of your holdings has a price, so there is nothing to calculate.",
};

/** What the conversation says about a check that has ended. */
export function runOutcome(run: SavedRun) {
  return {
    // A check that runs inside a request and is not watched: nobody knows yet.
    status: run.state === "queued" || run.state === "running" ? ("interrupted" as const) : run.state,
    check: run.result ?? undefined,
    error:
      run.state === "cancelled"
        ? "Check cancelled. Any computation already running may finish, but its result will not be published."
        : run.state === "failed"
          ? FAILURES[run.error_code ?? ""] ?? "The server could not complete this check. Start a new check when inputs are available."
          : run.state !== "interrupted"
            ? undefined
            : run.step
              ? "This check was interrupted on the server before it finished. You can run it again on the same holdings."
              : "This server run expired. It was not restarted. You can start a new check.",
  };
}

export function savedRunsEnabled() {
  return process.env.NEXT_PUBLIC_COPILOT_RUNS_ENABLED === "true";
}

/** Needs the saved checks as well: a background check is one of them. */
export function backgroundChecksEnabled() {
  return savedRunsEnabled() && process.env.NEXT_PUBLIC_BACKGROUND_CHECKS_ENABLED === "true";
}

const BASE = "/api/v1/copilot/runs";

async function request(
  method: "GET" | "POST", path: string, id: string, portfolioId: string,
  token: string | null, signal: AbortSignal, body?: object,
): Promise<SavedRun> {
  const run = await apiFetch<SavedRun>(BASE + path, {
    method, authToken: token ?? undefined, signal, body, schema: savedRunSchema,
  });
  if (run.id !== id || run.portfolio_id !== portfolioId ||
      (run.result && run.result.portfolio_id !== portfolioId)) {
    throw new ApiError(409, "run_scope_mismatch", "The saved result does not match this portfolio and request.");
  }
  return run;
}

type Call = (id: string, portfolioId: string, token: string | null, signal: AbortSignal) => Promise<SavedRun>;

export const readRun: Call = (id, ...call) => request("GET", `/${id}`, id, ...call);
export const cancelRun: Call = (id, ...call) => request("POST", `/${id}/cancel`, id, ...call);
/** Runs an interrupted background check again, or one nobody picked up. */
export const resumeRun: Call = (id, ...call) => request("POST", `/${id}/resume`, id, ...call);
/** The answer comes when the check is finished. */
const start: Call = (id, portfolioId, ...call) =>
  request("POST", "", id, portfolioId, ...call, { id, expected_portfolio_id: portfolioId });
/** Answers at once; the check goes on without the page. */
export const startInBackground: Call = (id, portfolioId, ...call) =>
  request("POST", "", id, portfolioId, ...call, { id, expected_portfolio_id: portfolioId, background: true });

function pause(signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    signal.throwIfAborted();
    const onAbort = () => {
      clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
    };
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", onAbort);
      resolve();
    }, 2500);
    signal.addEventListener("abort", onAbort, { once: true });
  });
}

export async function loadSavedRun(
  id: string,
  portfolioId: string,
  token: string | null,
  signal: AbortSignal,
  operation: "start" | "retrieve" | "cancel",
): Promise<SavedRun> {
  let next = { start, retrieve: readRun, cancel: cancelRun }[operation];
  while (!signal.aborted) {
    const run = await next(id, portfolioId, token, signal);
    if (!isActive(run)) return run;
    // An idempotent start may find a run already running in another request.
    // Poll only: no analysis replay, even after a browser refresh.
    await pause(signal);
    next = readRun;
  }
  throw new DOMException("Aborted", "AbortError");
}
