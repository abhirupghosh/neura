/**
 * Structural coverage for the four TodoDailyBrief block components plus their
 * registry dispatch (kind="todo_daily_brief", version=1).
 *
 * Each test mounts a component (or routes through ``<Brief>``) with a
 * representative payload and asserts on the data contract: the summary
 * counts, the per-item ``#ordinal`` reply-to-act chip, the source-agnostic
 * due rendering, and the empty-list behaviour. The visual chrome is iterated
 * on, so we assert on testids + key text, never snapshots.
 */

import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { Brief } from "../../../registry";
import "../../../kinds";
import { TodoBriefSummary } from "../TodoBriefSummary";
import { TodoOpenList } from "../TodoOpenList";
import { TodoOverdue } from "../TodoOverdue";
import { TodoCapturedToday } from "../TodoCapturedToday";
import type {
  StructuredBriefEnvelope,
  TodoBriefItem,
  TodoBriefSummaryBlock,
  TodoCapturedTodayBlock,
  TodoOpenListBlock,
  TodoOverdueBlock,
} from "@/types/automations";

let container: HTMLDivElement;
let root: Root;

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

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

function makeItem(overrides: Partial<TodoBriefItem> = {}): TodoBriefItem {
  return {
    ordinal: 1,
    todo_id: "todo-1",
    title: "Reply to the design review thread",
    status: "active",
    due_at: null,
    due_is_inferred: false,
    priority_score: null,
    captured_at: null,
    ...overrides,
  };
}

describe("TodoBriefSummary", () => {
  it("renders headline and the open/overdue/new counts", async () => {
    const block: TodoBriefSummaryBlock = {
      type: "todo_daily_brief.summary",
      headline: "3 open to-dos, 1 overdue, 2 new",
      open_count: 3,
      overdue_count: 1,
      captured_today_count: 2,
      window_hours: 24,
    };
    await mount(<TodoBriefSummary block={block} />);
    const card = container.querySelector('[data-testid="todo-brief-summary"]');
    expect(card).not.toBeNull();
    expect(card!.textContent).toContain("3 open to-dos, 1 overdue, 2 new");
    expect(card!.textContent).toContain("Captured window: last 24h");
    expect(card!.textContent).toContain("3");
    expect(card!.textContent).toContain("1");
    expect(card!.textContent).toContain("2");
  });
});

describe("TodoOpenList", () => {
  it("renders an item per row with its #ordinal reply chip", async () => {
    const block: TodoOpenListBlock = {
      type: "todo_daily_brief.todo_open_list",
      items: [
        makeItem({ ordinal: 1, todo_id: "a", title: "Ship the brief" }),
        makeItem({ ordinal: 2, todo_id: "b", title: "Review PR 240" }),
      ],
      truncated: false,
    };
    await mount(<TodoOpenList block={block} />);
    const list = container.querySelector('[data-testid="todo-open-list"]');
    expect(list).not.toBeNull();
    const rows = container.querySelectorAll('[data-testid="todo-brief-item"]');
    expect(rows.length).toBe(2);
    expect(rows[0].textContent).toContain("#1");
    expect(rows[0].textContent).toContain("Ship the brief");
    expect(rows[1].textContent).toContain("#2");
    expect(rows[1].getAttribute("data-ordinal")).toBe("2");
  });

  it("renders nothing when the open list is empty", async () => {
    const block: TodoOpenListBlock = {
      type: "todo_daily_brief.todo_open_list",
      items: [],
      truncated: false,
    };
    await mount(<TodoOpenList block={block} />);
    expect(
      container.querySelector('[data-testid="todo-open-list"]')
    ).toBeNull();
  });
});

describe("TodoOverdue", () => {
  it("tints the due label and shows the overdue ring", async () => {
    const past = new Date(Date.now() - 1000 * 60 * 60 * 48).toISOString();
    const block: TodoOverdueBlock = {
      type: "todo_daily_brief.todo_overdue",
      items: [makeItem({ ordinal: 1, due_at: past })],
      truncated: false,
    };
    await mount(<TodoOverdue block={block} />);
    const section = container.querySelector('[data-testid="todo-overdue"]');
    expect(section).not.toBeNull();
    expect(section!.className).toContain("ring-destructive");
    expect(section!.textContent).toContain("overdue");
  });

  it("renders nothing when there is nothing overdue", async () => {
    const block: TodoOverdueBlock = {
      type: "todo_daily_brief.todo_overdue",
      items: [],
      truncated: false,
    };
    await mount(<TodoOverdue block={block} />);
    expect(container.querySelector('[data-testid="todo-overdue"]')).toBeNull();
  });
});

describe("TodoCapturedToday", () => {
  it("renders the captured items", async () => {
    const block: TodoCapturedTodayBlock = {
      type: "todo_daily_brief.todo_captured_today",
      items: [makeItem({ ordinal: 1, title: "New thing from Slack" })],
      truncated: false,
    };
    await mount(<TodoCapturedToday block={block} />);
    const section = container.querySelector(
      '[data-testid="todo-captured-today"]'
    );
    expect(section).not.toBeNull();
    expect(section!.textContent).toContain("New thing from Slack");
  });
});

describe("TodoDailyBrief registry dispatch", () => {
  it("routes a todo_daily_brief envelope to the registered renderers", async () => {
    const envelope: StructuredBriefEnvelope = {
      _kind: "structured_brief",
      brief: {
        blocks: [
          {
            type: "todo_daily_brief.summary",
            headline: "1 open to-do",
            open_count: 1,
            overdue_count: 0,
            captured_today_count: 1,
            window_hours: 24,
          } as TodoBriefSummaryBlock,
          {
            type: "todo_daily_brief.todo_open_list",
            items: [makeItem({ ordinal: 1, title: "Only item" })],
            truncated: false,
          } as TodoOpenListBlock,
        ],
      },
      kind: "todo_daily_brief",
      kind_version: 1,
    };
    await mount(<Brief envelope={envelope} />);
    expect(
      container.querySelector('[data-testid="todo-brief-summary"]')
    ).not.toBeNull();
    expect(
      container.querySelector('[data-testid="todo-open-list"]')
    ).not.toBeNull();
    // No fallback — the triples resolved.
    expect(
      container.querySelector('[data-testid="brief-fallback-block"]')
    ).toBeNull();
  });
});
