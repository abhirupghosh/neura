import React, { act, type ComponentType } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

import { buildSessionsUrl, type HostView, type SessionView, type SessionsResponse } from "@/lib/api/agent-mesh";

vi.mock("next/link", () => ({
  default: ({ href, children, ...props }: React.AnchorHTMLAttributes<HTMLAnchorElement> & { href: string }) => (
    <a href={href} {...props}>{children}</a>
  ),
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: () => {}, push: () => {} }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/agents",
}));
vi.mock("@/lib/auth/client", () => ({
  useSession: () => ({ data: { user: { name: "Ada Lovelace", email: "ada@abhirupghosh.com" } } }),
  signOut: vi.fn(),
}));
vi.mock("@/components/project-picker", () => ({ ProjectPicker: () => <div>Projects</div> }));

import AgentsPage from "../page";
import { Sidebar } from "@/components/sidebar";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
if (typeof Element.prototype.getAnimations !== "function") Element.prototype.getAnimations = () => [];

const sessionDefaults: Omit<SessionView, "session_id"> = {
  external_session_id: "ext", tool: "claude", surface: "terminal", state: "idle", reach: "next_turn",
  name: null, repo: null, branch: null, ticket_id: null, started_at: null,
  last_activity_at: "2026-11-28T09:40:00Z", pending_messages: 0,
};
function session(session_id: string, over: Partial<SessionView> = {}): SessionView {
  return { ...sessionDefaults, ...over, session_id, external_session_id: session_id };
}
function host(host_id: string, hostname: string, sessions: SessionView[], over: Partial<HostView> = {}): HostView {
  return {
    host_id, hostname, kind: "daemon", os: "linux",
    owner: { user_id: "user-1", email: "ada@abhirupghosh.com", name: "Ada" },
    daemon_status: "online", last_seen_at: "2026-11-28T09:41:00Z", capabilities: [], sessions, ...over,
  };
}

let container: HTMLDivElement;
let root: Root;
let requested: string[];
let httpStatus: number;
let payload: SessionsResponse;

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  requested = [];
  httpStatus = 200;
  payload = { hosts: [] };
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    requested.push(String(input));
    return new Response(httpStatus === 200 ? JSON.stringify(payload) : "not found", { status: httpStatus });
  }));
});
afterEach(() => {
  act(() => root.unmount());
  container.remove();
  vi.unstubAllGlobals();
});

async function render(Page: ComponentType) {
  await act(async () => {
    root.render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}><Page /></SWRConfig>,
    );
  });
  for (let i = 0; i < 8; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
}

