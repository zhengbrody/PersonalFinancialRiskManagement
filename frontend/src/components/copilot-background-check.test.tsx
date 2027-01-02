import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { clearUserScopedStorage } from "@/lib/user-scoped-storage";
import { BOOK, CheckServer, end, refuse, RUN, status } from "@/lib/run-stream.fixtures";
import { renderWithQuery } from "@/test-utils";

const OTHER_BOOK = "55555555-5555-4555-8555-555555555555";
const identity = { userId: "u1", portfolioId: BOOK as string | null, token: "jwt" };
vi.mock("@/lib/auth-context", () => ({
  useAuth: () => ({ user: { id: identity.userId }, accessToken: identity.token }),
}));
vi.mock("@/lib/portfolio-context", () => ({
  usePortfolioContext: () => ({
    activePortfolioId: identity.portfolioId,
    current: identity.portfolioId ? { name: "My book" } : null,
    isLoading: false,
  }),
}));
import { CopilotConversation } from "./copilot-conversation";

const POINTER = `mm:copilot:check:v1:u1:${BOOK}`;
let server: CheckServer;

beforeEach(() => {
  vi.stubEnv("NEXT_PUBLIC_COPILOT_RUNS_ENABLED", "true");
  vi.stubEnv("NEXT_PUBLIC_BACKGROUND_CHECKS_ENABLED", "true");
  vi.spyOn(crypto, "randomUUID").mockReturnValueOnce(RUN);
  sessionStorage.clear();
  const kept = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    getItem: (k: string) => kept.get(k) ?? null,
    setItem: (k: string, v: string) => void kept.set(k, v),
    removeItem: (k: string) => void kept.delete(k),
    key: (i: number) => [...kept.keys()][i] ?? null,
    get length() { return kept.size; },
  });
  Object.assign(identity, { userId: "u1", portfolioId: BOOK, token: "jwt" });
  server = new CheckServer();
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

const open = () => renderWithQuery(<CopilotConversation />);
const click = (name: string) => fireEvent.click(screen.getByRole("button", { name }));
async function begin() {
  const view = open();
  click("Check my portfolio");
  await waitFor(() => expect(server.lines).toHaveLength(1));
  return view;
}
async function tell(...frames: string[]) {
  await act(async () => { server.line.send(...frames); await new Promise((r) => setTimeout(r)); });
}

