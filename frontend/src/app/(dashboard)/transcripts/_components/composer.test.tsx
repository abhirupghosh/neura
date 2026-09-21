/**
 * Composer smoke tests (NEURA-652). Mounts the controlled composer
 * with each of the four locked presets and asserts the controls
 * render the expected primitive / dimension / window / bucket copy.
 *
 * Also guards the "every control does something true" contract: the
 * Viz dropdown is gone (nothing read it), and the Repo filter only
 * appears when the caller actually has repos to offer.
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

  it("renders no Viz control for any preset", async () => {
    // The Viz dropdown was read by no preset and no chart — changing
    // it rewrote the URL and re-rendered an identical chart. It is
    // deleted, not hidden.
    for (const key of Object.keys(presetTemplates) as Array<
      keyof typeof presetTemplates
    >) {
      await mount(
        <Composer state={presetTemplates[key]} onChange={() => {}} />,
      );
      expect(container.textContent ?? "").not.toContain("Viz");
    }
  });

  it("renders the primitive read-only, with no Primitive dropdown", async () => {
    // The preset owns the primitive; the composer states it.
    const state = presetTemplates["failure-mining"];
    await mount(<Composer state={state} onChange={() => {}} />);
    const text = container.textContent ?? "";
    expect(text).toContain(PRIMITIVE_LABELS[state.primitive]);
    // Dimension / Window / Bucket are dropdown triggers; the
    // primitive is not one of them.
    const triggers = Array.from(
      container.querySelectorAll("[data-slot='dropdown-menu-trigger']"),
    ).map((el) => el.textContent ?? "");
    // Dimension, Window, Bucket — and no Primitive, no Viz. (Asserting
    // the count keeps the negative assertion below from passing just
    // because the selector matched nothing.)
    expect(triggers).toHaveLength(3);
    expect(triggers).not.toContain(PRIMITIVE_LABELS[state.primitive]);
  });

  it("renders a Repo filter when repoOptions are supplied", async () => {
    await mount(
      <Composer
        state={presetTemplates["team-productivity"]}
        onChange={() => {}}
        repoOptions={["neura", "neura-frontend"]}
      />,
    );
    const text = container.textContent ?? "";
    expect(text).toContain("Repo");
    // Nothing selected yet, so the trigger reads "Any". (The option
    // list itself lives in a Radix portal that only mounts on open,
    // which happy-dom can't drive — the selected-value assertions
    // below cover that the options reach the control.)
    expect(text).toContain("Any");
  });

  it("hides the Repo filter when repoOptions is empty", async () => {
    // Covers the loading / errored `useTelemetryRepos` case: no repos
    // to offer means no control, rather than an empty dropdown.
    await mount(
      <Composer
        state={presetTemplates["team-productivity"]}
        onChange={() => {}}
      />,
    );
    expect(container.textContent ?? "").not.toContain("Repo");
  });

  it("shows the active repo in the Repo trigger", async () => {
    await mount(
      <Composer
        state={{
          ...presetTemplates["team-productivity"],
          filters: { repo: "neura-frontend" },
        }}
        onChange={() => {}}
        repoOptions={["neura", "neura-frontend"]}
      />,
    );
    expect(container.textContent ?? "").toContain("neura-frontend");
  });

  it("keeps a URL-supplied repo that isn't in the fetched list", async () => {
    // A shared link can carry someone else's repo. It must stay
    // applied and stay visible, not silently blank the trigger.
    await mount(
      <Composer
        state={{
          ...presetTemplates["team-productivity"],
          filters: { repo: "some-other-repo" },
        }}
        onChange={() => {}}
        repoOptions={["neura"]}
      />,
    );
    expect(container.textContent ?? "").toContain("some-other-repo");
  });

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

  it("renders Dimension as a live dropdown by default", async () => {
    await mount(
      <Composer
        state={presetTemplates["team-productivity"]}
        onChange={() => {}}
      />,
    );
    // The Picker renders a label span beside a dropdown trigger; the
    // read-only form renders a single "Dimension:&nbsp;<value>" badge.
    expect(container.textContent).toContain("Dimension");
    expect(container.textContent).not.toContain("Dimension:");
  });

  it("renders Dimension read-only when the preset pins its group_by", async () => {
    // Same treatment as `primitive`: a statement of what you are
    // looking at, not a control that rewrites the URL and nothing else.
    // Per-engineer coaching hardcodes `group_by: "user"` / `"tool"`,
    // so the dropdown there issued byte-identical queries.
    await mount(
      <Composer
        state={presetTemplates["per-engineer-coaching"]}
        onChange={() => {}}
        dimensionLocked
      />,
    );
    expect(container.textContent).toContain("Dimension:");
    expect(container.textContent).toContain("User");
  });
});
