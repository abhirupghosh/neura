import React, { act, type ComponentType } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

import type { DeliveryView, HostView, MessageView, SessionView, SessionsResponse } from "@/lib/api/agent-mesh";

import AgentsPage from "../page";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
if (typeof Element.prototype.getAnimations !== "function") Element.prototype.getAnimations = () => [];

const sessionDefaults: Omit<SessionView, "session_id"> = {
  external_session_id: "ext", tool: "claude", surface: "terminal", state: "idle", reach: "wake",
  name: "billing schema", repo: null, branch: null, ticket_id: null, started_at: null,
  last_activity_at: "2026-11-28T09:40:00Z", pending_messages: 0,
};
function session(session_id: string, over: Partial<SessionView> = {}): SessionView {
  return { ...sessionDefaults, ...over, session_id, external_session_id: session_id };
}
function host(sessions: SessionView[], over: Partial<HostView> = {}): HostView {
  return {
    host_id: "h1", hostname: "ada-box", kind: "daemon", os: "linux",
    owner: { user_id: "user-1", email: "ada@abhirupghosh.com", name: "Ada" },
    daemon_status: "online", last_seen_at: "2026-11-28T09:41:00Z", capabilities: [], sessions, ...over,
  };
}
function message(id: string, over: Partial<MessageView> = {}): MessageView {
  return {
    id, tenant_id: "platform", thread_id: "thread-1", reply_to: null, depth: 0, kind: "note", body: id,
    from_type: "human", from_user_id: "user-1", from_session_id: null, to_type: "session", to_ref: "s-wake",
    wake_requested: true, idempotency_key: null, created_at: "2026-11-28T09:00:00Z", deliveries: [], ...over,
  };
}
function delivery(id: string, over: Partial<DeliveryView>): DeliveryView {
  return { delivery_id: id, recipient_user_id: "user-1", session_id: "s-wake", route: "hook", status: "pending", ...over };
}

type Call = { url: string; method: string; body: string | null };
let root: Root;
let calls: Call[];
let sessionsPayload: SessionsResponse;
let messagesPayload: MessageView[];
let postStatus = 201;
let postDetail = "";

beforeEach(() => {
  const container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  calls = [];
  sessionsPayload = { hosts: [] };
  messagesPayload = [];
  postStatus = 201;
  postDetail = "";
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: typeof init?.body === "string" ? init.body : null });
    if (url.startsWith("/api/proxy/agent-mesh/sessions")) return new Response(JSON.stringify(sessionsPayload), { status: 200 });
    if (url.startsWith("/api/proxy/agent-mesh/messages") && method === "GET") {
      return new Response(JSON.stringify({ messages: messagesPayload }), { status: 200 });
    }
    if (url === "/api/proxy/agent-mesh/messages" && method === "POST") {
      const payload = postStatus === 201 ? { message_id: "m-new", thread_id: "thread-1", deliveries: [] } : { detail: postDetail };
      return new Response(JSON.stringify(payload), { status: postStatus });
    }
    if (url === "/api/proxy/agent-mesh/prefs/dnd" && (method === "GET" || method === "PUT")) {
      return new Response(JSON.stringify({ dnd_until: null }), { status: 200 });
    }
    return new Response("not found", { status: 404 });
  }));
});
afterEach(() => {
  act(() => root.unmount());
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

async function settle() {
  for (let i = 0; i < 8; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
}
async function render(Page: ComponentType) {
  await act(async () => {
    root.render(<SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}><Page /></SWRConfig>);
  });
  await settle();
}
async function openDrawer() {
  await act(async () => { document.querySelector<HTMLElement>("[data-testid=session-row]")?.click(); });
  await settle();
}
async function typeMessage(text: string) {
  const textarea = document.querySelector("textarea");
  if (!(textarea instanceof HTMLTextAreaElement)) throw new Error("missing message box");
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set?.call(textarea, text);
    textarea.dispatchEvent(new Event("input", { bubbles: true }));
  });
}
function button(label: string) {
  return [...document.querySelectorAll("button")].find((item) => item.textContent === label);
}
function posts() {
  return calls.filter((call) => call.method === "POST" && call.url === "/api/proxy/agent-mesh/messages");
}

