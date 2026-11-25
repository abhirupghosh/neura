/**
 * Productivity pages rendered from contract-v1 fixtures.
 *
 * Real SWR + the real API client; only `fetch` and `next/navigation` are
 * stubbed. Asserts on what the user sees (picker or not, tables, cards)
 * and on what the client asks the backend for (scope in the URL).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, type ComponentType } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

import type { ProductivityCapabilities } from "@/lib/api/productivity";
import { SAVED_VIEWS_KEY } from "@/lib/productivity-filters";

import { OTHER_ID, OWN_ID, adminCaps, memberCaps, respond } from "./fixtures";

const nav = vi.hoisted(() => ({
  search: "",
  path: "/productivity",
  replaced: [] as string[],
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    replace: (url: string) => nav.replaced.push(url),
    push: () => {},
  }),
  useSearchParams: () => new URLSearchParams(nav.search),
  usePathname: () => nav.path,
}));

import OverviewPage from "../page";
import TrendsPage from "../trends/page";
import PatternsPage from "../patterns/page";
import ReposPage from "../repos/page";
import QuestionsPage from "../questions/page";
import OutputPage from "../output/page";
import PromptsPage from "../prompts/page";
import SessionsPage from "../sessions/page";
import EfficiencyPage from "../efficiency/page";

// happy-dom gaps used by Base UI / chart hooks.
if (typeof Element.prototype.getAnimations !== "function") {
  Element.prototype.getAnimations = () => [];
}

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function memoryStorage(): Storage {
  const m = new Map<string, string>();
  return {
    get length() {
      return m.size;
    },
    clear: () => m.clear(),
    getItem: (k) => m.get(k) ?? null,
    key: (i) => Array.from(m.keys())[i] ?? null,
    removeItem: (k) => void m.delete(k),
    setItem: (k, v) => void m.set(k, String(v)),
  };
}

let container: HTMLDivElement;
let root: Root;
let requested: string[];
let caps: ProductivityCapabilities;

function installFetch() {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      requested.push(url);
      const body = respond(url, caps);
      return new Response(JSON.stringify(body), {
        status: body === null ? 404 : 200,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
}

async function flush() {
  for (let i = 0; i < 8; i++) {
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
  }
}

async function render(Page: ComponentType, opts: { path: string; search?: string }) {
  nav.path = opts.path;
  nav.search = opts.search ?? "";
  await act(async () => {
    root.render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <Page />
      </SWRConfig>,
    );
  });
  await flush();
}

const productivityRequests = (path: string) =>
  requested.filter((u) => u.startsWith(`/api/proxy/productivity/${path}`));

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  requested = [];
  nav.replaced = [];
  caps = memberCaps;
  vi.stubGlobal("localStorage", memoryStorage());
  installFetch();
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  vi.unstubAllGlobals();
});

describe("overview", () => {
  it("non-admin: no people picker, headline cards for self, no user_ids sent", async () => {
    await render(OverviewPage, { path: "/productivity" });
    expect(container.querySelector("[data-testid=people-picker]")).toBeNull();
    const prompts = container.querySelector("[data-testid=card-human_prompts]");
    expect(prompts?.textContent).toContain("412");
    expect(prompts?.querySelector(".text-h2")).not.toBeNull();
    expect(container.querySelector("[data-testid=card-active_days] .text-h3")).not.toBeNull();
    const labels = Array.from(
      container.querySelectorAll("[data-testid=comparison-table] tbody span.truncate"),
    ).map((node) => node.textContent);
    expect(labels).not.toContain("Human prompts");
    expect(labels).not.toContain("Active days");
    expect(labels).toContain("Prompts / active day");
    const measures = container.querySelector("[aria-label='All measures']");
    expect(measures?.className ?? "").not.toContain("rounded-2xl");
    expect(measures?.querySelector(".bg-card")).not.toBeNull();
    expect(measures?.querySelector(".w-max")).not.toBeNull();
    expect(measures?.querySelector("table")?.className ?? "").toContain("w-max");
    expect(measures?.querySelector("table")?.className ?? "").not.toContain("w-full");
    expect(container.textContent).toContain("Data through");
    for (const u of productivityRequests("summary")) expect(u).not.toContain("user_ids");
  });

  it("non-admin: foreign ids in the URL are dropped, never sent, and stripped from the URL", async () => {
    await render(OverviewPage, { path: "/productivity", search: `u=${OTHER_ID}&range=7d` });
    expect(container.querySelector("[data-testid=people-picker]")).toBeNull();
    expect(container.textContent).toContain("requires an admin role");
    expect(requested.some((u) => u.includes(OTHER_ID))).toBe(false);
    const last = nav.replaced.at(-1) ?? "";
    expect(last).toContain("range=7d");
    expect(last).not.toContain("u=");
    expect(last).toContain("scoped=1");
  });

  it("non-admin: u=all is dropped too", async () => {
    await render(OverviewPage, { path: "/productivity", search: "u=all" });
    expect(requested.some((u) => u.includes("user_ids=all"))).toBe(false);
  });

  it("admin: picker shown and the comparison table has a column per person", async () => {
    caps = adminCaps;
    await render(OverviewPage, { path: "/productivity", search: `u=${OWN_ID},${OTHER_ID}` });
    expect(container.querySelector("[data-testid=people-picker]")).not.toBeNull();
    const table = container.querySelector("[data-testid=comparison-table]");
    expect(table).not.toBeNull();
    const headers = Array.from(table!.querySelectorAll("thead th")).map((th) => th.textContent);
    expect(headers).toEqual(["Metric", "You", "Ada"]);
    const labels = Array.from(table!.querySelectorAll("tbody span.truncate")).map((node) => node.textContent);
    expect(labels).toContain("Human prompts");
    expect(productivityRequests("summary").at(-1)).toContain(
      `user_ids=${encodeURIComponent([OWN_ID, OTHER_ID].sort().join(","))}`,
    );
    expect(nav.replaced).toHaveLength(0);
  });

  it("admin: everyone sends user_ids=all", async () => {
    caps = adminCaps;
    await render(OverviewPage, { path: "/productivity", search: "u=all" });
    expect(productivityRequests("summary").at(-1)).toContain("user_ids=all");
  });

  it("shows the error state when the summary fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/summary")) return new Response("boom", { status: 500 });
        return new Response(JSON.stringify(respond(url, caps)), { status: 200 });
      }),
    );
    await render(OverviewPage, { path: "/productivity" });
    expect(container.querySelector("[role=alert]")?.textContent).toContain("HTTP 500");
  });

  it("does not fetch data before the capability probe answers", async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((r) => (release = r));
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        requested.push(url);
        if (url.endsWith("/capabilities")) await gate;
        return new Response(JSON.stringify(respond(url, caps)), { status: 200 });
      }),
    );
    await render(OverviewPage, { path: "/productivity" });
    expect(productivityRequests("summary")).toHaveLength(0);
    expect(container.querySelector("[data-testid=panel-skeleton]")).not.toBeNull();
    release();
    await flush();
    expect(productivityRequests("summary").length).toBeGreaterThan(0);
  });
});

describe("trends", () => {
  it("renders a panel per metric from the URL and requests them together", async () => {
    await render(TrendsPage, { path: "/productivity/trends", search: "m=human_prompts,prs_merged&grain=week" });
    const titles = Array.from(container.querySelectorAll("section h2")).map((h) => h.textContent);
    expect(titles).toContain("Human prompts");
    expect(titles).toContain("PRs merged");
    const ts = productivityRequests("timeseries").at(-1) ?? "";
    expect(ts).toContain("metrics=human_prompts%2Cprs_merged");
    expect(ts).toContain("grain=week");
    expect(container.querySelectorAll("svg").length).toBeGreaterThan(0);
  });

  it("loading a default view writes its metrics, chart and grain to the URL", async () => {
    await render(TrendsPage, { path: "/productivity/trends" });
    const btn = Array.from(container.querySelectorAll("button")).find((b) => b.textContent === "Output");
    expect(btn).toBeDefined();
    act(() => btn!.click());
    const last = nav.replaced.at(-1) ?? "";
    expect(last).toContain("/productivity/trends?");
    const qs = new URLSearchParams(last.split("?")[1]);
    expect(qs.get("m")).toBe("prs_merged");
    expect(qs.get("chart")).toBe("bar");
    expect(qs.get("grain")).toBe("week");
  });

  it("saves the current view to localStorage and lists it", async () => {
    vi.stubGlobal("prompt", () => "My view");
    await render(TrendsPage, { path: "/productivity/trends", search: "m=avg_prompt_chars&roll=7" });
    const save = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Save view"),
    );
    act(() => save!.click());
    const stored = JSON.parse(globalThis.localStorage.getItem(SAVED_VIEWS_KEY) ?? "[]");
    expect(stored).toHaveLength(1);
    expect(stored[0].name).toBe("My view");
    expect(stored[0].trends.metrics).toEqual(["avg_prompt_chars"]);
    expect(stored[0].trends.rolling).toBe(7);
    expect(container.textContent).toContain("My view");
    const del = container.querySelector("[aria-label='Delete view My view']") as HTMLButtonElement;
    act(() => del.click());
    expect(JSON.parse(globalThis.localStorage.getItem(SAVED_VIEWS_KEY) ?? "[]")).toHaveLength(0);
  });

  it("hides the org-total toggle for non-admins and never sends group=all", async () => {
    await render(TrendsPage, { path: "/productivity/trends", search: "org=1" });
    expect(container.textContent).not.toContain("Org total");
    expect(productivityRequests("timeseries").some((u) => u.includes("group=all"))).toBe(false);
  });

  it("admin with several people can request the org total", async () => {
    caps = adminCaps;
    await render(TrendsPage, { path: "/productivity/trends", search: "u=all&org=1" });
    expect(container.textContent).toContain("Org total");
    expect(productivityRequests("timeseries").at(-1)).toContain("group=all");
  });
});

describe("other tabs render from fixtures", () => {
  it("work patterns: heatmap, length distribution, timing and parallelism", async () => {
    await render(PatternsPage, { path: "/productivity/patterns" });
    expect(container.querySelector("[aria-label='Heatmap']")).not.toBeNull();
    const dims = productivityRequests("breakdown").map((u) => new URL(u, "http://x").searchParams.get("dim"));
    expect(dims).toEqual(expect.arrayContaining(["weekday_hour", "length_bucket"]));
    expect(container.textContent).toContain("Agent run vs human wait");
    expect(container.textContent).toContain("Parallelism");
  });

  it("repos: table sorted by prompts", async () => {
    await render(ReposPage, { path: "/productivity/repos" });
    const rows = Array.from(container.querySelectorAll("[data-testid=repo-table] tbody tr"));
    expect(rows.map((r) => r.querySelector("td")?.textContent)).toEqual([
      "neura",
      "agent-skills",
    ]);
    expect(rows[0].textContent).toContain("120.5");
  });

  it("agent questions: rates cards and a question table with previews", async () => {
    await render(QuestionsPage, { path: "/productivity/questions" });
    expect(container.querySelector("[data-testid=card-questions_answered_pct]")?.textContent).toContain("91.2%");
    const table = container.querySelector("[data-testid=drilldown-questions]");
    expect(table?.textContent).toContain("Move charts to a shared folder?");
    expect(table?.textContent).toContain("1st option");
    expect(table?.textContent).toContain("1.5 min");
  });

  it("output: PR table links to GitHub", async () => {
    await render(OutputPage, { path: "/productivity/output" });
    const link = container.querySelector("[data-testid=drilldown-prs] a") as HTMLAnchorElement;
    expect(link.href).toBe("https://github.com/abhirupghosh/neura/pull/391");
    expect(container.textContent).toContain("merged");
  });

  it("prompts: paginates with the cursor and resets on filter change", async () => {
    await render(PromptsPage, { path: "/productivity/prompts" });
    const table = container.querySelector("[data-testid=drilldown-prompts]");
    expect(table?.textContent).toContain("Implement the productivity dashboard frontend");
    const next = Array.from(container.querySelectorAll("button")).find((b) => b.textContent?.includes("Next"));
    await act(async () => next!.click());
    await flush();
    expect(productivityRequests("prompts").at(-1)).toContain("cursor=cur-2");
    expect(container.textContent).toContain("Page 2");
  });

  it("sessions: renders rows with a transcript link", async () => {
    await render(SessionsPage, { path: "/productivity/sessions" });
    const link = container.querySelector("[data-testid=drilldown-sessions] a") as HTMLAnchorElement;
    expect(link.getAttribute("href")).toBe("/transcripts/sess-aaaa-1111");
    expect(container.textContent).toContain("Interactive");
  });

  it("drill-downs show a Person column only for admins", async () => {
    await render(SessionsPage, { path: "/productivity/sessions" });
    expect(container.textContent).not.toContain("Person");
    act(() => root.unmount());
    root = createRoot(container);
    caps = adminCaps;
    await render(SessionsPage, { path: "/productivity/sessions" });
    expect(container.querySelector("[data-testid=drilldown-sessions] thead")?.textContent).toContain("Person");
  });
});

describe("efficiency", () => {
  it("non-admin: own metrics, score withheld behind the calibration gate", async () => {
    await render(EfficiencyPage, { path: "/productivity/efficiency" });
    expect(container.querySelector('[data-testid="calibration-gate"]')?.textContent).toContain(
      "12 of 30",
    );
    expect(container.querySelector('[data-testid="efficiency-score"]')?.textContent).toContain(
      "Waiting on calibration",
    );
    expect(container.textContent).toContain("Model mix");
    expect(container.textContent).toContain("Dedupe Claude usage records");
    const [req] = productivityRequests("efficiency");
    expect(req).not.toContain("user_ids");
    expect(req).not.toContain("preview");
    expect(container.textContent).toContain("14 useful sessions");
    // The calibration list must never carry the digest's estimate.
    const check = container.querySelector('section[aria-label="Check our estimates"]');
    expect(check?.textContent).not.toMatch(/\d+(\.\d+)?\s*h\b|hours?:/i);
  });

  it("admin: everyone gets a table, and preview shows scores", async () => {
    caps = adminCaps;
    await render(EfficiencyPage, { path: "/productivity/efficiency", search: "u=all" });
    expect(productivityRequests("efficiency").at(-1)).toContain("user_ids=all");
    expect(container.querySelector("table")?.textContent).toContain("Waiting on calibration");
    const toggle = container.querySelector('[aria-label="Preview scores"]') as HTMLElement;
    await act(async () => toggle.click());
    await flush();
    expect(toggle.getAttribute("aria-checked")).toBe("true");
    expect(productivityRequests("efficiency").at(-1)).toContain("preview=true");
    expect(container.querySelector("table")?.textContent).toContain("62");
  });
});
