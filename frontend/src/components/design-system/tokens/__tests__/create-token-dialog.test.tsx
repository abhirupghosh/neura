/**
 * Component test for <CreateTokenDialog>.
 *
 * Walks the happy path: fills in name + edits the seeded JSON value,
 * submits, and confirms `createToken` is called with the family from
 * props plus the parsed JSON body. Also covers the parse-error path
 * (invalid JSON keeps the dialog open and surfaces an alert).
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { Token, TokenFamily } from "@/lib/design-system/types";

// ---------- Mocks ----------

const createCalls: Array<{
  family: TokenFamily;
  name: string;
  value: Record<string, unknown>;
  description?: string | null;
}> = [];

const createImpl: (input: {
  family: TokenFamily;
  name: string;
  value: Record<string, unknown>;
  description?: string | null;
}) => Promise<Token> = async (input) => ({
  id: "new-id",
  family: input.family,
  name: input.name,
  value: input.value,
  description: input.description ?? null,
  usage_notes: null,
  alias_of: null,
  canonical_prototype_id: null,
  status: "draft",
  version: 1,
  created_at: null,
  updated_at: null,
});

vi.mock("@/lib/design-system/tokens", async () => {
  const actual = await vi.importActual<typeof import("@/lib/design-system/tokens")>(
    "@/lib/design-system/tokens",
  );
  return {
    ...actual,
    createToken: async (input: Parameters<typeof createImpl>[0]) => {
      createCalls.push({
        family: input.family,
        name: input.name,
        value: input.value,
        description: input.description ?? null,
      });
      return createImpl(input);
    },
  };
});

import { CreateTokenDialog } from "../create-token-dialog";

// ---------- Harness ----------

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

function fireInput(input: HTMLInputElement | HTMLTextAreaElement, value: string) {
  const proto =
    input instanceof HTMLTextAreaElement
      ? HTMLTextAreaElement.prototype
      : HTMLInputElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
  setter?.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  createCalls.length = 0;
});

afterEach(async () => {
  await act(async () => {
    root.unmount();
  });
  container.remove();
  vi.restoreAllMocks();
});

describe("<CreateTokenDialog>", () => {
  it("submits the family from props together with the entered name + parsed value", async () => {
    const onOpenChange = vi.fn();
    const onCreated = vi.fn();

    await mount(
      <CreateTokenDialog
        open={true}
        onOpenChange={onOpenChange}
        family="spacing"
        onCreated={onCreated}
      />,
    );

    const nameInput = document.querySelector(
      "[data-testid='create-token-name']",
    ) as HTMLInputElement;
    expect(nameInput).not.toBeNull();

    await act(async () => {
      fireInput(nameInput, "space-8");
    });

    const valueArea = document.querySelector(
      "[data-testid='create-token-value']",
    ) as HTMLTextAreaElement;
    expect(valueArea).not.toBeNull();
    await act(async () => {
      fireInput(valueArea, '{"px": 32, "rem": 2}');
    });

    const submit = document.querySelector(
      "[data-testid='create-token-submit']",
    ) as HTMLButtonElement;
    await act(async () => {
      submit.click();
    });

    expect(createCalls).toHaveLength(1);
    expect(createCalls[0].family).toBe("spacing");
    expect(createCalls[0].name).toBe("space-8");
    expect(createCalls[0].value).toEqual({ px: 32, rem: 2 });
    expect(onCreated).toHaveBeenCalledTimes(1);
    // Dialog should be closed by the parent — verify we asked it to.
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it("surfaces a JSON parse error without calling createToken", async () => {
    await mount(
      <CreateTokenDialog
        open={true}
        onOpenChange={vi.fn()}
        family="color"
        onCreated={vi.fn()}
      />,
    );

    const nameInput = document.querySelector(
      "[data-testid='create-token-name']",
    ) as HTMLInputElement;
    await act(async () => {
      fireInput(nameInput, "primary-700");
    });

    const valueArea = document.querySelector(
      "[data-testid='create-token-value']",
    ) as HTMLTextAreaElement;
    await act(async () => {
      fireInput(valueArea, "not-valid-json");
    });

    const submit = document.querySelector(
      "[data-testid='create-token-submit']",
    ) as HTMLButtonElement;
    await act(async () => {
      submit.click();
    });

    expect(createCalls).toHaveLength(0);
    const alert = document.querySelector("[role='alert']");
    expect(alert).not.toBeNull();
    expect(alert?.textContent ?? "").toMatch(/json/i);
  });
});
