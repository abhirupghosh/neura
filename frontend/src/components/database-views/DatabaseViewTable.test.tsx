import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { DatabaseViewTable } from "./DatabaseViewTable";

// React 19 only flushes updates synchronously inside `act()` when this flag is
// set. `vitest.config.ts` declares no `setupFiles`, so without it every `act()`
// call below is a no-op wrapper: state set inside it (e.g. the Base UI
// `Menu` open flag) never commits and the menu content is never
// portalled into `document.body`. Scoped to this file on purpose — flipping it
// globally would turn silent act warnings into failures across the rest of the
// suite.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

import type {
  DatabaseFieldDefinition,
  DatabaseRow,
  DatabaseSavedView,
} from "@/lib/api/database-views";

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

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

function field(
  slug: string,
  label: string,
  overrides: Partial<DatabaseFieldDefinition> = {},
): DatabaseFieldDefinition {
  return {
    slug,
    label,
    resource_family: overrides.resource_family ?? "common",
    value_type: overrides.value_type ?? "text",
    source_path: overrides.source_path ?? `normalized.${slug}`,
    filter_ops: overrides.filter_ops ?? ["eq", "contains", "is_empty"],
    sort_allowed: overrides.sort_allowed ?? true,
    group_allowed: overrides.group_allowed ?? false,
    display_default: overrides.display_default ?? false,
    edit_policy: overrides.edit_policy ?? "readonly",
    computed: overrides.computed ?? false,
    project_scope_required: overrides.project_scope_required ?? false,
  };
}

const FIELDS: DatabaseFieldDefinition[] = [
  field("resource", "Resource", {
    value_type: "enum",
    display_default: true,
    group_allowed: true,
  }),
  field("name_or_id", "Name", { display_default: true }),
  field("status", "Status", {
    value_type: "enum",
    display_default: true,
    group_allowed: true,
  }),
  field("cost_usd", "Cost", { value_type: "currency" }),
  field("annotation:field-text", "Review Note", {
    resource_family: "code_session",
    edit_policy: "annotation",
  }),
];

const VIEWS: DatabaseSavedView[] = [
  {
    id: "personal-view",
    scope: "personal",
    project_id: null,
    owner_user_id: "u1",
    name: "Mine",
    description: "",
    resource_families: ["code_session"],
    filters: {},
    sorts: [],
    grouping: {},
    display: {},
    layout: "table",
  },
  {
    id: "project-view",
    scope: "project",
    project_id: "p1",
    owner_user_id: null,
    name: "Failed runs",
    description: "",
    resource_families: ["code_session", "browser_run"],
    filters: { field: "status", op: "eq", value: "failed" },
    sorts: [{ field: "status", direction: "asc" }],
    grouping: {},
    display: { visible_fields: ["status", "name_or_id"] },
    layout: "table",
  },
];

const ROW: DatabaseRow = {
  id: "code_session:cs1",
  resource_family: "code_session",
  resource_id: "cs1",
  project_id: "p1",
  values: {
    resource: "Code Session",
    name_or_id: "cs1",
    status: "running",
    cost_usd: 1.23,
    "annotation:field-text": "Needs review",
  },
  annotations: { "field-text": "Needs review" },
};

const ROW_FAILED: DatabaseRow = {
  id: "code_session:cs2",
  resource_family: "code_session",
  resource_id: "cs2",
  project_id: "p1",
  values: {
    resource: "Code Session",
    name_or_id: "cs2",
    status: "failed",
    cost_usd: 4.5,
  },
};

/** A saved view already grouped by status, for grouped-render coverage. */
const GROUPED_VIEW: DatabaseSavedView = {
  id: "grouped-view",
  scope: "personal",
  project_id: null,
  owner_user_id: "u1",
  name: "By status",
  description: "",
  resource_families: ["code_session"],
  filters: {},
  sorts: [],
  grouping: { field: "status" },
  display: {},
  layout: "table",
};

function clickButton(label: string): void {
  const button = Array.from(document.body.querySelectorAll("button")).find(
    (item) => item.getAttribute("aria-label") === label || item.textContent?.includes(label),
  );
  if (!button) throw new Error(`button not found: ${label}`);
  act(() => {
    button.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  });
}

function findButtons(label: string): HTMLButtonElement[] {
  return Array.from(document.body.querySelectorAll("button")).filter(
    (item) => item.getAttribute("aria-label") === label || item.textContent?.includes(label),
  );
}

