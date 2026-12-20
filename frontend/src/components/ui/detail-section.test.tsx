import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { DetailSection } from "./detail-section";

describe("DetailSection", () => {
  it("says its main fact while closed, and mounts the body once, on first open", async () => {
    const mounted = vi.fn();
    function Body() {
      mounted();
      return <p>Every figure</p>;
    }
    render(
      <DetailSection title="Correlation" fact="average 0.28">
        <Body />
      </DetailSection>,
    );
    expect(screen.getByText("average 0.28")).toBeVisible();
    expect(mounted).not.toHaveBeenCalled();

    fireEvent.click(screen.getByText("Correlation"));
    expect(await screen.findByText("Every figure")).toBeVisible();

    fireEvent.click(screen.getByText("Correlation"));
    expect(screen.getByText("Every figure")).not.toBeVisible();
  });
});
