/**
 * Unit coverage for the brief block registry (project 014, Phase 2).
 *
 * What this guards:
 *
 *   - An unknown ``(kind, version, type)`` triple renders the fallback
 *     instead of throwing — the deploy-skew safety net.
 *   - A registered triple renders the correct component.
 *   - The ``system.cost_cap_or_fallback`` system block surfaces its
 *     ``raw_blocks`` via a ``<details>`` so a curious user can audit
 *     what the agent emitted on strike-2.
 *
 * We mount each scenario into happy-dom and assert on the rendered
 * DOM rather than snapshotting — the testid contracts are part of the
 * component contract.
 */

import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { Brief, registerBlock } from "../registry";
import type {
  BriefBlockBase,
  ShipSummaryBlock,
  StructuredBriefEnvelope,
  SystemCostCapOrFallbackBlock,
} from "@/types/automations";

// Importing the canary kinds barrel triggers ``registerBlock`` for
// the three GitHubShipBrief blocks so the "known triple" test has a
// real renderer to find.
import "../kinds";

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

function makeEnvelope(blocks: BriefBlockBase[]): StructuredBriefEnvelope {
  return {
    _kind: "structured_brief",
    brief: { blocks },
    kind: "github_ship_brief",
    kind_version: 1,
  };
}

describe("Brief registry", () => {
  it("renders the fallback for an unknown (kind, version, type) triple", async () => {
    const block: BriefBlockBase = {
      type: "github_ship_brief.future_block_type_we_havent_shipped",
      payload: { foo: 1 },
    };
    await mount(<Brief envelope={makeEnvelope([block])} />);
    const fallback = container.querySelector(
      '[data-testid="brief-fallback-block"]'
    );
    expect(fallback).not.toBeNull();
    // The fallback exposes the raw payload via a <details> element so
    // the user can still inspect it.
    expect(fallback!.querySelector("details")).not.toBeNull();
    expect(fallback!.textContent).toContain("Unrecognized block");
  });

  it("renders the correct component for a registered triple", async () => {
    const block: ShipSummaryBlock = {
      type: "github_ship_brief.ship_summary",
      headline: "5 PRs merged across 2 repos",
      window_hours: 24,
      pr_count: 5,
      repo_count: 2,
      contributor_count: 3,
    };
    await mount(<Brief envelope={makeEnvelope([block])} />);
    const summary = container.querySelector('[data-testid="ship-summary"]');
    expect(summary).not.toBeNull();
    expect(summary!.textContent).toContain("5 PRs merged across 2 repos");
    // Fallback should not have been rendered.
    expect(
      container.querySelector('[data-testid="brief-fallback-block"]')
    ).toBeNull();
  });

  it("surfaces system.cost_cap_or_fallback raw_blocks in a collapsible details", async () => {
    const block: SystemCostCapOrFallbackBlock = {
      type: "system.cost_cap_or_fallback",
      reason: "Brief validation failed twice; coerced to markdown.",
      raw_blocks: [{ type: "agent_attempted_unknown", payload: { x: 1 } }],
    };
    await mount(<Brief envelope={makeEnvelope([block])} />);
    const fallback = container.querySelector(
      '[data-testid="brief-fallback-block"]'
    );
    expect(fallback).not.toBeNull();
    expect(fallback!.textContent).toContain("Brief was truncated");
    expect(fallback!.textContent).toContain(
      "Brief validation failed twice; coerced to markdown."
    );
    const details = fallback!.querySelector("details");
    expect(details).not.toBeNull();
    // The summary copy nudges the user that raw_blocks is the agent's
    // last attempt, not generic JSON.
    expect(details!.querySelector("summary")!.textContent).toContain(
      "agent"
    );
    expect(details!.querySelector("pre")!.textContent).toContain(
      "agent_attempted_unknown"
    );
  });

  it("falls back per-block when kind/version cannot be resolved", async () => {
    const envelope: StructuredBriefEnvelope = {
      _kind: "structured_brief",
      brief: {
        blocks: [
          {
            type: "github_ship_brief.ship_summary",
            headline: "headline",
            window_hours: 24,
            pr_count: 5,
            repo_count: 2,
            contributor_count: 3,
          } as ShipSummaryBlock,
        ],
      },
      // Intentionally omit kind/version on the envelope. ``<Brief>``
      // is called without explicit ``kind``/``kindVersion`` props, so
      // the dispatch cannot resolve and the fallback should fire even
      // though the registry would have a renderer if we'd told it
      // which kind to use.
    };

    await mount(<Brief envelope={envelope} />);
    expect(container.querySelector('[data-testid="ship-summary"]')).toBeNull();
    expect(
      container.querySelector('[data-testid="brief-fallback-block"]')
    ).not.toBeNull();
  });

  it("registerBlock dispatches a custom triple over the fallback", async () => {
    // Register a one-off triple and verify ``<Brief>`` picks it up
    // instead of the fallback. Picks a kind name that no shipped
    // module uses so the registration is safe across test order.
    registerBlock<BriefBlockBase>(
      "test_only_kind",
      42,
      "test_only.custom",
      ({ block }) => (
        <div data-testid="custom-block">{String(block.type)}</div>
      )
    );

    const envelope: StructuredBriefEnvelope = {
      _kind: "structured_brief",
      brief: { blocks: [{ type: "test_only.custom" }] },
      kind: "test_only_kind",
      kind_version: 42,
    };
    await mount(<Brief envelope={envelope} />);
    expect(
      container.querySelector('[data-testid="custom-block"]')
    ).not.toBeNull();
    expect(
      container.querySelector('[data-testid="brief-fallback-block"]')
    ).toBeNull();
  });

  it("staggers block entrances by ~90ms per block (rule 5)", async () => {
    const blocks: ShipSummaryBlock[] = [0, 1, 2].map((i) => ({
      type: "github_ship_brief.ship_summary",
      headline: `block ${i}`,
      window_hours: 24,
      pr_count: i,
      repo_count: 1,
      contributor_count: 1,
    }));
    await mount(<Brief envelope={makeEnvelope(blocks)} />);
    const wrappers = Array.from(
      container.querySelectorAll<HTMLElement>(
        '[data-testid="brief"] > [data-block-type]'
      )
    );
    expect(wrappers).toHaveLength(3);
    // Each wrapper rides the finite feel-fade-in-up keyframe with a
    // cascading delay so the brief assembles chunk-by-chunk.
    expect(wrappers.map((w) => w.className)).toEqual([
      "feel-fade-in-up",
      "feel-fade-in-up",
      "feel-fade-in-up",
    ]);
    expect(wrappers.map((w) => w.style.animationDelay)).toEqual([
      "0ms",
      "90ms",
      "180ms",
    ]);
  });
});
