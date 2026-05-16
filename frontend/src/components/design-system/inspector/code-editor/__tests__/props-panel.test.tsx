/**
 * Vitest coverage for the Phase 13 control-inference upgrades on
 * <PropsPanel>. Verifies that a prop name like ``padding`` now renders
 * the spacing picker, ``cornerRadius`` renders the radius picker,
 * ``boxShadow`` the shadow picker, ``transitionDuration`` the motion
 * picker, ``fontSize`` the typography picker, and that the original
 * Phase 7 controls (text, checkbox, select, color, JSON) still fire.
 *
 * The pickers themselves only need to *appear*; the per-picker tests
 * cover their interactive behaviour. This file asserts the routing
 * layer in ``inferType``.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

vi.mock("@/lib/design-system/hooks", () => ({
  useTokensByFamily: () => ({
    data: [],
    isLoading: false,
    error: undefined,
    mutate: vi.fn(),
  }),
}));

import { PropsPanel } from "../props-panel";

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

describe("<PropsPanel> Phase 13 inference", () => {
  it("renders the spacing picker for a prop named ``padding``", async () => {
    await mount(
      <PropsPanel
        propsSchema={{ padding: { type: "string" } }}
        defaultProps={{}}
        value={{}}
        onChange={vi.fn()}
      />,
    );

    expect(
      container.querySelector("[data-testid='token-spacing-picker']"),
    ).not.toBeNull();
    const wrapper = container.querySelector("[data-testid='prop-padding']");
    expect(wrapper).not.toBeNull();
    expect(wrapper!.getAttribute("data-prop-type")).toBe("spacing");
  });

  it("renders the spacing picker for ``gap``, ``margin``, ``inset``, ``offset``", async () => {
    await mount(
      <PropsPanel
        propsSchema={{
          gap: { type: "string" },
          marginTop: { type: "string" },
          inset: { type: "string" },
          offsetY: { type: "string" },
        }}
        defaultProps={{}}
        value={{}}
        onChange={vi.fn()}
      />,
    );
    for (const name of ["gap", "marginTop", "inset", "offsetY"]) {
      const el = container.querySelector(`[data-testid='prop-${name}']`);
      expect(el, `prop-${name}`).not.toBeNull();
      expect(el!.getAttribute("data-prop-type")).toBe("spacing");
    }
  });

  it("renders the radius picker for ``cornerRadius`` / ``borderRadius``", async () => {
    await mount(
      <PropsPanel
        propsSchema={{
          cornerRadius: { type: "string" },
          round: { type: "string" },
        }}
        defaultProps={{}}
        value={{}}
        onChange={vi.fn()}
      />,
    );
    const radiusEls = container.querySelectorAll(
      "[data-testid='token-radius-picker']",
    );
    expect(radiusEls.length).toBeGreaterThanOrEqual(2);
    const corner = container.querySelector(
      "[data-testid='prop-cornerRadius']",
    );
    expect(corner!.getAttribute("data-prop-type")).toBe("radius");
  });

  it("renders the shadow picker for ``boxShadow`` / ``elevation``", async () => {
    await mount(
      <PropsPanel
        propsSchema={{
          boxShadow: { type: "string" },
          elevation: { type: "string" },
        }}
        defaultProps={{}}
        value={{}}
        onChange={vi.fn()}
      />,
    );
    expect(
      container.querySelector("[data-testid='token-shadow-picker']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='prop-elevation']")!.getAttribute(
        "data-prop-type",
      ),
    ).toBe("shadow");
  });

  it("renders the motion picker for ``transitionDuration`` / ``easing``", async () => {
    await mount(
      <PropsPanel
        propsSchema={{
          transitionDuration: { type: "string" },
          easing: { type: "string" },
        }}
        defaultProps={{}}
        value={{}}
        onChange={vi.fn()}
      />,
    );
    expect(
      container.querySelector("[data-testid='token-motion-picker']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='prop-easing']")!.getAttribute(
        "data-prop-type",
      ),
    ).toBe("motion");
  });

  it("renders the typography picker for ``fontFamily`` / ``textStyle``", async () => {
    await mount(
      <PropsPanel
        propsSchema={{
          fontFamily: { type: "string" },
          textStyle: { type: "string" },
        }}
        defaultProps={{}}
        value={{}}
        onChange={vi.fn()}
      />,
    );
    expect(
      container.querySelector("[data-testid='token-typography-picker']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='prop-fontFamily']")!.getAttribute(
        "data-prop-type",
      ),
    ).toBe("typography");
    expect(
      container.querySelector("[data-testid='prop-textStyle']")!.getAttribute(
        "data-prop-type",
      ),
    ).toBe("typography");
  });

  it("still routes ``color`` / ``backgroundColor`` to the color picker", async () => {
    await mount(
      <PropsPanel
        propsSchema={{
          color: { type: "string" },
          backgroundColor: { type: "string" },
        }}
        defaultProps={{}}
        value={{}}
        onChange={vi.fn()}
      />,
    );
    expect(
      container.querySelector("[data-testid='token-color-picker']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='prop-color']")!.getAttribute(
        "data-prop-type",
      ),
    ).toBe("color");
  });

  it("falls back to the JSON textarea for genuinely unknown props", async () => {
    await mount(
      <PropsPanel
        propsSchema={{ somethingWeird: { type: "array" } }}
        defaultProps={{}}
        value={{}}
        onChange={vi.fn()}
      />,
    );
    expect(
      container.querySelector("[data-testid='prop-somethingWeird-json']"),
    ).not.toBeNull();
  });

  it("explicit ``type: 'spacing'`` overrides name-based inference", async () => {
    await mount(
      <PropsPanel
        propsSchema={{
          // Name has nothing to do with spacing, but the explicit type wins.
          density: { type: "spacing" },
        }}
        defaultProps={{}}
        value={{}}
        onChange={vi.fn()}
      />,
    );
    expect(
      container.querySelector("[data-testid='prop-density']")!.getAttribute(
        "data-prop-type",
      ),
    ).toBe("spacing");
  });

  it("propagates picker selection back through onChange", async () => {
    const onChange = vi.fn();
    await mount(
      <PropsPanel
        propsSchema={{ padding: { type: "string" } }}
        defaultProps={{}}
        value={{}}
        onChange={onChange}
      />,
    );

    // The spacing picker mock has zero tokens, so we use the custom
    // escape hatch — exercises the same code path.
    const trigger = container.querySelector(
      "[data-testid='token-spacing-picker-trigger']",
    ) as HTMLButtonElement;
    await act(async () => {
      trigger.click();
    });
    const customInput = container.querySelector(
      "[data-testid='token-spacing-picker-custom']",
    ) as HTMLInputElement;
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        "value",
      )?.set;
      setter?.call(customInput, "12px");
      customInput.dispatchEvent(new Event("input", { bubbles: true }));
    });
    const useBtn = Array.from(
      container.querySelectorAll("button"),
    ).find((b) => b.textContent === "Use") as HTMLButtonElement;
    await act(async () => {
      useBtn.click();
    });

    expect(onChange).toHaveBeenCalledWith({ padding: "12px" });
  });
});
