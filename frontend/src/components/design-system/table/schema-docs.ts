// Field descriptions used by the column-header `?` info tooltips.
// This is the killer feature of the Table lens — the schema doc is reachable
// at the cell level. Mirrors `frontend/src/lib/design-system/schema-docs.ts`
// from design-system-schema; kept locally so the Table lens is self-contained.

export interface FieldDoc {
  label: string;
  description: string;
  example?: string;
}

export type SchemaDocs = Record<string, Record<string, FieldDoc>>;

export const schemaDocs: SchemaDocs = {
  components: {
    slug: {
      label: "Slug",
      description:
        "Stable, machine-readable identifier. Lowercase, hyphenated, immutable once published.",
      example: "primary-button",
    },
    name: {
      label: "Name",
      description: "Human-friendly display label shown in the library and editor surfaces.",
      example: "Primary Button",
    },
    category: {
      label: "Category",
      description:
        "Broad grouping in the library taxonomy. One of: action, input, surface, navigation, feedback, data-display, layout, overlay.",
    },
    status: {
      label: "Status",
      description:
        "Lifecycle state of the component. draft → in_review → approved → deprecated.",
    },
    version: {
      label: "Version",
      description:
        "Semantic version string. Bumps when public props or contract change.",
      example: "1.4.0",
    },
    tags: {
      label: "Tags",
      description:
        "Free-form, searchable labels. Useful for cross-cutting concerns (accessibility, marketing, mobile).",
    },
    canonical_thumbnail: {
      label: "Canonical thumbnail",
      description:
        "Preview image rendered from the component's canonical prototype. Empty if no prototype is yet assigned.",
    },
    updated_at: {
      label: "Updated",
      description:
        "ISO timestamp of the most recent material change to the component record.",
    },
    created_by: {
      label: "Created by",
      description: "Email or handle of the designer who first authored the record.",
    },
  },
  sections: {
    slug: {
      label: "Slug",
      description: "Stable, machine-readable identifier for the section.",
    },
    name: {
      label: "Name",
      description: "Human-friendly display label.",
    },
    shell_area: {
      label: "Shell area",
      description:
        "Where in the app shell the section is mounted: header, sidebar, content, footer, modal.",
    },
    parent_section_id: {
      label: "Parent section",
      description:
        "If non-null, this section is nested inside another. Used to model composite sections.",
    },
    status: {
      label: "Status",
      description: "Lifecycle state: draft → in_review → approved → deprecated.",
    },
    version: {
      label: "Version",
      description: "Semantic version string.",
    },
    updated_at: {
      label: "Updated",
      description: "ISO timestamp of the most recent material change.",
    },
    created_by: {
      label: "Created by",
      description: "Email or handle of the section's original author.",
    },
  },
  screens: {
    slug: {
      label: "Slug",
      description: "Stable identifier for the screen.",
    },
    name: {
      label: "Name",
      description: "Display label for the screen.",
    },
    status: {
      label: "Status",
      description: "Lifecycle state.",
    },
    updated_at: {
      label: "Updated",
      description: "ISO timestamp of the most recent change.",
    },
    created_by: {
      label: "Created by",
      description: "Author of the screen record.",
    },
  },
  pages: {
    slug: { label: "Slug", description: "Stable identifier for the page." },
    name: { label: "Name", description: "Display label for the page." },
    status: { label: "Status", description: "Lifecycle state." },
    updated_at: { label: "Updated", description: "ISO timestamp." },
    created_by: { label: "Created by", description: "Author of the page." },
  },
  flows: {
    slug: { label: "Slug", description: "Stable identifier for the flow." },
    name: { label: "Name", description: "Display label." },
    status: { label: "Status", description: "Lifecycle state." },
    updated_at: { label: "Updated", description: "ISO timestamp." },
    created_by: { label: "Created by", description: "Author of the flow." },
  },
  sequences: {
    slug: { label: "Slug", description: "Stable identifier for the sequence." },
    name: { label: "Name", description: "Display label." },
    status: { label: "Status", description: "Lifecycle state." },
    updated_at: { label: "Updated", description: "ISO timestamp." },
    created_by: { label: "Created by", description: "Author of the sequence." },
  },
  tokens: {
    family: {
      label: "Family",
      description:
        "Token family: color, typography, spacing, radius, shadow, motion, border, opacity, z_index, breakpoint.",
    },
    slug: { label: "Slug", description: "Stable identifier for the token." },
    name: { label: "Name", description: "Display label for the token." },
    value: {
      label: "Value",
      description: "Resolved primitive value (e.g. #4F46E5, 16px, 200ms).",
    },
    status: { label: "Status", description: "Lifecycle state." },
    updated_at: { label: "Updated", description: "ISO timestamp." },
    created_by: { label: "Created by", description: "Author of the token." },
  },
};

export function fieldDoc(entity: string, field: string): FieldDoc | undefined {
  return schemaDocs[entity]?.[field];
}
