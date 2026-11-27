/**
 * The rail groups the existing destinations and drops the ink wordmark block.
 * Link names stay exact so e2e can still click "Chat".
 */

import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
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

import { signOut } from "@/lib/auth/client";
import { Sidebar } from "./sidebar";

let root: Root | null = null;
let host: HTMLDivElement | null = null;

const themeStore = new Map<string, string>();

beforeEach(() => {
  themeStore.clear();
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => themeStore.get(key) ?? null,
    setItem: (key: string, value: string) => {
      themeStore.set(key, value);
    },
    removeItem: (key: string) => {
      themeStore.delete(key);
    },
    clear: () => themeStore.clear(),
    key: () => null,
    get length() {
      return themeStore.size;
    },
  });
});

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
  vi.unstubAllGlobals();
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
    expect(chat?.className).toContain("bg-foreground");
    expect(chat?.className).toContain("text-background");
    expect(chat?.className).toContain("min-h-8");
    expect(chat?.className).toContain("border-foreground/70");
    const library = rail?.querySelector("a[href='/library']");
    expect(library?.className).toContain("min-h-8");
    expect(library?.className).toContain("border-foreground/70");
    expect(chat?.className).not.toContain("feel-nav-active");

    const menu = host.querySelector("[data-testid='mobile-nav-trigger']");
    const menuTokens = menu?.className.split(/\s+/) ?? [];
    expect(menuTokens).toContain("size-11");
    expect(menuTokens).toContain("border-foreground/70");
    expect(rail?.querySelector("a[href='/reviews']")?.textContent).toBe("Reviews");
    expect(rail?.textContent).toContain("Ada Lovelace");
    expect(rail?.querySelector("a[href='/settings']")).toBeNull();
    expect(rail?.textContent).not.toContain("Sign out");

    expect(rail?.querySelector("img[src='/brand/neura-logo.svg']")).not.toBeNull();
    const mark = [...(rail?.querySelectorAll("span") ?? [])].find(
      (node) => node.childNodes.length === 1 && node.textContent === "Neura",
    );
    expect(mark?.className).toContain("font-heading");
    expect(mark?.className).not.toContain("font-bold");
    expect(rail?.querySelector(".bg-foreground")).toBe(chat);
    const account = rail?.querySelector("[data-testid='account-menu']");
    expect(account?.className).toContain("min-h-8");
    expect(account?.className).toContain("border-foreground/70");

    const nav = rail?.querySelector("nav");
    expect(nav?.className).toContain("md:overflow-y-hidden");
    expect(nav?.className).not.toContain("md:overflow-y-auto");
    expect(rail?.className).toContain("overflow-hidden");
    expect(rail?.className).toContain("h-full");
    expect(rail?.className).not.toContain("h-dvh");
  });

  it("opens settings, theme, and sign out from the name", async () => {
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    act(() => {
      root?.render(<Sidebar />);
    });

    expect(document.body.querySelector("[data-slot='dropdown-menu-content']")).toBeNull();

    const trigger = host.querySelector("[data-testid='account-menu']");
    if (!(trigger instanceof HTMLElement)) throw new Error("account menu missing");
    act(() => {
      trigger.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
      trigger.dispatchEvent(new PointerEvent("pointerup", { bubbles: true }));
      trigger.click();
    });

    const settings = document.body.querySelector("a[href='/settings']");
    expect(settings?.textContent).toContain("Settings");
    expect(document.body.textContent).toContain("Light");
    expect(document.body.textContent).toContain("Dark");
    expect(document.body.textContent).toContain("System");

    const signOutItem = [...document.body.querySelectorAll("[data-slot='dropdown-menu-item']")].find(
      (el) => el.textContent?.includes("Sign out"),
    );
    if (!(signOutItem instanceof HTMLElement)) throw new Error("sign out missing");
    await act(async () => {
      signOutItem.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
      signOutItem.dispatchEvent(new PointerEvent("pointerup", { bubbles: true }));
      signOutItem.click();
    });
    expect(signOut).toHaveBeenCalledOnce();
  });
});
