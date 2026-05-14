"use client";

import { useParams } from "next/navigation";
import Link from "next/link";

import { LensComingSoon } from "@/components/design-system/lens-coming-soon";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { useComponent } from "@/lib/design-system/hooks";

export default function InspectorSlugPage() {
  const params = useParams<{ slug: string }>();
  const slug = params?.slug ?? "";
  const { data: component, error, isLoading } = useComponent(slug);

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center gap-3 text-sm text-muted-foreground">
        <Link
          href="/design-system/inspector"
          className="font-medium text-primary hover:underline"
        >
          ← All components
        </Link>
        <span>·</span>
        <span className="font-mono text-xs">{slug}</span>
        {component?.status ? (
          <Badge variant="outline" className="text-[10px] uppercase">
            {component.status}
          </Badge>
        ) : null}
      </div>

      <LensComingSoon
        lens={component?.name ?? slug}
        description={
          component?.description ??
          "The dedicated Inspector lens subagent renders the full block dossier here — prose fields, prototypes, states, actions, animations, and revisions."
        }
        capabilities={[
          "Render canonical_prototype.image_url (live-rendition first).",
          "Show the four prose fields with field-level provenance from revisions.",
          "Iframe Storybook deep-link when DESIGN_SYSTEM_STORYBOOK_URL is set.",
          "Switch between states (hover/loading/empty/…) and animate state transitions.",
        ]}
      />

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Foundation data</CardTitle>
          <CardDescription>
            Raw component row from <code className="font-mono">/api/design-system/components/{slug}</code>{" "}
            (rendered as JSON until the Inspector lens ships).
          </CardDescription>
        </CardHeader>
        <CardContent>
          {error ? (
            <p className="text-sm text-destructive">
              {(error as Error).message}
            </p>
          ) : isLoading ? (
            <p className="text-sm text-muted-foreground">Loading…</p>
          ) : !component ? (
            <p className="text-sm text-muted-foreground">
              No row found for slug <code className="font-mono">{slug}</code>.
            </p>
          ) : (
            <pre className="overflow-auto rounded-md bg-muted/40 p-3 text-xs">
              {JSON.stringify(component, null, 2)}
            </pre>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
