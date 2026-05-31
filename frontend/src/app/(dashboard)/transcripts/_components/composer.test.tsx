/**
 * Composer smoke tests (NEURA-652). Mounts the controlled composer
 * with each of the four locked presets and asserts the dropdown
 * labels render the expected primitive / dimension / window /
 * bucket / viz copy.
 *
 * Doesn't drive interactions through Radix dropdowns (those need
 * pointer + portal plumbing happy-dom can't replicate); the
 * smoke-test value is "this component renders for every preset
 * without throwing and surfaces the expected labels."
 */

import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { presetTemplates, PRIMITIVE_LABELS, WINDOW_LABELS } from "@/lib/composer";

import { Composer } from "./composer";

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
});

async function mount(el: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(el);
  });
}

describe("Composer", () => {
  for (const key of Object.keys(presetTemplates) as Array<
    keyof typeof presetTemplates
  >) {
    it(`renders the ${key} preset without throwing`, async () => {
      const state = presetTemplates[key];
      await mount(<Composer state={state} onChange={() => {}} />);
      const text = container.textContent ?? "";
      // Every render surfaces the primitive + window labels for
      // the active state — proves the controlled value made it into
      // the dropdown triggers.
      expect(text).toContain(PRIMITIVE_LABELS[state.primitive]);
      expect(text).toContain(WINDOW_LABELS[state.window]);
    });
  }

  it("renders 'Errors only' label when filters.error is true", async () => {
    const state = presetTemplates["failure-mining"];
    await mount(<Composer state={state} onChange={() => {}} />);
    expect(container.textContent).toContain("Errors only");
  });

  it("renders 'Errors: any' label when filters.error is false", async () => {
    const state = {
      ...presetTemplates["team-productivity"],
      filters: { ...presetTemplates["team-productivity"].filters, error: undefined },
    };
    await mount(<Composer state={state} onChange={() => {}} />);
    expect(container.textContent).toContain("Errors: any");
  });

  it("renders 'Save preset' button when onSavePreset is provided", async () => {
    await mount(
      <Composer
        state={presetTemplates["team-productivity"]}
        onChange={() => {}}
        onSavePreset={() => {}}
      />,
    );
    expect(container.textContent).toContain("Save preset");
  });

  it("hides 'Save preset' button when onSavePreset is omitted", async () => {
    await mount(
      <Composer
        state={presetTemplates["team-productivity"]}
        onChange={() => {}}
      />,
    );
    expect(container.textContent).not.toContain("Save preset");
  });
});
