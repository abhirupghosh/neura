/**
 * `SessionHeader` contracts (Project 031, item A2).
 *
 * The subject here is the bar's COST, not its content: the real parent
 * session this view was critiqued against has 110 children, and a header that
 * rendered one chip per child took ~470px of a 900px viewport before a word
 * of the conversation appeared. So what is pinned below is that the child
 * list is bounded at every size — collapsed by default, capped when open —
 * and that the route derivation the segmented control depends on survives.
 *
 * Header *content* (repo, branch, tool, duration, the `?seq=` round-trip) is
 * asserted through the mounted view in `conversation-view.test.tsx`; this
 * file does not repeat it.
 */

import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { TelemetrySession, TelemetrySessionTree } from "@/lib/api/telemetry";

import { SessionHeader } from "./session-header";

let mockPathname = "/transcripts/session-1";
let mockSearchParams = "";

vi.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
  useSearchParams: () => new URLSearchParams(mockSearchParams),
}));

vi.mock("next/link", () => ({
  default: ({
    children,
    href,
    className,
  }: {
    children: React.ReactNode;
    href: string;
    className?: string;
  }) => (
    <a href={href} className={className}>
      {children}
    </a>
  ),
}));

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  mockPathname = "/transcripts/session-1";
  mockSearchParams = "";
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

function session(id: string, overrides: Partial<TelemetrySession> = {}): TelemetrySession {
  return {
    id,
    tool: "claude",
    kind: "agent",
    branch: "feat/reader",
    repo_matched: true,
    repo_full_name: "abhirupghosh/neura",
    started_at: "2026-06-02T12:00:00Z",
    last_event_at: "2026-06-02T13:12:00Z",
    ...overrides,
  } as unknown as TelemetrySession;
}

function tree(childCount: number): TelemetrySessionTree {
  return {
    session: session("session-1", { kind: "root" }),
    ancestors: [],
    children: Array.from({ length: childCount }, (_, index) => ({
      session: session(`child-${index}`, { nick: `worker-${index}` } as Partial<TelemetrySession>),
      rel: "spawned",
    })),
  } as TelemetrySessionTree;
}

async function mount(childCount: number): Promise<void> {
  await act(async () => {
    root.render(
      <SessionHeader
        session={session("session-1")}
        sessionId="session-1"
        tree={childCount === 0 ? undefined : tree(childCount)}
        view="conversation"
      />,
    );
  });
}

function subagentButton(): HTMLButtonElement | null {
  return container.querySelector("[data-testid='conversation-header-subagents']");
}

