import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, describe, expect, it } from "vitest";
import { createAgent } from "@ui-sdk/react/agent";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

describe("ui agent bridge", () => {
  let root: Root | null = null;
  let host: HTMLDivElement | null = null;

  afterEach(() => {
    root?.unmount();
    host?.remove();
    root = null;
    host = null;
  });

  it("finds a named field and button, then sets the field", async () => {
    const agent = createAgent();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);

    await act(async () => {
      root?.render(
        <>
          <Input aria-label="Project name" defaultValue="Apollo" />
          <Button>Save project</Button>
        </>,
      );
    });

    const components = agent
      .snapshot()
      .filter((entry) => !entry.offPage && entry.component !== "more");
    const labels = components.map((entry) => entry.label);
    expect(labels).toContain("Project name");
    expect(labels).toContain("Save project");

    const result = await agent.act({
      steps: [{ ref: "Project name", action: "setValue", args: ["Atlas"] }],
    });
    expect(result.ok, result.error?.message).toBe(true);
    const field = host.querySelector("input");
    expect(field?.value).toBe("Atlas");
  });

  it("refuses a confirmed press", async () => {
    const agent = createAgent({ allow: (step) => !step.confirm });
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);

    await act(async () => {
      root?.render(
        <Button data-agent-confirm="Deletes the project">Delete forever</Button>,
      );
    });

    const result = await agent.act({
      steps: [{ ref: "Delete forever", action: "press" }],
    });
    expect(result.ok).toBe(false);
  });
});
