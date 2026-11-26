import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { BarList, type BarListItem } from "./bar-list";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
});

const ITEMS: BarListItem[] = [
  { key: "a", label: "Alpha", value: 80 },
  { key: "b", label: "Beta", value: 40 },
];

function render(el: React.ReactElement) {
  act(() => root.render(el));
}

describe("BarList", () => {
  it("scales bars to the max and renders static rows without buttons", () => {
    render(<BarList label="Things" items={ITEMS} />);
    const bars = Array.from(container.querySelectorAll<HTMLElement>("[data-slot=bar]"));
    expect(bars.map((b) => b.style.getPropertyValue("--size"))).toEqual(["100%", "50%"]);
    expect(container.querySelectorAll("button")).toHaveLength(0);
    expect(container.querySelector("ol")?.getAttribute("aria-label")).toBe("Things");
  });

  it("honours an explicit max (percent scale)", () => {
    render(<BarList label="x" items={ITEMS} max={100} />);
    const bars = Array.from(container.querySelectorAll<HTMLElement>("[data-slot=bar]"));
    expect(bars.map((b) => b.style.getPropertyValue("--size"))).toEqual(["80%", "40%"]);
  });

  it("rows are labelled buttons that report their key and mark the selection", () => {
    const onSelect = vi.fn();
    render(
      <BarList
        label="x"
        items={ITEMS}
        onSelect={onSelect}
        selectedKey="b"
        valueName="You"
        formatValue={(v) => `${v}%`}
      />,
    );
    const buttons = Array.from(container.querySelectorAll("button"));
    expect(buttons).toHaveLength(2);
    expect(buttons[0].getAttribute("aria-label")).toBe("Alpha: You 80%. Show examples");
    expect(buttons[1].getAttribute("aria-pressed")).toBe("true");
    act(() => buttons[0].click());
    expect(onSelect).toHaveBeenCalledWith("a");
  });

  it("draws compare bars, a ghost tick and a legend, and names them for screen readers", () => {
    render(
      <BarList
        label="x"
        max={100}
        items={[{ key: "a", label: "Alpha", value: 60, compareValue: 30, ghost: 50 }]}
        onSelect={() => {}}
        valueName="Your top third"
        compareName="Your bottom third"
      />,
    );
    expect(container.querySelector<HTMLElement>("[data-slot=compare-bar]")?.style.getPropertyValue("--size")).toBe("30%");
    expect(container.querySelector<HTMLElement>("[data-slot=ghost]")?.style.getPropertyValue("--offset")).toBe("50%");
    expect(container.querySelector("[data-slot=bar-list-legend]")?.textContent).toContain("Team median");
    expect(container.querySelector("button")?.getAttribute("aria-label")).toBe(
      "Alpha: Your top third 60, Your bottom third 30, Team median 50. Show examples",
    );
  });

  it("muted rows show their note instead of a bar", () => {
    render(<BarList label="x" items={[{ key: "a", label: "Alpha", value: 10, muted: true, note: "Not enough data" }]} />);
    expect(container.querySelector("[data-slot=bar]")).toBeNull();
    expect(container.textContent).toContain("Not enough data");
  });
});