/** Click a button by label scoped to the first element matching a test id. */
function clickButtonIn(testId: string, label: string): void {
  const scope = document.body.querySelector(`[data-testid="${testId}"]`);
  if (!scope) throw new Error(`container not found: ${testId}`);
  const button = Array.from(scope.querySelectorAll("button")).find(
    (item) => item.getAttribute("aria-label") === label || item.textContent?.includes(label),
  );
  if (!button) throw new Error(`button not found in ${testId}: ${label}`);
  act(() => {
    button.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  });
}

function changeInput(label: string, value: string): void {
  const input = Array.from(document.body.querySelectorAll("input")).find(
    (item) => item.getAttribute("aria-label") === label,
  ) as HTMLInputElement | undefined;
  if (!input) throw new Error(`input not found: ${label}`);
  const valueSetter = Object.getOwnPropertyDescriptor(
    window.HTMLInputElement.prototype,
    "value",
  )?.set;
  act(() => {
    valueSetter?.call(input, value);
    input.dispatchEvent(new InputEvent("input", { bubbles: true }));
    input.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
  });
}

/** Opens the active-tab `⋯` dropdown (Base UI opens on pointerdown). */
function openViewMenu(): void {
  const trigger = document.body.querySelector(
    '[data-testid="database-view-menu-trigger"]',
  ) as HTMLButtonElement | null;
  if (!trigger) throw new Error("view menu trigger not found");
  act(() => {
    trigger.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, button: 0 }));
    trigger.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, button: 0 }));
    trigger.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  });
}

/** Selects a Base UI menu item by test id (`Menu.Item` selects on click). */
function selectMenuItem(testId: string): void {
  const item = document.body.querySelector(`[data-testid="${testId}"]`) as HTMLElement | null;
  if (!item) throw new Error(`menu item not found: ${testId}`);
  act(() => {
    item.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, button: 0 }));
    item.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, button: 0 }));
    item.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  });
}

/** Clicks an element by exact data-testid (used for dialog action buttons). */
function clickTestId(testId: string): void {
  const node = document.body.querySelector(`[data-testid="${testId}"]`) as HTMLElement | null;
  if (!node) throw new Error(`element not found: ${testId}`);
  act(() => {
    node.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  });
}

