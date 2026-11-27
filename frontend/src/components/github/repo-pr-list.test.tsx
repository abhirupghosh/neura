import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { RepoPRList } from "@/components/github/repo-pr-list";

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

describe("RepoPRList empty state", () => {
  it("uses the shared empty state for a filter that matches nothing", async () => {
    await act(async () => {
      root.render(
        <RepoPRList
          prs={[]}
          loading={false}
          loadingMore={false}
          hasMore={false}
          onLoadMore={() => {}}
          error={null}
          onRetry={() => {}}
          emptyLabel="No open PRs across all repositories"
        />,
      );
    });

    const empty = container.querySelector("[data-slot='empty-state']");
    expect(empty?.textContent).toContain("No open PRs across all repositories");
    expect(empty?.textContent).toContain("Try a different repository or PR state.");
    expect(empty?.className).not.toContain("border-dashed");
    expect(empty?.className).toContain("items-start");
  });
});
