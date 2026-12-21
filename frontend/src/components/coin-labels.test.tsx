/**
 * A coin held in the account reads by name ("Bitcoin (BTC)") wherever Analyze
 * or Copilot lists a holding; every other ticker reads exactly as before.
 */

import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import type { Concentration, ScoreResponse } from "@/lib/schemas";
import type { CopilotAnswer } from "@/lib/queries";

vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));

import { CopilotAnswerCard } from "./copilot-answer";
import { DataProvenance } from "./data-provenance";
import { buildLevers } from "./improve-score";
import { ScoreConcentration } from "./score-concentration";
import { ConfidenceBadge } from "./score-change-report";

const conc = (top: string) =>
  ({ num_holdings: 5, sectors: [], top_holding_ticker: top, top_holding_weight: 0.42, top5_weight: 0.9 }) as Concentration;

describe("coin names in Analyze", () => {
  it("names the largest holding by coin name in the concentration card", () => {
    render(<ScoreConcentration concentration={conc("BTC-USD")} />);
    expect(screen.getByText("Top · Bitcoin (BTC)")).toBeInTheDocument();
    expect(screen.getByText(/Bitcoin \(BTC\) is 42% of your book/)).toBeInTheDocument();
  });

  it("leaves a stock ticker, including a bare BTC, as it is", () => {
    render(<ScoreConcentration concentration={conc("BTC")} />);
    expect(screen.getByText("Top · BTC")).toBeInTheDocument();
    expect(screen.getByText(/BTC is 42% of your book/)).toBeInTheDocument();
  });

  it("names a coin with no price in the data footer", () => {
    render(
      <DataProvenance
        priceProvenance={{ primary: "massive", fallback: "yfinance", missing: ["BTC-USD", "ABC"], trading_days: 252 }}
      />,
    );
    expect(screen.getByText("Missing: Bitcoin (BTC), ABC")).toBeInTheDocument();
  });

  it("names a coin in the lever text, but asks Copilot about the pair it can look up", () => {
    const score = {
      overall_score: 600,
      risk_preference: 3,
      risk_target: {},
      metrics: { annual_volatility: 0.12, beta_to_benchmark: 0.8, max_drawdown: -0.12, sharpe_ratio: 1.1, leverage: 1 },
      dimensions: {},
      concentration: { top_holding_ticker: "ETH-USD", top_holding_weight: 0.5 },
      options: null,
    } as unknown as ScoreResponse;
    const lever = buildLevers(score).find((l) => l.key === "concentration")!;
    expect(lever.detail).toMatch(/^Ethereum \(ETH\) is 50% of your holdings/);
    expect(lever.q).toContain("ETH-USD");
  });

  it("names a coin with no price in the confidence note", () => {
    const metrics = { confidence: "low", data_quality: 0.4, dropped_tickers: ["SOL-USD", "CCC"] };
    render(<ConfidenceBadge metrics={metrics as unknown as ScoreResponse["metrics"]} />);
    expect(screen.getByText(/missing price data for Solana \(SOL\), CCC/)).toBeInTheDocument();
  });
});

describe("coin names in Copilot", () => {
  it("labels the tickers an answer is about", () => {
    const answer = {
      intent: "explain_metric",
      tickers: ["BTC-USD", "AAPL"],
      answer_markdown: "Text.",
      evidence: [],
      data_only: true,
    } as unknown as CopilotAnswer;
    render(<CopilotAnswerCard answer={answer} />);
    expect(screen.getByText("Bitcoin (BTC)")).toBeInTheDocument();
    expect(screen.getByText("AAPL")).toBeInTheDocument();
    expect(screen.queryByText("BTC-USD")).not.toBeInTheDocument();
  });
});
