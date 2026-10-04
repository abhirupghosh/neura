import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

vi.mock("@/hooks/use-is-mobile", () => ({
  useIsMobile: () => false,
}));

import { IntelligencePicker, MODELS, isSupportedModel } from "../IntelligencePicker";

let container: HTMLDivElement;
let root: Root;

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
  document.body.innerHTML = "";
});

async function renderPicker(model: string, onModelChange = vi.fn()) {
  await act(async () => {
    root.render(
      <IntelligencePicker
        model={model}
        reasoningEffort="medium"
        onModelChange={onModelChange}
        onReasoningEffortChange={vi.fn()}
      />,
    );
  });
  return onModelChange;
}

describe("IntelligencePicker model catalog", () => {
  it("offers only GPT-6.1 Sol and GPT-6 Luna, by gateway id", () => {
    expect(MODELS.map((entry) => entry.id)).toEqual([
      "openai/gpt-6.1-sol",
      "openai/gpt-6-luna",
    ]);
    expect(MODELS.map((entry) => entry.fullLabel)).toEqual(["GPT-6.1 Sol", "GPT-6 Luna"]);
  });

  it("recognizes only catalog ids as supported", () => {
    expect(isSupportedModel("openai/gpt-6.1-sol")).toBe(true);
    expect(isSupportedModel("openai/gpt-6-luna")).toBe(true);
    for (const retired of [
      "anthropic/claude-sonnet-4.6",
      "z-ai/glm-4.7:nitro",
      "openai/gpt-5.5",
      "deepseek/deepseek-v4-pro",
      "",
      undefined,
      null,
    ]) {
      expect(isSupportedModel(retired)).toBe(false);
    }
  });

  it("labels a retired saved model as the default instead of a dead entry", async () => {
    await renderPicker("z-ai/glm-4.7:nitro");

    const trigger = container.querySelector("button[aria-label='Model and reasoning']");
    expect(trigger?.textContent).toContain("Sol");
  });

  it("lists exactly the two models when opened and reports the pick", async () => {
    const onModelChange = await renderPicker("openai/gpt-6.1-sol");
    const trigger = container.querySelector<HTMLButtonElement>(
      "button[aria-label='Model and reasoning']",
    );

    await act(async () => {
      trigger?.click();
    });

    const popover = document.querySelector("[data-testid='intelligence-picker-popover']");
    expect(popover).not.toBeNull();
    const modelButtons = Array.from(popover?.querySelectorAll("button[aria-pressed]") ?? []);
    expect(modelButtons.map((button) => button.textContent)).toEqual([
      expect.stringContaining("GPT-6.1 Sol"),
      expect.stringContaining("GPT-6 Luna"),
    ]);

    await act(async () => {
      (modelButtons[1] as HTMLButtonElement).click();
    });
    expect(onModelChange).toHaveBeenCalledWith("openai/gpt-6-luna");
  });
});