describe("DatabaseViewTable", () => {
  it("infers default columns and separates personal/project saved views", async () => {
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session", "browser_run"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={VIEWS}
        activeViewId="personal-view"
      />,
    );

    expect(container.textContent).toContain("Resource");
    expect(container.textContent).toContain("Name");
    expect(container.textContent).toContain("Status");
    expect(container.textContent).not.toContain("Cost");
    expect(container.querySelector('[role="tab"][aria-selected="true"]')?.textContent).toContain(
      "Mine",
    );
    expect(container.textContent).toContain("Failed runs");
    expect(container.textContent).toContain("Shared");
  });

  it("emits display overrides when a field is toggled", async () => {
    const onConfigChange = vi.fn();
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={VIEWS}
        activeViewId="personal-view"
        onConfigChange={onConfigChange}
      />,
    );

    clickButton("Properties");
    const costCheckbox = Array.from(document.body.querySelectorAll("label")).find((label) =>
      label.textContent?.includes("Cost"),
    )!.querySelector("input")!;
    act(() => {
      costCheckbox.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    expect(onConfigChange).toHaveBeenCalled();
    const latest = onConfigChange.mock.calls.at(-1)![0];
    expect(latest.display.visible_fields).toContain("cost_usd");
  });

  it("emits filter, sort, and group config changes", async () => {
    const onConfigChange = vi.fn();
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={VIEWS}
        activeViewId="personal-view"
        onConfigChange={onConfigChange}
      />,
    );

    clickButton("Filters");
    clickButton("Add filter Resource");
    expect(onConfigChange.mock.calls.at(-1)![0].filters.field).toBe("resource");
    expect(onConfigChange.mock.calls.at(-1)![0].filters.value).toBe("Code Session");
    expect(document.body.textContent).toContain("Resource is Code Session");

    clickButton("Sort");
    clickButton("Add sort Resource");
    expect(onConfigChange.mock.calls.at(-1)![0].sorts[0]).toEqual({
      field: "resource",
      direction: "asc",
    });

    clickButton("Group");
    clickButton("Group field");
    clickButton("Status");
    expect(onConfigChange.mock.calls.at(-1)![0].grouping).toEqual({ field: "status" });
  });

  it("emits saved-view selection changes", async () => {
    const onViewChange = vi.fn();
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={VIEWS}
        activeViewId="personal-view"
        onViewChange={onViewChange}
      />,
    );

    clickButton("Failed runs");

    expect(onViewChange).toHaveBeenCalledWith("project-view");
  });

  it("reorders visible columns from the Properties reorder list", async () => {
    const onConfigChange = vi.fn();
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={VIEWS}
        activeViewId="personal-view"
        onConfigChange={onConfigChange}
      />,
    );

    clickButton("Properties");
    // The reorder list mirrors the visible default columns in display order.
    const items = Array.from(
      document.body.querySelectorAll('[data-testid="database-column-reorder-item"]'),
    ).map((node) => node.getAttribute("data-slug"));
    expect(items).toEqual(["resource", "name_or_id", "status"]);

    // Moving "name_or_id" up swaps it ahead of "resource" in field_order.
    clickButton("Move Name up");
    const latest = onConfigChange.mock.calls.at(-1)![0];
    expect(latest.display.field_order).toEqual(["name_or_id", "resource", "status"]);

    // The flat table re-renders headers in the new order.
    const headerText = Array.from(document.body.querySelectorAll("th"))
      .map((th) => th.textContent?.trim())
      .filter(Boolean);
    expect(headerText.slice(0, 2)).toEqual(["Name", "Resource"]);
  });

  it("persists a column width from the header resize handle", async () => {
    const onConfigChange = vi.fn();
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={VIEWS}
        activeViewId="personal-view"
        onConfigChange={onConfigChange}
      />,
    );

    // Double-click resets to the default width, exercising the persisted path
    // without needing synthetic pointer-drag geometry in happy-dom.
    const handle = document.body.querySelector(
      '[data-testid="database-column-resize"]',
    ) as HTMLButtonElement;
    expect(handle).not.toBeNull();
    act(() => {
      handle.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
    });
    const latest = onConfigChange.mock.calls.at(-1)![0];
    // First visible column is "resource"; the default width lands in field_widths.
    expect(latest.display.field_widths.resource).toBe(180);
  });

  it("widens a column via the keyboard resize handle", async () => {
    const onConfigChange = vi.fn();
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={VIEWS}
        activeViewId="personal-view"
        onConfigChange={onConfigChange}
      />,
    );

    const handle = document.body.querySelector(
      '[data-testid="database-column-resize"]',
    ) as HTMLButtonElement;
    act(() => {
      handle.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }));
    });
    const latest = onConfigChange.mock.calls.at(-1)![0];
    // Default 180 + 8px step.
    expect(latest.display.field_widths.resource).toBe(188);
  });

  it("shows an Edited indicator and wires Save/Reset", async () => {
    const onSaveEdits = vi.fn();
    const onResetEdits = vi.fn();
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={VIEWS}
        activeViewId="personal-view"
        isEdited
        onSaveEdits={onSaveEdits}
        onResetEdits={onResetEdits}
      />,
    );

    expect(document.body.querySelector('[data-testid="database-view-edited"]')).not.toBeNull();
    clickButton("Save view edits");
    expect(onSaveEdits).toHaveBeenCalled();
    clickButton("Discard view edits");
    expect(onResetEdits).toHaveBeenCalled();
  });

  it("renames the active view through the tab menu dialog", async () => {
    const onRenameView = vi.fn();
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={VIEWS}
        activeViewId="personal-view"
        onRenameView={onRenameView}
      />,
    );

    openViewMenu();
    selectMenuItem("database-view-rename");
    changeInput("View name", "Renamed view");
    clickTestId("database-view-rename-save");

    expect(onRenameView).toHaveBeenCalledWith(
      expect.objectContaining({ id: "personal-view" }),
      "Renamed view",
    );
  });

  it("duplicates the active view from the tab menu", async () => {
    const onDuplicateView = vi.fn();
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={VIEWS}
        activeViewId="personal-view"
        onDuplicateView={onDuplicateView}
      />,
    );

    openViewMenu();
    selectMenuItem("database-view-duplicate");
    expect(onDuplicateView).toHaveBeenCalledWith(
      expect.objectContaining({ id: "personal-view" }),
    );
  });

  it("confirms before deleting the active view", async () => {
    const onDeleteView = vi.fn();
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={VIEWS}
        activeViewId="personal-view"
        onDeleteView={onDeleteView}
      />,
    );

    openViewMenu();
    selectMenuItem("database-view-delete");
    // Delete is gated behind a confirmation dialog — nothing fires yet.
    expect(onDeleteView).not.toHaveBeenCalled();
    clickTestId("database-view-delete-confirm");
    expect(onDeleteView).toHaveBeenCalledWith(
      expect.objectContaining({ id: "personal-view" }),
    );
  });

  it("offers Reset to shared default only for overridden project views", async () => {
    const onResetOverride = vi.fn();
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session", "browser_run"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={VIEWS}
        activeViewId="project-view"
        projectViewsAllowed
        hasOverride
        onResetOverride={onResetOverride}
      />,
    );

    openViewMenu();
    selectMenuItem("database-view-reset-override");
    expect(onResetOverride).toHaveBeenCalledWith(
      expect.objectContaining({ id: "project-view" }),
    );
  });

  it("lets enum filter values be picked from valid row values", async () => {
    const onConfigChange = vi.fn();
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={VIEWS}
        activeViewId="personal-view"
        onConfigChange={onConfigChange}
      />,
    );

    clickButton("Filters");
    clickButton("Add filter Status");
    clickButton("Filter value");
    clickButton("running");

    expect(onConfigChange.mock.calls.at(-1)![0].filters).toEqual({
      field: "status",
      op: "eq",
      value: "running",
    });
    expect(document.body.textContent).toContain("Status is running");
  });

  it("opens the row drawer and requests lazy evidence", async () => {
    const onRowEvidenceLoad = vi.fn();
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={VIEWS}
        activeViewId="personal-view"
        evidenceByRowId={{
          "code_session:cs1": {
            resource_family: "code_session",
            resource_id: "cs1",
            row: { status: "running" },
            events: [{ seq: 0, type: "started" }],
          },
        }}
        onRowEvidenceLoad={onRowEvidenceLoad}
      />,
    );

    clickButton("Open row detail");

    expect(onRowEvidenceLoad).toHaveBeenCalledWith(ROW);
    // The Sheet portals into document.body; the drawer body still carries the
    // preserved data-testid and renders the timeline event label.
    const drawer = document.body.querySelector('[data-testid="database-row-drawer"]');
    expect(drawer).not.toBeNull();
    expect(drawer!.textContent).toContain("started");
  });

  it("edits annotation values from the row drawer", async () => {
    const onAnnotationValueChange = vi.fn();
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={VIEWS}
        activeViewId="personal-view"
        onAnnotationValueChange={onAnnotationValueChange}
      />,
    );

    clickButton("Properties");
    const noteCheckbox = Array.from(document.body.querySelectorAll("label")).find((label) =>
      label.textContent?.includes("Review Note"),
    )!.querySelector("input")!;
    act(() => {
      noteCheckbox.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    clickButton("Open row detail");
    changeInput("Edit Review Note", "Ready to ship");

    expect(onAnnotationValueChange).toHaveBeenCalledWith(
      ROW,
      expect.objectContaining({ slug: "annotation:field-text" }),
      "Ready to ship",
    );
  });

  it("emits annotation field creation drafts from the field picker", async () => {
    const onCreateAnnotationField = vi.fn().mockResolvedValue(undefined);
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={VIEWS}
        activeViewId="personal-view"
        onCreateAnnotationField={onCreateAnnotationField}
      />,
    );

    clickButton("Properties");
    changeInput("Annotation field label", "QA Note");
    clickButton("Add annotation field");
    await act(async () => {
      await Promise.resolve();
    });

    expect(onCreateAnnotationField).toHaveBeenCalledWith({
      scope: "personal",
      resource_family: "code_session",
      label: "QA Note",
      value_type: "text",
    });
  });

  it("parses a flat {and:[...]} saved-view filter for backward compatibility", async () => {
    const flatView: DatabaseSavedView = {
      ...VIEWS[0],
      filters: {
        and: [
          { field: "status", op: "eq", value: "running" },
          { field: "resource", op: "eq", value: "Code Session" },
        ],
      },
    };
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={[flatView]}
        activeViewId={flatView.id}
      />,
    );

    // Both legacy leaves render as readable chips in the active query bar.
    expect(document.body.textContent).toContain("Status is running");
    expect(document.body.textContent).toContain("Resource is Code Session");
    // The toolbar count reflects two parsed leaves.
    expect(findButtons("Filters")[0]?.textContent).toContain("2");
  });

  it("builds a nested OR group and the all/any toggle rewrites the joiner", async () => {
    const onConfigChange = vi.fn();
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={VIEWS}
        activeViewId="personal-view"
        onConfigChange={onConfigChange}
      />,
    );

    clickButton("Filters");
    // Seed a top-level condition, then nest a group with two conditions.
    clickButton("Add filter Status");
    clickButton("Add group");
    // Add a second condition inside the nested group and flip it to "Any" (OR).
    clickButtonIn("filter-nested-group", "Add condition");
    clickButtonIn("filter-nested-group", "Any");

    const filters = onConfigChange.mock.calls.at(-1)![0].filters;
    expect(Array.isArray(filters.and)).toBe(true);
    // One top-level leaf plus one nested OR group with two leaves.
    const orGroup = filters.and.find((node: Record<string, unknown>) => "or" in node);
    expect(orGroup).toBeTruthy();
    expect(Array.isArray(orGroup.or)).toBe(true);
    expect(orGroup.or.length).toBe(2);

    // The query bar prefixes OR-group leaves with an "Any of" pill.
    expect(document.body.textContent).toContain("Any of");
  });

  it("removes a nested group when its last condition is removed", async () => {
    const onConfigChange = vi.fn();
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={VIEWS}
        activeViewId="personal-view"
        onConfigChange={onConfigChange}
      />,
    );

    clickButton("Filters");
    clickButton("Add filter Status");
    clickButton("Add group"); // nested group with one default leaf

    // Remove the single condition inside the group; the group should prune away.
    clickButtonIn("filter-nested-group", "Remove filter");

    const filters = onConfigChange.mock.calls.at(-1)![0].filters;
    // Only the surviving top-level leaf remains, serialized flat.
    expect(filters.field).toBe("status");
    expect(filters.and).toBeUndefined();
  });

  it("sources value-picker options from server facets when provided", async () => {
    const onConfigChange = vi.fn();
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={VIEWS}
        activeViewId="personal-view"
        facets={{
          status: [
            { value: "queued", label: "queued", count: 7 },
            { value: "failed", label: "failed", count: 3 },
          ],
        }}
        onConfigChange={onConfigChange}
      />,
    );

    clickButton("Filters");
    clickButton("Add filter Status");
    clickButton("Filter value");

    // The picker shows the server facet labels (not just the single loaded row value).
    expect(document.body.textContent).toContain("queued");
    expect(document.body.textContent).toContain("failed");

    clickButton("queued");
    expect(onConfigChange.mock.calls.at(-1)![0].filters).toEqual({
      field: "status",
      op: "eq",
      value: "queued",
    });
  });

  it("removes a chip and prunes empty groups from the query bar", async () => {
    const onConfigChange = vi.fn();
    const seededView: DatabaseSavedView = {
      ...VIEWS[0],
      filters: {
        and: [
          { field: "status", op: "eq", value: "running" },
          { or: [{ field: "resource", op: "eq", value: "Code Session" }] },
        ],
      },
    };
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={[seededView]}
        activeViewId={seededView.id}
        onConfigChange={onConfigChange}
      />,
    );

    // Remove the chip belonging to the single-leaf OR group.
    clickButton("Remove Resource is Code Session");

    const filters = onConfigChange.mock.calls.at(-1)![0].filters;
    // The now-empty OR group is pruned; only the status leaf remains (flat).
    expect(filters.field).toBe("status");
    expect(filters.and).toBeUndefined();
    expect(filters.or).toBeUndefined();
  });
});

