import React, { act } from "react";
import { afterEach, describe, expect, it } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import { DiffToolbar } from "../pr-diff-view";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function renderToolbar(fileCount: number) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  act(() => {
    root.render(
      <DiffToolbar
        diffStyle="unified"
        setDiffStyle={() => {}}
        themeType="light"
        setThemeType={() => {}}
        expanded
        toggleExpanded={() => {}}
        showResolved={false}
        setShowResolved={() => {}}
        hasResolved={false}
        fileCount={fileCount}
      />,
    );
  });
  return { container, root };
}

describe("DiffToolbar", () => {
  const roots: Root[] = [];
  const containers: HTMLDivElement[] = [];

  afterEach(() => {
    for (const root of roots) act(() => root.unmount());
    for (const container of containers) container.remove();
    roots.length = 0;
    containers.length = 0;
  });

  it("keeps Split and Unified, and folds theme into one control", () => {
    const { container, root } = renderToolbar(1);
    roots.push(root);
    containers.push(container);
    const split = container.querySelector("[data-testid=diff-style-split]");
    expect(split?.textContent).toContain("Split");
    expect(split?.className).toContain("max-md:sr-only");
    expect(container.querySelector("[data-testid=diff-style-unified]")?.textContent).toContain("Unified");
    const style = container.querySelector("[aria-label='Diff style']");
    expect(style?.className).toContain("h-7");
    const toolbar = container.querySelector("[role=toolbar]");
    expect(toolbar?.className).toContain("md:gap-4");
    const theme = container.querySelector("select[aria-label=Theme]");
    expect(theme).not.toBeNull();
    expect(theme?.className).toContain("h-7");
    expect(theme?.className).not.toContain("h-8");
    expect(theme?.parentElement?.className).toContain("gap-3");
    expect(theme?.querySelectorAll("option").length).toBe(3);
    expect(container.textContent).not.toContain("Collapse all");
  });

  it("offers Collapse all only when more than one file is open", () => {
    const { container, root } = renderToolbar(2);
    roots.push(root);
    containers.push(container);
    expect(container.textContent).toContain("Collapse all");
  });
});
