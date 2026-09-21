/**
 * `SessionsList` must reset its own pagination accumulator when the query
 * changes — for *every* prop that shapes the query, not just the two it
 * shipped with.
 *
 * `SessionsListBody` holds the collected pages and the active cursor in
 * state, and its remount key (`filterKey`) is the only thing that clears
 * them. That key used to cover `repoKey` and `tool` alone, so flipping
 * `hasErrors`, `since` or `showSubagentRuns` after a "Load more" left page 1
 * of the *old* query glued above a page fetched from the old query's cursor —
 * with every matching session newer than that cursor missing entirely.
 *
 * `/transcripts` happens to wrap the component in its own `key`, which made
 * the defect invisible rather than absent. These cases drive the documented
 * props directly, the way any other consumer would, with no outer key.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type {
  SessionListResponse,
  TelemetrySessionListRow,
  UseTelemetrySessionsOptions,
} from "@/lib/api/telemetry";

// ---------- Mocks ----------

/** Every `useTelemetrySessions(opts)` the list issued, in order. */
let sessionsCalls: UseTelemetrySessionsOptions[] = [];

function makeRow(id: string): TelemetrySessionListRow {
  return {
    id,
    tool: "claude",
    external_session_id: `ext-${id}`,
    started_at: "2026-09-20T10:00:00Z",
    last_event_at: "2026-09-20T10:30:00Z",
    cwd: null,
    repo_owner: null,
    repo_name: null,
    branch: null,
    kind: "human_root",
    first_prompt_preview: id,
  };
}

/** Which query a row came from, so a stale page is visible in the DOM. */
function querySignature(opts: UseTelemetrySessionsOptions): string {
  return (
    [
      opts.repoKey ?? "all",
      opts.hasErrors ? "err" : "",
      opts.since ? "since" : "",
      // The list spells `showSubagentRuns` as `rollUpChildren: !flag` on the
      // wire, so that is what a query is distinguishable by here.
      opts.rollUpChildren === false ? "sub" : "",
    ]
      .filter(Boolean)
      .join("+")
  );
}

/** A two-page fake backend, one page per cursor. */
function respond(opts: UseTelemetrySessionsOptions): SessionListResponse {
  const sig = querySignature(opts);
  return opts.cursor
    ? { sessions: [makeRow(`${sig}/page2`)], next_cursor: null }
    : { sessions: [makeRow(`${sig}/page1`)], next_cursor: "cursor-1" };
}

vi.mock("@/lib/api/telemetry", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/telemetry")>();
  return {
    ...actual,
    useTelemetrySessions: (opts: UseTelemetrySessionsOptions = {}) => {
      sessionsCalls.push(opts);
      return {
        data: respond(opts),
        error: undefined,
        isLoading: false,
        mutate: () => {},
      };
    },
    useTelemetrySessionTree: () => ({
      data: undefined,
      error: undefined,
      isLoading: false,
      mutate: () => {},
    }),
  };
});

vi.mock("next/link", () => ({
  default: ({
    children,
    ...rest
  }: { children: React.ReactNode } & Record<string, unknown>) => (
    <a {...(rest as Record<string, string>)}>{children}</a>
  ),
}));

vi.mock("@/components/ui/scroll-area", () => ({
  ScrollArea: ({
    children,
    className,
  }: {
    children: React.ReactNode;
    className?: string;
  }) => <div className={className}>{children}</div>,
}));

import { SessionsList } from "../sessions-list";

// ---------- Harness ----------

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

async function click(el: Element | null): Promise<void> {
  expect(el).toBeTruthy();
  await act(async () => {
    el?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  });
}

function rowTitles(): string[] {
  return Array.from(
    container.querySelectorAll("[data-testid='transcripts-session-link']"),
  ).map((el) => el.textContent ?? "");
}

function loadMore(): Element | null {
  return (
    Array.from(container.querySelectorAll("button")).find(
      (b) => b.textContent?.trim() === "Load more",
    ) ?? null
  );
}

function lastCall(): UseTelemetrySessionsOptions {
  return sessionsCalls[sessionsCalls.length - 1];
}

beforeEach(() => {
  sessionsCalls = [];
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

// ---------- Tests ----------

/**
 * Each case: paginate once on the base query, then re-render the *same*
 * element type with one facet flipped — a prop change, not a remount.
 */
const FACETS: ReadonlyArray<
  [name: string, props: Record<string, unknown>, signature: string]
> = [
  ["hasErrors", { hasErrors: true }, "all+err"],
  ["since", { since: "2026-09-01T00:00:00Z" }, "all+since"],
  ["showSubagentRuns", { showSubagentRuns: true }, "all+sub"],
  ["repoKey", { repoKey: "other-repo" }, "other-repo"],
  ["tool", { tool: "codex" as const }, "all"],
];

describe("SessionsList — accumulator reset on facet change", () => {
  it.each(FACETS)(
    "drops the stale pages when %s changes",
    async (_name, props, signature) => {
      await mount(<SessionsList tool="" />);
      await click(loadMore());
      expect(rowTitles()).toEqual(["all/page1", "all/page2"]);

      await mount(<SessionsList tool="" {...props} />);

      // Page 1 of the new query, and nothing else: no row from the old
      // query, and no page fetched from the old query's cursor.
      expect(rowTitles()).toEqual([`${signature}/page1`]);
      expect(lastCall().cursor).toBeUndefined();
    },
  );

  /**
   * `groupByDate` off — what `/transcripts/all` and the repo pages render.
   * `sessionGroups` still yields one group, with `label: null`, and that group
   * must not pay for the date-band chrome: no header, no hairline, and no
   * 24px top margin above the very first row.
   */
  it("renders no date band when grouping is off", async () => {
    await mount(<SessionsList tool="" />);

    expect(
      container.querySelectorAll("[data-testid='sessions-date-heading']"),
    ).toHaveLength(0);
    expect(container.querySelector(".mt-6")).toBeNull();
  });

  it("keeps paginating when nothing about the query changed", async () => {
    // The guard must not be so eager that "Load more" resets itself.
    await mount(<SessionsList tool="" />);
    await click(loadMore());
    expect(rowTitles()).toEqual(["all/page1", "all/page2"]);

    await mount(<SessionsList tool="" />);
    expect(rowTitles()).toEqual(["all/page1", "all/page2"]);
  });
});