function groupHeaders(): HTMLElement[] {
  return Array.from(
    document.body.querySelectorAll('[data-testid="database-group-header"] button'),
  ) as HTMLElement[];
}

describe("DatabaseViewTable grouped rendering", () => {
  it("renders sticky group headers with server counts and partitions rows", async () => {
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW, ROW_FAILED]}
        savedViews={[GROUPED_VIEW]}
        activeViewId="grouped-view"
        groups={[
          { field: "status", value: "running", count: 5 },
          { field: "status", value: "failed", count: 2 },
        ]}
      />,
    );

    const headers = groupHeaders();
    expect(headers).toHaveLength(2);
    // Header order + counts come from the server `groups`.
    expect(headers[0].textContent).toContain("running");
    expect(headers[0].textContent).toContain("5");
    expect(headers[1].textContent).toContain("failed");
    expect(headers[1].textContent).toContain("2");
    // Both partitioned rows render under their headers.
    expect(document.body.querySelectorAll('[data-testid="database-row"]').length).toBe(2);
  });

  it("collapses and expands a group when its header is clicked", async () => {
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW, ROW_FAILED]}
        savedViews={[GROUPED_VIEW]}
        activeViewId="grouped-view"
        groups={[
          { field: "status", value: "running", count: 1 },
          { field: "status", value: "failed", count: 1 },
        ]}
      />,
    );

    expect(document.body.querySelectorAll('[data-testid="database-row"]').length).toBe(2);
    const [runningHeader] = groupHeaders();
    expect(runningHeader.getAttribute("aria-expanded")).toBe("true");

    act(() => {
      runningHeader.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    // The running row is hidden; the failed row remains.
    expect(groupHeaders()[0].getAttribute("aria-expanded")).toBe("false");
    expect(document.body.querySelectorAll('[data-testid="database-row"]').length).toBe(1);

    act(() => {
      groupHeaders()[0].dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(document.body.querySelectorAll('[data-testid="database-row"]').length).toBe(2);
  });

  it("honors the Hide empty groups display toggle", async () => {
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={[GROUPED_VIEW]}
        activeViewId="grouped-view"
        groups={[
          { field: "status", value: "running", count: 3 },
          { field: "status", value: "queued", count: 0 },
        ]}
      />,
    );

    // Default hides the zero-count "queued" group (no page rows for it).
    expect(groupHeaders().map((h) => h.textContent)).toHaveLength(1);
    expect(document.body.textContent).toContain("running");
    expect(document.body.textContent).not.toContain("queued");

    // Turning the toggle off surfaces the empty group from the server summary.
    clickButton("Display");
    const hideEmpty = Array.from(document.body.querySelectorAll("input")).find(
      (item) => item.getAttribute("aria-label") === "Hide empty groups",
    ) as HTMLInputElement;
    expect(hideEmpty.checked).toBe(true);
    act(() => {
      hideEmpty.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    expect(document.body.textContent).toContain("queued");
  });
});

describe("DatabaseViewTable board layout", () => {
  it("switches to board layout and renders a column per group", async () => {
    const onConfigChange = vi.fn();
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW, ROW_FAILED]}
        savedViews={[GROUPED_VIEW]}
        activeViewId="grouped-view"
        groups={[
          { field: "status", value: "running", count: 1 },
          { field: "status", value: "failed", count: 1 },
        ]}
        onConfigChange={onConfigChange}
      />,
    );

    clickButton("Board layout");
    expect(onConfigChange.mock.calls.at(-1)![0].layout).toBe("board");

    expect(document.body.querySelector('[data-testid="database-board"]')).not.toBeNull();
    const columns = document.body.querySelectorAll('[data-testid="database-board-column"]');
    expect(columns.length).toBe(2);
    const cards = document.body.querySelectorAll('[data-testid="database-board-card"]');
    expect(cards.length).toBe(2);
  });

  it("opens the row drawer when a board card is clicked", async () => {
    const onRowEvidenceLoad = vi.fn();
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={[GROUPED_VIEW]}
        activeViewId="grouped-view"
        groups={[{ field: "status", value: "running", count: 1 }]}
        onRowEvidenceLoad={onRowEvidenceLoad}
      />,
    );

    clickButton("Board layout");
    const card = document.body.querySelector(
      '[data-testid="database-board-card"]',
    ) as HTMLButtonElement;
    act(() => {
      card.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    expect(onRowEvidenceLoad).toHaveBeenCalledWith(ROW);
    expect(document.body.querySelector('[data-testid="database-row-drawer"]')).not.toBeNull();
  });

  it("falls back to the first groupable field and prompts when none is set on board", async () => {
    const onConfigChange = vi.fn();
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW, ROW_FAILED]}
        savedViews={VIEWS}
        activeViewId="personal-view"
        groups={[]}
        onConfigChange={onConfigChange}
      />,
    );

    // Personal view has no grouping; switching to board seeds the first
    // groupable field (resource precedes status in FIELDS) so the board renders.
    clickButton("Board layout");
    const latest = onConfigChange.mock.calls.at(-1)![0];
    expect(latest.layout).toBe("board");
    expect(latest.grouping).toEqual({ field: "resource" });
    expect(document.body.querySelector('[data-testid="database-board"]')).not.toBeNull();
  });

  it("shows the choose-a-field prompt on board when no groupable field exists", async () => {
    const ungroupableFields: DatabaseFieldDefinition[] = [
      field("name_or_id", "Name", { display_default: true }),
      field("cost_usd", "Cost", { value_type: "currency", display_default: true }),
    ];
    const boardView: DatabaseSavedView = {
      ...GROUPED_VIEW,
      grouping: {},
      layout: "board",
    };
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={ungroupableFields}
        rows={[ROW]}
        savedViews={[boardView]}
        activeViewId={boardView.id}
        groups={[]}
      />,
    );

    expect(document.body.querySelector('[data-testid="database-board-prompt"]')).not.toBeNull();
    expect(document.body.textContent).toContain("Choose a field to group by");
  });
});

