/**
 * Component test for <CreateComponentWizard>.
 *
 * Drives the wizard from step 0 to step 4 via the Next/Back buttons
 * and verifies validation gates the navigation. The heavy modules
 * (CodeMirror, fetcher) are mocked at the import boundary.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { ComponentCreateInput } from "@/lib/design-system/create-component";
import type { DSComponent } from "@/lib/design-system/types";

// Slug-availability probe always says "free" so the gating doesn't
// block navigation.
vi.mock("@/lib/design-system/create-component", async () => {
  const actual = await vi.importActual<
    typeof import("@/lib/design-system/create-component")
  >("@/lib/design-system/create-component");
  return {
    ...actual,
    checkSlugAvailable: async () => true,
    createComponent: async (input: ComponentCreateInput): Promise<DSComponent> => ({
      id: "new-id",
      slug: input.slug,
      name: input.name,
      when_used: input.when_used,
      how_behaves: input.how_behaves,
      interactions: input.interactions,
      information: input.information,
      status: "draft",
      version: 1,
      created_by: "test@abhirupghosh.com",
      created_at: new Date().toISOString(),
      updated_at: null,
      canonical_prototype_id: null,
      category: input.category ?? null,
      tags: [],
      component_path: null,
      props_schema: input.props_schema ?? null,
      default_props: input.default_props ?? null,
      storybook_ref: null,
      description: null,
    }),
  };
});

// CodeMirror — swap for a plain textarea (same trick used in code-tab tests).
vi.mock(
  "@/components/design-system/inspector/code-editor/code-mirror-editor",
  () => ({
    CodeMirrorEditor: (props: {
      value: string;
      onChange?: (next: string) => void;
      "data-testid"?: string;
    }) => (
      <textarea
        data-testid={props["data-testid"] ?? "code-mirror-editor"}
        value={props.value}
        onChange={(e) => props.onChange?.(e.target.value)}
      />
    ),
  }),
);

// SWR mutate is a no-op in tests.
vi.mock("swr", async () => {
  const actual = await vi.importActual<typeof import("swr")>("swr");
  return {
    ...actual,
    useSWRConfig: () => ({ mutate: vi.fn().mockResolvedValue(undefined) }),
  };
});

// next/navigation router is unused once onCreated overrides the
// default behavior, but we still need it imported.
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
}));

import { CreateComponentWizard } from "../create-component-wizard";

let container: HTMLDivElement;
let root: Root;

async function mount(open = true, onCreated?: (c: DSComponent) => void): Promise<void> {
  await act(async () => {
    root.render(
      <CreateComponentWizard
        open={open}
        onOpenChange={() => {}}
        onCreated={onCreated}
      />,
    );
  });
}

function $<T extends Element = HTMLElement>(sel: string): T | null {
  return document.querySelector(sel) as T | null;
}

function typeInto(el: HTMLInputElement | HTMLTextAreaElement, value: string) {
  const proto =
    el.tagName === "TEXTAREA"
      ? HTMLTextAreaElement.prototype
      : HTMLInputElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
  setter?.call(el, value);
  el.dispatchEvent(new Event("input", { bubbles: true }));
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

// Drain the debounced slug-availability probe so isStepValid clears.
async function waitForSlugProbe(): Promise<void> {
  // Walk the 400ms debounce + a few microtask flushes. happy-dom uses
  // real timers, so a single 500ms wait covers it.
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 500));
  });
  await act(async () => {
    await Promise.resolve();
  });
}

describe("<CreateComponentWizard>", () => {
  it("starts on step 0 and gates Next on identity validity", async () => {
    await mount();

    expect($("[data-testid='step-identity']")).not.toBeNull();

    const next = $<HTMLButtonElement>("[data-testid='create-component-next']");
    expect(next!.disabled).toBe(true);

    // Fill name → slug derives → wait for the availability probe to
    // settle → next un-gates.
    const nameInput = $<HTMLInputElement>("[data-testid='step-identity-name']")!;
    await act(async () => typeInto(nameInput, "My Button"));
    await waitForSlugProbe();

    expect(
      $<HTMLButtonElement>("[data-testid='create-component-next']")!.disabled,
    ).toBe(false);
  });

  it("traverses steps forward and back through the footer buttons", async () => {
    await mount();

    // Fill identity.
    const nameInput = $<HTMLInputElement>("[data-testid='step-identity-name']")!;
    await act(async () => typeInto(nameInput, "My Button"));
    await waitForSlugProbe();

    // Next → step 1 (prose).
    await act(async () => {
      $<HTMLButtonElement>("[data-testid='create-component-next']")!.click();
    });
    expect($("[data-testid='step-prose']")).not.toBeNull();
    // Step 1 starts invalid (empty prose).
    expect(
      $<HTMLButtonElement>("[data-testid='create-component-next']")!.disabled,
    ).toBe(true);

    // Fill all four prose fields.
    for (const field of [
      "when_used",
      "how_behaves",
      "interactions",
      "information",
    ]) {
      const ta = $<HTMLTextAreaElement>(
        `[data-testid='step-prose-${field}-input']`,
      )!;
      await act(async () => typeInto(ta, "x"));
    }
    await act(async () => {
      await Promise.resolve();
    });

    // Next → step 2 (props).
    await act(async () => {
      $<HTMLButtonElement>("[data-testid='create-component-next']")!.click();
    });
    expect($("[data-testid='step-props-schema']")).not.toBeNull();

    // Back → step 1.
    await act(async () => {
      $<HTMLButtonElement>("[data-testid='create-component-back']")!.click();
    });
    expect($("[data-testid='step-prose']")).not.toBeNull();
  });

  it("renders all five progress dots with the right active state", async () => {
    await mount();
    for (let i = 0; i < 5; i++) {
      expect(
        $(`[data-testid='create-component-progress-step-${i}']`),
      ).not.toBeNull();
    }
    expect(
      $("[data-testid='create-component-progress-step-0']")!.getAttribute(
        "data-state",
      ),
    ).toBe("current");
  });

  it("resets state when the parent re-opens the wizard", async () => {
    await mount(true);
    const nameInput = $<HTMLInputElement>("[data-testid='step-identity-name']")!;
    await act(async () => typeInto(nameInput, "Something"));
    await act(async () => {
      await Promise.resolve();
    });

    // Close.
    await act(async () => {
      root.render(
        <CreateComponentWizard open={false} onOpenChange={() => {}} />,
      );
    });
    // Re-open.
    await act(async () => {
      root.render(
        <CreateComponentWizard open={true} onOpenChange={() => {}} />,
      );
    });

    const fresh = $<HTMLInputElement>("[data-testid='step-identity-name']")!;
    expect(fresh.value).toBe("");
  });
});
