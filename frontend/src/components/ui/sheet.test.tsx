import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, describe, expect, it } from "vitest";

import { Sheet, SheetContent } from "./sheet";

describe("Sheet close control", () => {
  let root: Root | null = null;
  let host: HTMLDivElement | null = null;

  afterEach(() => {
    act(() => root?.unmount());
    host?.remove();
    root = null;
    host = null;
  });

  it("draws the close control as a 36px outline button", async () => {
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    await act(async () => {
      root?.render(
        <Sheet defaultOpen>
          <SheetContent>Nav</SheetContent>
        </Sheet>
      );
    });

    const close = [...document.body.querySelectorAll("button")].find((node) =>
      node.textContent?.includes("Close"),
    );
    const tokens = close?.className.split(/\s+/) ?? [];
    expect(tokens).toContain("size-9");
    expect(tokens).toContain("border-foreground/70");
  });
});
