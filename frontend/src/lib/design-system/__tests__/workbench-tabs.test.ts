/**
 * Unit tests for the workbench-tabs store + URL helpers (NEURA-543).
 *
 * These tests touch the singleton store directly so each test resets
 * it via `closeAll` to keep ordering deterministic.
 */
import { afterEach, describe, expect, it } from "vitest";

import {
  __workbenchTabsStore as store,
  decodeTabsParam,
  encodeTabsParam,
  hydrateWorkspaceTabs,
  readWorkspaceFromUrl,
  tabKey,
  workspaceSupportsResourceTabs,
  type OpenTab,
} from "../workbench-tabs";
import { WORKSPACE_ENTRIES } from "@/components/design-system/workbench/workspace-entries";

const WORKSPACE = "inspector" as const;

function tab(slug: string): OpenTab {
  return { kind: "component", key: slug, label: slug };
}

afterEach(() => {
  store.closeAll(WORKSPACE);
  store.closeAll("tokens");
  store.closeAll("code");
});

describe("workbench-tabs store", () => {
  it("opens and activates a tab", () => {
    store.open(WORKSPACE, tab("button"));
    const s = store.getWorkspace(WORKSPACE);
    expect(s.tabs.map((t) => t.key)).toEqual(["button"]);
    expect(s.activeKey).toBe("button");
  });

  it("dedupes same-key opens", () => {
    store.open(WORKSPACE, tab("button"));
    store.open(WORKSPACE, tab("button"));
    store.open(WORKSPACE, tab("card"));
    expect(store.getWorkspace(WORKSPACE).tabs.map((t) => t.key)).toEqual([
      "button",
      "card",
    ]);
  });

  it("updates the label on a re-open with the same key", () => {
    // Regression: the inspector first opens a component tab with the
    // slug as a provisional label, then re-opens with the human name
    // once metadata loads. The store used to ignore the second call
    // entirely, so the pill stayed on the slug forever.
    store.open(WORKSPACE, { kind: "component", key: "button", label: "button" });
    store.open(WORKSPACE, { kind: "component", key: "button", label: "Button" });
    const s = store.getWorkspace(WORKSPACE);
    expect(s.tabs).toHaveLength(1);
    expect(s.tabs[0]?.label).toBe("Button");
  });

  it("activates the right neighbour when closing the active tab", () => {
    store.open(WORKSPACE, tab("button"));
    store.open(WORKSPACE, tab("card"));
    store.open(WORKSPACE, tab("avatar"));
    store.activate(WORKSPACE, "card");
    store.close(WORKSPACE, "card");
    const s = store.getWorkspace(WORKSPACE);
    expect(s.tabs.map((t) => t.key)).toEqual(["button", "avatar"]);
    expect(s.activeKey).toBe("avatar"); // neighbour to the right
  });

  it("falls back to the left neighbour when closing the rightmost tab", () => {
    store.open(WORKSPACE, tab("button"));
    store.open(WORKSPACE, tab("card"));
    store.activate(WORKSPACE, "card");
    store.close(WORKSPACE, "card");
    expect(store.getWorkspace(WORKSPACE).activeKey).toBe("button");
  });

  it("activeKey becomes null when the last tab closes", () => {
    store.open(WORKSPACE, tab("button"));
    store.close(WORKSPACE, "button");
    const s = store.getWorkspace(WORKSPACE);
    expect(s.tabs).toEqual([]);
    expect(s.activeKey).toBeNull();
  });

  it("activate is a no-op for unknown keys", () => {
    store.open(WORKSPACE, tab("button"));
    store.activate(WORKSPACE, "nonexistent");
    expect(store.getWorkspace(WORKSPACE).activeKey).toBe("button");
  });

  it("workspaces are isolated", () => {
    store.open(WORKSPACE, tab("button"));
    store.open("tokens", {
      kind: "token",
      key: "color:primary-500",
      label: "primary-500",
      family: "color",
      name: "primary-500",
    });
    expect(store.getWorkspace(WORKSPACE).tabs).toHaveLength(1);
    expect(store.getWorkspace("tokens").tabs).toHaveLength(1);
    expect(store.getWorkspace(WORKSPACE).tabs[0]?.key).toBe("button");
    expect(store.getWorkspace("tokens").tabs[0]?.key).toBe("color:primary-500");
  });
});

describe("tabKey", () => {
  it("formats keys per discriminator", () => {
    expect(tabKey("component", { slug: "button" })).toBe("button");
    expect(tabKey("token", { family: "color", name: "primary-500" })).toBe(
      "color:primary-500",
    );
    expect(tabKey("section", { slug: "hero" })).toBe("section:hero");
    expect(tabKey("storybook", { slug: "button" })).toBe("sb:button");
    expect(tabKey("code", { slug: "button", language: "jsx" })).toBe("code:button:jsx");
  });
});

