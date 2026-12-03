/**
 * Test-only builders for SYNTHETIC broker files. Every ticker, date and
 * amount here is invented — no real account data belongs in this repo.
 */

export const RH_HEADER =
  '"Activity Date","Process Date","Settle Date","Instrument","Description","Trans Code","Quantity","Price","Amount"';

export const RH_DISCLAIMER =
  '"","","","","","","","",""\n"The data provided is for informational purposes only. Please consult a professional, this is synthetic footer text, with commas."';

export type Act = {
  date: string;
  instrument?: string;
  description?: string;
  code: string;
  quantity?: string;
  price?: string;
  amount?: string;
};

const q = (s: string) => `"${s.replace(/"/g, '""')}"`;

export function rhRow(a: Act): string {
  return [
    a.date,
    a.date,
    a.date,
    a.instrument ?? "",
    a.description ?? "",
    a.code,
    a.quantity ?? "",
    a.price ?? "",
    a.amount ?? "",
  ]
    .map(q)
    .join(",");
}

/**
 * Build an activity export from rows listed in CHRONOLOGICAL order. By
 * default the file is written newest-first with the trailing blank line and
 * disclaimer, exactly like the real export.
 */
export function rhFile(acts: Act[], opts?: { oldestFirst?: boolean; bare?: boolean }): string {
  const rows = acts.map(rhRow);
  if (!opts?.oldestFirst) rows.reverse();
  const body = [RH_HEADER, ...rows].join("\n");
  return opts?.bare ? body : `${body}\n${RH_DISCLAIMER}\n`;
}

export const buy = (date: string, t: string, qty: string, amount: string, price = ""): Act => ({
  date,
  instrument: t,
  description: `${t} Synthetic Corp\nCUSIP: 000000000`,
  code: "Buy",
  quantity: qty,
  price,
  amount: `($${amount})`,
});

export const sell = (date: string, t: string, qty: string, amount: string, price = ""): Act => ({
  date,
  instrument: t,
  description: `${t} Synthetic Corp\nCUSIP: 000000000`,
  code: "Sell",
  quantity: qty,
  price,
  amount: `$${amount}`,
});

export const opt = (
  date: string,
  code: string,
  contract: string,
  qty: string,
  amount: string,
): Act => ({
  date,
  instrument: contract.split(" ")[0],
  description: contract,
  code,
  quantity: qty,
  amount,
});
