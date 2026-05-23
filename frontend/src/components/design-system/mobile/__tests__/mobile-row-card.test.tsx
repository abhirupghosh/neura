/**
 * Component test for the shared <MobileRowCard>.
 *
 * Locks in the contract from the Phase 16 spec:
 *   - Renders kind badge, name (bold), slug (muted, monospace), and a
 *     chevron affordance.
 *   - Optional summary + fields render when supplied.
 *   - Tap (click) and Enter/Space keypresses fire the `onClick` handler.
 *   - Card meets the 44px minimum height tap-target floor.
 *
 * Phase 16, NEURA-529.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import { MobileRowCard } from "../mobile-row-card";

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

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

describe("<MobileRowCard>", () => {
  it("renders kind label, name, slug, and chevron", async () => {
    await mount(
      <MobileRowCard
        kindLabel="component"
        name="Button"
        slug="button"
        onClick={() => {}}
        testId="card-button"
      />,
    );
    const card = container.querySelector(
      "[data-testid='card-button']",
    ) as HTMLButtonElement | null;
    expect(card).not.toBeNull();
    expect(card!.tagName).toBe("BUTTON");

    const kind = container.querySelector("[data-testid='card-button-kind']");
    expect(kind?.textContent).toBe("component");

    const name = container.querySelector("[data-testid='card-button-name']");
    expect(name?.textContent).toBe("Button");

    const slug = container.querySelector("[data-testid='card-button-slug']");
    expect(slug?.textContent).toBe("button");

    // ARIA: each card carries a synthesized aria-label so screen readers
    // announce "component Button" rather than just the chevron.
    expect(card!.getAttribute("aria-label")).toBe("component Button");
  });

  it("renders the optional summary and label/value fields", async () => {
    await mount(
      <MobileRowCard
        kindLabel="component"
        name="Button"
        slug="button"
        summary="Primary call-to-action element."
        fields={[
          { label: "Status", value: "approved" },
          { label: "Version", value: "v3" },
        ]}
        onClick={() => {}}
        testId="card-button"
      />,
    );
    const summary = container.querySelector(
      "[data-testid='card-button-summary']",
    );
    expect(summary?.textContent).toBe("Primary call-to-action element.");

    const status = container.querySelector(
      "[data-testid='card-button-field-status']",
    );
    expect(status?.textContent).toBe("approved");

    const version = container.querySelector(
      "[data-testid='card-button-field-version']",
    );
    expect(version?.textContent).toBe("v3");
  });

  it("fires onClick on tap", async () => {
    const onClick = vi.fn();
    await mount(
      <MobileRowCard
        kindLabel="component"
        name="Button"
        slug="button"
        onClick={onClick}
        testId="card-button"
      />,
    );
    const card = container.querySelector(
      "[data-testid='card-button']",
    ) as HTMLButtonElement;
    await act(async () => {
      card.click();
    });
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it("fires onClick on Enter and Space keypress", async () => {
    const onClick = vi.fn();
    await mount(
      <MobileRowCard
        kindLabel="component"
        name="Button"
        slug="button"
        onClick={onClick}
        testId="card-button"
      />,
    );
    const card = container.querySelector(
      "[data-testid='card-button']",
    ) as HTMLButtonElement;

    await act(async () => {
      card.dispatchEvent(
        new KeyboardEvent("keydown", { key: "Enter", bubbles: true }),
      );
    });
    await act(async () => {
      card.dispatchEvent(
        new KeyboardEvent("keydown", { key: " ", bubbles: true }),
      );
    });
    expect(onClick).toHaveBeenCalledTimes(2);
  });

  it("declares a 44px minimum height tap-target via Tailwind class", async () => {
    await mount(
      <MobileRowCard
        kindLabel="component"
        name="Button"
        slug="button"
        onClick={() => {}}
        testId="card-button"
      />,
    );
    const card = container.querySelector(
      "[data-testid='card-button']",
    ) as HTMLButtonElement;
    // We assert the class rather than the computed style because jsdom
    // does not compute Tailwind utilities — the contract is "the card
    // ships with min-h-[44px]".
    expect(card.className).toMatch(/min-h-\[44px\]/);
  });
});
