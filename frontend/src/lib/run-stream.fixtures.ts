/** A server for background checks, as the browser sees it. Test use only. */
import { vi } from "vitest";

export const RUN = "44444444-4444-4444-8444-444444444444";
export const BOOK = "33333333-3333-4333-8333-333333333333";
const AT = "2026-12-16T17:00:00+00:00";

const reply = (data: unknown, status = 200, error: unknown = null) =>
  new Response(JSON.stringify({ data, error, meta: { request_id: "t" } }), { status });
export const refuse = (status: number, code: string, details = {}) =>
  reply(null, status, { code, message: `${code}.`, details });

export function savedRun(state: string, step: string, revision: number, more = {}) {
  return {
    id: RUN, portfolio_id: BOOK, state, step, revision, error_code: null,
    created_at: AT, updated_at: AT, expires_at: "2026-12-17T17:00:00+00:00",
    result: state !== "completed" ? null : {
      portfolio_id: BOOK, result_id: "r1", methodology_version: "risk-check-v1", computed_at: AT,
      price_history_as_of: "2026-12-15", status: "limited", summary: "The finished check.",
      findings: [], metrics: [], strategies: [], limitations: [],
    },
    ...more,
  };
}

export const status = (revision: number, step: string, state = "running", run = RUN) =>
  `id: ${revision}\nevent: status\ndata: ${JSON.stringify({
    v: 1, run_id: run, portfolio_id: BOOK, revision, state, step, updated_at: AT,
  })}\n\n`;
export const end = (reason: string) => `event: end\ndata: {"v":1,"reason":"${reason}"}\n\n`;

/** One open stream the test writes to. */
export class Line {
  private controller!: ReadableStreamDefaultController<Uint8Array>;
  cancelled = false;
  readonly response: Response;
  constructor(readonly headers: Record<string, string>, signal?: AbortSignal | null) {
    const body = new ReadableStream<Uint8Array>({
      start: (controller) => { this.controller = controller; },
      cancel: () => { this.cancelled = true; },
    });
    signal?.addEventListener("abort", () => {
      this.cancelled = true;
      try { this.controller.error(new DOMException("Aborted", "AbortError")); } catch { /* closed */ }
    });
    this.response = new Response(body, { headers: { "Content-Type": "text/event-stream" } });
  }
  send(...frames: string[]) { frames.forEach((f) => this.controller.enqueue(new TextEncoder().encode(f))); }
  bytes(bytes: Uint8Array) { this.controller.enqueue(bytes); }
  drop() { this.controller.close(); }
}

type Answer = () => Response | Promise<Response>;

export class CheckServer {
  calls: { method: string; path: string; body?: Record<string, unknown>; token?: string }[] = [];
  lines: Line[] = [];
  start: Answer = () => reply(savedRun("queued", "queued", 0), 202);
  read: Answer = () => reply(savedRun("completed", "done", 9));
  cancel: Answer = () => reply(savedRun("cancelled", "capturing", 9));
  resume: Answer = () => reply(savedRun("queued", "queued", 5), 202);
  stream: null | Answer = null;
  other: Answer = () => refuse(404, "not_mocked");

  constructor() {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = new URL(String(input), "http://test");
      const path = url.pathname.replace("/api/v1/copilot/runs", "");
      const headers = (init?.headers ?? {}) as Record<string, string>;
      const method = init?.method ?? "GET";
      this.calls.push({
        method, path: path + url.search, token: headers.Authorization,
        body: init?.body ? JSON.parse(String(init.body)) : undefined,
      });
      if (url.pathname === path) return this.other();
      if (path.endsWith("/events")) {
        if (this.stream) return this.stream();
        const line = new Line(headers, init?.signal);
        this.lines.push(line);
        return line.response;
      }
      if (path.endsWith("/cancel")) return this.cancel();
      if (path.endsWith("/resume")) return this.resume();
      return method === "POST" ? this.start() : this.read();
    });
  }
  saved(...args: Parameters<typeof savedRun>) { return () => reply(savedRun(...args)); }
  get line() { return this.lines[this.lines.length - 1]; }
  posts(path = "") { return this.calls.filter((c) => c.method === "POST" && c.path === path); }
  gets() { return this.calls.filter((c) => c.method === "GET" && !c.path.includes("/events")); }
}
