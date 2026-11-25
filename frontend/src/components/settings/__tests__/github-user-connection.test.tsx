/**
 * Settings section for "act on GitHub as yourself": shows the connected
 * account, disconnects, and finishes the popup's `#github_user_pending` hop.
 * The backend is mocked at `fetch`.
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

import { GitHubUserConnectionPanel } from "../github-user-connection";
import type { GitHubUserConnection } from "@/lib/api/github-user";

const active: GitHubUserConnection = {
  connected: true,
  state: "active",
  github_login: "octocat",
  github_user_id: 42,
  reason: null,
  access_token_expires_at: null,
  refresh_token_expires_at: null,
  connected_at: "2026-11-18T12:00:00+00:00",
};
const notConnected: GitHubUserConnection = {
  ...active,
  connected: false,
  state: "not_connected",
  github_login: null,
  github_user_id: null,
};

let container: HTMLDivElement;
let root: Root;
let connection: GitHubUserConnection;
let fetchSpy: ReturnType<typeof vi.fn>;
type FetchImpl = (url: string, init?: RequestInit) => Promise<Response>;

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
  window.history.replaceState({}, "", "/settings");
  connection = active;
  fetchSpy = vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (url.endsWith("/github-user/connection") && method === "DELETE") {
      connection = notConnected;
      return json({ disconnected: true, revoked_on_github: true });
    }
    if (url.endsWith("/github-user/connection")) return json(connection);
    if (url.endsWith("/github-user/connect/complete")) {
      connection = active;
      return json(active);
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

async function render() {
  await act(async () => {
    root.render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <GitHubUserConnectionPanel />
      </SWRConfig>,
    );
  });
  await flush();
}

function button(label: string): HTMLButtonElement | undefined {
  return [...container.querySelectorAll("button")].find((b) => b.textContent === label);
}

describe("GitHubUserConnectionPanel", () => {
  it("shows the connected account and disconnects", async () => {
    await render();
    expect(container.textContent).toContain("Connected as");
    expect(container.querySelector('a[href="https://github.com/octocat"]')).not.toBeNull();
    expect(button("Connect GitHub")).toBeUndefined();
    await act(async () => button("Disconnect")!.click());
    await flush();
    const deletes = fetchSpy.mock.calls.filter(([, init]) => init?.method === "DELETE");
    expect(deletes).toHaveLength(1);
    expect(container.textContent).toContain("GitHub accepted the revoke request");
    expect(container.textContent).toContain("Not connected");
  });

  it("offers Connect when not connected", async () => {
    connection = notConnected;
    const popup = { location: { href: "about:blank" }, close: vi.fn() };
    const open = vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
    await render();
    expect(container.textContent).toContain("Not connected");
    expect(button("Disconnect")).toBeUndefined();
    await act(async () => button("Enable actions")!.click());
    await flush();
    expect(open).toHaveBeenCalled();
  });

  it("completes the pending hash and clears it", async () => {
    connection = notConnected;
    window.history.replaceState({}, "", "/settings#github_user_pending=handle-1");
    await render();
    await flush();
    const complete = fetchSpy.mock.calls.find(([url]) => String(url).endsWith("/connect/complete"));
    expect(complete).toBeTruthy();
    expect(JSON.parse(String(complete![1].body))).toEqual({ token: "handle-1" });
    expect(window.location.hash).toBe("");
    expect(container.textContent).toContain("Connected GitHub as octocat");
  });

  it("keeps the pending handle after a transient failure and retries it", async () => {
    connection = notConnected;
    let attempts = 0;
    const base = fetchSpy.getMockImplementation() as FetchImpl;
    fetchSpy.mockImplementation(async (url: string, init?: RequestInit) => {
      if (String(url).endsWith("/connect/complete") && attempts++ === 0) {
        return json({ detail: { code: "unavailable", message: "Cannot finish connecting GitHub right now" } }, 503);
      }
      return base(url, init);
    });
    window.history.replaceState({}, "", "/settings#github_user_pending=handle-2");
    await render();
    await flush();
    expect(container.textContent).toContain("Cannot finish connecting GitHub right now");
    expect(window.location.hash).toBe("#github_user_pending=handle-2");
    expect(button("Connect GitHub")).toBeUndefined();
    await act(async () => button("Finish connecting")!.click());
    await flush();
    const completes = fetchSpy.mock.calls.filter(([url]) => String(url).endsWith("/connect/complete"));
    expect(completes).toHaveLength(2);
    expect(JSON.parse(String(completes[1][1].body))).toEqual({ token: "handle-2" });
    expect(window.location.hash).toBe("");
    expect(container.textContent).toContain("Connected GitHub as octocat");
    expect(button("Finish connecting")).toBeUndefined();
  });

  it("keeps the pending handle after a rate limit", async () => {
    connection = notConnected;
    const base = fetchSpy.getMockImplementation() as FetchImpl;
    fetchSpy.mockImplementation(async (url: string, init?: RequestInit) => {
      if (String(url).endsWith("/connect/complete")) {
        return json({ detail: "Too many requests" }, 429);
      }
      return base(url, init);
    });
    window.history.replaceState({}, "", "/settings#github_user_pending=handle-4");
    await render();
    await flush();
    expect(window.location.hash).toBe("#github_user_pending=handle-4");
    expect(button("Finish connecting")).toBeDefined();
  });

  it("shows the connection when the server committed before the response was lost", async () => {
    connection = notConnected;
    const base = fetchSpy.getMockImplementation() as FetchImpl;
    fetchSpy.mockImplementation(async (url: string, init?: RequestInit) => {
      if (String(url).endsWith("/connect/complete")) {
        connection = active; // stored server-side, then the gateway timed out
        return json({ detail: "Gateway timeout" }, 504);
      }
      return base(url, init);
    });
    window.history.replaceState({}, "", "/settings#github_user_pending=handle-5");
    await render();
    await flush();
    expect(container.textContent).toContain("Connected GitHub as octocat");
    expect(window.location.hash).toBe("");
    expect(button("Finish connecting")).toBeUndefined();
  });

  it("does not read an existing connection as this attempt's success", async () => {
    // Another window already connected account A; this popup's attempt for B hits a 503.
    connection = active;
    const base = fetchSpy.getMockImplementation() as FetchImpl;
    fetchSpy.mockImplementation(async (url: string, init?: RequestInit) => {
      if (String(url).endsWith("/connect/complete")) {
        return json({ detail: { code: "unavailable", message: "Cannot finish connecting GitHub right now" } }, 503);
      }
      return base(url, init);
    });
    window.history.replaceState({}, "", "/settings#github_user_pending=handle-6");
    await render();
    await flush();
    expect(container.textContent).toContain("Cannot finish connecting GitHub right now");
    expect(window.location.hash).toBe("#github_user_pending=handle-6");
    expect(button("Finish connecting")).toBeDefined();
  });

  it("shows a definite rejection even while another connection is active", async () => {
    connection = active;
    const base = fetchSpy.getMockImplementation() as FetchImpl;
    fetchSpy.mockImplementation(async (url: string, init?: RequestInit) => {
      if (String(url).endsWith("/connect/complete")) {
        return json({ detail: { code: "github_account_in_use", message: "This GitHub account is already connected to another Neura user." } }, 409);
      }
      return base(url, init);
    });
    window.history.replaceState({}, "", "/settings#github_user_pending=handle-7");
    await render();
    await flush();
    expect(container.textContent).toContain("already connected to another Neura user");
    expect(window.location.hash).toBe("");
  });

  it("accepts a lost response when a newer connection replaced the old one", async () => {
    connection = active;
    const base = fetchSpy.getMockImplementation() as FetchImpl;
    fetchSpy.mockImplementation(async (url: string, init?: RequestInit) => {
      if (String(url).endsWith("/connect/complete")) {
        connection = { ...active, github_login: "hubot", connected_at: "2026-11-19T09:00:00+00:00" };
        return json({ detail: "Gateway timeout" }, 504);
      }
      return base(url, init);
    });
    window.history.replaceState({}, "", "/settings#github_user_pending=handle-8");
    await render();
    await flush();
    expect(container.textContent).toContain("Connected GitHub as hubot");
    expect(window.location.hash).toBe("");
  });

  it("does not count any connection as success when the earlier status read failed", async () => {
    connection = active;
    const base = fetchSpy.getMockImplementation() as FetchImpl;
    let completed = false;
    fetchSpy.mockImplementation(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      // Every status read before the attempt fails; the re-read after it succeeds.
      if (String(url).endsWith("/github-user/connection") && method === "GET" && !completed) {
        return json({ detail: "boom" }, 500);
      }
      if (String(url).endsWith("/connect/complete")) {
        completed = true;
        return json({ detail: "Gateway timeout" }, 504);
      }
      return base(url, init);
    });
    window.history.replaceState({}, "", "/settings#github_user_pending=handle-9");
    await render();
    await flush();
    expect(container.textContent).not.toContain("Connected GitHub as");
    expect(window.location.hash).toBe("#github_user_pending=handle-9");
  });

  it("does not count an older connected_at as a new connection", async () => {
    connection = active;
    const base = fetchSpy.getMockImplementation() as FetchImpl;
    fetchSpy.mockImplementation(async (url: string, init?: RequestInit) => {
      if (String(url).endsWith("/connect/complete")) {
        connection = { ...active, connected_at: "2026-11-01T00:00:00+00:00" };
        return json({ detail: "Gateway timeout" }, 504);
      }
      return base(url, init);
    });
    window.history.replaceState({}, "", "/settings#github_user_pending=handle-10");
    await render();
    await flush();
    expect(container.textContent).not.toContain("Connected GitHub as");
    expect(button("Finish connecting")).toBeDefined();
  });

  it("drops a parked retry handle when the user disconnects", async () => {
    connection = active;
    const base = fetchSpy.getMockImplementation() as FetchImpl;
    fetchSpy.mockImplementation(async (url: string, init?: RequestInit) => {
      if (String(url).endsWith("/connect/complete")) {
        return json({ detail: { code: "unavailable", message: "Cannot finish connecting GitHub right now" } }, 503);
      }
      return base(url, init);
    });
    window.history.replaceState({}, "", "/settings#github_user_pending=handle-11");
    await render();
    await flush();
    expect(button("Finish connecting")).toBeDefined();
    await act(async () => button("Disconnect")!.click());
    await flush();
    expect(window.location.hash).toBe("");
    expect(button("Finish connecting")).toBeUndefined();
  });

  it("drops the pending handle after a final rejection", async () => {
    connection = notConnected;
    const base = fetchSpy.getMockImplementation() as FetchImpl;
    fetchSpy.mockImplementation(async (url: string, init?: RequestInit) => {
      if (String(url).endsWith("/connect/complete")) {
        return json({ detail: { code: "expired", message: "GitHub connection expired. Try connecting again." } }, 400);
      }
      return base(url, init);
    });
    window.history.replaceState({}, "", "/settings#github_user_pending=handle-3");
    await render();
    await flush();
    expect(container.textContent).toContain("GitHub connection expired");
    expect(window.location.hash).toBe("");
    expect(button("Finish connecting")).toBeUndefined();
    expect(button("Enable actions")).toBeDefined();
  });

  it("maps a callback error code to a fixed message", async () => {
    connection = notConnected;
    window.history.replaceState({}, "", "/settings#github_user_error=browser_mismatch");
    await render();
    expect(container.textContent).toContain("same browser window");
    expect(window.location.hash).toBe("");
  });
});
