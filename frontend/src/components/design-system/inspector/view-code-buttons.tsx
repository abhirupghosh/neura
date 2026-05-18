/**
 * Inspector "View code" affordances (NEURA-544).
 *
 * Four small buttons that open a code-view resource tab in the
 * inspector workspace — designers can pop the JSX / tokens / schema /
 * story for the current component out of the right rail and into a
 * full-width tab without leaving the Inspector.
 *
 * Mounted by ``<CodeTab>`` (the natural code-related area for a
 * component) so the affordances ride alongside the existing edit
 * surface. Limited to ~32px of vertical chrome (the buttons row plus
 * its gap) so it doesn't push the editor below the fold.
 */
"use client";

import { useCallback } from "react";
import { FileCode2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  tabKey,
  useWorkbenchTabs,
  type OpenTab,
} from "@/lib/design-system/workbench-tabs";

type CodeLanguage = Extract<OpenTab, { kind: "code" }>["language"];

const LANGUAGES: ReadonlyArray<{ language: CodeLanguage; label: string }> = [
  { language: "jsx", label: "View JSX" },
  { language: "tokens", label: "View tokens" },
  { language: "schema", label: "View schema" },
  { language: "story", label: "View story" },
];

interface ViewCodeButtonsProps {
  /** Slug of the component the buttons open code views for. */
  slug: string;
  /** Component display name — used to label the resulting tab. */
  name: string;
}

export function ViewCodeButtons({ slug, name }: ViewCodeButtonsProps) {
  const { open } = useWorkbenchTabs("inspector");

  const openFor = useCallback(
    (language: CodeLanguage) => {
      open(
        {
          kind: "code",
          key: tabKey("code", { slug, language }),
          label: `${name} · ${language}`,
          componentSlug: slug,
          language,
        },
        { activate: true },
      );
    },
    [name, open, slug],
  );

  return (
    <div
      className="flex flex-wrap items-center gap-1.5"
      data-testid="inspector-view-code-buttons"
    >
      <span className="flex items-center gap-1 text-[10px] uppercase tracking-wider text-muted-foreground">
        <FileCode2 className="h-3 w-3" aria-hidden />
        Open
      </span>
      {LANGUAGES.map(({ language, label }) => (
        <Button
          key={language}
          type="button"
          size="sm"
          variant="outline"
          className="h-6 px-2 text-[11px]"
          onClick={() => openFor(language)}
          data-testid={`view-code-${language}`}
          aria-label={`${label} for ${name}`}
        >
          {label}
        </Button>
      ))}
    </div>
  );
}
