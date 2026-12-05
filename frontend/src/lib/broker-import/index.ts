/**
 * Client-side broker-file import. Pure and dependency-free: the file the user
 * picks is parsed in the browser and never uploaded.
 */

import { parseCsv } from "./csv";
import { importHoldingsSnapshot, looksLikeTransactionHistory } from "./holdings";
import { findRobinhoodHeader, importRobinhoodActivity } from "./robinhood";
import type { ImportOptions, ImportResult } from "./types";

export type {
  ImportFormat,
  ImportedOption,
  ImportedPosition,
  ImportOptions,
  ImportResult,
  ImportSummary,
  ImportWarning,
  LedgerEvent,
  LedgerKind,
} from "./types";
export { parseCsv } from "./csv";

function unknown(code: string, message: string): ImportResult {
  return {
    format: "unknown",
    broker: null,
    positions: [],
    options: [],
    summary: null,
    events: [],
    warnings: [{ code, message }],
  };
}

/**
 * Turn a brokerage CSV into positions. Never throws: anything it cannot read
 * comes back as `format: "unknown"` with a warning.
 */
export function importBrokerFile(text: string, opts?: ImportOptions): ImportResult {
  try {
    if (typeof text !== "string" || text.trim() === "") {
      return unknown("empty_file", "That file looks empty.");
    }
    const table = parseCsv(text);
    const today =
      opts?.today instanceof Date && !Number.isNaN(opts.today.getTime())
        ? opts.today
        : new Date();

    const activity = findRobinhoodHeader(table);
    if (activity) return importRobinhoodActivity(table, activity, today);

    if (looksLikeTransactionHistory(table)) {
      return unknown(
        "transaction_history_unsupported",
        "This looks like a transaction history from a broker we can't read yet. Robinhood activity exports are supported; for other brokers, export your current positions (holdings) instead.",
      );
    }

    const snapshot = importHoldingsSnapshot(table);
    if (snapshot) return snapshot;

    return unknown(
      "unrecognized_format",
      "This doesn't look like a Robinhood activity export or a holdings file with Symbol and Quantity columns.",
    );
  } catch {
    return unknown("parse_failed", "The file could not be read as a CSV.");
  }
}
