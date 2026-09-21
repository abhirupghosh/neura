import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

interface SurfaceProps {
  resourceFamilies: string[];
  defaultViewName?: string;
}

const renderedSurfaces: SurfaceProps[] = [];

vi.mock("@/components/database-views/DatabaseViewSurface", () => ({
  DatabaseViewSurface: (props: SurfaceProps) => {
    renderedSurfaces.push(props);
    return (
      <div
        data-testid="database-view-surface"
        data-families={props.resourceFamilies.join(",")}
      />
    );
  },
}));

vi.mock("next/link", () => ({
  default: ({
    children,
    ...rest
  }: { children: React.ReactNode } & Record<string, unknown>) => (
    <a {...(rest as Record<string, string>)}>{children}</a>
  ),
}));

import AllTranscriptsPage from "./page";

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

beforeEach(() => {
  renderedSurfaces.length = 0;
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

describe("AllTranscriptsPage", () => {
  it("renders the database-view primitive for telemetry and browser harness runs", async () => {
    await mount(<AllTranscriptsPage />);

    const surface = container.querySelector("[data-testid='database-view-surface']");
    expect(surface?.getAttribute("data-families")).toBe("telemetry_session,browser_run");
    expect(renderedSurfaces[0]).toMatchObject({
      resourceFamilies: ["telemetry_session", "browser_run"],
      defaultViewName: "Execution runs",
    });
    expect(container.textContent).toContain("All runs");
  });

  it("no longer surfaces a Graph link in the header", async () => {
    await mount(<AllTranscriptsPage />);

    expect(container.querySelector("a[href='/transcripts/graph']")).toBeNull();
  });
});
