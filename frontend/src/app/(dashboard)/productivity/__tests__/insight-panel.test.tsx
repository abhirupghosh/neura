/**
 * InsightPanel (project 033) through the real pages: lens swaps keep the
 * layout, Compare modes, the not-enough-data state, the examples drawer
 * (open, paginate) and the draft-rule Copy button. Real SWR and API
 * client; `fetch` and `next/navigation` are stubbed, and the router's
 * `replace` feeds the next render's search params like the real one.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, type ComponentType } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

import type { ProductivityCapabilities } from "@/lib/api/productivity";

import { adminCaps, insightFor, memberCaps, OTHER_ID, respond, theme } from "./fixtures";

const nav = vi.hoisted(() => ({ search: "", path: "/productivity", replaced: [] as string[] }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    replace: (url: string) => {
      nav.replaced.push(url);
      nav.search = url.split("?")[1] ?? "";
    },
    push: () => {},
  }),
  useSearchParams: () => new URLSearchParams(nav.search),
  usePathname: () => nav.path,
}));

import OverviewPage from "../page";
import OutputPage from "../output/page";
import PromptsPage from "../prompts/page";
import SessionsPage from "../sessions/page";

if (typeof Element.prototype.getAnimations !== "function") {
  Element.prototype.getAnimations = () => [];
}
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root;
let requested: string[];
let caps: ProductivityCapabilities;
let override: ((url: string) => unknown) | null;
let current: ComponentType | null;

function installFetch() {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      requested.push(url);
      const body = override?.(url) ?? respond(url, caps);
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

async function rerender() {
  const Page = current!;
  await act(async () => {
    root.render(
      <SWRConfig value={{ provider: () => cache, dedupingInterval: 0 }}>
        <Page />
      </SWRConfig>,
    );
  });
  await flush();
}

let cache: Map<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any

async function render(Page: ComponentType, path: string, search = "") {
  nav.path = path;
  nav.search = search;
  current = Page;
  await rerender();
}

const insightRequests = (sub = "insights?") =>
  requested.filter((u) => u.startsWith(`/api/proxy/productivity/${sub}`));

const q = (sel: string) => document.querySelector(sel);
const qa = (sel: string) => Array.from(document.querySelectorAll(sel));
const button = (name: string) =>
  qa("button").find((b) => b.getAttribute("aria-label") === name || b.textContent?.trim() === name) as
    | HTMLButtonElement
    | undefined;

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  cache = new Map();
  requested = [];
  nav.replaced = [];
  caps = memberCaps;
  override = null;
  installFetch();
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

describe("InsightPanel", () => {
  it("prompts: renders the clarity panel with badge, n, headline, takeaway and bars", async () => {
    await render(PromptsPage, "/productivity/prompts");
    const panel = q("[data-testid=insight-clarity]")!;
    expect(panel.querySelector("h2")?.textContent).toBe("How clear are your prompts?");
    expect(panel.querySelector("[data-testid=insight-kind]")?.textContent).toContain("Estimated");
    // The Estimated help says clarity is scored over task prompts only.
    expect(panel.querySelector("[data-testid=insight-kind]")?.textContent).toContain(
      "short follow-ups like 'continue' are excluded",
    );
    expect(panel.querySelector("[data-testid=insight-n]")?.textContent).toContain("n = 128 prompts");
    expect(panel.querySelector("[data-testid=insight-headline]")?.textContent).toContain("54");
    expect(panel.querySelector("[data-testid=insight-takeaway]")?.textContent).toContain("say how to verify 18%");
    expect(panel.querySelectorAll("[data-testid=insight-bars] li")).toHaveLength(5);
    // Rows with n < 5 are greyed with a note, not a bar.
    expect(panel.textContent).toContain("Not enough data");
    const url = insightRequests().at(-1)!;
    expect(url).toContain("panel=clarity&lens=coverage&compare=none");
    expect(url).not.toContain("user_ids");
  });

  it("lens swap changes the data, not the layout, and lands in the URL", async () => {
    await render(PromptsPage, "/productivity/prompts");
    const shape = () => {
      const p = q("[data-testid=insight-clarity]")!;
      return ["insight-headline", "insight-chart", "insight-bars", "insight-controls"].map(
        (id) => p.querySelector(`[data-testid=${id}]`) !== null,
      );
    };
    expect(shape()).toEqual([true, true, true, true]);
    const impact = qa("[data-testid=insight-clarity] button").find((b) => b.getAttribute("aria-label") === "Impact");
    await act(async () => (impact as HTMLButtonElement).click());
    expect(nav.replaced.at(-1)).toContain("ip=clarity&il=impact");
    await rerender();
    expect(q("[data-testid=insight-clarity]")?.getAttribute("data-lens")).toBe("impact");
    expect(shape()).toEqual([true, true, true, true]);
    expect(insightRequests().at(-1)).toContain("lens=impact");
    expect(q("[data-testid=insight-bars]")?.textContent).toContain("1.6×");
  });

  it("lens swap never relabels the previous lens's data while the new one loads", async () => {
    await render(PromptsPage, "/productivity/prompts");
    expect(q("[data-testid=insight-body]")).not.toBeNull();
    // The impact response never arrives.
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        requested.push(url);
        if (url.includes("lens=impact")) return new Promise<Response>(() => {});
        return new Response(JSON.stringify(respond(url, caps)), { status: 200 });
      }),
    );
    const impact = qa("[data-testid=insight-clarity] button").find((b) => b.getAttribute("aria-label") === "Impact");
    await act(async () => (impact as HTMLButtonElement).click());
    await rerender();
    const panel = q("[data-testid=insight-clarity]")!;
    expect(panel.getAttribute("data-lens")).toBe("impact");
    expect(panel.querySelector("[data-testid=insight-body]")).toBeNull();
    expect(panel.querySelector("[data-testid=panel-skeleton]")).not.toBeNull();
  });

  it("the clarity Estimated tooltip says which prompts are scored", async () => {
    await render(PromptsPage, "/productivity/prompts");
    expect(q("[data-testid=insight-clarity] [data-testid=insight-kind]")?.textContent).toContain(
      "Scored over prompts that start or redirect a task; short follow-ups like 'continue' are excluded.",
    );
  });

  it("compare=team draws the team median as a ghost tick, never as a ranked bar", async () => {
    await render(PromptsPage, "/productivity/prompts", "ic=team");
    expect(insightRequests().at(-1)).toContain("compare=team");
    expect(qa("[data-testid=insight-clarity] [data-slot=ghost]").length).toBeGreaterThan(0);
    expect(qa("[data-testid=insight-clarity] [data-slot=compare-bar]")).toHaveLength(0);
    expect(q("[data-testid=headline-team]")?.textContent).toBe("Team median 50");
  });

  it("compare=thirds adds a second bar per row for your bottom third", async () => {
    await render(PromptsPage, "/productivity/prompts", "ic=thirds");
    expect(qa("[data-testid=insight-clarity] [data-slot=compare-bar]").length).toBeGreaterThan(0);
    expect(q("[data-testid=insight-clarity] [data-slot=bar-list-legend]")?.textContent).toContain(
      "Your bottom third",
    );
    expect(qa("[data-testid=insight-clarity] [data-slot=ghost]")).toHaveLength(0);
  });

  it("n < 5 shows a not-enough-data state instead of numbers", async () => {
    override = (url) =>
      url.includes("/insights?") ? insightFor("clarity", "coverage", "none", true) : null;
    await render(PromptsPage, "/productivity/prompts");
    const panel = q("[data-testid=insight-clarity]")!;
    expect(panel.querySelector("[data-testid=insight-not-enough]")?.textContent).toContain(
      "at least 5 prompts in this window (3 so far)",
    );
    expect(panel.querySelector("[data-testid=insight-headline]")).toBeNull();
  });

  it("clicking a bar opens the drawer with annotated prompts; Next pages with the cursor", async () => {
    await render(PromptsPage, "/productivity/prompts");
    const row = qa("[data-testid=insight-bars] button").find((b) =>
      b.getAttribute("aria-label")?.startsWith("Says how to verify"),
    ) as HTMLButtonElement;
    await act(async () => row.click());
    expect(nav.replaced.at(-1)).toContain("ik=says_how_to_verify");
    await rerender();
    const drawer = q("[data-testid=insight-drawer]")!;
    expect(drawer).not.toBeNull();
    expect(drawer.textContent).toContain("Says how to verify");
    const ex = drawer.querySelector("[data-testid=clarity-example]")!;
    expect(ex.querySelector("[data-testid=clarity-prompt]")?.textContent).toContain("Fix the heatmap");
    expect(ex.querySelector("mark")?.textContent).toBe("Run the vitest suite after.");
    expect(ex.textContent).toContain("Clarity 42");
    expect(ex.textContent).toContain("Preview only");
    expect(ex.textContent).toContain("Satisfied");
    const chips = Array.from(ex.querySelectorAll("[aria-label='Clarity habits'] li")).map((li) => li.textContent);
    expect(chips).toHaveLength(5);
    expect(chips.find((c) => c?.startsWith("Says how to verify"))).toContain("present (91% likely)");
    expect(chips.find((c) => c?.startsWith("States constraints"))).toContain("missing (10% likely)");
    expect(ex.querySelector("a")?.getAttribute("href")).toBe("/transcripts/sess-aaaa-1111");
    const exReq = insightRequests("insights/examples").at(-1)!;
    expect(exReq).toContain("panel=clarity&lens=coverage&key=says_how_to_verify&order=asc");
    const highest = Array.from(drawer.querySelectorAll("button")).find(
      (b) => b.getAttribute("aria-label") === "Highest scores first",
    ) as HTMLButtonElement;
    await act(async () => highest.click());
    await flush();
    expect(insightRequests("insights/examples").at(-1)).toContain("order=desc");

    const next = Array.from(drawer.querySelectorAll("button")).find((b) => b.textContent?.includes("Next"))!;
    await act(async () => next.click());
    await flush();
    expect(insightRequests("insights/examples").at(-1)).toContain("cursor=ex-2");
    expect(q("[data-testid=insight-drawer]")?.textContent).toContain("Page 2");
  });

  it("closing the drawer clears the key from the URL", async () => {
    await render(PromptsPage, "/productivity/prompts", "ip=clarity&ik=says_how_to_verify");
    expect(q("[data-testid=insight-drawer]")).not.toBeNull();
    await act(async () => button("Close")!.click());
    expect(nav.replaced.at(-1)).not.toContain("ik=");
  });

  it("sessions: outcomes are a 100% split; failure modes are Confirmed", async () => {
    await render(SessionsPage, "/productivity/sessions");
    const panel = q("[data-testid=insight-sessions]")!;
    expect(panel.querySelector("[data-testid=insight-share]")).not.toBeNull();
    expect(panel.querySelectorAll("[data-slot=share-segment]")).toHaveLength(5);
    expect(panel.textContent).toContain("Satisfied");
    await render(SessionsPage, "/productivity/sessions", "ip=sessions&il=failure_modes");
    expect(q("[data-testid=insight-sessions] [data-testid=insight-kind]")?.textContent).toContain("Confirmed");
  });

  it("output: a review comment sits beside its full originating prompt, with a truncated note", async () => {
    await render(OutputPage, "/productivity/output", "ip=review&ik=spec_gap");
    const ex = q("[data-testid=insight-drawer] [data-testid=review-example]")!;
    expect(ex.textContent).toContain("This will throw when user is None.");
    expect(ex.textContent).toContain("Add the endpoint to api.py. Scope it like /summary.");
    expect(ex.textContent).toContain("Truncated");
    expect(ex.textContent).toContain("Spec gap");
    expect(ex.querySelector("a")?.getAttribute("href")).toBe("https://github.com/abhirupghosh/neura/pull/391");
  });

  it("output: review causes; the themes drawer offers a draft rule with a working Copy button", async () => {
    const writeText = vi.fn(async () => {});
    vi.stubGlobal("navigator", { ...globalThis.navigator, clipboard: { writeText } });
    await render(OutputPage, "/productivity/output", `ip=review&il=themes&ik=${theme.id}`);
    const panel = q("[data-testid=insight-review]")!;
    expect(panel.querySelector("h2")?.textContent).toBe("What do reviewers keep flagging on your PRs?");
    const drawer = q("[data-testid=insight-drawer]")!;
    const draft = drawer.querySelector("[data-testid=draft-block]")!;
    // The path comes from the contract's draft.target_path, not a client-side guess.
    expect(draft.textContent).toContain(".claude/rules/null-handling-from-api.md");
    expect(draft.textContent).toContain("applies to src/neura/**/*.py");
    expect(draft.textContent).toContain("Suggestion, review before adding.");
    expect(draft.querySelector("pre")?.textContent).toContain("Rule: check optional values before use.");
    await act(async () => (draft.querySelector("button[aria-label='Copy draft']") as HTMLButtonElement).click());
    await flush();
    expect(writeText).toHaveBeenCalledWith(theme.draft.markdown);
    expect(draft.textContent).toContain("Copied");
  });

  it("overview: two compact cards linking to their home tabs, no controls", async () => {
    await render(OverviewPage, "/productivity");
    for (const [panel, href] of [
      ["clarity", "/productivity/prompts"],
      ["sessions", "/productivity/sessions"],
    ]) {
      const card = q(`[data-testid=insight-${panel}]`)!;
      expect(card).not.toBeNull();
      expect(card.querySelector("[data-testid=insight-controls]")).toBeNull();
      const link = card.querySelector("a[href^='" + href + "']");
      expect(link).not.toBeNull();
      expect(link?.className).toContain("border-foreground/70");
      expect(link?.className).toContain("text-foreground");
      expect(link?.className).not.toContain("text-text-link");
    }
    expect(q("[data-testid=insight-review]")).toBeNull();
    const clarity = q("[data-testid=insight-clarity] [data-testid=insight-headline]")!;
    const clarityText = clarity.textContent ?? "";
    expect(clarity.querySelector("[data-testid=insight-takeaway]")).toBeNull();
    expect(clarityText.indexOf("clarity score")).toBeGreaterThanOrEqual(0);
    expect(clarityText.indexOf("clarity score")).toBeLessThan(clarityText.indexOf("54"));
    const sessions = q("[data-testid=insight-sessions] [data-testid=insight-headline]")!;
    const sessionsText = sessions.textContent ?? "";
    expect(sessions.querySelector("[data-testid=insight-takeaway]")).toBeNull();
    expect(sessionsText.indexOf("ended satisfied")).toBeLessThan(sessionsText.indexOf("48"));
    const bar = q("[data-testid=insight-clarity] [data-slot=bar]") as HTMLElement | null;
    expect(bar?.className).toContain("swatch-var");
    expect(bar?.style.getPropertyValue("--swatch")).toBe("var(--chart-2)");
    const shares = Array.from(
      q("[data-testid=insight-sessions]")!.querySelectorAll("[data-slot=share-segment]"),
    ) as HTMLElement[];
    expect(shares.length).toBeGreaterThan(0);
    expect(shares[0]?.style.getPropertyValue("--swatch")).toBe("var(--chart-4)");
    expect(shares[1]?.style.getPropertyValue("--swatch")).toBe("var(--chart-1)");
    expect(shares[0]?.parentElement?.className ?? "").toContain("h-1.5");
    expect(shares.every((el) => !el.style.getPropertyValue("--swatch").includes("chart-person"))).toBe(true);
    expect(insightRequests().every((u) => u.includes("compare=none"))).toBe(true);
  });

  it("overview: compact clarity bars are the gaps under the score, not a row of full bars", async () => {
    override = (url) => {
      if (!url.includes("/insights?") || !url.includes("panel=clarity")) return undefined;
      const base = insightFor("clarity", "coverage", "none");
      return {
        ...base,
        headline: { ...base.headline, value: 74 },
        rows: [
          { ...base.rows[0], key: "names_components", label: "Names components", value: 100, n: 40 },
          { ...base.rows[1], key: "states_done_criteria", label: "States done criteria", value: 100, n: 40 },
          { ...base.rows[2], key: "says_how_to_verify", label: "Says how to verify", value: 100, n: 40 },
          { ...base.rows[3], key: "states_constraints", label: "States constraints", value: 40, n: 40 },
          { ...base.rows[4], key: "gives_context", label: "Gives context", value: 30, n: 40 },
        ],
      };
    };
    await render(OverviewPage, "/productivity");
    const card = q("[data-testid=insight-clarity]")!;
    const text = card.textContent ?? "";
    expect(text).toContain("Gives context");
    expect(text).toContain("States constraints");
    expect(text).not.toContain("Names components");
    const bars = qa("[data-testid=insight-clarity] [data-slot=bar]") as HTMLElement[];
    expect(bars.length).toBeGreaterThan(0);
    expect(bars.every((bar) => bar.style.getPropertyValue("--size") !== "100%")).toBe(true);
  });

  it("overview: full breakdown bars under a lower score become one meter", async () => {
    override = (url) => {
      if (!url.includes("/insights?") || !url.includes("panel=clarity")) return undefined;
      const base = insightFor("clarity", "coverage", "none");
      return {
        ...base,
        headline: { ...base.headline, value: 74, label: "Clarity score" },
        rows: base.rows.map((row) => ({ ...row, value: 100, n: 40 })),
      };
    };
    await render(OverviewPage, "/productivity");
    const card = q("[data-testid=insight-clarity]")!;
    expect(card.textContent?.match(/Clarity score/g)?.length).toBe(1);
    expect(card.textContent).not.toContain("Names the parts");
    const bar = q("[data-testid=insight-clarity] [data-slot=bar]") as HTMLElement;
    expect(bar.style.getPropertyValue("--size")).toBe("74%");
  });

  it("admin viewing someone else: neutral copy and the scope in the request", async () => {
    caps = adminCaps;
    await render(PromptsPage, "/productivity/prompts", `u=${OTHER_ID}`);
    expect(q("[data-testid=insight-clarity] h2")?.textContent).toBe("How clear are the prompts in this view?");
    expect(insightRequests().at(-1)).toContain(`user_ids=${OTHER_ID}`);
  });

  it("non-admin: a foreign id in the URL never reaches /insights", async () => {
    await render(PromptsPage, "/productivity/prompts", `u=${OTHER_ID}`);
    expect(insightRequests().length).toBeGreaterThan(0);
    expect(insightRequests().some((u) => u.includes(OTHER_ID))).toBe(false);
  });

  it("shows the error state with retry when /insights fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/insights?")) return new Response("boom", { status: 500 });
        return new Response(JSON.stringify(respond(url, caps)), { status: 200 });
      }),
    );
    await render(PromptsPage, "/productivity/prompts");
    await flush();
    expect(q("[data-testid=insight-clarity] [role=alert]")?.textContent).toContain("HTTP 500");
  });
});
