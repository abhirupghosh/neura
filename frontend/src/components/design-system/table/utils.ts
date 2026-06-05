import type { BlockStatus } from "@/lib/design-system/types";
import { getFieldDocs } from "@/lib/design-system/schema-docs";

export function relativeTime(iso: string | null, now: Date = new Date()): string {
  if (!iso) return "—";
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return "—";
  const diffMs = now.getTime() - t;
  const diffMin = Math.round(diffMs / 60_000);
  if (diffMin < 1) return "just now";
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffH = Math.round(diffMin / 60);
  if (diffH < 24) return `${diffH}h ago`;
  const diffD = Math.round(diffH / 24);
  if (diffD < 30) return `${diffD}d ago`;
  const diffMo = Math.round(diffD / 30);
  if (diffMo < 12) return `${diffMo}mo ago`;
  const diffY = Math.round(diffMo / 12);
  return `${diffY}y ago`;
}

export const STATUS_BADGE_CLASS: Record<BlockStatus, string> = {
  draft: "bg-muted text-muted-foreground border-transparent",
  proposed: "bg-surface-warning text-surface-warning-foreground border-surface-warning-border",
  approved: "bg-surface-success text-surface-success-foreground border-surface-success-border",
  rejected: "bg-surface-error text-surface-error-foreground border-surface-error-border",
  deprecated: "bg-muted text-muted-foreground border-border",
};

// Loose chip palette keyed by the canonical `ComponentCategory` enum values
// the backend emits. Unknown / null categories fall back to muted in the
// consumer via `CATEGORY_CHIP_CLASS[c] ?? "bg-muted text-muted-foreground"`.
export const CATEGORY_CHIP_CLASS: Record<string, string> = {
  action: "bg-surface-info text-surface-info-foreground",
  form: "bg-accent text-accent-foreground",
  navigation: "bg-accent text-accent-foreground",
  feedback: "bg-surface-warning text-surface-warning-foreground",
  data_display: "bg-brand-accent/15 text-brand-accent",
  layout: "bg-muted text-muted-foreground",
  overlay: "bg-muted text-muted-foreground",
  utility: "bg-muted text-muted-foreground",
  typography: "bg-muted text-muted-foreground",
  media: "bg-surface-error text-surface-error-foreground",
  disclosure: "bg-surface-success text-surface-success-foreground",
};

// ---------------------------------------------------------------------------
// Schema-doc adapter
//
// The Table lens renders column-header tooltips with `{label, description,
// example?}`. The foundation `getFieldDocs(tableName, fieldName)` returns a
// `SchemaField` keyed by the canonical Postgres column name. We normalise:
//
//   * Entity → foundation table name (e.g. `components` → `components`,
//     `tokens` → `design_tokens`, `sequences` → `action_sequences`).
//   * Synthetic Table-only columns (`canonical_thumbnail`) → the underlying
//     real column (`canonical_prototype_id`) so designers still see the
//     schema description on hover.
//   * `SchemaField → FieldDoc`: title-cases the column name for `label`,
//     joins description with any constraint hints, and extracts the first
//     inline `code` example out of the description if present.
// ---------------------------------------------------------------------------

export interface FieldDoc {
  label: string;
  description: string;
  example?: string;
}

const ENTITY_TABLE_MAP: Record<string, string> = {
  components: "components",
  sections: "sections",
  screens: "screens",
  pages: "pages",
  flows: "flows",
  tokens: "design_tokens",
  sequences: "action_sequences",
};

// A handful of common columns live on the `blocks` parent table in the
// foundation schema doc and aren't repeated per entity. We keep concise
// fallbacks here so the tooltip is still useful even if the foundation
// `getFieldDocs` returns nothing.
const FALLBACK_FIELD_DOCS: Record<string, FieldDoc> = {
  slug: {
    label: "Slug",
    description: "Stable, machine-readable identifier. Lowercase, hyphenated, immutable once published.",
    example: "primary-button",
  },
  name: {
    label: "Name",
    description: "Human-friendly display label.",
  },
  status: {
    label: "Status",
    description: "Lifecycle state: draft → proposed → approved → deprecated (or rejected).",
  },
  version: {
    label: "Version",
    description: "Monotonic integer that bumps when the record materially changes.",
  },
  updated_at: {
    label: "Updated",
    description: "ISO timestamp of the most recent material change.",
  },
  created_by: {
    label: "Created by",
    description: "Email or handle of the record's author.",
  },
  canonical_thumbnail: {
    label: "Canonical thumbnail",
    description: "Preview image rendered from the canonical prototype. Empty if no prototype is assigned.",
  },
  tags: {
    label: "Tags",
    description: "Free-form, searchable labels.",
  },
};

function titleCase(s: string): string {
  return s
    .replace(/_/g, " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

function extractExample(description: string): string | undefined {
  // Pull the first markdown inline-code span out of a description, e.g.
  // "short identifier (`primary-button`)." → "primary-button".
  const m = description.match(/`([^`]+)`/);
  return m ? m[1] : undefined;
}

export function fieldDoc(entity: string, field: string): FieldDoc | undefined {
  const tableName = ENTITY_TABLE_MAP[entity] ?? entity;

  // Synthetic Table column → real schema column.
  const fieldKey =
    field === "canonical_thumbnail" ? "canonical_prototype_id" : field;

  const f = getFieldDocs(tableName, fieldKey);
  if (f) {
    return {
      label: titleCase(field),
      description: f.description,
      example: extractExample(f.description),
    };
  }

  // Fall back to the shared block-level doc copy.
  return FALLBACK_FIELD_DOCS[field];
}