describe("session drawer", () => {
  it("opens from a row and renders the thread oldest first", async () => {
    sessionsPayload = { hosts: [host([session("s-wake", { pending_messages: 2 })])] };
    messagesPayload = [
      message("newer", { body: "newer-body", kind: "question", from_type: "agent", from_session_id: "s-wake", created_at: "2026-11-28T10:00:00Z" }),
      message("older", { body: "older-body", kind: "note", created_at: "2026-11-28T09:00:00Z" }),
    ];
    await render(AgentsPage);
    expect(document.querySelector("[data-testid=pending-messages]")?.textContent).toBe("2");
    expect(document.querySelector("[data-testid=session-drawer]")).toBeNull();
    await openDrawer();
    const items = [...document.querySelectorAll("[data-testid=mesh-message]")].map((item) => item.textContent ?? "");
    expect(items[0]).toContain("older-body");
    expect(items[0]).toContain("Ada");
    expect(items[0]).toContain("note");
    expect(items[1]).toContain("newer-body");
    expect(items[1]).toContain("billing schema");
    expect(items[1]).toContain("question");
  });

  it("posts the compose body, including wake: false and reply_to", async () => {
    sessionsPayload = { hosts: [host([session("s-wake")])] };
    messagesPayload = [message("from-agent", { from_type: "agent", from_session_id: "s-wake", body: "need a decision" })];
    await render(AgentsPage);
    await openDrawer();
    const checkbox = document.querySelector<HTMLElement>("[aria-label='Wake if idle']");
    expect(checkbox?.hasAttribute("disabled") || checkbox?.getAttribute("aria-disabled") === "true").toBe(false);
    await act(async () => { checkbox?.click(); });
    await act(async () => { button("Reply")?.click(); });
    await typeMessage("ping the session");
    await act(async () => { button("Send")?.click(); });
    await settle();
    expect(JSON.parse(posts().at(-1)?.body ?? "")).toMatchObject({
      to: { session_id: "s-wake" }, kind: "reply", body: "ping the session", wake: false, reply_to: "from-agent",
    });
    expect(typeof JSON.parse(posts().at(-1)?.body ?? "").idempotency_key).toBe("string");
  });

  it("disables wake when the session reach is next_turn and sends wake: false", async () => {
    sessionsPayload = { hosts: [host([session("s-next", { reach: "next_turn" })])] };
    await render(AgentsPage);
    await openDrawer();
    const checkbox = document.querySelector("[aria-label='Wake if idle']");
    expect(checkbox?.hasAttribute("disabled") || checkbox?.getAttribute("aria-disabled") === "true").toBe(true);
    expect(checkbox?.getAttribute("aria-checked")).not.toBe("true");
    expect(checkbox?.closest("label")?.getAttribute("title")).toBe("Hooks deliver at the next event.");
    await typeMessage("next turn msg");
    await act(async () => { button("Send")?.click(); });
    await settle();
    expect(JSON.parse(posts().at(-1)?.body ?? "")).toMatchObject({
      to: { session_id: "s-next" }, wake: false, body: "next turn msg",
    });
  });

  it("renders a chip for each delivery route and status including pending Slack and filters sibling sessions", async () => {
    sessionsPayload = { hosts: [host([session("s-wake")])] };
    messagesPayload = [message("sent", { deliveries: [
      delivery("d1", { route: "hook", status: "pending" }),
      delivery("d2", { route: "hook", status: "dispatched" }),
      delivery("d3", { route: "wake", status: "pending" }),
      delivery("d4", { route: "wake", status: "dispatched" }),
      delivery("d5", { route: "hook", status: "delivered" }),
      delivery("d6", { route: "slack", status: "delivered" }),
      delivery("d7", { route: "hook", status: "failed" }),
      delivery("d8", { route: "wake", status: "expired" }),
      delivery("d9", { route: "hook", status: "pending", escalated_at: "2026-11-28T09:05:00Z" }),
      delivery("d10", { route: "slack", status: "pending" }),
      delivery("d-other", { session_id: "s-other", route: "hook", status: "failed" }),
    ] })];
    await render(AgentsPage);
    await openDrawer();
    const chips = [...document.querySelectorAll("[data-testid=delivery-chip]")].map((chip) => chip.textContent);
    for (const label of [
      "Queued for next turn",
      "Waking",
      "Sending to Slack",
      "Delivered",
      "Sent to Slack",
      "Failed",
      "Expired",
      "Owner notified in Slack",
    ]) {
      expect(chips).toContain(label);
    }
    expect(chips.filter((label) => label === "Failed")).toHaveLength(1);
  });

  it("shows sender_rate_limited when send returns 429", async () => {
    postStatus = 429;
    postDetail = "sender_rate_limited";
    sessionsPayload = { hosts: [host([session("s-wake")])] };
    await render(AgentsPage);
    await openDrawer();
    await typeMessage("too fast");
    await act(async () => { button("Send")?.click(); });
    await settle();
    expect(document.querySelector("[role=alert]")?.textContent).toBe("sender_rate_limited");
  });

  it("sets do not disturb for one hour", async () => {
    sessionsPayload = { hosts: [host([session("s-wake")])] };
    await render(AgentsPage);
    await act(async () => { button("1 hour")?.click(); });
    await settle();
    const call = calls.find(
      (item) => item.url === "/api/proxy/agent-mesh/prefs/dnd" && item.method === "PUT",
    );
    expect(call?.method).toBe("PUT");
    expect(JSON.parse(call?.body ?? "")).toEqual({ minutes: 60 });
  });
});
