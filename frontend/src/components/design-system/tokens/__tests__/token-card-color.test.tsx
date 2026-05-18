/**
 * Component test for <TokenCardColor>.
 *
 * Locks in the contract from the Phase 11 spec:
 *
 *   - Hex input round-trips through state.
 *   - Blur fires `patchToken` with `{value: {...prev, hex: newHex}}`
 *     and preserves `hex_fallback` on payloads that carry it.
 *   - `onMutate` is called after a successful PATCH so the parent's SWR
 *     cache can revalidate.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { Token } from "@/lib/design-system/types";

// ---------- Mocks ----------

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

import { TokenCardColor } from "../cards/token-card-color";

// ---------- Harness ----------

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

function buildToken(overrides: Partial<Token> = {}): Token {
  return {
    id: "tok-color",
    family: "color",
    name: "primary-500",
    value: { hex_fallback: "#7c3aed", l: 0.62, c: 0.21, h: 295, a: 1 },
    description: null,
    usage_notes: null,
    alias_of: null,
    canonical_prototype_id: null,
    status: "approved",
    version: 1,
    created_at: null,
    updated_at: null,
    ...overrides,
  };
}

describe("<TokenCardColor>", () => {
  it("PATCHes hex on blur and preserves hex_fallback when it was the original key", async () => {
    const onMutate = vi.fn();
    const token = buildToken();
    await mount(
      <TooltipProvider>
        <TokenCardColor token={token} onMutate={onMutate} />
      </TooltipProvider>,
    );

    const hexInput = container.querySelector(
      "[data-testid='token-card-primary-500-hex-input']",
    ) as HTMLInputElement;
    expect(hexInput).not.toBeNull();
    expect(hexInput.value).toBe("#7c3aed");

    await act(async () => {
      fireInput(hexInput, "#ff0000");
    });
    expect(hexInput.value).toBe("#ff0000");

    await act(async () => {
      hexInput.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
    });

    expect(patchCalls).toHaveLength(1);
    expect(patchCalls[0].id).toBe("tok-color");
    const patch = patchCalls[0].patch as { value: Record<string, unknown> };
    expect(patch.value.hex).toBe("#ff0000");
    // hex_fallback must be preserved/updated so the OKLCH renderer keeps working.
    expect(patch.value.hex_fallback).toBe("#ff0000");
    // OKLCH fields untouched so we don't accidentally null out the canonical shape.
    expect(patch.value.l).toBe(0.62);
    expect(onMutate).toHaveBeenCalled();
  });

  it("no-ops on blur when the hex value did not change", async () => {
    const onMutate = vi.fn();
    const token = buildToken();
    await mount(
      <TooltipProvider>
        <TokenCardColor token={token} onMutate={onMutate} />
      </TooltipProvider>,
    );
    const hexInput = container.querySelector(
      "[data-testid='token-card-primary-500-hex-input']",
    ) as HTMLInputElement;

    await act(async () => {
      hexInput.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
    });
    expect(patchCalls).toHaveLength(0);
    expect(onMutate).not.toHaveBeenCalled();
  });

  it("ignores invalid hex strings (no PATCH issued)", async () => {
    const onMutate = vi.fn();
    const token = buildToken();
    await mount(
      <TooltipProvider>
        <TokenCardColor token={token} onMutate={onMutate} />
      </TooltipProvider>,
    );
    const hexInput = container.querySelector(
      "[data-testid='token-card-primary-500-hex-input']",
    ) as HTMLInputElement;

    await act(async () => {
      fireInput(hexInput, "not-a-hex");
    });
    await act(async () => {
      hexInput.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
    });
    expect(patchCalls).toHaveLength(0);
  });

  it("reserves at least 9ch of width for the hex input so #RRGGBB never clips (NEURA-533)", async () => {
    const onMutate = vi.fn();
    const token = buildToken();
    await mount(
      <TooltipProvider>
        <TokenCardColor token={token} onMutate={onMutate} />
      </TooltipProvider>,
    );
    const hexInput = container.querySelector(
      "[data-testid='token-card-primary-500-hex-input']",
    ) as HTMLInputElement;
    // The visual-only fix is encoded as a Tailwind ``min-w-[9ch]`` class
    // on both the input and the wrapping column. Asserting against the
    // className keeps the regression check stable across Tailwind 4
    // and JSDOM (which doesn't compute CSS).
    expect(hexInput.className).toMatch(/min-w-\[9ch\]/);
    const wrapper = hexInput.closest("div");
    expect(wrapper?.className).toMatch(/min-w-\[9ch\]/);
  });

  it("falls through to the raw value when the stored value is a CSS function (NEURA-533)", async () => {
    const onMutate = vi.fn();
    const token = buildToken({
      value: { hex_fallback: "var(--accent)" } as unknown as Token["value"],
    });
    await mount(
      <TooltipProvider>
        <TokenCardColor token={token} onMutate={onMutate} />
      </TooltipProvider>,
    );
    const swatch = container.querySelector(
      "[data-testid='token-card-primary-500-swatch']",
    ) as HTMLElement;
    // `var(--accent)` is not a strict hex, but the swatch must still
    // attempt to render it (the browser will silently no-op on truly
    // bad values, which is the correct failure mode). Before this fix
    // the swatch background was hard-coded to `transparent` whenever
    // the strict hex parser returned null.
    expect(swatch.style.background).toContain("var(--accent)");
  });
});
