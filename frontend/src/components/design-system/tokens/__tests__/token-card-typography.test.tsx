/**
 * Component test for <TokenCardTypography>.
 *
 * Asserts that editing family/size/weight/line-height drives the live
 * preview's inline style and produces a PATCH body that carries both
 * the live (`size_px`, `line_height`) and spec (`size`, `lineHeight`)
 * field shapes so consumers reading either contract keep working.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { Token } from "@/lib/design-system/types";

const patchCalls: Array<{ id: string; patch: Record<string, unknown> }> = [];

vi.mock("@/lib/design-system/tokens", async () => {
  const actual = await vi.importActual<typeof import("@/lib/design-system/tokens")>(
    "@/lib/design-system/tokens",
  );
  return {
    ...actual,
    patchToken: async (id: string, patch: Record<string, unknown>) => {
      patchCalls.push({ id, patch });
      return {} as Token;
    },
    deprecateToken: async () => undefined,
  };
});

import { TooltipProvider } from "@/components/ui/tooltip";

import { TokenCardTypography } from "../cards/token-card-typography";

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

function fireInput(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype,
    "value",
  )?.set;
  setter?.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  patchCalls.length = 0;
});

afterEach(async () => {
  await act(async () => {
    root.unmount();
  });
  container.remove();
  vi.restoreAllMocks();
});

function buildToken(): Token {
  return {
    id: "tok-typo",
    family: "typography",
    name: "heading-1",
    value: {
      family: "Inter",
      weight: 600,
      size_px: 24,
      line_height: 1.5,
      letter_spacing: "0.01em",
    },
    description: null,
    usage_notes: null,
    alias_of: null,
    canonical_prototype_id: null,
    status: "approved",
    version: 1,
    created_at: null,
    updated_at: null,
  };
}

describe("<TokenCardTypography>", () => {
  it("updates the preview inline style when fields change", async () => {
    const token = buildToken();
    await mount(
      <TooltipProvider>
        <TokenCardTypography token={token} onMutate={vi.fn()} />
      </TooltipProvider>,
    );

    const preview = container.querySelector(
      "[data-testid='token-card-heading-1-preview']",
    ) as HTMLDivElement;
    expect(preview).not.toBeNull();
    expect(preview.style.fontWeight).toBe("600");
    expect(preview.style.fontSize).toBe("24px");

    const sizeInput = container.querySelector(
      "[data-testid='token-card-heading-1-size']",
    ) as HTMLInputElement;
    await act(async () => {
      fireInput(sizeInput, "32");
    });
    expect(preview.style.fontSize).toBe("28px"); // clamped to 28 in the preview
  });

  it("PATCHes both live and spec field shapes on blur", async () => {
    const token = buildToken();
    await mount(
      <TooltipProvider>
        <TokenCardTypography token={token} onMutate={vi.fn()} />
      </TooltipProvider>,
    );

    const weightInput = container.querySelector(
      "[data-testid='token-card-heading-1-weight']",
    ) as HTMLInputElement;

    await act(async () => {
      fireInput(weightInput, "700");
    });
    await act(async () => {
      weightInput.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
    });

    expect(patchCalls).toHaveLength(1);
    const value = patchCalls[0].patch.value as Record<string, unknown>;
    expect(value.weight).toBe(700);
    // Both the live shape (size_px, line_height) and the spec shape (size,
    // lineHeight) should be present so consumers of either keep working.
    expect(value.size_px).toBe(24);
    expect(value.size).toBe(24);
    expect(value.line_height).toBe(1.5);
    expect(value.lineHeight).toBe(1.5);
    // Untouched fields preserved on the way through.
    expect(value.letter_spacing).toBe("0.01em");
  });

  it("does not PATCH when fields are unchanged", async () => {
    const token = buildToken();
    await mount(
      <TooltipProvider>
        <TokenCardTypography token={token} onMutate={vi.fn()} />
      </TooltipProvider>,
    );
    const familyInput = container.querySelector(
      "[data-testid='token-card-heading-1-family']",
    ) as HTMLInputElement;
    await act(async () => {
      familyInput.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
    });
    expect(patchCalls).toHaveLength(0);
  });
});
