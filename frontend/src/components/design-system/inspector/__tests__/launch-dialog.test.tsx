/**
 * Component test for <LaunchDialog>.
 *
 * Locks in the regression fix from PR #115: when the parent flips
 * ``open`` from ``false`` to ``true`` (the regenerate flow), the form
 * must reset to the parent-supplied defaults — even though Radix never
 * fires its own ``onOpenChange`` for parent-driven opens.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { LaunchShotgunInput } from "@/lib/design-system/shotgun";
import type { PrototypeRun } from "@/lib/design-system/types";

// ---------- Module-level mock state ----------

const launchImpl: (
  kind: string,
  slug: string,
  body: LaunchShotgunInput,
) => Promise<PrototypeRun> = async (kind, _slug, body) => ({
  id: "run-x",
  target_kind: kind,
  target_id: "tgt",
  model: "gpt-image-1",
  count: body.count ?? 5,
  focus_prompt: body.focus_prompt ?? null,
  prompt_context: null,
  status: "pending",
  parent_run_id: body.parent_run_id ?? null,
  error: null,
  created_by: "test@abhirupghosh.com",
  created_at: new Date().toISOString(),
  started_at: null,
  completed_at: null,
});

vi.mock("@/lib/design-system/shotgun", async () => {
  const actual = await vi.importActual<
    typeof import("@/lib/design-system/shotgun")
  >("@/lib/design-system/shotgun");
  return {
    ...actual,
    launchShotgun: (kind: string, slug: string, body: LaunchShotgunInput = {}) =>
      launchImpl(kind, slug, body),
  };
});

vi.mock("swr", async () => {
  const actual = await vi.importActual<typeof import("swr")>("swr");
  return {
    ...actual,
    useSWRConfig: () => ({ mutate: vi.fn().mockResolvedValue(undefined) }),
  };
});

import { LaunchDialog } from "../shotgun/launch-dialog";

// ---------- Harness ----------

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
  vi.restoreAllMocks();
});

describe("<LaunchDialog>", () => {
  it("resets the form when the parent re-opens the dialog", async () => {
    const onOpenChange = vi.fn();
    const onLaunched = vi.fn();

    // First open with the default count of 5.
    await mount(
      <LaunchDialog
        open={true}
        onOpenChange={onOpenChange}
        onLaunched={onLaunched}
        kind="component"
        slug="button"
        initialCount={5}
      />,
    );

    const findCount = () =>
      document.querySelector(
        "[data-testid='shotgun-launch-count']",
      ) as HTMLInputElement;

    expect(findCount().value).toBe("5");

    // User edits the count to 7.
    await act(async () => {
      const numSetter = Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        "value",
      )?.set;
      numSetter?.call(findCount(), "7");
      findCount().dispatchEvent(new Event("input", { bubbles: true }));
    });
    expect(findCount().value).toBe("7");

    // Parent closes the dialog (open -> false) without firing Radix's own
    // onOpenChange callback — this is how shotgun-tab.tsx drives it.
    await act(async () => {
      root.render(
        <LaunchDialog
          open={false}
          onOpenChange={onOpenChange}
          onLaunched={onLaunched}
          kind="component"
          slug="button"
          initialCount={5}
        />,
      );
    });

    // Parent re-opens. The form must show the parent default (5), not 7.
    await act(async () => {
      root.render(
        <LaunchDialog
          open={true}
          onOpenChange={onOpenChange}
          onLaunched={onLaunched}
          kind="component"
          slug="button"
          initialCount={5}
        />,
      );
    });

    expect(findCount().value).toBe("5");
  });

  it("renders an estimated cost preview that scales with variant count (NEURA-533)", async () => {
    const onOpenChange = vi.fn();
    const onLaunched = vi.fn();

    await mount(
      <LaunchDialog
        open={true}
        onOpenChange={onOpenChange}
        onLaunched={onLaunched}
        kind="component"
        slug="button"
        initialCount={2}
      />,
    );

    const findPreview = () =>
      document.querySelector(
        "[data-testid='shotgun-launch-cost-preview']",
      ) as HTMLElement;

    // ≈ $0.04 × 2 = $0.08, label includes "2 variants".
    expect(findPreview().textContent).toContain("$0.08");
    expect(findPreview().textContent).toContain("2 variants");

    // Bump count to 5; preview should rescale.
    const findCount = () =>
      document.querySelector(
        "[data-testid='shotgun-launch-count']",
      ) as HTMLInputElement;

    await act(async () => {
      const numSetter = Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        "value",
      )?.set;
      numSetter?.call(findCount(), "5");
      findCount().dispatchEvent(new Event("input", { bubbles: true }));
    });

    // ≈ $0.04 × 5 = $0.20, label includes "5 variants".
    expect(findPreview().textContent).toContain("$0.20");
    expect(findPreview().textContent).toContain("5 variants");
  });
});