describe("/agents", () => {
  it("renders two host cards and three session rows", async () => {
    payload = {
      hosts: [
        host("h1", "ada-devbox", [
          session("s1", { name: "billing schema", repo: "abhirupghosh/neura", branch: "feat/billing", ticket_id: "abhirupghosh/neura#418" }),
          session("s2", { name: "mesh page", tool: "codex", state: "busy", reach: "wake" }),
        ]),
        host("h2", "nikhil-mac", [session("s3", { name: "review notes", tool: "grok", state: "waiting" })], {
          os: "darwin", owner: { user_id: "user-2", email: "nikhil@abhirupghosh.com", name: "Nikhil" },
        }),
      ],
    };
    await render(AgentsPage);
    expect(container.querySelectorAll("[data-testid=host-card]")).toHaveLength(2);
    expect(container.querySelectorAll("[data-testid=session-row]")).toHaveLength(3);
    expect(container.textContent).toContain("ada-devbox");
    expect(container.textContent).toContain("Ada");
    expect(container.textContent).toContain("linux");
    expect(container.textContent).toContain("Nikhil");
    expect(container.querySelector("a[href='https://github.com/abhirupghosh/neura/issues/418']")?.textContent).toBe("abhirupghosh/neura#418");
    expect(requested.at(-1)).toBe("/api/proxy/agent-mesh/sessions");
  });

  it("shows a stale chip and Unknown sessions when the daemon stopped reporting", async () => {
    payload = {
      hosts: [host("h-stale", "quiet-box", [session("s-stale", { state: "unknown" })], {
        daemon_status: "stale",
        last_seen_at: new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString(),
      })],
    };
    await render(AgentsPage);
    const card = container.querySelector("[data-testid=host-card]");
    expect(card?.querySelector("[data-testid=daemon-status]")?.textContent).toBe("stale");
    expect(card?.textContent).toContain("daemon not reporting since");
    expect(card?.querySelector("[data-testid=session-row]")?.textContent).toContain("Unknown");
  });

  it("renders every state and reach label", async () => {
    payload = {
      hosts: [host("h-labels", "label-box", [
        session("a", { state: "busy", reach: "wake" }),
        session("b", { state: "idle", reach: "next_turn" }),
        session("c", { state: "waiting", reach: "notify_only" }),
        session("d", { state: "unknown", reach: "wake" }),
        session("e", { state: "gone", reach: "next_turn" }),
      ])],
    };
    await render(AgentsPage);
    const text = container.textContent ?? "";
    for (const label of ["Working", "Idle", "Waiting on owner", "Unknown", "Ended", "Wakeable", "Next turn", "Notify only"]) {
      expect(text).toContain(label);
    }
    expect(container.querySelector("[title='An idle session can be started on a message.']")).not.toBeNull();
    expect(container.querySelector("[title='Hooks deliver at the next event.']")).not.toBeNull();
    expect(container.querySelector("[title='No hooks and no adapter.']")).not.toBeNull();
  });

  it("shows the not-enabled message when the API returns 404", async () => {
    httpStatus = 404;
    await render(AgentsPage);
    expect(container.textContent).toContain("Agent Mesh is not enabled.");
    expect(container.textContent).not.toContain("No live agent sessions");
  });

  it("shows the empty state when no hosts are reporting", async () => {
    await render(AgentsPage);
    expect(container.textContent).toContain(
      "No live agent sessions. Sessions appear here when the code-telemetry daemon has mesh.enabled turned on.",
    );
  });

  it("renders live summary counts and T3 Code surface badges including antigravity", async () => {
    payload = {
      hosts: [
        host("h1", "devbox", [
          session("s1", { name: "Cross-Epic Agent Communication", tool: "antigravity", surface: "t3", state: "busy", reach: "wake" }),
          session("s2", { name: "Terminal work", tool: "claude", surface: "terminal", state: "idle", reach: "next_turn" }),
        ]),
      ],
    };
    await render(AgentsPage);
    const summary = container.querySelector("[data-testid=agents-summary]")?.textContent ?? "";
    expect(summary).toContain("Live agents");
    expect(summary).toContain("Working");
    expect(summary).toContain("Hosts online");
    const text = container.textContent ?? "";
    expect(text).toContain("Antigravity");
    expect(text).toContain("T3 Code");
    expect(text).toContain("Terminal");
    expect(text).toContain("2 agents");
  });

  it("asks for sessions with contract query keys in a fixed order", () => {
    expect(buildSessionsUrl({
      repo: "abhirupghosh/neura", user_id: "user-1", tool: "claude", state: "idle", include_gone: true,
    })).toBe("/api/proxy/agent-mesh/sessions?repo=abhirupghosh%2Fneura&user_id=user-1&tool=claude&state=idle&include_gone=true");
    expect(buildSessionsUrl({ include_gone: false })).toBe("/api/proxy/agent-mesh/sessions");
  });
});

describe("sidebar", () => {
  it("lists Agents in the Code group after Sessions", async () => {
    await render(Sidebar);
    const rail = container.querySelector("[data-testid=sidebar-rail]");
    const hrefs = Array.from(rail?.querySelectorAll("a") ?? []).map((link) => link.getAttribute("href"));
    expect(rail?.querySelector("a[href='/agents']")?.textContent).toBe("Agents");
    expect(hrefs.indexOf("/transcripts")).toBeLessThan(hrefs.indexOf("/agents"));
    expect(hrefs.indexOf("/agents")).toBeLessThan(hrefs.indexOf("/productivity"));
  });
});
