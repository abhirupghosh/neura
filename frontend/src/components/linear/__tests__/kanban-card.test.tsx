/**
 * Coverage for the ``childCount`` affordance on ``KanbanCard``.
 *
 * The chip is the user-visible signal that a card is "drillable" into
 * a nested ticket board. We mount the component into happy-dom and
 * assert on the rendered DOM rather than snapshotting — the chip's
 * label is part of the contract (the user reads "5 sub-issues") and
 * a snapshot would mask copy regressions.
 */

import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { KanbanCard } from "../kanban-card";
import type { LinearIssue } from "@/lib/types";

function makeIssue(overrides: Partial<LinearIssue> = {}): LinearIssue {
  return {
    id: "NEU-1",
    identifier: "NEU-1",
    title: "An epic ticket",
    description: null,
    state_id: "s1",
    state_name: "Todo",
    state_type: "unstarted",
    assignee_id: "",
    assignee_name: "",
    priority: 0,
    project_id: "",
    team_id: "",
    labels_json: "",
    url: "",
    sort_order: 0,
    created_at: null,
    updated_at: null,
    ...overrides,
  };
}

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

describe("KanbanCard childCount affordance", () => {
  it("does not render the sub-issues chip when childCount is 0", async () => {
    await mount(<KanbanCard issue={makeIssue()} />);
    expect(
      container.querySelector('[data-testid="kanban-card-sub-issues-chip"]')
    ).toBeNull();
  });

  it("does not render the chip when childCount is omitted", async () => {
    await mount(<KanbanCard issue={makeIssue()} />);
    expect(
      container.querySelector('[data-testid="kanban-card-sub-issues-chip"]')
    ).toBeNull();
  });

  it("renders the sub-issues chip with a singular label when childCount is 1", async () => {
    await mount(<KanbanCard issue={makeIssue()} childCount={1} />);
    const chip = container.querySelector<HTMLElement>(
      '[data-testid="kanban-card-sub-issues-chip"]'
    );
    expect(chip).not.toBeNull();
    expect(chip!.textContent).toContain("1 sub-issue");
    expect(chip!.getAttribute("aria-label")).toContain("Has 1 sub-issue");
  });

  it("renders the sub-issues chip with a plural label when childCount > 1", async () => {
    await mount(<KanbanCard issue={makeIssue()} childCount={5} />);
    const chip = container.querySelector<HTMLElement>(
      '[data-testid="kanban-card-sub-issues-chip"]'
    );
    expect(chip).not.toBeNull();
    expect(chip!.textContent).toContain("5 sub-issues");
    expect(chip!.getAttribute("aria-label")).toContain("Has 5 sub-issues");
    expect(chip!.getAttribute("aria-label")).toContain("nested board");
  });

  it("exposes child_count via a data attribute for click routers", async () => {
    await mount(<KanbanCard issue={makeIssue()} childCount={3} />);
    const card = container.querySelector<HTMLElement>(
      '[data-testid="kanban-card"]'
    );
    expect(card).not.toBeNull();
    expect(card!.getAttribute("data-child-count")).toBe("3");
  });

  it("adds a primary-ring class so parents stand out from leaf cards", async () => {
    await mount(<KanbanCard issue={makeIssue()} childCount={2} />);
    const card = container.querySelector<HTMLElement>(
      '[data-testid="kanban-card"]'
    );
    expect(card).not.toBeNull();
    expect(card!.className).toContain("ring-primary");
  });
});

describe("KanbanCard Linear link affordance (NEURA-618)", () => {
  it("renders no link when issue.url is empty", async () => {
    await mount(<KanbanCard issue={makeIssue({ url: "" })} />);
    expect(
      container.querySelector('[data-testid="kanban-card-linear-link"]')
    ).toBeNull();
  });

  it("renders an external link to issue.url when present", async () => {
    await mount(
      <KanbanCard
        issue={makeIssue({ url: "https://linear.app/platform/issue/NEURA-618" })}
      />
    );
    const link = container.querySelector<HTMLAnchorElement>(
      '[data-testid="kanban-card-linear-link"]'
    );
    expect(link).not.toBeNull();
    expect(link!.href).toBe("https://linear.app/platform/issue/NEURA-618");
    expect(link!.target).toBe("_blank");
    expect(link!.rel).toContain("noopener");
    expect(link!.rel).toContain("noreferrer");
    expect(link!.getAttribute("aria-label")).toContain("View");
    expect(link!.getAttribute("aria-label")).toContain("in Linear");
  });
});
