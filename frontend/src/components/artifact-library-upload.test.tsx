import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, describe, expect, it } from "vitest";

import { ArtifactLibrary } from "./artifact-library";

describe("Artifact library upload hint", () => {
  let root: Root | null = null;
  let host: HTMLDivElement | null = null;

  afterEach(() => {
    root?.unmount();
    host?.remove();
    root = null;
    host = null;
  });

  it("keeps the size limit on one line", async () => {
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);

    await act(async () => {
      root?.render(<ArtifactLibrary scope="user" />);
    });

    const hints = [...host.querySelectorAll("p")].filter((node) =>
      node.textContent?.includes("max"),
    );
    expect(hints.length).toBeGreaterThan(0);
    for (const hint of hints) {
      const size = hint.querySelector("span");
      expect(size?.className).toContain("whitespace-nowrap");
      expect(size?.textContent).toContain("100 MB");
    }
  });
});
