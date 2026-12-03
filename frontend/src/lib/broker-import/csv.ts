/**
 * RFC-4180 CSV parser over the WHOLE text (not line-by-line): broker exports
 * put newlines inside quoted fields, so splitting on "\n" first corrupts rows.
 * Tolerant by design: an unterminated quote consumes the rest of the file as
 * one cell instead of throwing.
 */

/** Strip a UTF-8 byte-order mark. */
export function stripBom(text: string): string {
  return text.charCodeAt(0) === 0xfeff ? text.slice(1) : text;
}

export function parseCsv(input: string): string[][] {
  const text = stripBom(input);
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = "";
  let inQuotes = false;
  // True once the current row has any content, so a trailing newline does not
  // produce a phantom empty row.
  let started = false;

  const endCell = () => {
    row.push(cell);
    cell = "";
  };
  const endRow = () => {
    endCell();
    rows.push(row);
    row = [];
    started = false;
  };

  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (inQuotes) {
      if (c === '"') {
        if (text[i + 1] === '"') {
          cell += '"';
          i++;
        } else {
          inQuotes = false;
        }
      } else {
        cell += c;
      }
      continue;
    }
    if (c === '"') {
      inQuotes = true;
      started = true;
    } else if (c === ",") {
      endCell();
      started = true;
    } else if (c === "\r") {
      if (text[i + 1] === "\n") i++;
      endRow();
    } else if (c === "\n") {
      endRow();
    } else {
      cell += c;
      started = true;
    }
  }
  if (started || cell.length > 0 || row.length > 0) endRow();
  return rows;
}

/** True when every cell is blank. */
export function isBlankRow(row: string[]): boolean {
  return row.every((c) => c.trim() === "");
}

/** Serialise one row back to a single CSV line (newlines in cells → spaces). */
export function toCsvLine(row: string[]): string {
  return row
    .map((c) => {
      const flat = c.replace(/[\r\n]+/g, " ");
      return /[",]/.test(flat) ? `"${flat.replace(/"/g, '""')}"` : flat;
    })
    .join(",");
}
