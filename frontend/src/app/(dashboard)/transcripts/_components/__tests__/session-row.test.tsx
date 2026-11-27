/**
 * Render tests for the pure `SessionRow`.
 *
 * `SessionRow` mounts no hooks, so it can be rendered straight from synthetic
 * rows — no SWR provider, no fetch mock. That is a deliberate constraint of
 * the component (the fixture page depends on it), and these tests are what
 * keeps it true: if a hook ever creeps in, mounting here starts failing.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { TelemetrySessionListRow } from "@/lib/api/telemetry";

vi.mock("next/link", () => ({
  default: ({
    children,
    ...rest
  }: { children: React.ReactNode } & Record<string, unknown>) => (
    <a {...(rest as Record<string, string>)}>{children}</a>
  ),
}));

import { formatDuration, SessionRow } from "../session-row";

function primary(): HTMLElement {
  const el = container.querySelector<HTMLElement>("[data-testid='session-row-primary']");
  if (!el) throw new Error("line 1 not rendered");
  return el;
}

function rowEl(): HTMLElement {
  const el = container.querySelector<HTMLElement>("[data-testid='transcripts-session-row']");
  if (!el) throw new Error("row not rendered");
  return el;
}

function meta(): HTMLElement {
  const el = container.querySelector<HTMLElement>("[data-testid='session-row-meta']");
  if (!el) throw new Error("line 2 not rendered");
  return el;
}

function makeRow(overrides: Partial<TelemetrySessionListRow> = {}): TelemetrySessionListRow {
  return {
    id: "sess-1",
    tool: "claude",
    external_session_id: "abcdef0123456789",
    started_at: "2026-09-20T10:00:00Z",
    last_event_at: "2026-09-20T10:30:00Z",
    cwd: null,
    repo_owner: null,
    repo_name: null,
    branch: null,
    repo_full_name: "abhirupghosh/neura",
    repo_matched: true,
    kind: "human_root",
    first_prompt_preview: "Fix the failing telemetry test",
    ...overrides,
  };
}

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

beforeEach(() => {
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

function text(): string {
  return container.textContent ?? "";
}

describe("SessionRow anatomy", () => {
  it("renders tool chip, title, repo, duration, turns and relative time", async () => {
    await mount(
      <SessionRow
        session={makeRow({ duration_sec: 3900, turn_count: 12, outcome: "ended" })}
      />,
    );
    expect(container.querySelector("[data-testid='tool-mark']")?.getAttribute("alt")).toBe("Claude");
    expect(text()).toContain("Fix the failing telemetry test");
    expect(text()).toContain("abhirupghosh/neura");
    expect(text()).toContain("1h 5m");
    expect(text()).toContain("12 turns");
    expect(
      container.querySelector("[data-testid='transcripts-session-link']")?.getAttribute("href"),
    ).toBe("/transcripts/sess-1");
  });

  it("omits the turn count when the rollup has none", async () => {
    await mount(<SessionRow session={makeRow({ turn_count: null })} />);
    expect(text()).not.toContain("turns");
  });

  it("says '1 turn', not '1 turns'", async () => {
    // A one-shot `codex exec` relay, or a session interrupted after the first
    // prompt. Common enough to be in the committed fixture screenshots.
    await mount(<SessionRow session={makeRow({ turn_count: 1 })} />);
    expect(text()).toContain("1 turn");
    expect(text()).not.toContain("1 turns");
  });
});

describe("SessionRow subagent disclosure", () => {
  it("is a real control when the caller can expand it", async () => {
    const onToggleChildren = vi.fn();
    await mount(
      <SessionRow
        session={makeRow({ child_count: 2 })}
        onToggleChildren={onToggleChildren}
      />,
    );
    const toggle = container.querySelector(
      "[data-testid='session-row-children-toggle']",
    );
    expect(toggle).not.toBeNull();
    expect(toggle?.getAttribute("aria-expanded")).toBe("false");
    await act(async () => {
      toggle?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(onToggleChildren).toHaveBeenCalledTimes(1);
  });

  it("renders the count as plain text when there is no handler to expand it", async () => {
    // A depth-1 child row gets a real grandchild `child_count` from
    // `list_children` but no `onToggleChildren`. Gating the button on the
    // count alone gave it a focusable control with `aria-expanded="false"`
    // and an undefined `onClick` — a disclosure that announced itself to
    // screen readers and could never open.
    await mount(<SessionRow session={makeRow({ child_count: 2 })} depth={1} />);

    expect(
      container.querySelector("[data-testid='session-row-children-toggle']"),
    ).toBeNull();
    expect(container.querySelector("[aria-expanded]")).toBeNull();
    expect(
      container.querySelector("[data-testid='session-row-children-count']")
        ?.textContent,
    ).toBe("2 subagent runs");
  });

  it("says '1 subagent run' for a single child", async () => {
    await mount(<SessionRow session={makeRow({ child_count: 1 })} depth={1} />);
    expect(
      container.querySelector("[data-testid='session-row-children-count']")
        ?.textContent,
    ).toBe("1 subagent run");
  });
});

describe("SessionRow outcome pill", () => {
  it.each([
    ["active", "Active"],
    ["interrupted", "Interrupted"],
    ["stuck", "Stuck"],
    ["ended", "Ended"],
  ] as const)("renders %s as %s", async (outcome, label) => {
    await mount(<SessionRow session={makeRow({ outcome })} />);
    expect(
      container.querySelector("[data-testid='session-row-outcome']")?.textContent,
    ).toBe(label);
  });

  it("renders no pill when the outcome is unknown", async () => {
    await mount(<SessionRow session={makeRow({ outcome: null })} />);
    expect(container.querySelector("[data-testid='session-row-outcome']")).toBeNull();
  });

  it("never says 'Completed' — nothing observes success", async () => {
    await mount(<SessionRow session={makeRow({ outcome: "ended" })} />);
    expect(text()).not.toContain("Completed");
    expect(text().toLowerCase()).not.toContain("completed");
  });
});

describe("SessionRow noise removal", () => {
  it("shows no absolute filesystem path", async () => {
    await mount(
      <SessionRow
        session={makeRow({
          repo_matched: false,
          repo_full_name: null,
          cwd: "/home/abhirup/data/code/neura",
        })}
      />,
    );
    expect(text()).toContain("Not linked · neura");
    expect(text()).not.toContain("/home/abhirup");
  });

  it("does not print the session id at all, let alone twice", async () => {
    await mount(<SessionRow session={makeRow()} />);
    expect(text()).not.toContain("abcdef0123456789".slice(0, 12));
    // …but it stays reachable as a hover/copy affordance on the link.
    expect(
      container
        .querySelector("[data-testid='transcripts-session-link']")
        ?.getAttribute("title"),
    ).toContain("abcdef012345");
  });

  it("drops the kind token on a human root but keeps it on a child", async () => {
    await mount(<SessionRow session={makeRow({ kind: "human_root" })} />);
    expect(container.querySelector("[data-testid='session-row-kind']")).toBeNull();
    expect(text()).not.toContain("human");

    await mount(<SessionRow session={makeRow({ kind: "spawned_subagent" })} />);
    expect(
      container.querySelector("[data-testid='session-row-kind']")?.textContent,
    ).toBe("subagent ·");
  });
});

describe("SessionRow harness title", () => {
  it("strips the harness frame and flags it", async () => {
    await mount(
      <SessionRow
        session={makeRow({
          first_prompt_preview:
            "[Workflow harness — user request] can you parallelize more?",
        })}
      />,
    );
    expect(text()).toContain("can you parallelize more?");
    expect(text()).not.toContain("Workflow harness");
    const harness = container.querySelector("[data-testid='session-row-harness']");
    expect(harness).toBeTruthy();
    expect(harness?.previousElementSibling?.getAttribute("aria-hidden")).toBe("true");
    expect(harness?.previousElementSibling?.textContent).toBe("·");
  });

  it("opens the parent card downward when the family is expanded", async () => {
    await mount(
      <SessionRow
        session={makeRow({ child_count: 2 })}
        expanded
        onToggleChildren={() => {}}
      />,
    );
    const classes = rowEl().className.split(/\s+/);
    expect(classes).toContain("rounded-b-none");
    expect(classes).toContain("border-b-0");
  });

  it("shows no harness chip on a plain prompt", async () => {
    await mount(<SessionRow session={makeRow()} />);
    expect(container.querySelector("[data-testid='session-row-harness']")).toBeNull();
  });
});

describe("SessionRow blocked badge", () => {
  it("is hidden at zero blocks", async () => {
    await mount(<SessionRow session={makeRow({ error_count: 0, stuck: false })} />);
    expect(container.querySelector("[data-testid='session-row-blocked']")).toBeNull();
  });

  it("counts hook blocks and denials, naming the breakdown in the tooltip", async () => {
    await mount(<SessionRow session={makeRow({ error_count: 3 })} />);
    const badge = container.querySelector("[data-testid='session-row-blocked']");
    expect(badge?.textContent).toBe("3 blocked");
    expect(badge?.getAttribute("title")).toContain("hook block");
    // Not "errors": the counters are refusals, not exceptions.
    expect(text()).not.toContain("errors");
  });

  it("surfaces a stuck loop even with no blocks", async () => {
    await mount(<SessionRow session={makeRow({ error_count: 0, stuck: true })} />);
    expect(
      container.querySelector("[data-testid='session-row-blocked']")?.textContent,
    ).toBe("stuck loop");
  });
});

describe("SessionRow issue chip", () => {
  it("links owner/repo#n to GitHub in a new tab", async () => {
    await mount(
      <SessionRow session={makeRow({ github_issue: "abhirupghosh/neura#412" })} />,
    );
    const chip = container.querySelector("[data-testid='session-row-issue']");
    expect(chip?.textContent).toBe("#412");
    expect(chip?.getAttribute("href")).toBe(
      "https://github.com/abhirupghosh/neura/issues/412",
    );
    expect(chip?.getAttribute("target")).toBe("_blank");
    expect(chip?.getAttribute("rel")).toBe("noopener noreferrer");
    expect(chip?.getAttribute("title")).toBe("abhirupghosh/neura#412");
  });

  it("renders nothing when there is no issue ref", async () => {
    await mount(<SessionRow session={makeRow({ github_issue: null })} />);
    expect(container.querySelector("[data-testid='session-row-issue']")).toBeNull();
  });
});

describe("SessionRow children disclosure", () => {
  it("pluralises the subagent-run count", async () => {
    const onToggle = vi.fn();
    await mount(
      <SessionRow session={makeRow({ child_count: 1 })} onToggleChildren={onToggle} />,
    );
    const toggle = container.querySelector("[data-testid='session-row-children-toggle']");
    expect(toggle?.textContent).toContain("1 subagent run");
    expect(toggle?.textContent).not.toContain("runs");
    expect(toggle?.getAttribute("aria-expanded")).toBe("false");

    await act(async () => {
      toggle?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(onToggle).toHaveBeenCalledTimes(1);

    await mount(
      <SessionRow session={makeRow({ child_count: 4 })} onToggleChildren={onToggle} expanded />,
    );
    const many = container.querySelector("[data-testid='session-row-children-toggle']");
    expect(many?.textContent).toContain("4 subagent runs");
    expect(many?.getAttribute("aria-expanded")).toBe("true");
  });

  it("hides the disclosure when the session has no children", async () => {
    await mount(<SessionRow session={makeRow({ child_count: 0 })} />);
    expect(
      container.querySelector("[data-testid='session-row-children-toggle']"),
    ).toBeNull();
  });

  it("links the count to the parent's page instead of disclosing it", async () => {
    // The transcripts list: agent runs are reached from their parent's
    // page, so the count is a link there, above the row's stretched link.
    await mount(
      <SessionRow
        session={makeRow({ child_count: 3 })}
        childrenHref="/transcripts/sess-1?children=open"
        onToggleChildren={() => {}}
      />,
    );
    const link = container.querySelector<HTMLAnchorElement>(
      "[data-testid='session-row-children-link']",
    );
    expect(link?.getAttribute("href")).toBe("/transcripts/sess-1?children=open");
    expect(link?.textContent).toContain("3 subagent runs");
    expect(link?.className).toContain("z-10");
    // The link wins: no disclosure beside it.
    expect(
      container.querySelector("[data-testid='session-row-children-toggle']"),
    ).toBeNull();
  });
});

describe("SessionRow orphan marker", () => {
  it.each([
    ["parent_not_captured", "parent not captured", "never uploaded"],
    ["automated", "automated", "names no session"],
  ] as const)("names why a %s run has no parent page", async (reason, label, why) => {
    await mount(<SessionRow session={makeRow({ orphan_reason: reason })} />);
    const mark = meta().querySelector<HTMLElement>("[data-testid='session-row-orphan']");
    expect(mark?.textContent).toBe(label);
    expect(mark?.getAttribute("title")).toContain(why);
  });

  it("marks nothing on a session a person started", async () => {
    await mount(<SessionRow session={makeRow({ orphan_reason: null })} />);
    expect(container.querySelector("[data-testid='session-row-orphan']")).toBeNull();
  });
});

describe("SessionRow depth", () => {
  it("indents a nested row and points it at the agent page", async () => {
    await mount(
      <SessionRow
        session={makeRow({ id: "child-1", kind: "spawned_subagent" })}
        depth={1}
      />,
    );
    const row = rowEl();
    expect(row.classList.contains("ml-6")).toBe(true);
    // The indent is a utility class now, not an inline style: one level is
    // all the list renders, so there is nothing to compute per row.
    expect(row.style.marginLeft).toBe("");
    expect(
      container.querySelector("[data-testid='transcripts-session-link']")?.getAttribute("href"),
    ).toBe("/transcripts/agents/child-1");
  });

  it("leaves a top-level row unindented", async () => {
    await mount(<SessionRow session={makeRow()} />);
    expect(rowEl().classList.contains("ml-6")).toBe(false);
  });

  it("de-cards a child: a left rule instead of a bordered, rounded box", async () => {
    // Fifteen children in card chrome read as fifteen unrelated sessions.
    await mount(
      <SessionRow session={makeRow({ kind: "spawned_subagent" })} depth={1} />,
    );
    const classes = rowEl().classList;
    expect(classes.contains("border-l-2")).toBe(true);
    expect(classes.contains("border-l-foreground/70")).toBe(true);
    expect(classes.contains("rounded-lg")).toBe(false);
    expect(classes.contains("border")).toBe(false);
    expect(classes.contains("bg-muted/30")).toBe(false);
    // The stretched title link is positioned against the row.
    expect(classes.contains("relative")).toBe(true);
  });

  it("keeps the card chrome on a root row", async () => {
    await mount(<SessionRow session={makeRow()} />);
    const classes = rowEl().classList;
    expect(classes.contains("rounded-lg")).toBe(true);
    expect(classes.contains("border")).toBe(true);
    expect(classes.contains("border-foreground/70")).toBe(true);
    expect(classes.contains("border-l-2")).toBe(false);
  });

  it("holds a child to the 46px that keeps a capped family inside 260px", async () => {
    // Arithmetic, not taste: 4 (`py-1`) + 20 (line 1) + 2 (`mt-0.5`) + 16
    // (line 2) + 4 = 46, so 5 children plus a 28px "Show N more" is 258 —
    // inside the round-2 critique's 260px budget for a 15-child family. At
    // `py-1.5`/`mt-1` the same family measured 288px and the fold test in
    // `e2e/transcripts-ia.spec.ts` failed by 202px. jsdom does no layout, so
    // this pins the inputs; the e2e measures the result.
    await mount(
      <SessionRow session={makeRow({ kind: "spawned_subagent" })} depth={1} />,
    );
    expect(rowEl().classList.contains("py-1")).toBe(true);
    expect(rowEl().classList.contains("py-1.5")).toBe(false);
    expect(meta().classList.contains("mt-0.5")).toBe(true);
  });

  it("leaves a root row's own line-2 gap alone", async () => {
    await mount(<SessionRow session={makeRow()} />);
    expect(meta().classList.contains("mt-1")).toBe(true);
    expect(meta().classList.contains("mt-0.5")).toBe(false);
  });
});

describe("SessionRow inherited fields", () => {
  const parent = makeRow({ tool: "claude" });

  it("keeps a tool mark when the child runs on the parent's tool", async () => {
    await mount(
      <SessionRow
        session={makeRow({ kind: "spawned_subagent", tool: "claude" })}
        depth={1}
        parent={parent}
      />,
    );
    expect(container.querySelector("[data-testid='tool-mark']")?.getAttribute("alt")).toBe(
      "Claude",
    );
  });

  it("keeps the tool badge when the child runs on a different tool", async () => {
    await mount(
      <SessionRow
        session={makeRow({ kind: "spawned_subagent", tool: "codex" })}
        depth={1}
        parent={parent}
      />,
    );
    expect(container.querySelector("[data-testid='tool-mark']")?.getAttribute("alt")).toBe("ChatGPT");
  });

  it("drops the repo span when the child shares the parent's repo label", async () => {
    await mount(
      <SessionRow
        session={makeRow({ kind: "spawned_subagent" })}
        depth={1}
        parent={parent}
      />,
    );
    expect(container.querySelector("[data-testid='session-row-repo']")).toBeNull();
  });

  it("keeps the repo span when the child ran somewhere else", async () => {
    await mount(
      <SessionRow
        session={makeRow({ kind: "spawned_subagent", branch: "feat/x" })}
        depth={1}
        parent={parent}
      />,
    );
    expect(
      container.querySelector("[data-testid='session-row-repo']")?.textContent,
    ).toBe("abhirupghosh/neura#feat/x");
  });

  it("stays fully populated when no parent is wired", async () => {
    // `sessions-list` passes `parent`, but the fixture page renders orphaned
    // children. Those must still say what ran and where.
    await mount(
      <SessionRow session={makeRow({ kind: "spawned_subagent" })} depth={1} />,
    );
    expect(container.querySelector("[data-testid='tool-mark']")?.getAttribute("alt")).toBe("Claude");
    expect(container.querySelector("[data-testid='session-row-repo']")).not.toBeNull();
  });
});

describe("SessionRow kind token", () => {
  it("prefers the nick and never prints the word 'subagent'", async () => {
    await mount(
      <SessionRow
        session={makeRow({ kind: "spawned_subagent", nick: "explore" })}
        depth={1}
        parent={makeRow()}
      />,
    );
    const kind = container.querySelector("[data-testid='session-row-kind']");
    expect(kind?.textContent).toBe("explore ·");
    expect(kind?.tagName).toBe("SPAN");
    expect(text()).not.toContain("subagent");
  });

  it("falls back to the kind label when the session has no nick", async () => {
    await mount(
      <SessionRow session={makeRow({ kind: "workflow_agent", nick: null })} depth={1} />,
    );
    expect(
      container.querySelector("[data-testid='session-row-kind']")?.textContent,
    ).toBe("wf agent ·");
  });

  it("renders no kind token at all for a nick-less human root", async () => {
    await mount(<SessionRow session={makeRow({ kind: "human_root", nick: null })} depth={1} />);
    expect(container.querySelector("[data-testid='session-row-kind']")).toBeNull();
  });

  it("keeps a child's outcome on the title row, the same place as a parent card", async () => {
    await mount(
      <SessionRow
        session={makeRow({ kind: "spawned_subagent", nick: "explore", outcome: "active" })}
        depth={1}
        parent={makeRow()}
      />,
    );
    const line1 = primary();
    const link = line1.querySelector("[data-testid='transcripts-session-link']");
    const phonePill = link?.querySelector("[data-testid='session-row-outcome']");
    expect(link?.className.split(/\s+/)).not.toContain("max-md:basis-full");
    expect(phonePill?.textContent).toBe("Active");
    expect(phonePill?.parentElement?.className).toContain("float-right");
    expect(phonePill?.parentElement?.className).toContain("md:hidden");
    const desktopPill = line1.querySelector(
      ":scope > .justify-self-end [data-testid='session-row-outcome']",
    );
    expect(desktopPill?.textContent).toBe("Active");
    expect(desktopPill?.parentElement?.className).toContain("max-md:hidden");
    expect(meta().querySelector("[data-testid='session-row-outcome']")).toBeNull();
  });

  it("keeps a long role in its own column so wrapped titles share a left edge", async () => {
    await mount(
      <SessionRow
        session={makeRow({
          kind: "spawned_subagent",
          nick: "backend-testing",
          outcome: "ended",
        })}
        depth={1}
        parent={makeRow()}
      />,
    );
    const classes = primary().className.split(/\s+/);
    expect(classes).toContain("grid");
    expect(classes).toContain("grid-cols-[1.25rem_auto_minmax(0,1fr)]");
    expect(classes).toContain("md:grid-cols-[1.25rem_auto_minmax(0,1fr)_auto]");
    expect(classes).not.toContain("grid-cols-[1.25rem_minmax(0,1fr)_auto]");
    const title = container.querySelector("[data-testid='transcripts-session-link']");
    expect(title?.className).toContain("md:line-clamp-2");
    expect(title?.className.split(/\s+/)).not.toContain("line-clamp-3");
    const kind = container.querySelector("[data-testid='session-row-kind']");
    expect(kind?.className).toContain("max-md:truncate");
    expect(kind?.className).toContain("text-foreground/80");
    expect(kind?.getAttribute("title")).toBe("backend-testing");
    const meta = container.querySelector("[data-testid='session-row-meta']");
    expect(meta?.className.split(/\s+/)).toContain("pl-7");
    const pill = container.querySelector("[data-testid='session-row-outcome']");
    expect(pill?.className).toContain("border-foreground/60");
    expect(pill?.className).toContain("text-foreground");
  });

  it("hides the token's trailing separator from assistive tech", async () => {
    // Every other separator on the row is `<span aria-hidden>·</span>`. With
    // the middot inside the readable text, a screen reader at any punctuation
    // verbosity above "none" announces "explore middle dot Fix the …" once
    // per child row — five times per capped family.
    await mount(
      <SessionRow
        session={makeRow({ kind: "spawned_subagent", nick: "explore" })}
        depth={1}
        parent={makeRow()}
      />,
    );
    const kind = container.querySelector("[data-testid='session-row-kind']");
    // Unchanged on screen…
    expect(kind?.textContent).toBe("explore ·");
    // …but the dot is punctuation, and only the dot.
    const hidden = kind?.querySelector("[aria-hidden]");
    expect(hidden?.textContent).toBe(" ·");
    expect(kind?.firstChild?.textContent).toBe("explore");
  });
});

describe("SessionRow status vs signal", () => {
  it("renders the blocked signal as text, sharing no colour class with the pill", async () => {
    await mount(
      <SessionRow session={makeRow({ error_count: 3, stuck: true, outcome: "stuck" })} />,
    );
    const signal = container.querySelector("[data-testid='session-row-blocked']");
    const pill = container.querySelector("[data-testid='session-row-outcome']");
    expect(signal?.classList.contains("bg-surface-warning")).toBe(false);
    expect(pill?.classList.contains("bg-surface-warning")).toBe(true);
    // A status and a signal must not be legible as the same object. Layout
    // tokens (`inline-flex`, `shrink-0`, the 10px size) are allowed to
    // coincide; a shared *colour* is the thing that made them one chip.
    const shared = [...(signal?.classList ?? [])].filter(
      (token) =>
        pill?.classList.contains(token) &&
        /^(bg|text|border)-/.test(token) &&
        !token.startsWith("text-["),
    );
    expect(shared).toEqual([]);
  });
});

describe("SessionRow line ranking", () => {
  // The round-2 critique: at 768 the title was the only flexible element on
  // line 1, so it was the only thing that gave up width while `harness` and
  // the outcome pill sat at full size. Line 1 now carries three things.
  const loaded = () =>
    makeRow({
      // `formatRelative` reads the real clock, so a fixed ISO string would
      // age out of "Nm ago" into a locale date and break the ordering check.
      last_event_at: new Date(Date.now() - 5 * 60 * 1000).toISOString(),
      outcome: "active",
      duration_sec: 3900,
      turn_count: 12,
      error_count: 3,
      child_count: 2,
      github_issue: "abhirupghosh/neura#412",
      first_prompt_preview:
        "[Workflow harness — user request] close the round-2 Fable critique on the transcripts list",
    });

  it("keeps line 1 to tool, title and outcome", async () => {
    await mount(<SessionRow session={loaded()} />);
    const line1 = primary();
    expect(line1.children).toHaveLength(3);
    expect(line1.children[1]?.getAttribute("data-testid")).toBe("transcripts-session-link");
    expect(line1.children[2]?.getAttribute("data-testid")).toBe("session-row-outcome");
    for (const testid of ["session-row-harness", "session-row-issue", "session-row-blocked"]) {
      expect(line1.querySelector(`[data-testid='${testid}']`)).toBeNull();
    }
  });

  it("moves harness, issue and blocked down to line 2", async () => {
    await mount(<SessionRow session={loaded()} />);
    const line2 = meta();
    for (const testid of [
      "session-row-harness",
      "session-row-issue",
      "session-row-blocked",
      "session-row-repo",
    ]) {
      expect(line2.querySelector(`[data-testid='${testid}']`)).not.toBeNull();
    }
  });

  it("ranks line 2 time-first with the repo label last", async () => {
    await mount(<SessionRow session={loaded()} />);
    const line2Text = meta().textContent ?? "";
    const order = [
      "5m ago",
      "1h 5m",
      "12 turns",
      "harness",
      "#412",
      "3 blocked",
      "abhirupghosh/neura",
    ].map((token) => line2Text.indexOf(token));
    expect(order.every((index) => index >= 0)).toBe(true);
    expect([...order].sort((a, b) => a - b)).toEqual(order);
  });

  it("makes the repo label the only field on line 2 that gives up width", async () => {
    await mount(<SessionRow session={loaded()} />);
    const truncating = [...meta().querySelectorAll("*")].filter((el) =>
      el.classList.contains("truncate"),
    );
    expect(truncating).toHaveLength(1);
    expect(truncating[0]?.getAttribute("data-testid")).toBe("session-row-repo");
    // `truncate` alone was not enough: line 2 is `flex-wrap`, so a label
    // allowed to shrink only to its own content prefers a second line to a
    // narrower box, and the label measured `scrollWidth === clientWidth` at
    // every width. `flex-1 min-w-0` drops its min-content contribution to
    // zero, which is what actually makes it clip. Whether it *does* clip is a
    // layout question jsdom cannot answer — `e2e/transcripts-ia.spec.ts`
    // ("the repo label clips instead of wrapping") measures it in a real
    // engine.
    expect(truncating[0]?.classList.contains("flex-1")).toBe(true);
    expect(truncating[0]?.classList.contains("min-w-0")).toBe(true);
    expect(truncating[0]?.classList.contains("whitespace-normal")).toBe(false);
    expect(truncating[0]?.className).toContain("max-md:whitespace-normal");
  });

  it("breaks a branched ref at the hash so a phone can show the branch", async () => {
    await mount(
      <SessionRow
        session={makeRow({ branch: "feat/transcripts-information-architecture" })}
      />,
    );
    const repo = container.querySelector("[data-testid='session-row-repo']");
    expect(repo?.querySelector("wbr")).not.toBeNull();
    expect(repo?.textContent).toContain("#feat/transcripts-information-architecture");
  });

  it("recovers a clipped repo label through the row's own tooltip", async () => {
    // The span carries no `title` of its own: the stretched `after:inset-0`
    // link covers line 2, so a pointer over the label hit-tests onto the link
    // and a tooltip on the span would never fire. The reachable tooltip has
    // to carry the label instead.
    await mount(<SessionRow session={loaded()} />);
    expect(
      container.querySelector("[data-testid='session-row-repo']")?.getAttribute("title"),
    ).toBeNull();
    expect(
      container
        .querySelector("[data-testid='transcripts-session-link']")
        ?.getAttribute("title"),
    ).toContain("abhirupghosh/neura");
  });

  it("omits the repo line from the tooltip when the row inherited it", async () => {
    // A child that dropped the repo span must not advertise a label it never
    // rendered.
    await mount(
      <SessionRow
        session={makeRow({ kind: "spawned_subagent" })}
        depth={1}
        parent={makeRow()}
      />,
    );
    expect(container.querySelector("[data-testid='session-row-repo']")).toBeNull();
    expect(
      container
        .querySelector("[data-testid='transcripts-session-link']")
        ?.getAttribute("title"),
    ).not.toContain("abhirupghosh/neura");
  });

  it("keeps the untruncated prompt on the title link", async () => {
    await mount(<SessionRow session={loaded()} />);
    const title = container
      .querySelector("[data-testid='transcripts-session-link']")
      ?.getAttribute("title");
    expect(title).toContain("close the round-2 Fable critique on the transcripts list");
    // The short id still rides along on the second line of the tooltip.
    expect(title).toContain("abcdef012345");
  });

  it("marks a missing prompt as italic placeholder text, not a real title", async () => {
    await mount(<SessionRow session={makeRow({ first_prompt_preview: null })} />);
    const link = container.querySelector("[data-testid='transcripts-session-link']");
    const placeholder = link?.querySelector("span");
    expect(placeholder?.textContent).toBe("(no prompt captured)");
    expect(placeholder?.classList.contains("italic")).toBe(true);
  });
});

describe("SessionRow line-2 separators", () => {
  it("gives the disclosure its own trailing slot, with no dangling separator", async () => {
    await mount(
      <SessionRow session={makeRow({ child_count: 2 })} onToggleChildren={() => {}} />,
    );
    const toggle = container.querySelector("[data-testid='session-row-children-toggle']");
    expect(toggle?.parentElement?.classList.contains("ml-auto")).toBe(true);
    expect(toggle?.parentElement?.classList.contains("shrink-0")).toBe(true);
    expect(text()).not.toContain("· 2 subagent run");
  });

  it.each([
    ["everything null", { duration_sec: null, turn_count: null, last_event_at: null }],
    ["time only", { duration_sec: null, turn_count: null }],
    ["duration only", { duration_sec: 45, turn_count: null, last_event_at: null }],
    ["turns only", { duration_sec: null, turn_count: 0, last_event_at: null }],
    ["time and turns", { duration_sec: null, turn_count: 4 }],
    ["all three", { duration_sec: 3900, turn_count: 4 }],
  ] as const)("never leads or dangles a separator — %s", async (_label, overrides) => {
    await mount(
      <SessionRow
        session={makeRow({ ...overrides, child_count: 2 })}
        onToggleChildren={() => {}}
      />,
    );
    const line2 = (meta().textContent ?? "").trim();
    expect(line2.startsWith("·")).toBe(false);
    expect(line2.endsWith("·")).toBe(false);
  });

  it("still renders a zero turn count — 0 is a fact, not an absence", async () => {
    await mount(<SessionRow session={makeRow({ turn_count: 0 })} />);
    expect(meta().textContent).toContain("0 turns");
  });
});

describe("formatDuration", () => {
  it.each([
    [45, "<1m"],
    [59, "<1m"],
    [600, "10m"],
    [3600, "1h"],
    [9120, "2h 32m"],
    [3900, "1h 5m"],
  ])("formats %ss as %s", (seconds, expected) => {
    expect(formatDuration(seconds)).toBe(expected);
  });

  it("returns null for an unusable duration", () => {
    expect(formatDuration(null)).toBeNull();
    expect(formatDuration(undefined)).toBeNull();
    expect(formatDuration(-1)).toBeNull();
    expect(formatDuration(Number.NaN)).toBeNull();
  });
});

describe("SessionRow — owner (team scope)", () => {
  it("leads line 2 with the owner's name when asked", async () => {
    await mount(<SessionRow session={makeRow({ owner_name: "Jordan" })} showOwner />);
    const owner = meta().querySelector("[data-testid='session-row-owner']");
    expect(owner?.textContent).toBe("Jordan");
    expect(meta().firstElementChild).toBe(owner);
  });

  it("omits the owner on a self-scoped list", async () => {
    await mount(<SessionRow session={makeRow({ owner_name: "Jordan" })} />);
    expect(meta().querySelector("[data-testid='session-row-owner']")).toBeNull();
  });

  it("omits an unresolved owner rather than printing a blank", async () => {
    await mount(<SessionRow session={makeRow({ owner_name: null })} showOwner />);
    expect(meta().querySelector("[data-testid='session-row-owner']")).toBeNull();
  });
});

describe("SessionRow — digest title", () => {
  it("shows the family digest's title, with the prompt in the tooltip", async () => {
    await mount(
      <SessionRow session={makeRow({ digest_title: "Repair the alembic head" })} />,
    );
    const link = container.querySelector<HTMLElement>("[data-testid='transcripts-session-link']");
    expect(link?.textContent).toBe("Repair the alembic head");
    expect(link?.getAttribute("title")).toContain("Prompt: Fix the failing telemetry test");
  });

  it("keeps the prompt as the title when there is no digest", async () => {
    await mount(<SessionRow session={makeRow()} />);
    const link = container.querySelector<HTMLElement>("[data-testid='transcripts-session-link']");
    expect(link?.textContent).toBe("Fix the failing telemetry test");
    expect(link?.getAttribute("title")).not.toContain("Prompt:");
  });
});
