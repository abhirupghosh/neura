import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { ShareBar, type ShareSegment } from "./share-bar";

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

const SEGMENTS: ShareSegment[] = [
  { key: "a", label: "Alpha" },
  { key: "b", label: "Beta" },
  { key: "c", label: "Gamma" },
];

function render(el: React.ReactElement) {
  act(() => root.render(el));
}

const qa = (sel: string) => Array.from(container.querySelectorAll(sel));

describe("ShareBar", () => {
  it("shows team medians as raw reference marks, never normalised into the 100% bar", () => {
    render(
      <ShareBar
        label="Split"
        segments={SEGMENTS}
        series={[
          { name: "You", values: { a: 50, b: 30, c: 20 } },
          { name: "Team median", values: { a: 60, b: 40, c: 40 }, reference: true },
        ]}
      />,
    );
    // One bar only (You): the reference series draws no segments.
    expect(qa("[data-slot=share-segment]")).toHaveLength(3);
    const marks = qa("[data-slot=share-reference-mark]").map((m) => m.textContent);
    expect(marks).toEqual(["Alpha60%", "Beta40%", "Gamma40%"]);
    expect(container.textContent).not.toContain("43%");
    expect(container.textContent).not.toContain("29%");
    // Legend numbers are the bar's shares only.
    expect(container.querySelector("ul[aria-label='Split legend']")?.textContent).toBe(
      "Alpha50%Beta30%Gamma20%",
    );
  });

  it("renders a suppressed (all-null) series as 'Not enough data', not 0%", () => {
    render(
      <ShareBar
        label="Clarity"
        segments={SEGMENTS}
        series={[
          { name: "Clearest third", values: { a: 70, b: 20, c: 10 } },
          { name: "Least clear third", values: { a: null, b: null, c: null } },
        ]}
      />,
    );
    const suppressed = qa("[data-slot=share-suppressed]");
    expect(suppressed).toHaveLength(1);
    expect(suppressed[0].textContent).toBe("Not enough data");
    const legend = container.querySelector("ul[aria-label='Clarity legend']")!.textContent!;
    expect(legend).not.toMatch(/(^|[^0-9])0%/);
    expect(legend).toContain("70% · n/a");
  });

  it("keeps a real zero as 0% and marks a single suppressed segment n/a", () => {
    render(
      <ShareBar
        label="Mixed"
        segments={SEGMENTS}
        series={[{ name: "You", values: { a: 3, b: 0, c: null } }]}
      />,
    );
    expect(container.querySelector("ul[aria-label='Mixed legend']")?.textContent).toBe(
      "Alpha100%Beta0%Gamman/a",
    );
  });
});