const BROWSER_ROW: DatabaseRow = {
  id: "browser_run:br1",
  resource_family: "browser_run",
  resource_id: "br1",
  project_id: "p1",
  values: { resource: "Browser Run", name_or_id: "br1", status: "failed" },
};

const BROWSER_VIEW: DatabaseSavedView = {
  ...VIEWS[0],
  id: "browser-view",
  resource_families: ["browser_run"],
};

const CODE_VIEW: DatabaseSavedView = {
  ...VIEWS[0],
  id: "code-view",
  resource_families: ["code_session"],
};

function drawer(): HTMLElement | null {
  return document.body.querySelector('[data-testid="database-row-drawer"]');
}

describe("RowEvidence drawer surface", () => {
  it("renders browser-run recording/screenshot paths and a formatted error (not raw JSON)", async () => {
    await mount(
      <DatabaseViewTable
        resourceFamilies={["browser_run"]}
        fieldCatalog={FIELDS}
        rows={[BROWSER_ROW]}
        savedViews={[BROWSER_VIEW]}
        activeViewId="browser-view"
        evidenceByRowId={{
          "browser_run:br1": {
            resource_family: "browser_run",
            resource_id: "br1",
            row: {
              status: "failed",
              video_path: "runs/br1/video.webm",
              screenshots_json: JSON.stringify(["a.png", "b.png"]),
              report_json: JSON.stringify({
                target_url: "https://example.com",
                steps: [{ index: 0, instruction: "Open login", status: "passed" }],
                assertions: [{ assertion: "Title visible", passed: true }],
              }),
              error_message: "Timed out waiting for selector",
            },
          },
        }}
      />,
    );

    clickButton("Open row detail");
    const panel = drawer();
    expect(panel).not.toBeNull();

    // Inline media delivery was retired in 07dc0fd8 ("chore(029): PR2
    // product-delete coding harness + browser tests"): the drawer no longer
    // embeds <video>/<img>, it surfaces the on-disk paths as text. Assert the
    // recording path is still reachable from the drawer.
    expect(panel!.querySelector("video")).toBeNull();
    expect(panel!.textContent).toContain("Recording");
    expect(panel!.textContent).toContain("runs/br1/video.webm");

    // The screenshot gallery is now a counted list of paths — one entry per
    // screenshot, still proving every screenshot reaches the surface.
    expect(panel!.textContent).toContain("2 screenshot path(s) recorded");
    const shotPaths = Array.from(panel!.querySelectorAll("li.font-mono")).map(
      (node) => node.textContent,
    );
    expect(shotPaths).toEqual(["a.png", "b.png"]);

    // The report renders as readable text, the error in a formatted block.
    expect(panel!.textContent).toContain("Open login");
    expect(panel!.textContent).toContain("Title visible");
    expect(panel!.textContent).toContain("Timed out waiting for selector");

    // The error appears in a labelled error region with role="alert" — not as
    // the default JSON dump. The raw escape hatch still exists but stays
    // collapsed (asserted separately), so the designed surface leads.
    const alert = panel!.querySelector('[role="alert"]');
    expect(alert).not.toBeNull();
    expect(alert!.textContent).toContain("Timed out waiting for selector");
  });

  it("renders a code-session PR link and a scannable event timeline", async () => {
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={[CODE_VIEW]}
        activeViewId="code-view"
        evidenceByRowId={{
          "code_session:cs1": {
            resource_family: "code_session",
            resource_id: "cs1",
            row: {
              status: "merged",
              runtime: "codex",
              pr_url: "https://github.com/acme/widgets/pull/42",
              cost_usd: 1.5,
            },
            events: [
              { id: "e1", seq: 0, type: "started", ts: "2026-06-01T10:00:00Z" },
              { id: "e2", seq: 1, type: "tool_call", ts: "2026-06-01T10:01:00Z" },
            ],
          },
        }}
      />,
    );

    clickButton("Open row detail");
    const panel = drawer();
    expect(panel).not.toBeNull();

    // PR link is a real anchor with a derived owner/repo#number label.
    const prLink = Array.from(panel!.querySelectorAll("a")).find((a) =>
      a.getAttribute("href")?.includes("/pull/42"),
    );
    expect(prLink).toBeTruthy();
    expect(prLink!.textContent).toContain("acme/widgets#42");

    // Timeline renders each event label, not a JSON blob.
    expect(panel!.textContent).toContain("started");
    expect(panel!.textContent).toContain("tool_call");
  });

  it("keeps a raw payload escape hatch that is collapsed by default", async () => {
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={[CODE_VIEW]}
        activeViewId="code-view"
        evidenceByRowId={{
          "code_session:cs1": {
            resource_family: "code_session",
            resource_id: "cs1",
            row: { status: "running" },
            events: [{ seq: 0, type: "started" }],
          },
        }}
      />,
    );

    clickButton("Open row detail");
    const raw = document.body.querySelector(
      '[data-testid="database-row-evidence-raw"]',
    ) as HTMLElement | null;
    expect(raw).not.toBeNull();
    // It lives inside a <details> that is NOT open by default.
    const details = raw!.closest("details");
    expect(details).not.toBeNull();
    expect(details!.hasAttribute("open")).toBe(false);
  });

  it("is a labelled modal dialog with a backdrop, and closes on Escape", async () => {
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={[CODE_VIEW]}
        activeViewId="code-view"
        evidenceByRowId={{
          "code_session:cs1": {
            resource_family: "code_session",
            resource_id: "cs1",
            row: { status: "running" },
          },
        }}
      />,
    );

    clickButton("Open row detail");
    expect(drawer()).not.toBeNull();

    // The Sheet renders a role="dialog" surface and a click-to-close backdrop
    // overlay (radix supplies focus-trap + scroll-lock + aria-modal alongside).
    const content = document.body.querySelector(
      '[data-slot="sheet-content"]',
    ) as HTMLElement | null;
    expect(content).not.toBeNull();
    expect(content!.getAttribute("role")).toBe("dialog");
    expect(document.body.querySelector('[data-slot="sheet-overlay"]')).not.toBeNull();

    // Escape (radix's content keydown handler) closes the drawer.
    act(() => {
      content!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(drawer()).toBeNull();
  });

  it("closes from the header close button", async () => {
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={[CODE_VIEW]}
        activeViewId="code-view"
        evidenceByRowId={{
          "code_session:cs1": {
            resource_family: "code_session",
            resource_id: "cs1",
            row: { status: "running" },
          },
        }}
      />,
    );

    clickButton("Open row detail");
    expect(drawer()).not.toBeNull();
    clickButton("Close row detail");
    await act(async () => {
      await Promise.resolve();
    });
    expect(drawer()).toBeNull();
  });

  it("shows a quiet empty state when evidence is unavailable", async () => {
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        savedViews={[CODE_VIEW]}
        activeViewId="code-view"
      />,
    );

    clickButton("Open row detail");
    const panel = drawer();
    expect(panel).not.toBeNull();
    expect(panel!.textContent).toContain("No evidence");
  });
});

