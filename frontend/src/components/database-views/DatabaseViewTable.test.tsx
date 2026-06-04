import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { DatabaseViewTable } from "./DatabaseViewTable";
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
    const drawer = container.querySelector('[data-testid="database-row-drawer"]');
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
