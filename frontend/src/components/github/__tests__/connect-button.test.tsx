/**
 * The GitHub connect button's overflow menu (NEURA-535 follow-up).
 *
 * One interaction test, for the one defect the "it renders" assertions
 * cannot catch: a `DropdownMenuItem` wired to `onSelect`. `DropdownMenuItem`
 * wraps Base UI's `Menu.Item`, whose activation prop is `onClick` — `onSelect`
 * is React's DOM text-selection handler, spread onto the underlying `div`. It
 * type-checks, it renders, and clicking it closes the menu and does nothing
 * else: no install URL fetched, no navigation, and (because the handler that
 * sets them never runs) no spinner and no error message either.
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// React 19 only flushes synchronously inside `act()` when this flag is set,
// and `vitest.config.ts` declares no `setupFiles`. Without it the Base UI
// `Menu` open flag never commits and the content is never portalled into
// `document.body`. Scoped to this file, like the transcripts composer suite.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

import { GitHubConnectButton } from "../connect-button";
import { getGitHubAppInstallUrl, listGitHubAppInstallations } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  getGitHubAppInstallUrl: vi.fn(),
  listGitHubAppInstallations: vi.fn(),
}));

vi.mock("next/link", () => ({
  default: ({ children, href }: { children: React.ReactNode; href: string }) => (
    <a href={href}>{children}</a>
  ),
}));

const getInstallUrlMock = vi.mocked(getGitHubAppInstallUrl);
const listInstallationsMock = vi.mocked(listGitHubAppInstallations);

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  listInstallationsMock.mockResolvedValue([
    {
      id: 1,
      installation_id: 4242,
      account_login: "abhirupghosh",
      account_type: "Organization",
      is_primary: true,
    },
  ] as unknown as Awaited<ReturnType<typeof listGitHubAppInstallations>>);
  getInstallUrlMock.mockResolvedValue({
    install_url: "https://github.com/apps/neura/installations/new",
  } as unknown as Awaited<ReturnType<typeof getGitHubAppInstallUrl>>);
});

afterEach(async () => {
  await act(async () => {
    root.unmount();
  });
  container.remove();
  vi.clearAllMocks();
});

/** Base UI opens on the pointer sequence, not on `click` alone. */
async function openMenu(): Promise<void> {
  const trigger = container.querySelector("button");
  if (!trigger) throw new Error("menu trigger not found");
  await act(async () => {
    trigger.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    trigger.dispatchEvent(new PointerEvent("pointerup", { bubbles: true }));
    trigger.click();
  });
}

async function clickMenuItem(text: string): Promise<void> {
  const item = Array.from(
    document.body.querySelectorAll('[data-slot="dropdown-menu-item"]'),
  ).find((el) => el.textContent?.includes(text)) as HTMLElement | undefined;
  if (!item) throw new Error(`menu item not found: ${text}`);
  await act(async () => {
    item.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
    item.dispatchEvent(new PointerEvent("pointerup", { bubbles: true }));
    item.click();
  });
}

describe("GitHubConnectButton", () => {
  it("fetches the install URL when 'Add another installation' is clicked", async () => {
    await act(async () => {
      root.render(<GitHubConnectButton />);
    });
    // Let SWR resolve the installation list so the menu renders at all.
    await act(async () => {
      await Promise.resolve();
    });
    expect(container.textContent).toContain("abhirupghosh");

    await openMenu();
    await clickMenuItem("Add another installation");

    // With `onSelect` this is 0 calls: the menu closes and nothing else
    // happens anywhere on the page, error surface included.
    expect(getInstallUrlMock).toHaveBeenCalledTimes(1);
  });

  it("fetches the install URL when the item is activated by keyboard", async () => {
    await act(async () => {
      root.render(<GitHubConnectButton />);
    });
    await act(async () => {
      await Promise.resolve();
    });

    await openMenu();

    const item = Array.from(
      document.body.querySelectorAll('[data-slot="dropdown-menu-item"]'),
    ).find((el) => el.textContent?.includes("Add another installation")) as
      | HTMLElement
      | undefined;
    if (!item) throw new Error("menu item not found");

    // Radix's `onSelect` fired for pointer *and* keyboard activation, so the
    // swap to `onClick` is only safe if Base UI routes Enter through it too.
    // Without this, moving off `onSelect` would silently cost keyboard a11y.
    await act(async () => {
      item.focus();
      item.dispatchEvent(
        new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }),
      );
      item.dispatchEvent(
        new KeyboardEvent("keyup", { key: "Enter", bubbles: true, cancelable: true }),
      );
    });

    expect(getInstallUrlMock).toHaveBeenCalledTimes(1);
  });
});
