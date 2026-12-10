/** The ledger hooks: gated off by default, and what they put on the wire. */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { LedgerEvent } from "@/lib/broker-import";

vi.mock("@/lib/auth-context", () => ({
  useAuth: () => ({ accessToken: "jwt", user: { id: "u1" } }),
}));

import {
  eventsToCsv,
  isTransactionHistoryEnabled,
  useDeleteLedgerBatch,
  useImportLedger,
  useExportLedger,
  useLedgerOverview,
  useLedgerPerformance,
} from "./ledger";

const client = () => new QueryClient({ defaultOptions: { queries: { retry: false } } });
function wrapper(qc = client()) {
  return function Providers({ children }: { children: React.ReactNode }) {
    return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
  };
}
type Call = { url: string; method: string; body: unknown; auth: string | null };
let calls: Call[];
beforeEach(() => {
  calls = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const headers = new Headers((init as RequestInit | undefined)?.headers);
    calls.push({
      url: String(input),
      method: (init as RequestInit | undefined)?.method ?? "GET",
      body: (init as RequestInit | undefined)?.body ? JSON.parse(String((init as RequestInit).body)) : null,
      auth: headers.get("authorization"),
    });
    const data = String(input).endsWith("/import")
      ? { batch_id: "b1", rows_received: 1, rows_stored: 1, rows_duplicate: 0 }
      : String(input).includes("/batches/")
        ? { deleted: true }
        : String(input).endsWith("/events")
          ? { events: [DEPOSIT] }
        : String(input).endsWith("/performance")
          ? PERFORMANCE
        : { batches: [], years: [], events: 0, first_on: null, last_on: null };
    return new Response(JSON.stringify({ data, error: null, meta: { request_id: "r" } }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  });
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

const EVENT: LedgerEvent = {
  occurred_on: "2026-02-10",
  kind: "dividend",
  ticker: "ZETA",
  quantity: null,
  price: null,
  amount: 1.25,
  option_type: null,
  strike: null,
  expiry: null,
};

describe("ledger", () => {
  it("is off unless the build flag is exactly 'true'", () => {
    expect(isTransactionHistoryEnabled()).toBe(false);
    vi.stubEnv("NEXT_PUBLIC_TRANSACTION_HISTORY_ENABLED", "1");
    expect(isTransactionHistoryEnabled()).toBe(false);
    vi.stubEnv("NEXT_PUBLIC_TRANSACTION_HISTORY_ENABLED", "true");
    expect(isTransactionHistoryEnabled()).toBe(true);
  });

  it("makes no overview request while the feature is off", async () => {
    renderHook(() => useLedgerOverview("pf1"), { wrapper: wrapper() });
    await new Promise((r) => setTimeout(r, 20));
    expect(calls).toEqual([]);
  });

  it("reads the overview for the given portfolio with the user's token", async () => {
    vi.stubEnv("NEXT_PUBLIC_TRANSACTION_HISTORY_ENABLED", "true");
    const { result } = renderHook(() => useLedgerOverview("pf1"), { wrapper: wrapper() });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toMatch(/\/api\/v1\/portfolios\/pf1\/transactions$/);
    expect(calls[0].auth).toBe("Bearer jwt");
  });

  it("sends only what each event states: unstated fields are left out, not sent as null", async () => {
    const { result } = renderHook(() => useImportLedger(), { wrapper: wrapper() });
    await result.current.mutateAsync({
      portfolioId: "pf1",
      history: { source: "robinhood_activity", events: [EVENT] },
    });
    expect(calls[0].method).toBe("POST");
    expect(calls[0].url).toMatch(/\/portfolios\/pf1\/transactions\/import$/);
    expect(calls[0].body).toEqual({
      source: "robinhood_activity",
      events: [{ occurred_on: "2026-02-10", kind: "dividend", ticker: "ZETA", amount: 1.25 }],
    });
  });

  it("refetches the overview after an import and after a delete", async () => {
    vi.stubEnv("NEXT_PUBLIC_TRANSACTION_HISTORY_ENABLED", "true");
    const qc = client();
    const overview = renderHook(() => useLedgerOverview("pf1"), { wrapper: wrapper(qc) });
    await waitFor(() => expect(overview.result.current.isSuccess).toBe(true));
    const reads = () => calls.filter((c) => c.method === "GET").length;
    expect(reads()).toBe(1);

    const importer = renderHook(() => useImportLedger(), { wrapper: wrapper(qc) });
    await importer.result.current.mutateAsync({
      portfolioId: "pf1",
      history: { source: "robinhood_activity", events: [EVENT] },
    });
    await waitFor(() => expect(reads()).toBe(2));

    const deleter = renderHook(() => useDeleteLedgerBatch(), { wrapper: wrapper(qc) });
    await deleter.result.current.mutateAsync({ portfolioId: "pf1", batchId: "b1" });
    expect(calls.at(-2)?.method === "DELETE" || calls.at(-1)?.method === "DELETE").toBe(true);
    expect(calls.some((c) => c.url.endsWith("/transactions/batches/b1"))).toBe(true);
    await waitFor(() => expect(reads()).toBe(3));
  });
});

const DEPOSIT = {
  occurred_on: "2025-01-02", kind: "deposit", ticker: null, quantity: null, price: null,
  amount: 100.5, option_type: null, strike: null, expiry: null,
}; // prettier-ignore
const PERFORMANCE = {
  realized: { years: [], excluded: [] },
  account: {
    available: false, reasons: ["no_deposits"], mismatched: [], ledger_cash: 0, saved_cash: 0,
    since: null, deposited: 0, withdrawn: 0, includes_free_shares: false, gain: null, return_on_deposits: null, annualized_return: null,
  },
}; // prettier-ignore

describe("performance and export", () => {
  it("asks the server for performance and refetches it when an import is deleted", async () => {
    const qc = client();
    const perf = renderHook(() => useLedgerPerformance("pf1"), { wrapper: wrapper(qc) });
    await waitFor(() => expect(perf.result.current.data?.account.reasons).toEqual(["no_deposits"]));
    expect(calls[0]).toMatchObject({ method: "GET", auth: "Bearer jwt" });
    expect(calls[0].url).toMatch(/\/portfolios\/pf1\/transactions\/performance$/);

    const del = renderHook(() => useDeleteLedgerBatch(), { wrapper: wrapper(qc) });
    await del.result.current.mutateAsync({ portfolioId: "pf1", batchId: "b1" });
    await waitFor(() =>
      expect(calls.filter((c) => c.url.endsWith("/performance"))).toHaveLength(2),
    );
  });

  it("writes every column, keeps numbers as numbers, and cannot produce a formula", () => {
    const csv = eventsToCsv([
      DEPOSIT,
      { ...DEPOSIT, kind: "fee", amount: -5 },
      { ...DEPOSIT, kind: "buy", ticker: "=HYPERLINK(1)" },
    ]);
    expect(csv.split("\n")).toEqual([
      "occurred_on,kind,ticker,quantity,price,amount,option_type,strike,expiry",
      "2025-01-02,deposit,,,,100.5,,,",
      "2025-01-02,fee,,,,-5,,,",
      "2025-01-02,buy,'=HYPERLINK(1),,,100.5,,,",
      "",
    ]);
  });

  it("downloads the file the server's events make", async () => {
    const texts: BlobPart[] = [];
    vi.stubGlobal("URL", Object.assign(URL, {
      createObjectURL: () => "blob:x", revokeObjectURL: () => {},
    })); // prettier-ignore
    vi.spyOn(globalThis, "Blob").mockImplementation(function (parts?: BlobPart[]) {
      texts.push(...(parts ?? []));
      return {} as Blob;
    } as never);
    const exporting = renderHook(() => useExportLedger(), { wrapper: wrapper() });
    await exporting.result.current.mutateAsync("pf1");
    expect(calls[0].url).toMatch(/\/portfolios\/pf1\/transactions\/events$/);
    expect(texts).toEqual([eventsToCsv([DEPOSIT])]);
  });
});
