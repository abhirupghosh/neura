/**
 * Two-pane preview surface:
 *   - LEFT  → the rendered screen (skeleton, via `ScreenRenderer`).
 *   - RIGHT → the raw `screen_full` payload, formatted JSON. This
 *             pane is the "ground truth" view so a designer can
 *             reconcile rendered output with the canonical schema row.
 *
 * The renderer fetches each section's `section_full` separately
 * (screen_full only carries section base rows), so SWR will issue one
 * GET per section — deduped naturally if a section is reused.
 */
"use client";

import Link from "next/link";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useScreenFull } from "@/lib/design-system/hooks";

import { ScreenRenderer } from "../renderer/screen-renderer";
import type { ScreenSectionRow } from "../renderer/types";

interface ScreenPreviewProps {
  slug: string;
}

export function ScreenPreview({ slug }: ScreenPreviewProps) {
  const { data, isLoading, error } = useScreenFull(slug);

  if (isLoading) {
    return <p className="text-sm text-muted-foreground">Loading {slug}…</p>;
  }
  if (error) {
    return (
      <p className="text-sm text-destructive">
        Failed to load screen: {(error as Error).message}
      </p>
    );
  }
  if (!data) {
    return (
      <p className="text-sm text-muted-foreground">
        Screen <code className="font-mono">{slug}</code> not found.
      </p>
    );
  }

  // The shape returned by `screen_full` is wider than the SWR type
  // states; cast through `unknown` so we only narrow at the renderer
  // boundary. The shape was captured 1:1 from the live API and lives in
  // `renderer/types.ts`.
  const sections = (data.sections ?? []) as unknown as ScreenSectionRow[];

  return (
    <div className="flex h-full flex-col gap-4">
      <header className="flex flex-wrap items-baseline justify-between gap-3 border-b pb-3">
        <div>
          <div className="flex items-center gap-2">
            <Link
              href="/design-system/screens"
              className="text-xs text-muted-foreground hover:underline"
            >
              ← screens
            </Link>
            <Badge variant="outline" className="font-mono text-[10px]">
              {data.status}
            </Badge>
            {data.screen_position ? (
              <Badge variant="secondary" className="font-mono text-[10px]">
                pos · {data.screen_position}
              </Badge>
            ) : null}
          </div>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight">
            {data.name}
          </h1>
          <code className="font-mono text-xs text-muted-foreground">
            {data.slug}
          </code>
        </div>
        <div className="flex items-center gap-2">
          <Button asChild size="sm" variant="outline">
            <Link href={`/design-system/inspector/${data.slug}`}>Inspect</Link>
          </Button>
        </div>
      </header>

      <Tabs defaultValue="preview" className="flex min-h-0 flex-1 flex-col">
        <TabsList className="w-fit">
          <TabsTrigger value="preview">Preview</TabsTrigger>
          <TabsTrigger value="schema">Schema JSON</TabsTrigger>
          <TabsTrigger value="prose">Prose</TabsTrigger>
        </TabsList>

        <TabsContent value="preview" className="mt-3 min-h-0 flex-1">
          <ScreenRenderer
            screen={{
              slug: data.slug,
              name: data.name,
              screen_position: (data.screen_position as string | null) ?? null,
              status: data.status,
              when_used: data.when_used,
              sections,
            }}
          />
        </TabsContent>

        <TabsContent value="schema" className="mt-3 min-h-0 flex-1">
          <pre
            data-testid="screen-schema-json"
            className="overflow-auto rounded-md border bg-muted/40 p-3 text-[11px] leading-relaxed"
          >
            {JSON.stringify(data, null, 2)}
          </pre>
        </TabsContent>

        <TabsContent value="prose" className="mt-3 min-h-0 flex-1">
          <ProseList
            entries={[
              ["when_used", data.when_used],
              ["how_behaves", data.how_behaves],
              ["interactions", data.interactions],
              ["information", data.information],
              ["purpose", (data as { purpose?: string | null }).purpose],
            ]}
          />
        </TabsContent>
      </Tabs>
    </div>
  );
}

function ProseList({
  entries,
}: {
  entries: Array<[string, string | null | undefined]>;
}) {
  return (
    <dl className="space-y-3 text-sm">
      {entries.map(([label, value]) => (
        <div key={label} className="rounded-md border bg-card p-3">
          <dt className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
            {label}
          </dt>
          <dd className="mt-1 whitespace-pre-wrap text-sm">
            {value ?? <span className="italic text-muted-foreground">Not set</span>}
          </dd>
        </div>
      ))}
    </dl>
  );
}
