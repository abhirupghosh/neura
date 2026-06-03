/**
 * Component tests for <TokenChip> (NEURA-545).
 *
 * Verifies:
 *   1. Renders family + name + aria-label.
 *   2. ``onClick`` fires on click and on Enter/Space when focused.
 *   3. ``draggable`` sets the HTML attribute only when a ``tokenId`` is
 *      present (drag without an id would produce a half-formed payload).
 *   4. ``dragstart`` writes a typed JSON payload to ``dataTransfer`` under
 *      the custom MIME ``application/x-design-system-token``.
 *   5. ``parseTokenDragPayload`` round-trips the payload; rejects bad
 *      shapes.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import {
  DESIGN_SYSTEM_DND_TYPE,
  dragHasTokenPayload,
  parseTokenDragPayload,
} from "../token-chip-dnd";
import { TokenChip } from "../token-chip";

// ---------- DOM harness ----------

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

async function unmount(): Promise<void> {
  await act(async () => {
    root.unmount();
  });
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(async () => {
  await unmount();
  container.remove();
  vi.restoreAllMocks();
});

// ---------- Fake DataTransfer ----------

/**
 * happy-dom's DataTransfer implementation is minimal — and on older
 * versions ``types`` is not populated after ``setData``. We supply a
 * tiny duck-typed stub so tests own the shape regardless of the host.
 */
function makeDataTransfer(): DataTransfer {
  const store = new Map<string, string>();
  const types: string[] = [];
  const dt = {
    setData: (type: string, value: string) => {
      store.set(type, value);
      if (!types.includes(type)) types.push(type);
    },
    getData: (type: string) => store.get(type) ?? "",
    clearData: () => {
      store.clear();
      types.length = 0;
    },
    get types() {
      return types;
    },
    effectAllowed: "none",
    dropEffect: "none",
    files: [] as unknown as FileList,
    items: [] as unknown as DataTransferItemList,
  } as unknown as DataTransfer;
  return dt;
}

// ---------- Tests ----------

describe("<TokenChip>", () => {
  it("renders family · name and announces an aria-label", async () => {
    await mount(
      <TokenChip family="color" name="primary-500" />,
    );
    const chip = container.querySelector(
      "[data-testid='token-chip-color-primary-500']",
    ) as HTMLElement;
    expect(chip).not.toBeNull();
    expect(chip.getAttribute("aria-label")).toBe("color · primary-500");
    expect(chip.textContent).toContain("color");
    expect(chip.textContent).toContain("primary-500");
  });

  it("fires onClick on click and on Enter/Space when focused", async () => {
    const handler = vi.fn();
    await mount(
      <TokenChip family="color" name="primary-500" onClick={handler} />,
    );
    const chip = container.querySelector(
      "[data-testid='token-chip-color-primary-500']",
    ) as HTMLElement;

    await act(async () => {
      chip.click();
    });
    expect(handler).toHaveBeenCalledTimes(1);

    await act(async () => {
      chip.dispatchEvent(
        new KeyboardEvent("keydown", {
          key: "Enter",
          bubbles: true,
          cancelable: true,
        }),
      );
    });
    expect(handler).toHaveBeenCalledTimes(2);

    await act(async () => {
      chip.dispatchEvent(
        new KeyboardEvent("keydown", {
          key: " ",
          bubbles: true,
          cancelable: true,
        }),
      );
    });
    expect(handler).toHaveBeenCalledTimes(3);
  });

  it("draggable=true only sets the attribute when tokenId is provided", async () => {
    await mount(
      <TokenChip
        family="spacing"
        name="md"
        tokenId="tok-1"
        draggable
        data-testid="chip-with-id"
      />,
    );
    let chip = container.querySelector(
      "[data-testid='chip-with-id']",
    ) as HTMLElement;
    expect(chip.getAttribute("draggable")).toBe("true");

    await unmount();
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);

    await mount(
      <TokenChip
        family="spacing"
        name="md"
        draggable
        data-testid="chip-no-id"
      />,
    );
    chip = container.querySelector(
      "[data-testid='chip-no-id']",
    ) as HTMLElement;
    // No tokenId → not actually draggable.
    expect(chip.getAttribute("draggable")).toBe("false");
  });

  it("dragstart writes the typed payload to dataTransfer", async () => {
    await mount(
      <TokenChip
        family="color"
        name="primary-500"
        tokenId="tok-abc"
        draggable
      />,
    );
    const chip = container.querySelector(
      "[data-testid='token-chip-color-primary-500']",
    ) as HTMLElement;

    const dt = makeDataTransfer();
    const event = new Event("dragstart", { bubbles: true, cancelable: true });
    Object.defineProperty(event, "dataTransfer", { value: dt });

    await act(async () => {
      chip.dispatchEvent(event);
    });

    const payload = dt.getData(DESIGN_SYSTEM_DND_TYPE);
    expect(payload).not.toBe("");
    expect(JSON.parse(payload)).toEqual({
      tokenId: "tok-abc",
      family: "color",
      name: "primary-500",
    });
    expect(dragHasTokenPayload(dt)).toBe(true);
    expect(parseTokenDragPayload(dt)).toEqual({
      tokenId: "tok-abc",
      family: "color",
      name: "primary-500",
    });
  });

  it("parseTokenDragPayload returns null for malformed payloads", () => {
    const dt = makeDataTransfer();
    dt.setData(DESIGN_SYSTEM_DND_TYPE, "not json");
    expect(parseTokenDragPayload(dt)).toBeNull();

    dt.clearData();
    dt.setData(DESIGN_SYSTEM_DND_TYPE, JSON.stringify({ tokenId: 42 }));
    expect(parseTokenDragPayload(dt)).toBeNull();

    expect(parseTokenDragPayload(null)).toBeNull();
  });

  it("draggable chip without tokenId cancels dragstart", async () => {
    await mount(
      <TokenChip family="color" name="primary-500" draggable />,
    );
    const chip = container.querySelector(
      "[data-testid='token-chip-color-primary-500']",
    ) as HTMLElement;

    const dt = makeDataTransfer();
    const event = new Event("dragstart", { bubbles: true, cancelable: true });
    Object.defineProperty(event, "dataTransfer", { value: dt });

    await act(async () => {
      chip.dispatchEvent(event);
    });
    expect(dt.getData(DESIGN_SYSTEM_DND_TYPE)).toBe("");
    expect(event.defaultPrevented).toBe(true);
  });
});
