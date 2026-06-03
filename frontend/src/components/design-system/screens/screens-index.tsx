/**
 * Index of every screen in the design-system DB. One card per screen
 * with a link to the skeleton-renderer preview at
 * `/design-system/screens/[slug]`.
 *
 * Status filter inherits the global default of `include_drafts=true` so
 * the bootstrap-era drafts surface immediately; once approval lands,
 * the filter on the layout's status pill will narrow this view.
 */
"use client";

import Link from "next/link";

import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { useScreens } from "@/lib/design-system/hooks";

export function ScreensIndex() {
  // The hook today only filters on status/surface/search; the
  // production drafts surface comes through because router defaults to
  // include_drafts=true server-side.
  const { data, isLoading, error } = useScreens();

  if (isLoading) {
    return <p className="text-sm text-muted-foreground">Loading screens…</p>;
  }
  if (error) {
    return (
      <p className="text-sm text-destructive">
        Failed to load screens: {(error as Error).message}
      </p>
    );
  }
  const screens = data ?? [];
  if (screens.length === 0) {
    return (
      <Card className="border-dashed">
        <CardHeader>
          <CardTitle>No screens yet</CardTitle>
          <CardDescription>
            The design-system DB returned zero screen rows. Seed the
            library or check the API health badge above.
          </CardDescription>
        </CardHeader>
      </Card>
    );
  }

  return (
    <div className="flex flex-col gap-6">
      <header className="flex items-baseline justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Screens</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Skeleton previews assembled from the live{" "}
            <code className="font-mono">screen_full</code> and{" "}
            <code className="font-mono">section_full</code> payloads. Each
            preview is rendered 1:1 against the schema, with junction
            overrides, slot names, and shell areas included.
          </p>
        </div>
        <Badge variant="outline" className="font-mono text-[10px]">
          {screens.length} screens
        </Badge>
      </header>

      <div
        data-testid="screens-grid"
        className="grid gap-3 md:grid-cols-2 lg:grid-cols-3"
      >
        {screens
          .slice()
          .sort((a, b) => a.slug.localeCompare(b.slug))
          .map((s) => (
            <Link
              key={s.slug}
              href={`/design-system/screens/${s.slug}`}
              className="group"
              data-testid={`screens-row-${s.slug}`}
            >
              <Card className="h-full transition-colors group-hover:border-primary/50">
                <CardHeader>
                  <div className="flex items-baseline justify-between gap-2">
                    <CardTitle className="text-base">{s.name}</CardTitle>
                    <Badge
                      variant={s.status === "approved" ? "default" : "outline"}
                      className="text-[10px]"
                    >
                      {s.status}
                    </Badge>
                  </div>
                  <code className="font-mono text-xs text-muted-foreground">
                    {s.slug}
                  </code>
                </CardHeader>
                <CardContent className="text-xs text-muted-foreground">
                  {s.when_used ? (
                    <p className="line-clamp-3">{s.when_used}</p>
                  ) : (
                    <p className="italic">No when_used set.</p>
                  )}
                </CardContent>
              </Card>
            </Link>
          ))}
      </div>
    </div>
  );
}