describe("SessionHeader child sessions", () => {
  it("folds 110 children into one line and renders none of their anchors", async () => {
    await mount(110);

    // Asserted on the ACCESSIBLE NAME rather than the rendered text: below
    // `sm` the button is icon-and-count and the words are hidden, so the
    // visible string is width-dependent and the `aria-label` is not.
    const counts = Array.from(container.querySelectorAll("button")).filter(
      (node) => node.getAttribute("aria-label") === "110 subagent runs",
    );
    expect(counts).toHaveLength(1);
    // The count itself is on screen at every width — only the words fold.
    expect(subagentButton()?.textContent).toContain("110");
    // Collapsed is the default: the nav does not exist at all, so no reader
    // pays for 110 destinations they did not ask for.
    expect(
      container.querySelector("[data-testid='conversation-header-children']"),
    ).toBeNull();
    // Back link + two toggle links + Graph. Anything more means child
    // anchors leaked back into the bar.
    expect(container.querySelectorAll("a").length).toBeLessThanOrEqual(10);
    expect(subagentButton()?.getAttribute("aria-expanded")).toBe("false");
  });

  it("opens onto at most eight children plus a count of the rest", async () => {
    await mount(110);

    await act(async () => {
      subagentButton()?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    const panel = container.querySelector("[data-testid='conversation-header-children']");
    expect(panel).toBeTruthy();
    const links = Array.from(panel!.querySelectorAll("a"));
    // Eight children, plus the tail. The tail used to be a dead `<p>`: a
    // reader who scrolled to the bottom of the panel looking for the other
    // 102 runs found a sentence instead of a destination.
    expect(links.length).toBe(9);
    expect(panel?.textContent).toContain("worker-0");
    expect(panel?.textContent).toContain("+102 more");
    expect(links[links.length - 1].getAttribute("href")).toContain("/graph");
    // Each row says what state the run is in, not just its name.
    expect(links[0].querySelector("[data-status]")).not.toBeNull();
    expect(subagentButton()?.getAttribute("aria-expanded")).toBe("true");
    expect(subagentButton()?.getAttribute("aria-controls")).toBe(panel?.getAttribute("id"));
  });

  it("keeps one or two children in the bar rather than behind a click", async () => {
    // A fold labelled "1 subagent run" hides a known destination behind an
    // unknown one and saves ~18px. The disclosure starts earning itself at 3.
    await mount(2);

    expect(subagentButton()).toBeNull();
    const nav = container.querySelector("[data-testid='conversation-header-children']");
    expect(nav?.querySelectorAll("a")).toHaveLength(2);
    expect(nav?.textContent).toContain("worker-0");
  });

  it("says nothing about children when the session has none", async () => {
    await mount(0);

    expect(subagentButton()).toBeNull();
    expect(
      container.querySelector("[data-testid='conversation-header-children']"),
    ).toBeNull();
  });
});

describe("SessionHeader clipping", () => {
  /*
   * The bar caps its own height, and whatever does not fit is simply cut —
   * `overflow-hidden`, so there is nothing to scroll to and clicks in the cut
   * region land on the conversation underneath. The view toggle and the Graph
   * link used to be LAST in flow order inside that clip, which made them the
   * first thing lost: two child sessions with long nicks push the wrapper past
   * the cap on a phone-width viewport and take both controls with them.
   *
   * Identity degrades gracefully when it is clipped. Controls do not degrade,
   * they disappear — so the clip must not contain any.
   */
  const inClip = (selector: string) => {
    const clip = container.querySelector("[data-testid='conversation-header-identity']");
    const node = container.querySelector(selector);
    expect(clip).toBeTruthy();
    expect(node).toBeTruthy();
    return clip!.contains(node!);
  };

  it("keeps the height cap on identity content only", async () => {
    await mount(2);

    const clip = container.querySelector("[data-testid='conversation-header-identity']")!;
    /*
     * The cap is the 88px HEADER budget minus what the header adds around
     * this element, so it tracks the header's own padding: 88 − 12 (`py-1.5`)
     * − 1 (the rule) = 75 below `sm`, 88 − 16 (`py-2`) − 1 = 71 above it.
     * Pinned because capping at the full 88 ignored the padding and measured
     * 92px of header in a real browser — see the 390x844 budget assertion in
     * `e2e/transcript-preview.spec.ts`, which is what caught it.
     */
    expect(clip.className).toContain("max-h-[75px]");
    expect(clip.className).toContain("sm:max-h-[71px]");
    expect(clip.className).toContain("overflow-hidden");
    // The two child chips are identity, and they may be clipped.
    expect(inClip("[data-testid='conversation-header-children']")).toBe(true);
  });

  it("never puts the view toggle or the Graph link inside the clip", async () => {
    // The Graph link is addressed by href: the `next/link` mount mock in this
    // file forwards only `children`/`href`/`className`, so its testid never
    // reaches the DOM here.
    for (const childCount of [0, 2, 110]) {
      await mount(childCount);
      expect(inClip("[data-testid='conversation-view-toggle']")).toBe(false);
      expect(inClip("a[href$='/graph']")).toBe(false);
    }
  });
});

describe("SessionHeader view toggle", () => {
  it("stays on the agents route the reader arrived through", async () => {
    // `/transcripts/agents/[id]` re-exports this page and is where every
    // child link points; a hard-coded `/transcripts/[id]` toggle would move
    // the reader off it, breadcrumb chrome and all.
    mockPathname = "/transcripts/agents/session-1";
    mockSearchParams = "seq=900";
    await mount(110);

    const links = Array.from(
      container.querySelectorAll("[data-testid='conversation-view-toggle'] a"),
    );
    expect(links.find((node) => node.textContent === "Events")?.getAttribute("href")).toBe(
      "/transcripts/agents/session-1?view=events&seq=900",
    );
    expect(
      links.find((node) => node.textContent === "Conversation")?.getAttribute("href"),
    ).toBe("/transcripts/agents/session-1?seq=900");
    const graph = Array.from(container.querySelectorAll("a")).find((node) =>
      node.textContent?.includes("Graph"),
    );
    expect(graph?.getAttribute("href")).toBe("/transcripts/agents/session-1/graph");
  });
});

describe("SessionHeader owner", () => {
  it("names whose session this is, from the session row", async () => {
    await act(async () => {
      root.render(
        <SessionHeader
          session={session("session-1", { owner_name: "Jordan" })}
          sessionId="session-1"
          tree={tree(1)}
          view="conversation"
        />,
      );
    });
    expect(
      container.querySelector("[data-testid='conversation-header-owner']")?.textContent,
    ).toBe("Jordan");
  });

  it("renders nothing when the owner is unresolved", async () => {
    await mount(0);
    expect(container.querySelector("[data-testid='conversation-header-owner']")).toBeNull();
  });
});

describe("SessionHeader repository attribution", () => {
  async function mountSession(overrides: Partial<TelemetrySession>): Promise<void> {
    await act(async () => {
      root.render(
        <SessionHeader
          session={session("session-1", overrides)}
          sessionId="session-1"
          tree={undefined}
          view="conversation"
        />,
      );
    });
  }

  it("names the other repositories a session touched, two then a count", async () => {
    await mountSession({
      also_touched: [
        {
          repo_owner: null,
          repo_name: "neura-frontend",
          role: "extra",
          source: "path_prefix",
          confidence: null,
        },
        {
          repo_owner: "abhirupghosh",
          repo_name: "UI",
          role: "secondary",
          source: "jev",
          confidence: 0.81,
        },
        {
          repo_owner: "abhirupghosh",
          repo_name: "repobox",
          role: "secondary",
          source: "jev",
          confidence: 0.77,
        },
      ],
    });

    const node = container.querySelector("[data-testid='conversation-header-also-touched']");
    expect(node?.textContent).toBe("also touched neura-frontend, UI +1");
    const title = node?.getAttribute("title") ?? "";
    expect(title).toContain("neura-frontend (files under it)");
    expect(title).toContain("abhirupghosh/UI (inferred from the transcript, p=0.81)");
    expect(title).toContain("abhirupghosh/repobox");
  });

  it("marks a repository jev inferred and says nothing for observed ones", async () => {
    await mountSession({ repo_source: "jev" });
    expect(
      container.querySelector("[data-testid='conversation-header-repo-inferred']")?.textContent,
    ).toBe("inferred");
    expect(
      container.querySelector("[data-testid='conversation-header-repo']")?.getAttribute("title"),
    ).toContain("inferred from the transcript");

    await mountSession({ repo_source: "git_remote" });
    expect(
      container.querySelector("[data-testid='conversation-header-repo-inferred']"),
    ).toBeNull();
    expect(
      container.querySelector("[data-testid='conversation-header-also-touched']"),
    ).toBeNull();
  });
});

describe("SessionHeader family navigation", () => {
  async function render(
    current: TelemetrySession,
    familyTree: TelemetrySessionTree | undefined,
  ): Promise<void> {
    await act(async () => {
      root.render(
        <SessionHeader
          session={current}
          sessionId={current.id}
          tree={familyTree}
          view="conversation"
        />,
      );
    });
  }

  it("opens the child list when the list row's link brought the reader here", async () => {
    // The transcripts list never shows an agent run; its "N subagent runs"
    // link lands here with `?children=open`, so the runs must be in view.
    mockSearchParams = "children=open";
    await mount(110);
    const panel = container.querySelector("[data-testid='conversation-header-children']");
    expect(panel).not.toBeNull();
    expect(subagentButton()?.getAttribute("aria-expanded")).toBe("true");
  });

  it("stays collapsed without the flag", async () => {
    await mount(110);
    expect(container.querySelector("[data-testid='conversation-header-children']")).toBeNull();
  });

  it("leads an agent run back to the session that launched it", async () => {
    mockPathname = "/transcripts/agents/child-1";
    const parent = session("root-1", {
      kind: "human_root",
      first_prompt_preview: "Ship the transcripts rework",
    } as Partial<TelemetrySession>);
    await render(
      session("child-1", { parent_external_id: "ext-root-1" } as Partial<TelemetrySession>),
      {
        session: session("child-1"),
        ancestors: [{ session: parent }],
        children: [],
      } as TelemetrySessionTree,
    );

    const back = Array.from(container.querySelectorAll("a")).find(
      (a) => a.getAttribute("href") === "/transcripts/root-1?children=open",
    );
    expect(back?.textContent).toContain("Ship the transcripts rework");
    expect(container.querySelector("[data-testid='conversation-header-orphan']")).toBeNull();
  });

  it("says why an agent run with no captured parent has nowhere to go back to", async () => {
    mockPathname = "/transcripts/agents/lost-1";
    await render(
      session("lost-1", {
        parent_external_id: "never-uploaded",
        orphan_reason: "parent_not_captured",
      } as Partial<TelemetrySession>),
      { session: session("lost-1"), ancestors: [], children: [] } as TelemetrySessionTree,
    );

    const mark = container.querySelector("[data-testid='conversation-header-orphan']");
    expect(mark?.textContent).toBe("parent not captured");
    expect(mark?.getAttribute("title")).toContain("never uploaded");
  });
});
