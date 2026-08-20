import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

vi.mock("./code-space-3d", () => ({
  CodeSpace3D: ({
    sessionId,
    repoKey,
    fill,
  }: {
    sessionId?: string;
    repoKey?: string;
    fill?: boolean;
  }) => (
    <div
      data-testid="code-space-3d"
      data-session={sessionId ?? ""}
      data-repo={repoKey ?? ""}
      data-fill={fill ? "1" : "0"}
    />
  ),
}));

vi.mock("next/link", () => ({
  default: ({
    children,
    href,
  }: {
    children: React.ReactNode;
    href: string;
  }) => <a href={href}>{children}</a>,
}));

import { TelemetryGraphPage } from "./graph-page";

describe("TelemetryGraphPage", () => {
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

  it("hosts the city full-bleed with a back link", async () => {
    await act(async () => {
      root.render(
        <TelemetryGraphPage
          backHref="/transcripts/s1"
          backLabel="Back to transcript"
          title="Graph · s1"
          sessionId="s1"
        />,
      );
    });
    expect(container.querySelector("[data-testid='telemetry-graph-page']")).toBeTruthy();
    const city = container.querySelector("[data-testid='code-space-3d']");
    expect(city?.getAttribute("data-session")).toBe("s1");
    expect(city?.getAttribute("data-fill")).toBe("1");
    const back = container.querySelector("a[href='/transcripts/s1']");
    expect(back?.textContent).toContain("Back to transcript");
  });
});
