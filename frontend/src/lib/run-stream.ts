/**
 * Watches one background check until it ends. Each step comes by event stream,
 * the result by a normal GET. Nothing here starts, repeats or cancels a check.
 */
import { z } from "@/lib/zod";
import { ApiError } from "./api";
import { isActive, readRun, RUN_STATES, RUN_STEPS, type SavedRun } from "./copilot-runs";
import { env } from "./env";

/** The server sends a heartbeat every 12 s; this long without one is a dead line. */
const SILENCE_MS = 40_000;
const MAX_FRAME = 16_384;
/** Streams that fail this often in a row mean the network will not carry them. */
const MAX_FAILURES = 4;
/** A stream that lasted this long was working, whatever ended it. */
const WORKING_MS = 30_000;
const MAX_BACKOFF_MS = 30_000;
const FIRST_POLL_MS = 2_500;
const MAX_POLL_MS = 15_000;
const MAX_POLLS = 80;
const MAX_POLL_FAILURES = 5;

const statusSchema = z.object({
  v: z.literal(1),
  run_id: z.string(),
  portfolio_id: z.string(),
  revision: z.number().int().nonnegative(),
  state: z.enum(RUN_STATES),
  step: z.enum(RUN_STEPS),
  updated_at: z.string(),
});
export type RunStatus = z.infer<typeof statusSchema>;
const endSchema = z.object({
  v: z.literal(1),
  reason: z.enum(["finished", "expired", "reauthenticate", "gone", "shutdown"]),
});

export type Watch = {
  runId: string;
  portfolioId: string;
  token: string;
  signal: AbortSignal;
  /** The newest revision already shown; older and repeated ones are ignored. */
  revision?: number | null;
  onStatus: (status: Pick<RunStatus, "state" | "step" | "revision">) => void;
};

/**
 * The finished check; or "reauthenticate" when the token is used up, and
 * "unreachable" when neither a stream nor asking got through. Rejects when the
 * server refuses the check itself, and when `signal` aborts.
 */
export async function watchRun(
  watch: Watch,
): Promise<SavedRun | "reauthenticate" | "unreachable"> {
  const seen = { revision: watch.revision ?? -1 };
  const end = await follow(watch, seen);
  return end === "reauthenticate" ? end : ask(watch, seen);
}

type StreamEnd = "finished" | "reauthenticate" | "refused" | "dropped";

/** Streams until the check has ended or streaming is of no use. */
async function follow(watch: Watch, seen: { revision: number }): Promise<StreamEnd> {
  for (let failures = 0; failures < MAX_FAILURES; ) {
    await whenVisible(watch.signal);
    const opened = Date.now();
    const end = await readStream(watch, seen);
    if (end !== "dropped") return end;
    failures = Date.now() - opened >= WORKING_MS ? 1 : failures + 1;
    const wait = Math.min(1000 * 2 ** (failures - 1), MAX_BACKOFF_MS);
    // Jitter, so the pages of a server that restarted do not return at once.
    await pause(wait * (0.5 + Math.random() / 2), watch.signal);
  }
  return "refused";
}

async function readStream(watch: Watch, seen: { revision: number }): Promise<StreamEnd> {
  const line = new AbortController();
  const hangUp = () => line.abort();
  watch.signal.addEventListener("abort", hangUp, { once: true });
  let silence = setTimeout(hangUp, SILENCE_MS);
  try {
    const query = new URLSearchParams({ expected_portfolio_id: watch.portfolioId });
    const response = await fetch(
      `${env.apiBaseUrl}/api/v1/copilot/runs/${watch.runId}/events?${query}`,
      {
        headers: {
          Accept: "text/event-stream",
          Authorization: `Bearer ${watch.token}`,
          ...(seen.revision >= 0 ? { "Last-Event-ID": String(seen.revision) } : {}),
        },
        cache: "no-store",
        signal: line.signal,
      },
    );
    if (response.status === 401) return "reauthenticate";
    if (response.status >= 500 && response.status !== 503) return "dropped";
    // Full, switched off, or not this user's: asking says which.
    if (!response.ok || !response.body) return "refused";

    const reader = response.body.getReader();
    const text = new TextDecoder();
    const frames = frameParser();
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return "dropped";
      clearTimeout(silence);
      silence = setTimeout(hangUp, SILENCE_MS);
      for (const frame of frames(text.decode(value, { stream: true }))) {
        if (frame.event === "end") {
          const { reason } = endSchema.parse(JSON.parse(frame.data));
          if (reason === "reauthenticate") return reason;
          return reason === "finished" || reason === "gone" ? "finished" : "dropped";
        }
        if (frame.event !== "status") continue;
        const status = statusSchema.parse(JSON.parse(frame.data));
        if (status.run_id !== watch.runId || status.portfolio_id !== watch.portfolioId)
          return "refused";
        if (status.revision > seen.revision) {
          seen.revision = status.revision;
          watch.onStatus(status);
        }
        if (status.state !== "queued" && status.state !== "running") return "finished";
      }
    }
  } catch (error) {
    watch.signal.throwIfAborted();
    // Something that is not this protocol will not become it by reconnecting.
    return error instanceof TypeError || line.signal.aborted ? "dropped" : "refused";
  } finally {
    clearTimeout(silence);
    watch.signal.removeEventListener("abort", hangUp);
    line.abort();
  }
}

