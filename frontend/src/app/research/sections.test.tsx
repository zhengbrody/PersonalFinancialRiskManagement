/**
 * The whole research page with its real sections, over the server's answer for a
 * made-up company.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderWithQuery } from "@/test-utils";
import bundle from "./__fixtures__/bundle.json";
import coverage from "./__fixtures__/coverage.json";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  useSearchParams: () => new URLSearchParams("ticker=AAA"),
}));
vi.mock("@/lib/auth-context", () => ({
  useAuth: () => ({
    user: { id: "u-1", email: "demo@example.test" },
    accessToken: "test-jwt",
    loading: false,
    configured: true,
  }),
}));
vi.mock("recharts", () => {
  const Pass = ({ children }: { children?: React.ReactNode }) => <div>{children}</div>;
  const Chart = () => <div data-testid="chart" />;
  const Noop = () => null;
  return {
    ResponsiveContainer: Pass,
    ComposedChart: Chart,
    BarChart: Chart,
    ScatterChart: Chart,
    Bar: Noop,
    Line: Noop,
    Scatter: Noop,
    Cell: Noop,
    XAxis: Noop,
    YAxis: Noop,
    ZAxis: Noop,
    CartesianGrid: Noop,
    Tooltip: Noop,
    Legend: Noop,
  };
});

import ResearchPage from "./page";

const REPORT = {
  ticker: "AAA",
  title: "Arbor Analytics (AAA) — Research report",
  as_of: "2026-09-30",
  html: "<html><body>report</body></html>",
  sections: [{ key: "snapshot", title: "Company snapshot", included: true }],
  disclaimer: "",
};

function answer(data: unknown) {
  return new Response(JSON.stringify({ data, error: null, meta: { request_id: "r" } }), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

let requests: string[];

beforeEach(() => {
  sessionStorage.clear();
  requests = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = new URL(String(input), "http://test").pathname;
    requests.push(path);
    if (path.endsWith("/bundle")) return answer({ bundle });
    if (path.endsWith("/coverage")) return answer(coverage);
    if (path.endsWith("/report")) return answer({ report: REPORT });
    return answer({});
  });
});

afterEach(() => vi.restoreAllMocks());

async function openPage() {
  renderWithQuery(<ResearchPage />);
  await screen.findByText(/high confidence, 80%, 3 gaps/);
}

async function openEverything() {
  for (;;) {
    const closed = [...document.querySelectorAll("details")].filter((d) => !d.open);
    if (closed.length === 0) break;
    // jsdom opens a details on click, and sends `toggle` a moment later.
    await act(async () => {
      closed.forEach((d) => d.querySelector("summary")!.click());
      await new Promise((r) => setTimeout(r, 0));
    });
  }
  await screen.findByText(REPORT.title);
}

const sections = () =>
  [...document.querySelectorAll("details > summary")].map((s) => s.textContent);

describe("research page sections", () => {
  it("opens with the figures and keeps every professional table closed", async () => {
    await openPage();

    expect(screen.getByText("$100.00")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "How it screens" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "What stands out" })).toBeInTheDocument();
    expect(sections()).toEqual([
      "Valuation P/E 29.8, base case 54% below the price",
      "Financials revenue +12.6% in a year, net margin 24.0%",
      "Earnings 2026-Q3, EPS beat the estimate by 3.0%",
      "Peers no data",
      "Momentum and ownership uptrend, 3.8% below its 52-week high",
      "News and filings 1 item",
      "Bull and bear points 7 for, 1 against",
      "Sources and gaps high confidence, 80%, 3 gaps",
      "Report to read, print or save",
    ]);
    expect(document.querySelectorAll("details[open]")).toHaveLength(0);
    expect(screen.queryByTestId("chart")).not.toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(requests.filter((p) => p.includes("/research/"))).toEqual([
      "/api/v1/research/AAA/bundle",
      "/api/v1/research/AAA/coverage",
    ]);
  });

  it("builds the report only when its section opens", async () => {
    await openPage();
    await userEvent.setup().click(screen.getByText("Report"));
    expect(await screen.findByText(REPORT.title)).toBeInTheDocument();
    await waitFor(() => expect(requests).toContain("/api/v1/research/AAA/report"));
  });

  it("states one confidence for the page", async () => {
    await openPage();
    expect(document.body.textContent!.match(/confidence/gi)).toHaveLength(1);
    await openEverything();
    const blocks = screen.getAllByLabelText(/confidence/i);
    expect(blocks).toHaveLength(1);
    expect(blocks[0].closest("details")!.querySelector("summary")).toHaveTextContent("Sources and gaps");
    const elsewhere = document.body.textContent!.replace(blocks[0].textContent!, "");
    expect(elsewhere.match(/confidence/gi)).toHaveLength(1); // the closed line above it
  });

  it("uses no developer words, even with everything open", async () => {
    await openPage();
    await openEverything();
    const shared = screen.getByLabelText(/confidence/i).textContent!; // its own component
    const text = document.body.textContent!.replace(shared, "");
    expect(text.length).toBeGreaterThan(3000);
    for (const word of [
      /deterministic/i,
      /fact ?pack/i,
      /backend/i,
      /workbook/i,
      /provenance/i,
      /provider/i,
      /upgrade/i,
      /data plan/i,
      /fallback/i,
      /derived/i,
      /\bthesis\b/i,
      /\d\/\d+ (periods|quarters|years)/,
      /[a-z]_[a-z]/, // raw field names
    ]) {
      expect(text).not.toMatch(word);
    }
    expect(text).toContain("5 of 8 quarters available");
  });
});
