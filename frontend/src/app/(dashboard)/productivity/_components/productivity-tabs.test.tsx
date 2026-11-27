import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  usePathname: () => "/productivity",
}));

import { lastFullTabEnd, PRODUCTIVITY_TABS, ProductivityTabs } from "./productivity-tabs";

describe("ProductivityTabs", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(async () => {
    await act(async () => {
      root.unmount();
    });
    container.remove();
  });

  it("keeps every section on one scrolling row", async () => {
    await act(async () => {
      root.render(<ProductivityTabs query="" />);
    });
    const nav = container.querySelector("nav");
    expect(nav?.className).toContain("overflow-x-auto");
    expect(nav?.className).not.toContain("flex-wrap");
    const links = Array.from(container.querySelectorAll("a"));
    expect(links.map((link) => link.textContent)).toEqual(
      PRODUCTIVITY_TABS.map((tab) => tab.label),
    );
    for (const link of links) {
      expect(link.className).toContain("whitespace-nowrap");
      expect(link.className).toContain("h-11");
      expect(link.className).toContain("border-foreground/70");
    }
    expect(links[0]?.className).toContain("bg-foreground");
    expect(links[0]?.className).toContain("text-background");
    expect(links[0]?.className).not.toContain("feel-nav-active");
    expect(links[1]?.className).toContain("text-foreground");
    expect(container.innerHTML).not.toContain("bg-gradient-to-l");
    const more = container.querySelector("button[aria-label='More sections']");
    expect(more).not.toBeNull();
    expect(more?.className).toContain("h-11");
    expect(more?.className).toContain("border-foreground/70");
    expect(more?.className).not.toContain("md:hidden");
    expect(links[3]?.className).toContain("md:hidden");
  });

  it("covers a tab that would otherwise end mid-word", () => {
    const tabs = [
      { left: 0, width: 70 },
      { left: 74, width: 56 },
      { left: 134, width: 108 },
      { left: 246, width: 52 },
      { left: 302, width: 120 },
    ];
    expect(lastFullTabEnd(tabs, 4, 0, 300, 800)).toBe(298);
    expect(lastFullTabEnd(tabs, 4, 0, 800, 800)).toBeNull();
    expect(lastFullTabEnd(tabs, 4, 302, 200, 800)).toBe(120);
  });
});
