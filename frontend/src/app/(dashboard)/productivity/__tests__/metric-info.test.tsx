import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { MetricInfo } from "../_components/metric-info";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DEF = "Days with at least one human prompt.";

let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
});

function popup(): HTMLElement | null {
  return document.querySelector<HTMLElement>("[data-slot=metric-info-content]");
}

describe("MetricInfo", () => {
  it("renders just the label when there is no definition", () => {
    act(() => root.render(<MetricInfo label="Active days" />));
    expect(host.textContent).toBe("Active days");
    expect(host.querySelector("button")).toBeNull();
  });

  it("gives the (i) an accessible name and description", () => {
    act(() => root.render(<MetricInfo label="Active days" description={DEF} />));
    const button = host.querySelector("button")!;
    expect(button.getAttribute("aria-label")).toBe("About Active days");
    const described = document.getElementById(button.getAttribute("aria-describedby")!);
    expect(described?.textContent).toBe(DEF);
  });

  it("shows the definition when the (i) is clicked or tapped", async () => {
    act(() => root.render(<MetricInfo label="Active days" description={DEF} />));
    expect(popup()).toBeNull();
    await act(async () => {
      host.querySelector("button")!.click();
    });
    expect(popup()?.textContent).toBe(DEF);
  });
});
