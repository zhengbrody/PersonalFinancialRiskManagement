import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import { frameParser, watchRun } from "./run-stream";
import { BOOK, CheckServer, end, refuse, RUN, status } from "./run-stream.fixtures";

let server: CheckServer;
let hidden = false;
let ac: AbortController;
const seen: string[] = [];

function watch(more = {}) {
  ac = new AbortController();
  const result = watchRun({
    runId: RUN, portfolioId: BOOK, token: "jwt", signal: ac.signal,
    onStatus: (s) => seen.push(`${s.revision} ${s.step}`), ...more,
  });
  result.catch(() => undefined);
  return result;
}
const pass = (ms: number) => vi.advanceTimersByTimeAsync(ms);

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(Math, "random").mockReturnValue(1);
  vi.spyOn(document, "visibilityState", "get").mockImplementation(() => (hidden ? "hidden" : "visible"));
  hidden = false;
  seen.length = 0;
  server = new CheckServer();
});
afterEach(() => {
  // Watching never starts, repeats or cancels anything.
  expect(server.calls.filter((c) => c.method !== "GET")).toEqual([]);
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("reading frames", () => {
  const text = `: café ☕\n\n${status(1, "capturing")}event: status\ndata: {"a":\ndata: "é"}\n\n${end("finished")}`;
  const whole = frameParser()(text);

  it("knows events, joined data and comments", () => {
    expect(whole.map((f) => f.event)).toEqual(["status", "status", "end"]);
    expect(whole[1].data).toBe('{"a":\n"é"}');
  });
  it.each(["\n", "\r\n", "\r"])("is the same wherever the bytes are cut (%j)", (newline) => {
    const bytes = new TextEncoder().encode(text.replaceAll("\n", newline));
    for (let cut = 1; cut < bytes.length; cut++) {
      const decoder = new TextDecoder();
      const parse = frameParser();
      const frames = [bytes.slice(0, cut), bytes.slice(cut), new TextEncoder().encode(":")]
        .flatMap((part) => parse(decoder.decode(part, { stream: true })));
      expect(frames, `cut at ${cut}`).toEqual(whole);
    }
  });
  it("gives up on an event that never ends", () => {
    const parse = frameParser();
    expect(() => { for (let i = 0; i < 20; i++) parse("x".repeat(1000)); }).toThrow();
  });
});

describe("watching a check", () => {
  it("shows each step once and reads the result when it is there", async () => {
    const result = watch();
    await pass(0);
    expect(server.line.headers.Authorization).toBe("Bearer jwt");
    expect(server.calls[0].path).not.toContain("jwt");
    server.line.send(status(1, "capturing"), status(1, "capturing"));
    await pass(0);
    server.line.send(status(3, "evaluating"), status(2, "capturing"));
    await pass(0);
    expect(server.gets()).toHaveLength(0);
    server.line.send(status(4, "done", "completed"), end("finished"));
    expect(await result).toMatchObject({ state: "completed", result: { summary: "The finished check." } });
    expect(seen).toEqual(["1 capturing", "3 evaluating", "4 done"]);
    expect(server.gets()).toHaveLength(1);
    expect(vi.getTimerCount()).toBe(0);
  });
  it("accepts an end that comes first", async () => {
    const result = watch();
    await pass(0);
    server.line.send(status(7, "done", "completed"));
    expect(await result).toMatchObject({ state: "completed" });
  });
  it("goes on where it was after a lost connection, and waits longer each time", async () => {
    const result = watch();
    await pass(0);
    server.line.send(status(2, "capturing"));
    await pass(0);
    server.line.drop();
    await pass(999);
    expect(server.lines).toHaveLength(1);
    await pass(1);
    expect(server.lines).toHaveLength(2);
    expect(server.line.headers["Last-Event-ID"]).toBe("2");
    server.line.drop();
    await pass(1999);
    expect(server.lines).toHaveLength(2);
    await pass(1);
    server.line.send(status(2, "capturing"), status(3, "done", "completed"));
    await result;
    expect(seen).toEqual(["2 capturing", "3 done"]);
  });
  it("starts the waits again after a connection that worked", async () => {
    watch();
    await pass(0);
    for (let round = 1; round <= 6; round++) {
      for (let beat = 0; beat < 3; beat++) { server.line.send(": still here\n\n"); await pass(12_000); }
      server.line.send(end("expired"));
      await pass(1000);
      expect(server.lines).toHaveLength(round + 1);
    }
    ac.abort();
  });
  it("hangs up on a line that has gone silent", async () => {
    watch();
    await pass(30_000);
    server.line.send(": still here\n\n");
    await pass(39_000);
    expect(server.lines).toHaveLength(1);
    await pass(3_000);
    expect(server.lines[0].cancelled).toBe(true);
    expect(server.lines).toHaveLength(2);
    ac.abort();
  });
  it("asks instead when streams keep failing", async () => {
    server.stream = () => Promise.reject(new TypeError("blocked"));
    server.read = server.saved("running", "capturing", 2);
    const result = watch();
    await pass(1000 + 2000 + 4000 + 8000);
    expect(server.calls.filter((c) => c.path.includes("/events"))).toHaveLength(4);
    await pass(60_000);
    const asked = server.gets().length;
    expect(asked).toBeGreaterThan(5);
    expect(asked).toBeLessThan(14);
    server.read = server.saved("completed", "done", 4);
    await pass(15_000);
    expect(await result).toMatchObject({ state: "completed" });
    expect(seen).toEqual(["2 capturing"]);
  });
  it.each([429, 503])("asks at once when the server offers no stream (%i)", async (code) => {
    server.stream = () => refuse(code, "no_stream");
    expect(await watch()).toMatchObject({ state: "completed" });
    expect(server.calls).toHaveLength(2);
  });
  it("does not ask for ever", async () => {
    server.stream = () => refuse(503, "background_unavailable");
    server.read = () => Promise.reject(new TypeError("offline"));
    const result = watch();
    await pass(60_000);
    expect(await result).toBe("unreachable");
    expect(server.gets()).toHaveLength(5);

    server.read = server.saved("queued", "queued", 0);
    const slow = watch();
    await pass(60 * 60_000);
    expect(await slow).toBe("unreachable");
  });
  it("says when the token is used up", async () => {
    const ended = watch();
    await pass(0);
    server.line.send(end("reauthenticate"));
    expect(await ended).toBe("reauthenticate");
    server.stream = () => refuse(401, "unauthorized");
    expect(await watch()).toBe("reauthenticate");
    expect(server.gets()).toHaveLength(0);
  });
  it("passes on that the check is gone", async () => {
    server.read = () => refuse(404, "run_not_found");
    const result = watch();
    await pass(0);
    server.line.send(end("gone"));
    await expect(result).rejects.toBeInstanceOf(ApiError);
  });
  it("shows nothing that belongs to another check, and nothing it cannot read", async () => {
    for (const frame of [status(1, "capturing", "running", BOOK), 'event: status\ndata: {"v":2}\n\n', "data: <html>\n\nevent: status\ndata: <html>\n\n"]) {
      const result = watch();
      await pass(0);
      server.line.send(frame);
      expect(await result).toMatchObject({ state: "completed" }); // asked instead
    }
    expect(seen).toEqual([]);
  });
  it("does nothing while the page is hidden and catches up once when it is seen", async () => {
    watch();
    await pass(0);
    hidden = true;
    server.line.drop();
    await pass(10 * 60_000);
    expect(server.lines).toHaveLength(1);
    hidden = false;
    document.dispatchEvent(new Event("visibilitychange"));
    await pass(0);
    expect(server.lines).toHaveLength(2);
    ac.abort();
  });
  it("leaves nothing behind when it is stopped, whatever it was doing", async () => {
    const stages: (() => Promise<unknown>)[] = [
      () => pass(0),                                               // connected
      async () => { await pass(0); server.line.drop(); await pass(10); },   // waiting to reconnect
      async () => { hidden = true; await pass(0); },               // hidden
    ];
    for (const reach of stages) {
      const result = watch();
      await reach();
      const calls = server.calls.length;
      ac.abort();
      await expect(result).rejects.toBeDefined();
      expect(vi.getTimerCount()).toBe(0);
      hidden = false;
      document.dispatchEvent(new Event("visibilitychange"));
      await pass(60_000);
      expect(server.calls).toHaveLength(calls);
    }
    expect(server.lines.every((line) => line.cancelled || line === server.lines[1])).toBe(true);
  });
});
