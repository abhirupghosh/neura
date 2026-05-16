"use client";

import {
  BookOpen,
  GitBranch,
  LayoutGrid,
  Monitor,
  MousePointerClick,
  Palette,
  Table2,
  Workflow,
} from "lucide-react";

import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { useHealth } from "@/lib/design-system/hooks";

const PROSE_FIELDS: Array<{ label: string; helper: string }> = [
  {
    label: "when_used",
    helper:
      "When to reach for this block. Drives retrieval — the AI agent answers “what should I use?” by reading this first.",
  },
  {
    label: "how_behaves",
    helper:
      "Visual and state behavior. Hover, focus, loading, empty, error — what changes when, and why.",
  },
  {
    label: "interactions",
    helper:
      "Keyboard model, ARIA roles, touch targets. How a real user moves through this block.",
  },
  {
    label: "information",
    helper:
      "What data the block accepts and displays. The contract a developer has to satisfy.",
  },
];

const ROW_LABELS: Record<string, string> = {
  components: "Components",
  sections: "Sections",
  screens: "Screens",
  pages: "Pages",
  flows: "Flows",
  prototypes: "Prototypes",
  action_sequences: "Sequences",
  sequence_steps: "Steps",
  design_tokens: "Tokens",
};

const LENS_CARDS = [
  {
    key: "catalog",
    title: "Catalog",
    icon: LayoutGrid,
    blurb: "Browse components, sections, screens, pages, and flows side-by-side with live previews.",
  },
  {
    key: "inspector",
    title: "Inspector",
    icon: MousePointerClick,
    blurb: "Drill into a single block: prose, prototypes, states, actions, animations, revisions.",
  },
  {
    key: "screens",
    title: "Screens",
    icon: Monitor,
    blurb: "Skeleton previews assembled 1:1 from screen_full → section_full → section_components.",
  },
  {
    key: "tokens",
    title: "Tokens",
    icon: Palette,
    blurb: "Walk the ten token families with rendered swatches, type specimens, and usage notes.",
  },
  {
    key: "sequences",
    title: "Sequences",
    icon: GitBranch,
    blurb: "Visualize action sequences as branching trees with signals and confidence gates.",
  },
  {
    key: "graph",
    title: "Graph",
    icon: Workflow,
    blurb: "See the design system as a network: flows → pages → screens → sections → components.",
  },
  {
    key: "docs",
    title: "Docs",
    icon: BookOpen,
    blurb: "Read the v2.2 schema, table-by-table, with anchored deep links and field definitions.",
  },
  {
    key: "table",
    title: "Table",
    icon: Table2,
    blurb: "Power-user grid for filtering, sorting, and bulk-comparing rows across the hierarchy.",
  },
];

export default function DesignSystemHomePage() {
  const { data: health, error, isLoading } = useHealth();
  const offline = !isLoading && (!health || !health.ok);

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-10">
      {/* Hero */}
      <section className="flex flex-col gap-4">
        <Badge variant="secondary" className="w-fit text-[10px] uppercase tracking-wider">
          Designer&apos;s IDE
        </Badge>
        <h1 className="text-4xl font-semibold tracking-tight">
          A single, queryable source of truth for what Neura looks like.
        </h1>
        <p className="max-w-3xl text-base text-muted-foreground">
          The design system is the brain that composes UI for the Extension and the Workshop —
          components, sections, screens, pages, flows, tokens, prototypes, sequences, and the
          approval workflow around all of it. Every block carries four agent-facing prose fields
          that make it usable by humans and AI alike.
        </p>

        <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {PROSE_FIELDS.map((f) => (
            <Card key={f.label} className="border-dashed">
              <CardHeader>
                <CardTitle className="font-mono text-xs tracking-tight">
                  {f.label}
                </CardTitle>
              </CardHeader>
              <CardContent className="pt-0">
                <p className="text-xs text-muted-foreground">{f.helper}</p>
              </CardContent>
            </Card>
          ))}
        </div>
      </section>

      {/* Live counts / not-configured banner */}
      <section>
        <h2 className="mb-3 text-sm font-medium uppercase tracking-wider text-muted-foreground">
          Live snapshot
        </h2>
        {offline ? (
          <Card className="border-amber-500/40 bg-amber-500/5">
            <CardHeader>
              <CardTitle className="text-base">
                Design-system database isn&apos;t configured
              </CardTitle>
              <CardDescription className="text-sm">
                Set <code className="font-mono">DESIGN_SYSTEM_DATABASE_URL</code> on the backend
                to the asyncpg DSN of the design-system Postgres (role:{" "}
                <code className="font-mono">design_system_reader</code>). Until then this surface
                renders the shell only.
                {health?.error ? (
                  <span className="mt-2 block text-xs opacity-75">{health.error}</span>
                ) : null}
                {error ? (
                  <span className="mt-2 block text-xs opacity-75">
                    {(error as Error).message}
                  </span>
                ) : null}
              </CardDescription>
            </CardHeader>
          </Card>
        ) : (
          <div className="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-5">
            {Object.entries(ROW_LABELS).map(([key, label]) => (
              <Card key={key}>
                <CardHeader className="pb-1">
                  <CardDescription className="text-[11px] uppercase tracking-wider">
                    {label}
                  </CardDescription>
                  <CardTitle className="text-2xl tabular-nums">
                    {health?.row_counts?.[key] ?? "—"}
                  </CardTitle>
                </CardHeader>
              </Card>
            ))}
          </div>
        )}
      </section>

      {/* Lens grid */}
      <section>
        <h2 className="mb-3 text-sm font-medium uppercase tracking-wider text-muted-foreground">
          Seven lenses
        </h2>
        <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
          {LENS_CARDS.map((lens) => {
            const Icon = lens.icon;
            return (
              <Card key={lens.key}>
                <CardHeader>
                  <div className="flex items-center gap-2">
                    <Icon className="h-4 w-4 text-primary" />
                    <CardTitle className="text-base">{lens.title}</CardTitle>
                  </div>
                  <CardDescription>{lens.blurb}</CardDescription>
                </CardHeader>
              </Card>
            );
          })}
        </div>
      </section>
    </div>
  );
}