describe("a check in the background", () => {
  it("shows the step it is really at, and the result only when it is finished", async () => {
    await begin();
    expect(server.posts()[0].body).toEqual({ id: RUN, expected_portfolio_id: BOOK, background: true });
    expect(screen.getByText("Waiting for its turn")).toBeInTheDocument();
    await tell(status(1, "capturing"));
    expect(screen.getByText("Reading prices")).toBeInTheDocument();
    await tell(status(2, "evaluating"));
    expect(screen.getByText("Calculating")).toBeInTheDocument();
    expect(screen.queryByText("The finished check.")).toBeNull();
    expect(screen.queryByRole("progressbar")).toBeNull();
    await tell(status(3, "done", "completed"), end("finished"));
    expect(await screen.findByText("The finished check.")).toBeInTheDocument();
    expect(server.posts()).toHaveLength(1);
    expect(localStorage.getItem(POINTER)).toBeNull();
  });

  it("leaves the input free, and starts no second check", async () => {
    await begin();
    const input = screen.getByRole("textbox");
    fireEvent.change(input, { target: { value: "Check my portfolio" } });
    fireEvent.click(screen.getByTestId("copilot-send"));
    expect(await screen.findByText(/already running above/)).toBeInTheDocument();
    expect(server.posts()).toHaveLength(1);
    fireEvent.change(input, { target: { value: "What is beta?" } });
    fireEvent.click(screen.getByTestId("copilot-send"));
    await waitFor(() => expect(server.calls.some((c) => c.path === "/api/v1/copilot/ask")).toBe(true));
    await tell(status(3, "done", "completed"));
    expect(await screen.findByText("The finished check.")).toBeInTheDocument();
  });

  it("stops watching without stopping the check, and can watch again", async () => {
    await begin();
    await tell(status(1, "capturing"));
    click("Stop watching");
    expect(screen.getByText("Not watching")).toBeInTheDocument();
    await waitFor(() => expect(server.lines[0].cancelled).toBe(true));
    expect(server.posts("/" + RUN + "/cancel")).toHaveLength(0);
    click("Watch again");
    await waitFor(() => expect(server.lines).toHaveLength(2));
    expect(server.line.headers["Last-Event-ID"]).toBe("1");
    await tell(status(4, "done", "completed"));
    expect(await screen.findByText("The finished check.")).toBeInTheDocument();
  });

  it("cancels only when asked, and says so only when the server has", async () => {
    await begin();
    server.cancel = () => Promise.reject(new TypeError("offline"));
    click("Cancel check");
    expect(await screen.findByText(/Cancelling was not confirmed/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel check" })).toBeEnabled();
    server.cancel = server.saved("cancelled", "capturing", 6);
    click("Cancel check");
    expect(await screen.findByText(/^Check cancelled\./)).toBeInTheDocument();
    expect(server.posts()).toHaveLength(1);
    expect(localStorage.getItem(POINTER)).toBeNull();
  });

  it("offers to resume an interrupted check, as the same check", async () => {
    await begin();
    server.read = server.saved("interrupted", "capturing", 3, { error_code: "execution_expired" });
    await tell(status(3, "capturing", "interrupted"));
    expect(await screen.findByText(/was interrupted on the server/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retrieve saved result" })).toBeNull();
    click("Resume");
    await waitFor(() => expect(server.lines).toHaveLength(2));
    expect(server.posts("/" + RUN + "/resume")).toHaveLength(1);
    expect(server.posts()).toHaveLength(1);
    server.read = server.saved("completed", "done", 9);
    await tell(status(9, "done", "completed"));
    expect(await screen.findByText("The finished check.")).toBeInTheDocument();
  });

  it("says when it cannot run a third time", async () => {
    server.start = server.saved("interrupted", "capturing", 8);
    server.resume = () => refuse(409, "run_not_resumable");
    open();
    click("Check my portfolio");
    fireEvent.click(await screen.findByRole("button", { name: "Resume" }));
    expect(await screen.findByText("run_not_resumable.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Resume" })).toBeNull();
    expect(screen.getByRole("button", { name: "Start a new check" })).toBeInTheDocument();
  });

  it.each([
    ["portfolio_changed", /Your holdings changed/],
    ["no_market_data", /No prices could be read/],
    ["something_new", /could not complete this check/],
  ])("explains a failure (%s)", async (code, words) => {
    server.start = server.saved("failed", "done", 4, { error_code: code });
    open();
    click("Check my portfolio");
    expect(await screen.findByText(words)).toBeInTheDocument();
  });
});

describe("coming back to a check", () => {
  it("picks it up after a reload without asking for a new one", async () => {
    const first = await begin();
    await tell(status(2, "evaluating"));
    first.unmount();
    expect(server.lines[0].cancelled).toBe(true);
    open();
    expect(screen.getByText("Calculating")).toBeInTheDocument();
    await waitFor(() => expect(server.lines).toHaveLength(2));
    expect(server.line.headers["Last-Event-ID"]).toBe("2");
    await tell(status(3, "done", "completed"));
    expect(await screen.findByText("The finished check.")).toBeInTheDocument();
    expect(server.posts()).toHaveLength(1);
  });

  it("picks it up when the tab was closed, from nothing but its id", async () => {
    const first = await begin();
    first.unmount();
    sessionStorage.clear();
    expect(localStorage.getItem(POINTER)).toBe(RUN);
    open();
    await waitFor(() => expect(server.lines).toHaveLength(2));
    await tell(status(3, "done", "completed"));
    expect(await screen.findByText("The finished check.")).toBeInTheDocument();
    expect(server.posts()).toHaveLength(1);
  });

  it("picks it up when the page closed before the server had answered", async () => {
    server.start = () => new Promise<Response>(() => undefined);
    const first = open();
    click("Check my portfolio");
    await waitFor(() => expect(server.posts()).toHaveLength(1));
    expect(screen.queryByRole("button", { name: "Cancel check" })).toBeNull();
    first.unmount();
    sessionStorage.clear();
    open();
    await waitFor(() => expect(server.lines).toHaveLength(1));
    expect(server.posts()).toHaveLength(1);
  });

  it("writes nothing for somebody who signed out during the request", async () => {
    let answer: (response: Response) => void = () => undefined;
    const accepted = server.start;
    server.start = () => new Promise<Response>((done) => { answer = done; });
    const view = open();
    click("Check my portfolio");
    await waitFor(() => expect(server.posts()).toHaveLength(1));
    view.unmount();
    clearUserScopedStorage();
    await act(async () => { answer(await accepted()); await new Promise((r) => setTimeout(r, 20)); });
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
  });

  it("keeps the id of a check another tab has started since", async () => {
    await begin();
    localStorage.setItem(POINTER, OTHER_BOOK);
    await tell(status(3, "done", "completed"));
    expect(await screen.findByText("The finished check.")).toBeInTheDocument();
    expect(localStorage.getItem(POINTER)).toBe(OTHER_BOOK);
  });

  it("says so when it turns out never to have started", async () => {
    server.start = () => Promise.reject(new TypeError("offline"));
    server.stream = () => refuse(404, "run_not_found");
    server.read = () => refuse(404, "run_not_found");
    open();
    click("Check my portfolio");
    expect(await screen.findByText(/did not start/)).toBeInTheDocument();
    expect(localStorage.getItem(POINTER)).toBeNull();
  });

  it("goes on with a new token, and waits for one when the old is used up", async () => {
    const view = await begin();
    await tell(status(1, "capturing"), end("reauthenticate"));
    expect(screen.getByText("Reading prices")).toBeInTheDocument();
    expect(server.lines).toHaveLength(1);
    identity.token = "jwt-2";
    view.rerender(<CopilotConversation />);
    await waitFor(() => expect(server.lines).toHaveLength(2));
    expect(server.line.headers.Authorization).toBe("Bearer jwt-2");
    expect(server.posts()).toHaveLength(1);
  });

  it("closes the stream on another portfolio and on sign-out", async () => {
    const view = await begin();
    await tell(status(1, "capturing"));
    identity.portfolioId = OTHER_BOOK;
    view.rerender(<CopilotConversation />);
    expect(server.lines[0].cancelled).toBe(true);
    expect(screen.queryByText("Reading prices")).toBeNull();
    identity.portfolioId = BOOK;
    view.rerender(<CopilotConversation />);
    await waitFor(() => expect(server.lines).toHaveLength(2));

    clearUserScopedStorage();
    Object.assign(identity, { userId: "anonymous", token: "" });
    view.rerender(<CopilotConversation />);
    expect(server.lines[1].cancelled).toBe(true);
    expect(localStorage.getItem(POINTER)).toBeNull();
    expect(server.posts()).toHaveLength(1);
  });
});

describe("when the server cannot take it", () => {
  it("falls back to waiting for the answer when background checks are off there", async () => {
    server.start = () => {
      server.start = () => server.saved("completed", "done", 0, {
        id: server.posts()[1].body?.id, step: null, revision: null,
      })();
      return refuse(503, "background_unavailable");
    };
    open();
    click("Check my portfolio");
    expect(await screen.findByText("The finished check.")).toBeInTheDocument();
    expect(server.posts().map((c) => c.body?.background)).toEqual([true, undefined]);
    expect(screen.getAllByText("Check my portfolio")).toHaveLength(1);
  });

  it("watches the check another tab started instead of starting one", async () => {
    const running = "66666666-6666-4666-8666-666666666666";
    server.start = () => refuse(429, "too_many_active_runs", { run_id: running, portfolio_id: BOOK });
    await begin();
    expect(server.calls.at(-1)?.path).toContain(`/${running}/events`);
    expect(localStorage.getItem(POINTER)).toBe(running);
  });

  it("does not mix in a check of another portfolio", async () => {
    server.start = () => refuse(429, "too_many_active_runs", { run_id: RUN, portfolio_id: OTHER_BOOK });
    open();
    click("Check my portfolio");
    expect(await screen.findByText(/still running for another portfolio/)).toBeInTheDocument();
    expect(server.lines).toHaveLength(0);
  });

  it("offers to start a check that was saved but not picked up", async () => {
    server.start = () => refuse(429, "analysis_queue_full", { saved: true });
    await begin();
    expect(screen.getByText("Saved, but not started yet")).toBeInTheDocument();
    click("Start it again");
    await waitFor(() => expect(server.posts("/" + RUN + "/resume")).toHaveLength(1));
    expect(await screen.findByText("Waiting for its turn")).toBeInTheDocument();
    expect(server.posts()).toHaveLength(1);
  });

  it("says nothing was saved when nothing was", async () => {
    server.start = () => refuse(429, "analysis_queue_full", { saved: false });
    open();
    click("Check my portfolio");
    expect(await screen.findByText("analysis_queue_full.")).toBeInTheDocument();
    expect(server.lines).toHaveLength(0);
    expect(localStorage.getItem(POINTER)).toBeNull();
  });
});

it("does nothing new while the switch is off", async () => {
  vi.stubEnv("NEXT_PUBLIC_BACKGROUND_CHECKS_ENABLED", "false");
  localStorage.setItem(POINTER, RUN);
  server.start = server.saved("completed", "done", 0, { step: null, revision: null });
  open();
  click("Check my portfolio");
  expect(await screen.findByText("The finished check.")).toBeInTheDocument();
  expect(server.posts()[0].body).toEqual({ id: RUN, expected_portfolio_id: BOOK });
  expect(server.lines).toHaveLength(0);
});
