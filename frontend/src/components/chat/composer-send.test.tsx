import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, describe, expect, it } from "vitest";

import { Composer } from "./Composer";

describe("Composer send control", () => {
  let root: Root | null = null;
  let host: HTMLDivElement | null = null;

  afterEach(() => {
    root?.unmount();
    host?.remove();
    root = null;
    host = null;
  });

  it("keeps the empty-field send mark on the darker coral at full strength", async () => {
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);

    await act(async () => {
      root?.render(
        <Composer
          value=""
          onChange={() => undefined}
          onSubmit={() => undefined}
          model="neura"
          reasoningEffort="medium"
          onModelChange={() => undefined}
          onReasoningEffortChange={() => undefined}
        />,
      );
    });

    const send = host.querySelector('button[aria-label="Send message"]');
    expect(send).not.toBeNull();
    expect(send?.hasAttribute("disabled")).toBe(true);
    const classes = send?.className ?? "";
    expect(classes).toContain("bg-primary-strong");
    expect(classes).toContain("text-primary-foreground");
    expect(classes).not.toContain("disabled:opacity-50");
    expect(classes).toContain("disabled:opacity-100");
    expect(classes).toContain("size-11");
    const composer = host.querySelector("[data-testid='chat-composer']");
    expect(composer?.className).toContain("border-foreground/70");
  });
});
