/**
 * Regression tests for the invisible design-system URL/store bridge.
 *
 * The sidebar links to `/design-system`, which briefly renders this
 * component before the server redirect lands on `/design-system/catalog`.
 * `useSyncExternalStore` snapshots must be referentially stable during
 * that no-workspace state or React will treat the subscriber as changing
 * on every render.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

let mockPathname = "/design-system";
let mockSearch = "";
const mockReplace = vi.fn();

vi.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
  useRouter: () => ({ replace: mockReplace }),
  useSearchParams: () => new URLSearchParams(mockSearch),
}));

import {
  WorkbenchUrlSync,
} from "../workbench-url-sync";
import { resolveWorkspaceFromPath } from "../workspace-path";

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  mockPathname = "/design-system";
  mockSearch = "";
  mockReplace.mockClear();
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

describe("<WorkbenchUrlSync>", () => {
  it("does not enter an external-store update loop on the base design-system route", async () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});

    await act(async () => {
      root.render(<WorkbenchUrlSync />);
    });

    expect(resolveWorkspaceFromPath("/design-system")).toBeNull();
    expect(mockReplace).not.toHaveBeenCalled();
    expect(
      errorSpy.mock.calls
        .flat()
        .map((entry) => String(entry))
        .join("\n"),
    ).not.toMatch(/maximum update depth|getSnapshot should be cached/i);

    errorSpy.mockRestore();
  });
});
