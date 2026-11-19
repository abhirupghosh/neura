/**
 * `GitHubConnectBanner`: hidden once connected, a warning with a Connect
 * button otherwise, and it refreshes when the Settings popup reports success.
 * The backend is mocked at `fetch`.
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

import { GitHubConnectBanner } from "../github-connect-banner";
import type { GitHubUserConnection } from "@/lib/api/github-user";

const notConnected: GitHubUserConnection = {
  connected: false,
  state: "not_connected",
  github_login: null,
  github_user_id: null,
  reason: null,
  access_token_expires_at: null,
  refresh_token_expires_at: null,
  connected_at: null,
};

let container: HTMLDivElement;
let root: Root;
let connections: GitHubUserConnection[];
let fetchSpy: ReturnType<typeof vi.fn>;

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  connections = [notConnected];
  fetchSpy = vi.fn(async (url: string) => {
    if (url.endsWith("/github-user/connection")) {
      return json(connections.length > 1 ? connections.shift() : connections[0]);
    }
    if (url.endsWith("/github-user/connect")) {
      return json({ launch_url: "https://api.neura.abhirupghosh.com/api/github-user/connect/launch?state=s" });
    }
    return json({}, 404);
  });
  // eslint-disable-next-line @typescript-eslint/no-explicit-any -- happy-dom shim
  (globalThis as any).fetch = fetchSpy;
});

afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
  // eslint-disable-next-line @typescript-eslint/no-explicit-any -- happy-dom shim
  delete (globalThis as any).fetch;
  vi.restoreAllMocks();
});

async function flush() {
  await act(async () => {
    await new Promise((r) => setTimeout(r, 0));
  });
}

async function render(onConnected?: () => void) {
  await act(async () => {
    root.render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <GitHubConnectBanner onConnected={onConnected} />
      </SWRConfig>,
    );
  });
  await flush();
}

function button(label: string): HTMLButtonElement | undefined {
  return [...container.querySelectorAll("button")].find((b) => b.textContent === label);
}

describe("GitHubConnectBanner", () => {
  it("explains what connecting unlocks and opens the popup", async () => {
    const popup = { location: { href: "about:blank" }, close: vi.fn() };
    const open = vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
    await render();
    const banner = container.querySelector('[data-testid="github-connect-banner"]');
    expect(banner?.getAttribute("role")).toBe("alert");
    expect(banner?.textContent).toContain("Your GitHub account isn't connected.");
    expect(banner?.textContent).toContain("comment, reply, resolve and approve as yourself");
    await act(async () => button("Connect GitHub")!.click());
    await flush();
    expect(open).toHaveBeenCalledTimes(1);
    expect(popup.location.href).toContain("/api/github-user/connect/launch?state=s");
  });

  it("asks to reconnect when the connection expired", async () => {
    connections = [
      { ...notConnected, state: "reconnect_required", github_login: "octocat", reason: "x" },
    ];
    await render();
    expect(container.textContent).toContain("needs to be renewed");
    expect(button("Reconnect GitHub")).toBeTruthy();
  });

  it("disappears after the popup reports success", async () => {
    connections = [
      notConnected,
      { ...notConnected, connected: true, state: "active", github_login: "octocat" },
    ];
    const onConnected = vi.fn();
    await render(onConnected);
    expect(button("Connect GitHub")).toBeTruthy();
    await act(async () => {
      window.dispatchEvent(
        new MessageEvent("message", {
          origin: window.location.origin,
          data: { source: "neura-github-user", ok: true },
        }),
      );
    });
    await flush();
    expect(container.querySelector('[data-testid="github-connect-banner"]')).toBeNull();
    expect(onConnected).toHaveBeenCalled();
  });

  it("ignores messages from other origins", async () => {
    await render();
    const calls = fetchSpy.mock.calls.length;
    await act(async () => {
      window.dispatchEvent(
        new MessageEvent("message", {
          origin: "https://evil.example",
          data: { source: "neura-github-user", ok: true },
        }),
      );
    });
    await flush();
    expect(fetchSpy.mock.calls.length).toBe(calls);
    expect(button("Connect GitHub")).toBeTruthy();
  });
});
