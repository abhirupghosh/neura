import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ViewTabMenu } from "./ViewTabMenu";
import type { DatabaseSavedView } from "@/lib/api/database-views";

const VIEW = {
  id: "v1",
  name: "My View",
  scope: "project",
  resource_families: ["code_session"],
} as unknown as DatabaseSavedView;

function press(el: Element) {
  for (const type of ["pointerdown", "mousedown", "pointerup", "mouseup", "click"]) {
    el.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, button: 0 }));
  }
}

/**
 * Guards the `closeOnClick={false}` on the Rename and Delete items.
 *
 * Base UI restores focus to the menu trigger when the menu closes. If these
 * items are allowed to close the menu, that focus-restore beats the dialog's
 * `autoFocus` and parks focus on the trigger *behind* the open modal — so the
 * dialog opens with the wrong element focused and keyboard users are stranded.
 * `closeOnClick={false}` is the Base UI equivalent of Radix's old
 * `onSelect` + `event.preventDefault()`.
 */
describe("ViewTabMenu dialog focus", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
  });

  async function openMenuItem(testId: string) {
    const trigger = document.body.querySelector(
      '[data-testid="database-view-menu-trigger"]'
    )!;
    await act(async () => press(trigger));

    const item = document.body.querySelector(`[data-testid="${testId}"]`)!;
    expect(item, `menu item ${testId} should render`).not.toBeNull();
    await act(async () => press(item));

    // Let the dialog mount and focus effects settle.
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
  }

  it("focuses the rename input rather than the menu trigger behind the modal", async () => {
    await act(async () => {
      root.render(
        <ViewTabMenu view={VIEW} canEdit hasOverride={false} onRename={vi.fn()} />
      );
    });

    await openMenuItem("database-view-rename");

    const input = document.body.querySelector(
      '[data-testid="database-view-rename-input"]'
    ) as HTMLInputElement | null;

    expect(input).not.toBeNull();
    expect(document.activeElement).toBe(input);
    // The draft buffer is seeded when the dialog opens, not copied from props.
    expect(input!.value).toBe("My View");
  });

  it("opens the delete confirmation without stranding focus on the trigger", async () => {
    await act(async () => {
      root.render(
        <ViewTabMenu view={VIEW} canEdit hasOverride={false} onDelete={vi.fn()} />
      );
    });

    await openMenuItem("database-view-delete");

    const confirm = document.body.querySelector(
      '[data-testid="database-view-delete-confirm"]'
    );
    expect(confirm, "delete confirmation should be open").not.toBeNull();

    const active = document.activeElement as HTMLElement | null;
    expect(
      active?.dataset?.testid,
      "focus must not be restored to the menu trigger behind the modal"
    ).not.toBe("database-view-menu-trigger");
  });
});
