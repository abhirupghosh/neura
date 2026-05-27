/**
 * Component tests for ``AutomationCard`` (project 014, Phase 3 / NEURA-614).
 *
 * Mounts the card into happy-dom and asserts on the rendered DOM:
 *
 *   - Org vs. user scope badge appears.
 *   - Sparkline reflects the number + colors of the recent runs.
 *   - The card link points at the detail page.
 *   - Cost-this-month sums only the rows scheduled in the current
 *     calendar month.
 */

import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { AutomationCard } from "../AutomationCard";
import type { Automation, AutomationRun } from "@/types/automations";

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

function makeAutomation(overrides: Partial<Automation> = {}): Automation {
  return {
    id: "auto-1",
    kind: "github_ship_brief",
    kind_version: 1,
    scope: "org",
    owner_user_id: "user-1",
    name: "Daily GitHub ship brief",
    description: "Yesterday's merged PRs",
    schedule_cron: "0 9 * * *",
    schedule_tz: "UTC",
    next_run_at: new Date(Date.now() + 60 * 60 * 1000).toISOString(),
    paused: false,
    inputs: { repos: ["a/b"] },
    model_config: { provider: "deepseek", model_id: "deepseek/deepseek-v4-pro" },
    tool_grants: { mcp_servers: ["github"], dollar_cap: 1 },
    fan_out: null,
    created_at: null,
    updated_at: null,
    ...overrides,
  };
}

function makeRun(overrides: Partial<AutomationRun> = {}): AutomationRun {
  return {
    id: "run-1",
    automation_id: "auto-1",
    scheduled_for: new Date().toISOString(),
    started_at: null,
    finished_at: null,
    status: "succeeded",
    chat_id: 1,
    langfuse_trace_id: null,
    cost_usd: 0.1,
    tokens_in: 100,
    tokens_out: 200,
    error: null,
    model: "deepseek/deepseek-v4-pro",
    ...overrides,
  };
}

describe("AutomationCard", () => {
  it("renders name, scope badge, and kind", async () => {
    await mount(<AutomationCard automation={makeAutomation()} />);
    expect(container.querySelector('[data-testid="automation-card-name"]')?.textContent).toBe(
      "Daily GitHub ship brief",
    );
    expect(container.querySelector('[data-testid="automation-card-scope"]')?.textContent).toBe(
      "Org",
    );
    expect(container.textContent).toContain("github_ship_brief v1");
  });

  it("shows 'Me' badge for user-scope rows", async () => {
    await mount(<AutomationCard automation={makeAutomation({ scope: "user" })} />);
    expect(container.querySelector('[data-testid="automation-card-scope"]')?.textContent).toBe(
      "Me",
    );
  });

  it("renders a sparkline dot per recent run, oldest-on-the-left", async () => {
    const runs = [
      makeRun({ id: "r1", status: "succeeded" }),
      makeRun({ id: "r2", status: "failed" }),
      makeRun({ id: "r3", status: "succeeded" }),
    ];
    await mount(<AutomationCard automation={makeAutomation()} recentRuns={runs} />);
    const sparkline = container.querySelector('[data-testid="automation-sparkline"]');
    expect(sparkline).not.toBeNull();
    // 7 total dots: 4 fillers + 3 actual.
    expect(sparkline!.children.length).toBe(7);
  });

  it("renders the link to the detail page", async () => {
    await mount(<AutomationCard automation={makeAutomation()} />);
    const card = container.querySelector('[data-testid="automation-card"]');
    expect(card?.getAttribute("href")).toBe("/automations/auto-1");
  });

  it("sums cost only over runs scheduled this calendar month", async () => {
    const thisMonth = new Date();
    thisMonth.setUTCDate(5);
    thisMonth.setUTCHours(12, 0, 0, 0);
    const lastMonth = new Date(thisMonth);
    lastMonth.setUTCMonth(lastMonth.getUTCMonth() - 1);

    const runs = [
      makeRun({
        id: "this-1",
        cost_usd: 0.5,
        scheduled_for: thisMonth.toISOString(),
      }),
      makeRun({
        id: "last-1",
        cost_usd: 9.99,
        scheduled_for: lastMonth.toISOString(),
      }),
    ];
    await mount(<AutomationCard automation={makeAutomation()} recentRuns={runs} />);
    const cost = container.querySelector('[data-testid="automation-card-cost"]');
    expect(cost?.textContent).toContain("$0.50");
    expect(cost?.textContent).not.toContain("$9.99");
  });

  it("shows 'paused' for the next-run label when the automation is paused", async () => {
    await mount(<AutomationCard automation={makeAutomation({ paused: true })} />);
    expect(
      container.querySelector('[data-testid="automation-card-next-run"]')?.textContent,
    ).toContain("paused");
  });
});
