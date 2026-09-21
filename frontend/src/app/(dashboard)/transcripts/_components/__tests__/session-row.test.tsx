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

import { SessionRow } from "../session-row";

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
    expect(text()).toContain("claude");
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

  it("drops the kind badge on a human root but keeps it on a child", async () => {
    await mount(<SessionRow session={makeRow({ kind: "human_root" })} />);
    expect(text()).not.toContain("human");

    await mount(<SessionRow session={makeRow({ kind: "spawned_subagent" })} />);
    expect(text()).toContain("subagent");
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
    expect(container.querySelector("[data-testid='session-row-harness']")).toBeTruthy();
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
});

describe("SessionRow depth", () => {
  it("indents a nested row and points it at the agent page", async () => {
    await mount(
      <SessionRow
        session={makeRow({ id: "child-1", kind: "spawned_subagent" })}
        depth={1}
      />,
    );
    const row = container.querySelector<HTMLElement>(
      "[data-testid='transcripts-session-row']",
    );
    expect(row?.style.marginLeft).toBe("24px");
    expect(
      container.querySelector("[data-testid='transcripts-session-link']")?.getAttribute("href"),
    ).toBe("/transcripts/agents/child-1");
  });

  it("leaves a top-level row unindented", async () => {
    await mount(<SessionRow session={makeRow()} />);
    const row = container.querySelector<HTMLElement>(
      "[data-testid='transcripts-session-row']",
    );
    expect(row?.style.marginLeft).toBe("");
  });
});
