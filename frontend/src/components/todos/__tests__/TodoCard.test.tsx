/**
 * Coverage for the web to-do list card.
 *
 * Guards the contract the page depends on: the title + status badge, the
 * source-backlink pills (the deep links from ``todo_sources.source_ref``),
 * the overdue affordance, and that the action buttons call back with the
 * todo. We mount into happy-dom and assert on testids + DOM.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { TodoCard } from "../TodoCard";
import type { Todo } from "@/lib/types";

let container: HTMLDivElement;
let root: Root;

const FIXTURE_NOW = "2026-01-15T12:00:00.000Z";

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

function clickButton(label: string): void {
  const btn = Array.from(container.querySelectorAll("button")).find((b) => {
    const name = b.getAttribute("aria-label") ?? "";
    return name === label || name.startsWith(`${label} `) || b.textContent?.includes(label);
  });
  if (!btn) throw new Error(`button not found: ${label}`);
  act(() => {
    btn.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  });
}

function makeTodo(overrides: Partial<Todo> = {}): Todo {
  return {
    id: "todo-1",
    title: "Reply to the design review thread",
    notes: null,
    status: "active",
    due_at: null,
    due_is_inferred: false,
    defer_until: null,
    priority_score: null,
    confidence: null,
    created_at: FIXTURE_NOW,
    updated_at: FIXTURE_NOW,
    completed_at: null,
    sources: [],
    ...overrides,
  };
}

const noop = () => {};

describe("TodoCard", () => {
  it("renders the title and status badge", async () => {
    await mount(
      <TodoCard
        todo={makeTodo()}
        onComplete={noop}
        onSnooze={noop}
        onDismiss={noop}
      />
    );
    const card = container.querySelector('[data-testid="todo-card"]');
    expect(card).not.toBeNull();
    expect(card!.textContent).toContain("Reply to the design review thread");
    expect(card!.getAttribute("data-status")).toBe("active");
    expect(card!.textContent).toContain("active");
  });

  it("renders source backlinks as deep links from source_ref", async () => {
    await mount(
      <TodoCard
        todo={makeTodo({
          sources: [
            {
              id: "src-1",
              source_type: "slack",
              source_ref: "https://slack.com/archives/C1/p123",
              raw_excerpt: "can you handle the deploy?",
              captured_via: "@mention",
              captured_at: FIXTURE_NOW,
            },
          ],
        })}
        onComplete={noop}
        onSnooze={noop}
        onDismiss={noop}
      />
    );
    const link = container.querySelector(
      '[data-testid="todo-source-link"]'
    ) as HTMLAnchorElement | null;
    expect(link).not.toBeNull();
    expect(link!.getAttribute("href")).toBe(
      "https://slack.com/archives/C1/p123"
    );
    expect(link!.getAttribute("rel")).toContain("noopener");
    expect(link!.textContent).toContain("slack");
  });

  it("falls back to a non-link badge when source_ref is null", async () => {
    await mount(
      <TodoCard
        todo={makeTodo({
          sources: [
            {
              id: "src-2",
              source_type: "manual",
              source_ref: null,
              raw_excerpt: null,
              captured_via: "web",
              captured_at: FIXTURE_NOW,
            },
          ],
        })}
        onComplete={noop}
        onSnooze={noop}
        onDismiss={noop}
      />
    );
    expect(
      container.querySelector('[data-testid="todo-source-link"]')
    ).toBeNull();
    expect(
      container.querySelector('[data-testid="todo-source-badge"]')
    ).not.toBeNull();
  });

  it("marks an overdue item with the destructive ring", async () => {
    const past = new Date(Date.now() - 1000 * 60 * 60 * 48).toISOString();
    await mount(
      <TodoCard
        todo={makeTodo({ due_at: past })}
        onComplete={noop}
        onSnooze={noop}
        onDismiss={noop}
      />
    );
    const card = container.querySelector('[data-testid="todo-card"]');
    expect(card!.className).toContain("ring-destructive");
    expect(card!.textContent).toContain("overdue");
  });

  it("invokes onComplete with the todo", async () => {
    const onComplete = vi.fn();
    const todo = makeTodo();
    await mount(
      <TodoCard
        todo={todo}
        onComplete={onComplete}
        onSnooze={noop}
        onDismiss={noop}
      />
    );
    clickButton("Complete");
    expect(onComplete).toHaveBeenCalledWith(todo);
  });

  it("reveals snooze/dismiss and invokes their callbacks", async () => {
    const onSnooze = vi.fn();
    const onDismiss = vi.fn();
    const todo = makeTodo();
    await mount(
      <TodoCard
        todo={todo}
        onComplete={noop}
        onSnooze={onSnooze}
        onDismiss={onDismiss}
      />
    );
    clickButton("More actions");
    clickButton("Snooze 1 day");
    expect(onSnooze).toHaveBeenCalledWith(todo);
    clickButton("Dismiss");
    expect(onDismiss).toHaveBeenCalledWith(todo);
  });

  it("carries the polish utilities (mount entrance + interruptible lift)", async () => {
    await mount(
      <TodoCard
        todo={makeTodo()}
        onComplete={noop}
        onSnooze={noop}
        onDismiss={noop}
      />
    );
    const card = container.querySelector('[data-testid="todo-card"]')!;
    // Rule 5/4: finite mount keyframe + named-property hover transition.
    expect(card.className).toContain("feel-fade-in-up");
    expect(card.className).toContain("feel-lift");
    // Rule 16: the icon controls extend to a 40x40 touch target.
    const complete = Array.from(container.querySelectorAll("button")).find((b) =>
      b.getAttribute("aria-label")?.startsWith("Complete ")
    )!;
    expect(complete.className).toContain("feel-hit");
  });

  it("staggers the mount entrance when given an enterIndex (rule 5)", async () => {
    await mount(
      <TodoCard
        todo={makeTodo()}
        enterIndex={3}
        onComplete={noop}
        onSnooze={noop}
        onDismiss={noop}
      />
    );
    const card = container.querySelector(
      '[data-testid="todo-card"]'
    ) as HTMLElement;
    // 3 * 70ms cascade delay rides the feel-fade-in-up keyframe.
    expect(card.className).toContain("delay-var");
    expect(card.style.getPropertyValue("--delay")).toBe("210ms");
  });

  it("caps the stagger delay so long lists don't crawl (rule 5)", async () => {
    await mount(
      <TodoCard
        todo={makeTodo()}
        enterIndex={50}
        onComplete={noop}
        onSnooze={noop}
        onDismiss={noop}
      />
    );
    const card = container.querySelector(
      '[data-testid="todo-card"]'
    ) as HTMLElement;
    // Capped at index 8 => 560ms regardless of how far down the list.
    expect(card.className).toContain("delay-var");
    expect(card.style.getPropertyValue("--delay")).toBe("560ms");
  });

  it("omits the entrance delay when used standalone", async () => {
    await mount(
      <TodoCard
        todo={makeTodo()}
        onComplete={noop}
        onSnooze={noop}
        onDismiss={noop}
      />
    );
    const card = container.querySelector(
      '[data-testid="todo-card"]'
    ) as HTMLElement;
    expect(card.className).not.toContain("delay-var");
    expect(card.style.getPropertyValue("--delay")).toBe("");
  });
});
