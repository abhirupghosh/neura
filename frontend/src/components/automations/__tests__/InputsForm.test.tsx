/**
 * Component tests for ``InputsForm`` (project 014, Phase 3 / NEURA-614).
 *
 * Drives the form against the actual ``github_ship_brief`` inputs
 * schema (``ShipBriefInputs``) — that's the only kind registered in
 * Phase 3, and re-deriving the schema verbatim here would diverge
 * over time. The schema literal at the top mirrors what
 * ``ShipBriefInputs.model_json_schema()`` emits from Pydantic.
 *
 * Key assertions:
 *
 *   - The form renders one field per ``properties`` entry, with
 *     labels picked from ``title``.
 *   - ``array<string>`` is rendered as a newline-separated textarea
 *     and parsed back into a list on change.
 *   - Required fields carry the ``*`` indicator.
 *   - Numeric fields parse to ``number`` on change.
 *   - Default values render immediately and flow into event payloads.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { InputsForm } from "../InputsForm";
import { defaultInputsFromSchema } from "../schema-defaults";
import type { JSONSchema } from "@/types/automations";

/**
 * React's synthetic event system caches the previous value of an input
 * on the DOM property setter — so a plain ``el.value = '...'`` re-
 * render is silently dropped. Bypass that by calling the native setter
 * explicitly, then dispatch an "input" event so the controlled value
 * flows back through onChange.
 */
function setReactValue(el: HTMLInputElement | HTMLTextAreaElement, value: string): void {
  const proto =
    el instanceof HTMLTextAreaElement
      ? HTMLTextAreaElement.prototype
      : HTMLInputElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(proto, "value")!.set!;
  setter.call(el, value);
  el.dispatchEvent(new Event("input", { bubbles: true }));
}

// Pydantic's emitted schema for ShipBriefInputs (verbatim from
// ``src/neura/automations/kinds/github_ship_brief.py``).
const SHIP_BRIEF_SCHEMA: JSONSchema = {
  type: "object",
  title: "ShipBriefInputs",
  properties: {
    repos: {
      type: "array",
      title: "Repos",
      description: "List of ``owner/repo`` strings to inspect.",
      items: { type: "string" },
      minItems: 1,
    },
    lookback_hours: {
      type: "integer",
      title: "Lookback Hours",
      description: "Window of merged-PR activity to summarize.",
      default: 24,
      minimum: 1,
      maximum: 168,
    },
  },
  required: ["repos"],
};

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

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

function mountInputsForm(
  schema: JSONSchema,
  onChange: (value: Record<string, unknown>) => void,
  value: Record<string, unknown> = defaultInputsFromSchema(schema),
): Promise<void> {
  return mount(<InputsForm schema={schema} value={value} onChange={onChange} />);
}

describe("InputsForm", () => {
  it("renders one field per schema property with the title as label", async () => {
    const onChange = vi.fn();
    await mountInputsForm(SHIP_BRIEF_SCHEMA, onChange);
    expect(container.querySelector('[data-testid="inputs-field-repos"]')).not.toBeNull();
    expect(
      container.querySelector('[data-testid="inputs-field-lookback_hours"]'),
    ).not.toBeNull();
    expect(container.textContent).toContain("Repos");
    expect(container.textContent).toContain("Lookback Hours");
  });

  it("renders schema defaults without pushing to onChange on mount", async () => {
    const onChange = vi.fn();
    await mountInputsForm(SHIP_BRIEF_SCHEMA, onChange);
    const hoursField = container.querySelector(
      '[data-testid="inputs-field-lookback_hours"]',
    ) as HTMLInputElement;
    expect(hoursField.value).toBe("24");
    expect(onChange).not.toHaveBeenCalled();
  });

  it("marks required fields with an asterisk", async () => {
    await mountInputsForm(SHIP_BRIEF_SCHEMA, () => {});
    const reposLabel = container.querySelector('label[for$="-repos"]');
    expect(reposLabel?.textContent).toContain("*");
    const hoursLabel = container.querySelector('label[for$="-lookback_hours"]');
    expect(hoursLabel?.textContent).not.toContain("*");
  });

  it("parses array<string> textarea by newlines on change", async () => {
    const onChange = vi.fn();
    await mountInputsForm(SHIP_BRIEF_SCHEMA, onChange);
    const reposField = container.querySelector(
      '[data-testid="inputs-field-repos"]',
    ) as HTMLTextAreaElement;
    expect(reposField).not.toBeNull();

    // React tracks the previous value on the underlying DOM property
    // setter so a plain ``element.value = ...`` re-render bails. Use
    // the native setter + dispatchEvent("input") pattern.
    setReactValue(reposField, "a/b\nc/d\n  e/f  ");

    const lastCall = onChange.mock.calls.at(-1)?.[0] as Record<string, unknown>;
    expect(lastCall).toMatchObject({
      lookback_hours: 24,
      repos: ["a/b", "c/d", "e/f"],
    });
  });

  it("parses integer fields back into numbers", async () => {
    const onChange = vi.fn();
    await mountInputsForm(SHIP_BRIEF_SCHEMA, onChange);
    const hoursField = container.querySelector(
      '[data-testid="inputs-field-lookback_hours"]',
    ) as HTMLInputElement;
    setReactValue(hoursField, "48");
    const lastCall = onChange.mock.calls.at(-1)?.[0] as Record<string, unknown>;
    expect(lastCall.lookback_hours).toBe(48);
  });

  it("renders a select for enum fields", async () => {
    const schema: JSONSchema = {
      type: "object",
      properties: {
        mode: { type: "string", title: "Mode", enum: ["a", "b", "c"], default: "b" },
      },
    };
    await mountInputsForm(schema, () => {});
    const select = container.querySelector(
      '[data-testid="inputs-field-mode"]',
    ) as HTMLSelectElement;
    expect(select.tagName).toBe("SELECT");
    expect(select.options.length).toBe(3);
  });

  it("renders a checkbox for boolean fields", async () => {
    const onChange = vi.fn();
    const schema: JSONSchema = {
      type: "object",
      properties: {
        notable_only: { type: "boolean", title: "Only notable PRs", default: false },
      },
    };
    await mountInputsForm(schema, onChange);
    const cb = container.querySelector(
      '[data-testid="inputs-field-notable_only"]',
    ) as HTMLInputElement;
    expect(cb.type).toBe("checkbox");
    await act(async () => {
      cb.click();
    });
    const lastCall = onChange.mock.calls.at(-1)?.[0] as Record<string, unknown>;
    expect(lastCall.notable_only).toBe(true);
  });

  it("shows a friendly message when the schema has no properties", async () => {
    const schema: JSONSchema = { type: "object", properties: {} };
    await mountInputsForm(schema, () => {});
    expect(container.textContent).toContain("This kind takes no inputs.");
  });
});