describe("URL encoding", () => {
  it("round-trips a component tab list", () => {
    const tabs: OpenTab[] = [
      { kind: "component", key: "button", label: "Button" },
      { kind: "component", key: "card", label: "Card" },
    ];
    const encoded = encodeTabsParam(tabs);
    const decoded = decodeTabsParam(encoded);
    expect(decoded).toEqual(tabs);
  });

  it("round-trips a mixed-kind tab list", () => {
    const tabs: OpenTab[] = [
      { kind: "component", key: "button", label: "Button" },
      {
        kind: "token",
        key: "color:primary-500",
        label: "color/primary-500",
        family: "color",
        name: "primary-500",
      },
      {
        kind: "code",
        key: "code:button:jsx",
        label: "Button.jsx",
        componentSlug: "button",
        language: "jsx",
      },
    ];
    const encoded = encodeTabsParam(tabs);
    const decoded = decodeTabsParam(encoded);
    expect(decoded).toEqual(tabs);
  });

  it("survives labels with commas and pipes", () => {
    const tabs: OpenTab[] = [
      {
        kind: "component",
        key: "button",
        label: "Button, primary | hover",
      },
    ];
    const decoded = decodeTabsParam(encodeTabsParam(tabs));
    expect(decoded[0]?.label).toBe("Button, primary | hover");
  });

  it("drops malformed entries silently", () => {
    expect(decodeTabsParam("garbage")).toEqual([]);
    expect(decodeTabsParam("component|")).toEqual([]);
    expect(decodeTabsParam("code|code:button|x")).toEqual([]); // missing language
  });

  it("decodes empty / nullish to empty list", () => {
    expect(decodeTabsParam(null)).toEqual([]);
    expect(decodeTabsParam(undefined)).toEqual([]);
    expect(decodeTabsParam("")).toEqual([]);
  });
});

describe("readWorkspaceFromUrl", () => {
  it("falls back to the first tab when active is unknown", () => {
    const params = new URLSearchParams();
    params.set(
      "tabs",
      encodeTabsParam([
        { kind: "component", key: "button", label: "Button" },
        { kind: "component", key: "card", label: "Card" },
      ]),
    );
    params.set("active", "nonexistent");
    const { activeKey } = readWorkspaceFromUrl(WORKSPACE, params);
    expect(activeKey).toBe("button");
  });

  it("returns null active when no tabs", () => {
    const { tabs, activeKey } = readWorkspaceFromUrl(
      WORKSPACE,
      new URLSearchParams(),
    );
    expect(tabs).toEqual([]);
    expect(activeKey).toBeNull();
  });
});

describe("hydrateWorkspaceTabs", () => {
  it("replaces state with the supplied tabs", () => {
    store.open(WORKSPACE, tab("button"));
    hydrateWorkspaceTabs(
      WORKSPACE,
      [tab("avatar"), tab("badge")],
      "badge",
    );
    const s = store.getWorkspace(WORKSPACE);
    expect(s.tabs.map((t) => t.key)).toEqual(["avatar", "badge"]);
    expect(s.activeKey).toBe("badge");
  });

  it("is idempotent when state matches", () => {
    hydrateWorkspaceTabs(WORKSPACE, [tab("button")], "button");
    const first = store.getWorkspace(WORKSPACE);
    hydrateWorkspaceTabs(WORKSPACE, [tab("button")], "button");
    const second = store.getWorkspace(WORKSPACE);
    expect(first).toBe(second); // referential equality
  });
});

describe("workspaceSupportsResourceTabs", () => {
  it("marks resource-bearing workspaces", () => {
    expect(workspaceSupportsResourceTabs("inspector")).toBe(true);
    expect(workspaceSupportsResourceTabs("tokens")).toBe(true);
    expect(workspaceSupportsResourceTabs("code")).toBe(true);
  });
  it("marks single-surface workspaces as unsupported", () => {
    expect(workspaceSupportsResourceTabs("graph")).toBe(false);
    expect(workspaceSupportsResourceTabs("docs")).toBe(false);
    expect(workspaceSupportsResourceTabs("table")).toBe(false);
  });
});

describe("WORKSPACE_ENTRIES (workspace tab strip)", () => {
  // NEURA-542 follow-up: the strip used to advertise `shotgun`, `code`,
  // and `storybook` as their own workspaces, but those routes don't
  // exist under `app/(dashboard)/design-system/` — clicking the pill
  // would 404. They are valid `OpenTab` kinds (per-resource tabs opened
  // from the Inspector / Catalog) but NOT lenses with their own page.
  // Keep the negative assertion here so any future re-introduction has
  // to update both the routes and this test.
  const phantomWorkspaces = ["shotgun", "code", "storybook"] as const;

  it.each(phantomWorkspaces)(
    "does not advertise the phantom %s workspace",
    (id) => {
      expect(WORKSPACE_ENTRIES.find((e) => e.id === id)).toBeUndefined();
      expect(WORKSPACE_ENTRIES.find((e) => e.href === `/design-system/${id}`)).toBeUndefined();
    },
  );

  it("only lists workspaces that have a matching route", () => {
    // Mirror of `app/(dashboard)/design-system/<dir>/` — kept in sync
    // by hand because spinning up `fs` reads in vitest jsdom isn't
    // worth the complexity for a 9-entry list.
    const realRoutes = new Set([
      "catalog",
      "inspector",
      "screens",
      "tokens",
      "sequences",
      "graph",
      "docs",
      "table",
    ]);
    for (const entry of WORKSPACE_ENTRIES) {
      expect(realRoutes.has(entry.id)).toBe(true);
      expect(entry.href).toBe(`/design-system/${entry.id}`);
    }
  });
});