/** GET until the check has ended, ever less often and not for ever. */
async function ask(
  watch: Watch,
  seen: { revision: number },
): Promise<SavedRun | "reauthenticate" | "unreachable"> {
  let wait = FIRST_POLL_MS;
  for (let polls = 0, failures = 0; polls < MAX_POLLS && failures < MAX_POLL_FAILURES; polls++) {
    await whenVisible(watch.signal);
    try {
      const run = await readRun(watch.runId, watch.portfolioId, watch.token, watch.signal);
      if (!isActive(run)) return run;
      failures = 0;
      if (run.step && run.revision !== null && run.revision > seen.revision) {
        seen.revision = run.revision;
        watch.onStatus({ state: run.state, step: run.step, revision: run.revision });
      }
    } catch (error) {
      watch.signal.throwIfAborted();
      if (error instanceof ApiError && error.status === 401) return "reauthenticate";
      if (error instanceof ApiError && error.status >= 400 && error.status < 500 && error.status !== 429)
        throw error;
      failures++;
    }
    await pause(wait, watch.signal);
    wait = Math.min(wait * 1.3, MAX_POLL_MS);
  }
  return "unreachable";
}

type Frame = { event: string; data: string };

/** Server-sent events from text that may be cut anywhere. Comments are dropped. */
export function frameParser(): (text: string) => Frame[] {
  let rest = "";
  return (text) => {
    rest += text;
    // A return at the very end may be the first half of a line break.
    const held = rest.endsWith("\r") ? "\r" : "";
    const parts = rest
      .slice(0, rest.length - held.length)
      .replace(/\r\n?/g, "\n")
      .split("\n\n");
    rest = parts.pop() + held;
    if (rest.length > MAX_FRAME) throw new Error("An event without an end");
    return parts.flatMap((part) => {
      let event = "message";
      const data: string[] = [];
      for (const line of part.split("\n")) {
        const [, field, value] = /^([^:]*):? ?(.*)$/.exec(line) ?? [];
        if (field === "event") event = value;
        if (field === "data") data.push(value);
      }
      return data.length ? [{ event, data: data.join("\n") }] : [];
    });
  };
}

function pause(ms: number, signal: AbortSignal): Promise<void> {
  return until(signal, (done) => {
    const timer = setTimeout(done, ms);
    return () => clearTimeout(timer);
  });
}

/** A hidden page neither reconnects nor asks: it catches up when looked at. */
async function whenVisible(signal: AbortSignal): Promise<void> {
  signal.throwIfAborted();
  if (document.visibilityState !== "hidden") return;
  await until(signal, (done) => {
    const look = () => document.visibilityState !== "hidden" && done();
    document.addEventListener("visibilitychange", look);
    return () => document.removeEventListener("visibilitychange", look);
  });
}

/** Waits for `done`, or rejects on abort; either way `start`'s clean-up runs. */
function until(signal: AbortSignal, start: (done: () => void) => () => void): Promise<void> {
  return new Promise((resolve, reject) => {
    signal.throwIfAborted();
    const settle = (result: () => void) => {
      signal.removeEventListener("abort", aborted);
      stop();
      result();
    };
    const aborted = () => settle(() => reject(signal.reason));
    const stop = start(() => settle(resolve));
    signal.addEventListener("abort", aborted, { once: true });
  });
}
