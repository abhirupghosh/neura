/**
 * Composer smoke tests (NEURA-652). Mounts the controlled composer
 * with each of the four locked presets and asserts the controls
 * render the expected primitive / dimension / window / bucket copy.
 *
 * Also guards the "every control does something true" contract: the
 * Viz dropdown is gone (nothing read it), and the Repo filter only
 * appears when the caller actually has repos to offer.
 *
 * Mostly smoke tests — "renders for every preset without throwing and
 * surfaces the expected labels" — plus ONE real interaction test at the
 * bottom. That one exists because the smoke tests could not catch the
 * defect they were most likely to hide: a `Picker` item wired to
 * `onSelect`, which Base UI's `Menu.Item` does not have, so React binds
 * it to the DOM text-selection event and the dropdown does nothing at
 * all. Every "the control renders" assertion stays green through that;
 * only opening the menu and clicking an item catches it.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

// React 19 only flushes updates synchronously inside `act()` when this flag is
// set, and `vitest.config.ts` declares no `setupFiles`. Without it the Base UI
// `Menu` open flag never commits and the menu content is never portalled into
// `document.body`. Scoped to this file, as in the database-views suites.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

import {
  presetTemplates,
  PRIMITIVE_LABELS,
  WINDOW_LABELS,
  type ComposerState,
} from "@/lib/composer";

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

  it("renders the measure read-only, with no Measure dropdown", async () => {
    // The preset owns the primitive; the composer states it — under
    // the reader's word for it ("Measure"), not ours.
    const state = presetTemplates["failure-mining"];
    await mount(<Composer state={state} onChange={() => {}} />);
    const text = container.textContent ?? "";
    expect(text).toContain("Measure:");
    expect(text).not.toContain("Primitive");
    expect(text).toContain(PRIMITIVE_LABELS[state.primitive]);
    // Dimension / Window / Bucket are menu triggers; the measure is
    // not one of them. UI SDK's button owns `data-slot` ("button"),
    // so the trigger is the element Base UI marks aria-haspopup=menu.
    const triggers = Array.from(
      container.querySelectorAll("[aria-haspopup='menu']"),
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

  it("locks the user chip to 'you' without the admin role", async () => {
    // "User: anyone" over a `scope=self` query is the filter chip
    // making the org-wide claim the data never had. Without the role
    // the chip states the only scope available and says who can
    // widen it, and is not clickable.
    await mount(
      <Composer
        state={presetTemplates["team-productivity"]}
        onChange={() => {}}
      />,
    );
    const text = container.textContent ?? "";
    expect(text).toContain("User: you");
    expect(text).not.toContain("anyone");
    const chip = container.querySelector("[title='Admins can filter by teammate.']");
    expect(chip?.textContent).toBe("User: you");
    expect(chip?.closest("button")).toBeNull();
  });

  it("offers the 'anyone' user chip with the admin role", async () => {
    await mount(
      <Composer
        state={presetTemplates["team-productivity"]}
        onChange={() => {}}
        canReadOrg
      />,
    );
    const text = container.textContent ?? "";
    expect(text).toContain("User: anyone");
    expect(text).not.toContain("User: you");
  });

  it("keeps the clear-filter button for a set user id at either role", async () => {
    // The locked chip is only the *unfiltered* case; a filter the
    // page already vetted stays clearable.
    for (const canReadOrg of [false, true]) {
      await mount(
        <Composer
          state={{
            ...presetTemplates["team-productivity"],
            filters: { user: "abcdef12-3456" },
          }}
          onChange={() => {}}
          canReadOrg={canReadOrg}
        />,
      );
      const clear = container.querySelector(
        '[aria-label="Clear user filter"]',
      );
      expect(clear).not.toBeNull();
      expect(container.textContent ?? "").toContain("abcdef12");
    }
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

describe("Composer — Picker dropdowns actually fire", () => {
  /** Base UI menus open on pointerdown. */
  function openPicker(label: string): void {
    const group = Array.from(container.querySelectorAll("div")).find(
      (el) => el.firstElementChild?.textContent === label,
    );
    if (!group) throw new Error(`picker not found: ${label}`);
    const trigger = group.querySelector("button");
    if (!trigger) throw new Error(`picker trigger not found: ${label}`);
    act(() => {
      trigger.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
      trigger.dispatchEvent(new PointerEvent("pointerup", { bubbles: true }));
      trigger.click();
    });
  }

  /** Base UI `Menu.Item` selects on click. */
  function clickMenuItem(text: string): void {
    const item = Array.from(
      document.body.querySelectorAll('[data-slot="dropdown-menu-item"]'),
    ).find((el) => el.textContent?.includes(text)) as HTMLElement | undefined;
    if (!item) throw new Error(`menu item not found: ${text}`);
    act(() => {
      item.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
      item.dispatchEvent(new PointerEvent("pointerup", { bubbles: true }));
      item.click();
    });
  }

  it("raises onChange when a Window option is clicked", async () => {
    const onChange = vi.fn();
    const state: ComposerState = presetTemplates["team-productivity"];
    await mount(<Composer state={state} onChange={onChange} />);

    openPicker("Window");
    clickMenuItem(WINDOW_LABELS["24h"]);

    // The whole point: with `onSelect` this is 0 calls and the label snaps
    // back to the old window with no chart re-query.
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(onChange.mock.calls[0][0]).toMatchObject({ window: "24h" });
  });
});
