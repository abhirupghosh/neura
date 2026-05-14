// Mock data backing the Table lens. The design-system-schema service exposes
// `/components`, `/sections`, etc., but in the absence of the foundation lib
// (`src/lib/design-system/*` is out of scope), the Table lens ships with
// deterministic local fixtures that match the seed counts in production
// (56 components, 20 sections, 76 prototypes covered indirectly via thumbnails).

import type {
  ComponentRow,
  ComponentStatus,
  SectionRow,
} from "./types";

const COMPONENT_CATEGORIES = [
  "action",
  "input",
  "surface",
  "navigation",
  "feedback",
  "data-display",
  "layout",
  "overlay",
];

const COMPONENT_STATUSES: ComponentStatus[] = [
  "approved",
  "approved",
  "approved",
  "in_review",
  "draft",
  "deprecated",
];

const COMPONENT_NAMES = [
  "Primary Button",
  "Secondary Button",
  "Ghost Button",
  "Icon Button",
  "Link",
  "Text Input",
  "Password Input",
  "Search Input",
  "Textarea",
  "Select",
  "Multi Select",
  "Combobox",
  "Date Picker",
  "Time Picker",
  "Slider",
  "Range Slider",
  "Switch",
  "Checkbox",
  "Radio Group",
  "File Upload",
  "Card",
  "Surface",
  "Panel",
  "Divider",
  "Avatar",
  "Avatar Group",
  "Badge",
  "Chip",
  "Tag",
  "Tooltip",
  "Popover",
  "Dialog",
  "Sheet",
  "Drawer",
  "Modal",
  "Toast",
  "Alert",
  "Banner",
  "Inline Notice",
  "Progress Bar",
  "Progress Circle",
  "Spinner",
  "Skeleton",
  "Empty State",
  "Tabs",
  "Sidebar",
  "Top Nav",
  "Breadcrumb",
  "Pagination",
  "Stepper",
  "Menu",
  "Dropdown Menu",
  "Context Menu",
  "Command Palette",
  "Data Table",
  "Stat Card",
];

const SECTION_NAMES = [
  "Auth Header",
  "Auth Footer",
  "App Shell Sidebar",
  "App Shell Top Bar",
  "Project Hero",
  "Project Tabs",
  "Settings Sidebar",
  "Settings Section Header",
  "Onboarding Welcome",
  "Onboarding Checklist",
  "Empty Project",
  "Empty Workspace",
  "Pricing Cards",
  "Pricing FAQ",
  "Marketing Hero",
  "Marketing Feature Grid",
  "Footer Mega",
  "Footer Compact",
  "Notification Drawer",
  "Command Palette Shell",
];

const SHELL_AREAS = ["header", "sidebar", "content", "footer", "modal"];

const TAG_POOL = [
  "marketing",
  "auth",
  "mobile-first",
  "a11y",
  "rtl",
  "high-contrast",
  "experimental",
  "legacy",
  "ai",
  "form",
  "data",
  "nav",
];

const CREATORS = [
  "alex@abhirupghosh.com",
  "priya@abhirupghosh.com",
  "kenji@abhirupghosh.com",
  "rosa@abhirupghosh.com",
  "design-system-bot",
];

function deterministicPick<T>(arr: T[], seed: number): T {
  return arr[seed % arr.length];
}

function isoDaysAgo(days: number): string {
  const d = new Date("2026-05-12T12:00:00.000Z");
  d.setUTCDate(d.getUTCDate() - days);
  return d.toISOString();
}

function buildComponent(i: number, name: string): ComponentRow {
  const slug = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
  const tagCount = (i % 3) + 1;
  const tags: string[] = [];
  for (let t = 0; t < tagCount; t++) {
    const tag = deterministicPick(TAG_POOL, i * 7 + t);
    if (!tags.includes(tag)) tags.push(tag);
  }
  const major = Math.floor(i / 20);
  const minor = (i * 3) % 12;
  const patch = (i * 7) % 9;
  const hasThumb = i % 3 !== 0; // ~2/3 have a canonical thumbnail
  return {
    id: `cmp_${String(i).padStart(3, "0")}`,
    slug,
    name,
    category: deterministicPick(COMPONENT_CATEGORIES, i),
    status: deterministicPick(COMPONENT_STATUSES, i),
    version: `${major}.${minor}.${patch}`,
    tags,
    canonical_prototype_id: hasThumb ? `pt_${String(i).padStart(3, "0")}` : null,
    canonical_thumbnail_url: hasThumb
      ? `https://placehold.co/64x40/0f172a/e2e8f0?text=${encodeURIComponent(
          slug.slice(0, 4)
        )}`
      : null,
    updated_at: isoDaysAgo((i * 3) % 60),
    created_by: deterministicPick(CREATORS, i),
  };
}

function buildSection(i: number, name: string): SectionRow {
  const slug = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
  return {
    id: `sec_${String(i).padStart(3, "0")}`,
    slug,
    name,
    shell_area: deterministicPick(SHELL_AREAS, i),
    parent_section_id: i % 5 === 0 ? `sec_${String((i - 1 + 20) % 20).padStart(3, "0")}` : null,
    status: deterministicPick(COMPONENT_STATUSES, i + 2),
    version: `${Math.floor(i / 5)}.${(i * 2) % 10}.${i % 5}`,
    updated_at: isoDaysAgo((i * 5) % 80),
    created_by: deterministicPick(CREATORS, i),
  };
}

export const MOCK_COMPONENTS: ComponentRow[] = COMPONENT_NAMES.map((name, i) =>
  buildComponent(i, name)
);
export const MOCK_SECTIONS: SectionRow[] = SECTION_NAMES.map((name, i) =>
  buildSection(i, name)
);

// Sanity: keep counts at 56 + 20 to match the seed.
if (process.env.NODE_ENV !== "production") {
  if (MOCK_COMPONENTS.length !== 56) {
    console.warn(
      `[design-system/table] expected 56 mock components, got ${MOCK_COMPONENTS.length}`
    );
  }
  if (MOCK_SECTIONS.length !== 20) {
    console.warn(
      `[design-system/table] expected 20 mock sections, got ${MOCK_SECTIONS.length}`
    );
  }
}
