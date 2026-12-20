import { describe, expect, it } from "vitest";

import { axisMoney, money } from "./research-format";

describe("company-sized money", () => {
  it("keeps the figures a whole billion would hide", () => {
    expect([3.11e9, 3.5e9].map(money)).toEqual(["$3.11B", "$3.50B"]);
    expect([3.11e9, 3.5e9, 120e9].map(axisMoney)).toEqual(["$3.1B", "$3.5B", "$120B"]);
  });

  it("writes small amounts in full, losses with a minus, and gaps as a dash", () => {
    expect(money(1234.5)).toBe("$1,234.50");
    expect(money(-2.5e6)).toBe("−$2.50M");
    expect(money(null)).toBe("—");
    expect(money(Number.NaN)).toBe("—");
  });
});
