import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

vi.mock("@/hooks/use-is-mobile", () => ({
  useIsMobile: () => false,
}));

import { IntelligencePicker, MODELS, isSupportedModel, snapEffort } from "../IntelligencePicker";

const CATALOG_IDS = [
  "openai/gpt-6-astra",
  "openai/gpt-6.1-sol",
  "openai/gpt-6.1-terra",
  "openai/gpt-6-luna",
  "google/gemini-4-hydrogen",
  "google/gemini-4-argon",
  "google/gemini-4-carbon",
  "anthropic/claude-sonnet-5.5",
  "anthropic/claude-opus-5.5",
  "anthropic/claude-haiku-5.5",
  "deepseek/deepseek-v4.1-flash",
  "alibaba/qwen4-max",
  "meta/llama-4-maverick",
  "moonshotai/kimi-k3.1-pro",
  "zai/glm-5.3",
  "mistral/mistral-large-4",
  "openai/gpt-oss-120b",
];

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

async function renderPicker(
  model: string,
  onModelChange = vi.fn(),
  onReasoningEffortChange = vi.fn(),
) {
  await act(async () => {
    root.render(
      <IntelligencePicker
        model={model}
        reasoningEffort="medium"
        onModelChange={onModelChange}
        onReasoningEffortChange={onReasoningEffortChange}
      />,
    );
  });
  return { onModelChange, onReasoningEffortChange };
}

describe("IntelligencePicker model catalog", () => {
  it("offers the gateway catalog by exact id, with no Fable model", () => {
    expect(MODELS.map((entry) => entry.id)).toEqual(CATALOG_IDS);
    expect(MODELS.map((entry) => entry.fullLabel)).toContain("GPT-6.1 Sol");
    expect(MODELS.map((entry) => entry.fullLabel)).toContain("Claude Haiku 5.5");
    expect(MODELS.some((entry) => entry.id.includes("fable"))).toBe(false);
  });

  it("recognizes only catalog ids as supported", () => {
    expect(isSupportedModel("openai/gpt-6.1-sol")).toBe(true);
    expect(isSupportedModel("openai/gpt-6-luna")).toBe(true);
    expect(isSupportedModel("anthropic/claude-sonnet-5.5")).toBe(true);
    for (const retired of [
      "anthropic/claude-sonnet-4.6",
      "anthropic/claude-fable-5",
      "anthropic/claude-fable-5.2",
      "z-ai/glm-4.7:nitro",
      "openai/gpt-5.5",
      "openai/gpt-5.6-terra",
      "deepseek/deepseek-v4-pro",
      "",
      undefined,
      null,
    ]) {
      expect(isSupportedModel(retired)).toBe(false);
    }
  });

  it("labels a retired saved model as Sol instead of a dead entry", async () => {
    await renderPicker("z-ai/glm-4.7:nitro");

    const trigger = container.querySelector("button[aria-label='Model and reasoning']");
    expect(trigger?.textContent).toContain("Sol");
    expect(trigger?.className).toContain("border-foreground/70");
    expect(trigger?.className).toContain("h-11");
  });

  it("lists every catalog model and reports the gateway id that was picked", async () => {
    const { onModelChange } = await renderPicker("openai/gpt-6.1-sol");
    const trigger = container.querySelector<HTMLButtonElement>(
      "button[aria-label='Model and reasoning']",
    );

    await act(async () => {
      trigger?.click();
    });

    const popover = document.querySelector("[data-testid='intelligence-picker-popover']");
    expect(popover).not.toBeNull();
    const modelButtons = Array.from(popover?.querySelectorAll<HTMLButtonElement>("[data-model-id]") ?? []);
    expect(modelButtons.map((button) => button.dataset.modelId)).toEqual(CATALOG_IDS);

    const sonnet = modelButtons.find(
      (button) => button.dataset.modelId === "anthropic/claude-sonnet-5.5",
    );
    await act(async () => {
      sonnet?.click();
    });
    expect(onModelChange).toHaveBeenCalledWith("anthropic/claude-sonnet-5.5");
  });

  it("snaps medium to high when the picked model does not accept medium", async () => {
    const { onModelChange, onReasoningEffortChange } = await renderPicker("openai/gpt-6.1-sol");
    const trigger = container.querySelector<HTMLButtonElement>(
      "button[aria-label='Model and reasoning']",
    );
    await act(async () => {
      trigger?.click();
    });
    const deepseek = document.querySelector<HTMLButtonElement>(
      "[data-model-id='deepseek/deepseek-v4.1-flash']",
    );
    await act(async () => {
      deepseek?.click();
    });
    expect(onModelChange).toHaveBeenCalledWith("deepseek/deepseek-v4.1-flash");
    expect(onReasoningEffortChange).toHaveBeenCalledWith("high");
    expect(snapEffort("medium", ["low", "high"])).toBe("high");
  });
});
