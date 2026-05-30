"use client";

/**
 * BriefBlockRegistry — per-kind block renderer dispatch.
 *
 * Per ADR-0019 §3 and project 014 spec §Brief blocks, brief blocks are
 * registered by the triple ``(kind, version, type)``. The runner pins
 * ``kind_version`` per run so old briefs keep rendering when a kind
 * bumps its block schema. When a triple is unknown — the typical
 * "deploy-skew" case where the backend has emitted a new block before
 * the frontend has shipped a renderer for it — the registry falls
 * through to ``FallbackBlock``, which surfaces the raw JSON inside a
 * ``<details>`` so the user still has something forensically useful to
 * look at instead of a blank or broken card.
 *
 * Registration happens as a side effect of importing the kind module
 * tree (see ``./kinds/index.ts``); each per-kind file calls
 * ``registerBlock`` at module top-level. ``<Brief>`` triggers that
 * import on first mount so the registry is hot by the time the
 * renderer runs.
 */

import type { FC } from "react";

import type { BriefBlockBase, StructuredBriefEnvelope } from "@/types/automations";

import { FallbackBlock } from "./FallbackBlock";

export type BlockRenderer<T extends BriefBlockBase = BriefBlockBase> = FC<{
  block: T;
}>;

const REGISTRY: Map<string, BlockRenderer> = new Map();

function makeKey(kind: string, version: number, type: string): string {
  return `${kind}@${version}/${type}`;
}

/**
 * Register a renderer for a specific ``(kind, version, type)`` triple.
 * Idempotent: re-registering the same triple overwrites — handy for
 * hot-reloading during development, harmless in production because
 * registration only fires at module-import time.
 */
export function registerBlock<T extends BriefBlockBase>(
  kind: string,
  version: number,
  type: string,
  renderer: BlockRenderer<T>
): void {
  REGISTRY.set(makeKey(kind, version, type), renderer as BlockRenderer);
}

/**
 * Look up a renderer for the given triple. Returns ``null`` when the
 * triple is unknown; callers decide whether to delegate to the
 * fallback or skip rendering (the ``<Brief>`` component delegates).
 */
export function getBlockRenderer(
  kind: string,
  version: number,
  type: string
): BlockRenderer | null {
  return REGISTRY.get(makeKey(kind, version, type)) ?? null;
}

/**
 * Render a single block. If the triple is unknown the fallback renders
 * the raw payload inside a collapsible ``<details>``.
 */
export function renderBlock(
  kind: string,
  version: number,
  block: BriefBlockBase
): React.ReactElement {
  const Renderer = getBlockRenderer(kind, version, block.type);
  if (Renderer) {
    return <Renderer block={block} />;
  }
  return <FallbackBlock block={block} />;
}

/**
 * Public ``<Brief>`` entry point. Iterates ``brief.blocks`` and
 * dispatches each through ``renderBlock``. Pass ``kind`` /
 * ``kindVersion`` explicitly when the message envelope didn't carry
 * them — the chat renderer typically pulls them from the surrounding
 * ``automation_run`` lookup.
 */
export function Brief({
  envelope,
  kind,
  kindVersion,
}: {
  envelope: StructuredBriefEnvelope;
  kind?: string | null;
  kindVersion?: number | null;
}) {
  const resolvedKind = envelope.kind ?? kind ?? null;
  const resolvedVersion = envelope.kind_version ?? kindVersion ?? null;

  if (!resolvedKind || resolvedVersion == null) {
    // Without a kind+version triple we can't dispatch. Render every
    // block through the fallback so the user still sees the payload.
    return (
      <div className="flex flex-col gap-3">
        {envelope.brief.blocks.map((block, index) => (
          <FallbackBlock key={index} block={block} />
        ))}
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-3" data-testid="brief">
      {envelope.brief.blocks.map((block, index) => (
        // Rule 5: split & stagger — each brief block is a semantic chunk that
        // fades up ~90ms after the previous one (capped at 6) rather than the
        // whole brief popping in as one container. feel-fade-in-up is a finite
        // keyframe with `both` fill, so delayed blocks hold at opacity:0 until
        // their turn instead of flashing.
        <div
          key={index}
          data-block-type={block.type}
          className="feel-fade-in-up"
          style={{ animationDelay: `${Math.min(index, 6) * 90}ms` }}
        >
          {renderBlock(resolvedKind, resolvedVersion, block)}
        </div>
      ))}
    </div>
  );
}

/**
 * Test helper. Clears the registry between unit tests so each test
 * starts from a known empty state. Not exported from the production
 * barrel.
 */
export function __resetRegistryForTests(): void {
  REGISTRY.clear();
}