describe("telemetry session evidence and paging", () => {
  const TELEMETRY_ROW: DatabaseRow = {
    id: "telemetry_session:ts-1",
    resource_family: "telemetry_session",
    resource_id: "ts-1",
    project_id: null,
    values: { resource: "Telemetry Session", name_or_id: "abc", status: "active", child_runs: 3 },
  };
  const TELEMETRY_VIEW: DatabaseSavedView = {
    ...VIEWS[0],
    id: "telemetry-view",
    resource_families: ["telemetry_session"],
  };

  it("links a session to its transcript page, where its child runs live", async () => {
    await mount(
      <DatabaseViewTable
        resourceFamilies={["telemetry_session"]}
        fieldCatalog={FIELDS}
        rows={[TELEMETRY_ROW]}
        savedViews={[TELEMETRY_VIEW]}
        activeViewId="telemetry-view"
        evidenceByRowId={{
          "telemetry_session:ts-1": {
            resource_family: "telemetry_session",
            resource_id: "ts-1",
            row: { status: "active" },
            events: [],
            child_runs: 3,
            lineage: "root",
          },
        }}
      />,
    );

    clickButton("Open row detail");
    const link = drawer()!.querySelector('a[href="/transcripts/ts-1"]');
    expect(link).not.toBeNull();
    expect(link!.textContent).toContain("Open transcript");
    expect(link!.textContent).toContain("3 child runs");
    expect(drawer()!.textContent).not.toContain("No captured parent");
  });

  it("marks an orphan session", async () => {
    await mount(
      <DatabaseViewTable
        resourceFamilies={["telemetry_session"]}
        fieldCatalog={FIELDS}
        rows={[TELEMETRY_ROW]}
        savedViews={[TELEMETRY_VIEW]}
        activeViewId="telemetry-view"
        evidenceByRowId={{
          "telemetry_session:ts-1": {
            resource_family: "telemetry_session",
            resource_id: "ts-1",
            row: {},
            events: [],
            child_runs: 0,
            lineage: "orphan",
            orphan_reason: "automated",
          },
        }}
      />,
    );

    clickButton("Open row detail");
    expect(drawer()!.textContent).toContain("No captured parent");
    expect(drawer()!.textContent).not.toContain("child run");
  });

  it("offers Load more only while the server reports more rows", async () => {
    const onLoadMore = vi.fn();
    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        total={250}
        savedViews={[CODE_VIEW]}
        activeViewId="code-view"
        hasMore
        onLoadMore={onLoadMore}
      />,
    );

    const bar = document.body.querySelector('[data-testid="database-load-more"]');
    expect(bar?.textContent).toContain("1 of 250 rows");
    clickButton("Load more");
    expect(onLoadMore).toHaveBeenCalledTimes(1);

    await mount(
      <DatabaseViewTable
        resourceFamilies={["code_session"]}
        fieldCatalog={FIELDS}
        rows={[ROW]}
        total={1}
        savedViews={[CODE_VIEW]}
        activeViewId="code-view"
        hasMore={false}
        onLoadMore={onLoadMore}
      />,
    );
    expect(document.body.querySelector('[data-testid="database-load-more"]')).toBeNull();
  });
});
