import { act } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("next/link", () => ({
  default: ({
    children,
    ...rest
  }: { children: React.ReactNode } & Record<string, unknown>) => (
    <a {...(rest as Record<string, string>)}>{children}</a>
  ),
}));

import { TranscriptsIaFixture } from "./transcripts-ia-fixture";

let host: HTMLDivElement;
let root: Root | null;

afterEach(() => {
  act(() => root?.unmount());
  host.remove();
});

describe("TranscriptsIaFixture", () => {
  it("insets nested status pills to the parent card padding and matches the phone search to the date control", async () => {
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    await act(async () => {
      root?.render(<TranscriptsIaFixture />);
    });

    const family = host.querySelector("[data-testid='session-children']");
    const tokens = family?.className.split(/\s+/) ?? [];
    expect(tokens).toContain("pr-3");
    expect(tokens).toContain("border-x");

    const search = host.querySelector("[aria-label='Search sessions and messages…']");
    const searchTokens = search?.parentElement?.className.split(/\s+/) ?? [];
    expect(searchTokens).toContain("max-md:h-11");
    expect(searchTokens).toContain("border-foreground/70");
  });
});
