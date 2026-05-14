"use client";

import Link from "next/link";

import { LensComingSoon } from "@/components/design-system/lens-coming-soon";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { useComponents } from "@/lib/design-system/hooks";

export default function InspectorIndexPage() {
  const { data: components, isLoading, error } = useComponents();

  return (
    <div className="flex flex-col gap-8">
      <LensComingSoon
        lens="Inspector"
        description="Drill into a single block to see everything the schema knows about it: the four prose fields, the canonical prototype, every named state, every action, every animation, and the full revision history."
        capabilities={[
          "Three-pane layout: prose on the left, live rendition centre, satellites on the right.",
          "Side-by-side comparison of canonical_prototype vs is_live_rendition screenshot.",
          "Tab through states, actions, animations, and revisions without leaving the page.",
          "Deep-links to Storybook (configured via DESIGN_SYSTEM_STORYBOOK_URL) for the rendered code.",
        ]}
      />

      <Card>
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle className="text-base">Component index</CardTitle>
            <Badge variant="outline" className="text-[11px]">
              {components?.length ?? 0} components
            </Badge>
          </div>
          <CardDescription>
            Alphabetised list of every component in the catalogue. Click through to land on the
            inspector stub for that slug — the dedicated lens subagent fills in the panes.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {error ? (
            <p className="text-sm text-muted-foreground">
              Could not load components: {(error as Error).message}. The design-system DB may
              not be configured yet.
            </p>
          ) : isLoading ? (
            <p className="text-sm text-muted-foreground">Loading components…</p>
          ) : !components || components.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              No components yet. Once <code className="font-mono">DESIGN_SYSTEM_DATABASE_URL</code>{" "}
              is set and seed data is loaded, every component slug will appear here.
            </p>
          ) : (
            <ul className="grid gap-1 sm:grid-cols-2 lg:grid-cols-3">
              {components.map((c) => (
                <li key={c.id}>
                  <Link
                    href={`/design-system/inspector/${c.slug}`}
                    className="flex items-center justify-between rounded-md px-2 py-1.5 text-sm hover:bg-muted/60"
                  >
                    <span className="truncate">
                      <span className="font-mono text-xs text-muted-foreground">
                        {c.slug}
                      </span>{" "}
                      <span>{c.name}</span>
                    </span>
                    <Badge
                      variant="outline"
                      className="ml-2 shrink-0 text-[10px] uppercase tracking-wider"
                    >
                      {c.status}
                    </Badge>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
