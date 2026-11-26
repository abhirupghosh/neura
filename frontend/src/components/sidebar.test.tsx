/**
 * The rail groups the existing destinations and drops the ink wordmark block.
 * Link names stay exact so e2e can still click "Chat".
 */

import React, { act } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

vi.mock("next/link", () => ({
  default: ({
    href,
    children,
    ...props
  }: React.AnchorHTMLAttributes<HTMLAnchorElement> & { href: string }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/chat",
}));

vi.mock("@/lib/auth/client", () => ({
  useSession: () => ({
    data: { user: { name: "Ada Lovelace", email: "ada@abhirupghosh.com" } },
  }),
  signOut: vi.fn(),
}));

vi.mock("@/components/project-picker", () => ({
  ProjectPicker: () => <div>Projects</div>,
}));

vi.mock("@/components/theme-toggle", () => ({
  ThemeToggle: () => <button type="button">Theme</button>,
}));

import { Sidebar } from "./sidebar";

let root: Root | null = null;
let host: HTMLDivElement | null = null;

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
});

describe("Sidebar", () => {
  it("groups destinations, marks Chat current, and uses a type wordmark", () => {
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    act(() => {
      root?.render(<Sidebar />);
    });

    const rail = host.querySelector("[data-testid='sidebar-rail']");
    expect(rail).not.toBeNull();
    const text = rail?.textContent ?? "";
    expect(text.indexOf("Work")).toBeGreaterThanOrEqual(0);
    expect(text.indexOf("Work")).toBeLessThan(text.indexOf("Code"));
    expect(text.indexOf("Code")).toBeLessThan(text.indexOf("Network"));

    const chat = rail?.querySelector("a[href='/chat']");
    expect(chat?.textContent).toBe("Chat");
    expect(chat?.getAttribute("aria-current")).toBe("page");
    expect(rail?.querySelector("a[href='/reviews']")?.textContent).toBe("Reviews");
    expect(rail?.querySelector("a[href='/settings']")?.textContent).toBe("Settings");
    expect(rail?.textContent).toContain("Sign out");

    expect(rail?.querySelector("img[src='/brand/neura-logo.svg']")).not.toBeNull();
    const mark = [...(rail?.querySelectorAll("span") ?? [])].find(
      (node) => node.childNodes.length === 1 && node.textContent === "Neura",
    );
    expect(mark?.className).toContain("font-heading");
    expect(mark?.className).not.toContain("font-bold");
    expect(rail?.querySelector(".bg-foreground")).toBeNull();

    const nav = rail?.querySelector("nav");
    expect(nav?.className).toContain("md:overflow-y-hidden");
    expect(nav?.className).not.toContain("md:overflow-y-auto");
    expect(rail?.className).toContain("overflow-hidden");
    expect(rail?.className).toContain("h-full");
    expect(rail?.className).not.toContain("h-dvh");
  });
});
