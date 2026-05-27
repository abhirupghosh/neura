/**
 * Structural coverage for the three GitHubShipBrief block components.
 *
 * Each test mounts the component with a representative payload and
 * asserts on the contract (testid + key text). We don't snapshot — the
 * visual chrome is iterated on, but the data contract (headline,
 * stats, author rows, +/- counters, the notable toggle) is fixed.
 */

import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { ShipSummary } from "../ShipSummary";
import { PRCard } from "../PRCard";
import { AuthorTally } from "../AuthorTally";
import type {
  AuthorTallyBlock,
  PRCardBlock,
  ShipSummaryBlock,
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

describe("ShipSummary", () => {
  it("renders headline and stat row", async () => {
    const block: ShipSummaryBlock = {
      type: "github_ship_brief.ship_summary",
      headline: "12 PRs merged across 3 repos",
      window_hours: 24,
      pr_count: 12,
      repo_count: 3,
      contributor_count: 5,
    };
    await mount(<ShipSummary block={block} />);
    const card = container.querySelector('[data-testid="ship-summary"]');
    expect(card).not.toBeNull();
    expect(card!.textContent).toContain("12 PRs merged across 3 repos");
    expect(card!.textContent).toContain("Window: last 24h");
    // All three stats are present.
    expect(card!.textContent).toContain("12");
    expect(card!.textContent).toContain("3");
    expect(card!.textContent).toContain("5");
  });
});

describe("PRCard", () => {
  function makePR(overrides: Partial<PRCardBlock> = {}): PRCardBlock {
    return {
      type: "github_ship_brief.pr_card",
      repo: "abhirupghosh/neura",
      pr_number: 205,
      title: "feat(automations): primitive + GitHub ship-brief canary",
      author: "abhirup",
      merged_at: new Date(Date.now() - 1000 * 60 * 60 * 2).toISOString(),
      additions: 1234,
      deletions: 56,
      summary_one_line: "Lands the Automations primitive with a daily ship brief.",
      notable: false,
      ...overrides,
    };
  }

  it("renders title, summary, author, and +/- counts", async () => {
    await mount(<PRCard block={makePR()} />);
    const card = container.querySelector('[data-testid="pr-card"]');
    expect(card).not.toBeNull();
    expect(card!.textContent).toContain(
      "feat(automations): primitive + GitHub ship-brief canary"
    );
    expect(card!.textContent).toContain("@abhirup");
    expect(card!.textContent).toContain("Lands the Automations primitive");
    expect(card!.textContent).toContain("+1,234");
    expect(card!.textContent).toContain("-56");
    expect(card!.getAttribute("data-notable")).toBe("false");
    // The Notable badge should be absent for un-flagged PRs.
    expect(
      container.querySelector('[data-testid="pr-card-notable-badge"]')
    ).toBeNull();
  });

  it("applies the notable affordance when notable=true", async () => {
    await mount(<PRCard block={makePR({ notable: true })} />);
    const card = container.querySelector('[data-testid="pr-card"]');
    expect(card).not.toBeNull();
    expect(card!.getAttribute("data-notable")).toBe("true");
    expect(card!.className).toContain("ring-primary");
    expect(
      container.querySelector('[data-testid="pr-card-notable-badge"]')
    ).not.toBeNull();
  });
});

describe("AuthorTally", () => {
  it("renders a row per contributor with PR count and +/-", async () => {
    const block: AuthorTallyBlock = {
      type: "github_ship_brief.author_tally",
      rows: [
        { author: "abhirup", pr_count: 5, additions: 1200, deletions: 80 },
        { author: "claude", pr_count: 3, additions: 400, deletions: 20 },
      ],
    };
    await mount(<AuthorTally block={block} />);
    const tally = container.querySelector('[data-testid="author-tally"]');
    expect(tally).not.toBeNull();
    const rows = container.querySelectorAll('[data-testid="author-tally-row"]');
    expect(rows.length).toBe(2);
    expect(rows[0].textContent).toContain("@abhirup");
    expect(rows[0].textContent).toContain("5");
    expect(rows[1].textContent).toContain("@claude");
  });

  it("renders nothing when there are zero rows", async () => {
    const block: AuthorTallyBlock = {
      type: "github_ship_brief.author_tally",
      rows: [],
    };
    await mount(<AuthorTally block={block} />);
    expect(
      container.querySelector('[data-testid="author-tally"]')
    ).toBeNull();
  });
});
