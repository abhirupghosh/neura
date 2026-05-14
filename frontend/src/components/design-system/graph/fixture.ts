/**
 * Deterministic local fixture used when the design-system API isn't reachable.
 *
 * Mirrors the production counts called out in the Lens 5 brief: 56 components,
 * 20 sections, 76 section_components edges, 0 screens / pages / flows. This
 * keeps the graph renderable in isolation and gives the e2e spec a stable
 * baseline that does not depend on the live Postgres DB.
 */
import type {
  Component,
  DesignStatus,
  Section,
  SectionFull,
} from "./types";

const COMPONENT_CATEGORIES = [
  "input",
  "layout",
  "feedback",
  "navigation",
  "data-display",
  "overlay",
  "typography",
  "primitive",
];

const COMPONENT_SLUGS = [
  "button",
  "icon-button",
  "input",
  "textarea",
  "select",
  "combobox",
  "checkbox",
  "radio-group",
  "switch",
  "slider",
  "label",
  "fieldset",
  "form",
  "card",
  "card-header",
  "card-footer",
  "separator",
  "scroll-area",
  "tabs",
  "tab-list",
  "accordion",
  "tooltip",
  "popover",
  "dialog",
  "sheet",
  "drawer",
  "toast",
  "alert",
  "badge",
  "tag",
  "avatar",
  "avatar-group",
  "breadcrumb",
  "pagination",
  "menubar",
  "dropdown",
  "command-palette",
  "search-input",
  "spinner",
  "skeleton",
  "progress",
  "table",
  "table-row",
  "table-cell",
  "data-grid",
  "tree-view",
  "kanban-column",
  "calendar",
  "date-picker",
  "time-picker",
  "code-block",
  "markdown",
  "kbd",
  "link",
  "heading",
  "prose",
];

const SECTION_SLUGS = [
  "nav-top",
  "nav-side",
  "hero",
  "auth-form",
  "settings-panel",
  "billing-summary",
  "notifications-list",
  "comments-thread",
  "kanban-board",
  "calendar-view",
  "table-view",
  "filter-bar",
  "empty-state",
  "error-state",
  "wizard",
  "footer",
  "user-menu",
  "search-results",
  "inbox-list",
  "detail-panel",
];

const STATUSES: DesignStatus[] = ["approved", "approved", "approved", "proposed", "draft"];

function pickStatus(seed: number): DesignStatus {
  return STATUSES[seed % STATUSES.length];
}

function pickCategory(seed: number): string {
  return COMPONENT_CATEGORIES[seed % COMPONENT_CATEGORIES.length];
}

export const FIXTURE_COMPONENTS: Component[] = COMPONENT_SLUGS.map(
  (slug, i) => ({
    slug,
    name: slug
      .split("-")
      .map((p) => p[0].toUpperCase() + p.slice(1))
      .join(" "),
    category: pickCategory(i + slug.length),
    status: pickStatus(i),
    description: `Reusable ${slug.replace(/-/g, " ")} primitive.`,
  })
);

/**
 * Deterministically build 76 section_components edges from 20 sections.
 * Each section gets between 2 and 6 components, summing to 76.
 */
const SECTION_COMPONENT_COUNTS = [
  5, 4, 6, 4, 3, 5, 4, 5, 6, 4, 3, 4, 2, 2, 5, 3, 3, 4, 4, 4,
];

export const FIXTURE_SECTIONS: Section[] = SECTION_SLUGS.map((slug, i) => {
  const count = SECTION_COMPONENT_COUNTS[i];
  const components = Array.from({ length: count }, (_, j) => {
    const idx = (i * 7 + j * 11) % FIXTURE_COMPONENTS.length;
    return FIXTURE_COMPONENTS[idx].slug;
  });
  return {
    slug,
    name: slug
      .split("-")
      .map((p) => p[0].toUpperCase() + p.slice(1))
      .join(" "),
    status: pickStatus(i + 3),
    description: `${slug.replace(/-/g, " ")} composition block.`,
    component_slugs: Array.from(new Set(components)),
  };
});

export const FIXTURE_SECTIONS_FULL: SectionFull[] = FIXTURE_SECTIONS.map(
  (section) => ({
    ...section,
    components: (section.component_slugs ?? [])
      .map((slug) => FIXTURE_COMPONENTS.find((c) => c.slug === slug))
      .filter((c): c is Component => Boolean(c)),
  })
);

export const FIXTURE_TOTALS = {
  components: FIXTURE_COMPONENTS.length,
  sections: FIXTURE_SECTIONS.length,
  edges: FIXTURE_SECTIONS.reduce(
    (acc, s) => acc + (s.component_slugs?.length ?? 0),
    0
  ),
};
