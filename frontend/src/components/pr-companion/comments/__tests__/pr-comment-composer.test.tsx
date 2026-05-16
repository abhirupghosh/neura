/**
 * Component-level tests for <PRCommentComposer> (Phase 7b).
 *
 * The frontend doesn't ship `@testing-library/react`, so we render via
 * `react-dom/client` into happy-dom and dispatch DOM events directly.
 * That keeps the test footprint to existing deps (`react`, `react-dom`,
 * `happy-dom`, `vitest`) — same constraint we used in Phase 6 for the
 * pure-helper tests.
 *
 * Coverage:
 *   - submit button is disabled with an empty body
 *   - typing enables submit, clicking it invokes onSubmit
 *   - Cmd+Enter / Ctrl+Enter submit from inside the textarea
 *   - the composer shows a "Posting…" label while the submit promise is
 *     in-flight
 *   - onCancel fires on Escape (when provided)
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import { PRCommentComposer } from "../pr-comment-composer";

// --- minimal RTL-style helpers --------------------------------------------

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

async function flush(): Promise<void> {
  // Give microtasks a beat to settle (React state, promise resolution).
  await act(async () => {
    await Promise.resolve();
  });
}

function $(selector: string): HTMLElement {
  const el = container.querySelector(selector);
  if (!el) throw new Error(`No element matched selector: ${selector}`);
  return el as HTMLElement;
}

function getTextarea(): HTMLTextAreaElement {
  return $("[data-testid='pr-comment-composer-textarea']") as HTMLTextAreaElement;
}

function getSubmit(): HTMLButtonElement {
  return $("[data-testid='pr-comment-composer-submit']") as HTMLButtonElement;
}

async function type(value: string): Promise<void> {
  const ta = getTextarea();
  await act(async () => {
    // Use the native input descriptor so React's onChange handler fires
    // identically to a real user keystroke (happy-dom dispatches the
    // 'input' event after we set value via the setter).
    const setter = Object.getOwnPropertyDescriptor(
      window.HTMLTextAreaElement.prototype,
      "value",
    )?.set;
    setter?.call(ta, value);
    ta.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

async function press(
  el: HTMLElement,
  key: string,
  opts: { meta?: boolean; ctrl?: boolean } = {},
): Promise<void> {
  await act(async () => {
    el.dispatchEvent(
      new KeyboardEvent("keydown", {
        key,
        bubbles: true,
        cancelable: true,
        metaKey: opts.meta ?? false,
        ctrlKey: opts.ctrl ?? false,
      }),
    );
  });
}

// --- tests -----------------------------------------------------------------

describe("PRCommentComposer", () => {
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

  it("disables the submit button when the body is empty", async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    await mount(<PRCommentComposer onSubmit={onSubmit} />);
    expect(getSubmit().disabled).toBe(true);
  });

  it("enables submit once the body has non-whitespace content", async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    await mount(<PRCommentComposer onSubmit={onSubmit} />);
    await type("   ");
    // Trimmed empty still counts as empty.
    expect(getSubmit().disabled).toBe(true);
    await type("hi");
    expect(getSubmit().disabled).toBe(false);
  });

  it("invokes onSubmit with the body and clears the textarea on success", async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    await mount(<PRCommentComposer onSubmit={onSubmit} />);
    await type("looks good");
    await act(async () => {
      getSubmit().click();
    });
    await flush();
    expect(onSubmit).toHaveBeenCalledWith("looks good");
    expect(getTextarea().value).toBe("");
  });

  it("submits on Cmd+Enter inside the textarea", async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    await mount(<PRCommentComposer onSubmit={onSubmit} />);
    await type("done");
    await press(getTextarea(), "Enter", { meta: true });
    await flush();
    expect(onSubmit).toHaveBeenCalledWith("done");
  });

  it("submits on Ctrl+Enter inside the textarea", async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    await mount(<PRCommentComposer onSubmit={onSubmit} />);
    await type("done");
    await press(getTextarea(), "Enter", { ctrl: true });
    await flush();
    expect(onSubmit).toHaveBeenCalledWith("done");
  });

  it("shows a 'Posting…' state while the submit promise is in-flight", async () => {
    let resolveSubmit: () => void = () => {};
    const submitPromise = new Promise<void>((resolve) => {
      resolveSubmit = resolve;
    });
    const onSubmit = vi.fn().mockReturnValue(submitPromise);
    await mount(<PRCommentComposer onSubmit={onSubmit} />);
    await type("hi");
    await act(async () => {
      getSubmit().click();
    });
    // Pending: button label flips to Posting… and the textarea disables.
    expect(getSubmit().textContent).toContain("Posting");
    expect(getSubmit().disabled).toBe(true);
    expect(getTextarea().disabled).toBe(true);

    await act(async () => {
      resolveSubmit();
      await Promise.resolve();
    });
    await flush();
    // After resolution, body cleared and disabled state lifted.
    expect(getTextarea().value).toBe("");
    expect(getTextarea().disabled).toBe(false);
  });

  it("invokes onCancel when Escape is pressed (when handler provided)", async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    const onCancel = vi.fn();
    await mount(<PRCommentComposer onSubmit={onSubmit} onCancel={onCancel} />);
    await press(getTextarea(), "Escape");
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it("does not crash when onCancel is omitted and Escape is pressed", async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    await mount(<PRCommentComposer onSubmit={onSubmit} />);
    await expect(press(getTextarea(), "Escape")).resolves.toBeUndefined();
  });

  it("keeps the body on submit failure so the user can retry", async () => {
    const onSubmit = vi.fn().mockRejectedValue(new Error("boom"));
    const onError = vi.fn();
    await mount(<PRCommentComposer onSubmit={onSubmit} onError={onError} />);
    await type("retry me");
    await act(async () => {
      getSubmit().click();
    });
    await flush();
    expect(onError).toHaveBeenCalled();
    // Body NOT cleared on error.
    expect(getTextarea().value).toBe("retry me");
    // Button is enabled again after the failed submit.
    expect(getSubmit().disabled).toBe(false);
  });
});
