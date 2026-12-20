/** Money the size of a company: $3.11B, $450.00M, $14.05. */

const full = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const compact = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  notation: "compact",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
const tick = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  notation: "compact",
  // Said outright: without it older engines write $120.0B and newer ones $120B.
  minimumFractionDigits: 0,
  maximumFractionDigits: 1,
});

export function money(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return "—";
  return (Math.abs(value) < 1e6 ? full : compact).format(value).replace("-", "−");
}

/** The same on a chart axis, where there is room for one decimal. */
export function axisMoney(value: number): string {
  return tick.format(value).replace("-", "−");
}
