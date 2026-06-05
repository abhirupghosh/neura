/**
 * Workbench code-view body — renders one of four flavours of source for
 * a component, dispatched off the ``language`` discriminator from a
 * resource tab created by NEURA-544.
 *
 * Variants:
 *   - ``jsx``    : delegates to the existing <CodeTab> editing surface
 *                   so designers can save a new version of the
 *                   component's ``react_tsx`` source without leaving
 *                   the workbench.
 *   - ``tokens`` : pretty-prints the component's bound tokens (resolved
 *                   to full Token rows) as JSON. Drag-to-bind is owned
 *                   by NEURA-545; the empty-state hints at that flow.
 *   - ``schema`` : pretty-prints the canonical ``schema-row`` payload,
 *                   with a collapsible <ColumnsLegend> above it.
 *   - ``story``  : reads the resolved ``*.stories.tsx`` from disk. When
 *                   the file doesn't exist, shows the resolved path
 *                   plus a hint pointing at the schema repo.
 *
 * The shell (header + body) is identical across variants so the four
 * tabs feel like four tabs of the same surface, not four ad-hoc UIs.
 */
"use client";

import { useCallback, useMemo, useState } from "react";
import { Check, ChevronDown, ChevronRight, Copy, RefreshCw } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { CodeMirrorEditor } from "@/components/design-system/inspector/code-editor/code-mirror-editor";
import { CodeTab } from "@/components/design-system/inspector/code-tab";
import {
  useComponentStories,
  useSchemaRow,
  useTokenValuesForComponent,
  type ResolvedComponentTokenBinding,
} from "@/lib/design-system/code-views";
import type { OpenTab } from "@/lib/design-system/workbench-tabs";
import type { SchemaRow } from "@/lib/design-system/types";
import { cn } from "@/lib/utils";

/**
 * Languages a code-resource tab can render. Re-exported off the
 * ``OpenTab`` discriminated union so this file stays the single source
 * of truth for the dispatch logic.
 */
export type CodeResourceLanguage = Extract<OpenTab, { kind: "code" }>["language"];

interface CodeResourceTabProps {
  componentSlug: string;
  language: CodeResourceLanguage;
}

const LANGUAGE_LABEL: Record<CodeResourceLanguage, string> = {
  jsx: "JSX",
  tokens: "Tokens",
  schema: "Schema",
  story: "Story",
};

export function CodeResourceTab({
  componentSlug,
  language,
}: CodeResourceTabProps) {
  return (
    <div
      className="flex h-full min-h-0 flex-col"
      data-testid="code-resource-tab"
      data-slug={componentSlug}
      data-language={language}
    >
      {language === "jsx" ? (
        <JsxView componentSlug={componentSlug} />
      ) : language === "tokens" ? (
        <TokensView componentSlug={componentSlug} />
      ) : language === "schema" ? (
        <SchemaView componentSlug={componentSlug} />
      ) : (
        <StoryView componentSlug={componentSlug} />
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Shell — shared chrome (header + body) used by every read-only variant.
// ---------------------------------------------------------------------------

interface CodeShellProps {
  language: CodeResourceLanguage;
  path: string | null;
  source: string | null;
  onRefresh: () => void;
  loading: boolean;
  emptyState?: React.ReactNode;
  /** Optional extra content rendered between the header and the editor. */
  beforeEditor?: React.ReactNode;
}

function CodeShell({
  language,
  path,
  source,
  onRefresh,
  loading,
  emptyState,
  beforeEditor,
}: CodeShellProps) {
  return (
    <div className="flex h-full min-h-0 flex-col gap-2 p-3">
      <CodeHeader
        language={language}
        path={path}
        source={source ?? ""}
        onRefresh={onRefresh}
        loading={loading}
      />
      {beforeEditor}
      <div className="min-h-0 flex-1 overflow-hidden">
        {emptyState ? (
          emptyState
        ) : (
          <CodeMirrorEditor
            value={source ?? ""}
            language="react_tsx"
            readOnly
            height="100%"
            data-testid={`code-resource-editor-${language}`}
          />
        )}
      </div>
    </div>
  );
}

interface CodeHeaderProps {
  language: CodeResourceLanguage;
  path: string | null;
  source: string;
  onRefresh: () => void;
  loading: boolean;
}

function CodeHeader({
  language,
  path,
  source,
  onRefresh,
  loading,
}: CodeHeaderProps) {
  const [copied, setCopied] = useState(false);
  const onCopy = useCallback(async () => {
    if (!source) return;
    try {
      await navigator.clipboard.writeText(source);
      setCopied(true);
      setTimeout(() => setCopied(false), 1200);
    } catch {
      // Clipboard can fail when the document isn't focused or the
      // browser refuses permission. Surface nothing — the button just
      // doesn't latch and the designer can try again.
    }
  }, [source]);

  return (
    <header className="flex items-center gap-2 text-xs">
      <Badge
        variant="outline"
        className="font-mono uppercase tracking-wider"
        data-testid="code-resource-language-pill"
      >
        {LANGUAGE_LABEL[language]}
      </Badge>
      <span
        className="min-w-0 flex-1 truncate font-mono text-muted-foreground"
        title={path ?? undefined}
        data-testid="code-resource-path"
      >
        {path ?? "—"}
      </span>
      <Button
        type="button"
        size="sm"
        variant="ghost"
        onClick={onCopy}
        disabled={!source}
        data-testid="code-resource-copy"
        aria-label="Copy source"
      >
        {copied ? (
          <Check className="size-3.5" aria-hidden />
        ) : (
          <Copy className="size-3.5" aria-hidden />
        )}
      </Button>
      <Button
        type="button"
        size="sm"
        variant="ghost"
        onClick={onRefresh}
        disabled={loading}
        data-testid="code-resource-refresh"
        aria-label="Refresh source"
      >
        <RefreshCw
          className={cn("size-3.5", loading && "animate-spin")}
          aria-hidden
        />
      </Button>
    </header>
  );
}

// ---------------------------------------------------------------------------
// JSX view — delegates to <CodeTab> so the editor flow stays one place.
// ---------------------------------------------------------------------------

function JsxView({ componentSlug }: { componentSlug: string }) {
  return (
    <div
      className="flex h-full min-h-0 flex-col overflow-y-auto p-3"
      data-testid="code-resource-jsx"
    >
      <CodeTab kind="component" slug={componentSlug} />
    </div>
  );
}

// ---------------------------------------------------------------------------
// Tokens view — bound tokens, pretty-printed.
// ---------------------------------------------------------------------------

function TokensView({ componentSlug }: { componentSlug: string }) {
  const { data, isLoading, mutate } = useTokenValuesForComponent(componentSlug);

  const empty = !isLoading && (data ?? []).length === 0;
  const source = useMemo(
    () => (empty ? "" : prettyJson(serialiseBindings(data ?? []))),
    [data, empty],
  );

  return (
    <CodeShell
      language="tokens"
      path={null}
      source={source}
      loading={isLoading}
      onRefresh={() => void mutate()}
      emptyState={
        empty ? (
          <EmptyState
            testId="code-resource-tokens-empty"
            title="No tokens bound."
            body="Drag a token from the Inspector onto a prop to bind one."
          />
        ) : undefined
      }
    />
  );
}

function serialiseBindings(rows: ResolvedComponentTokenBinding[]) {
  return rows.map(({ binding, token }) => ({
    prop_name: binding.prop_name,
    token_family: binding.token_family,
    token_name: binding.token_name,
    token_id: binding.token_id,
    value: token?.value ?? null,
    description: token?.description ?? null,
    status: token?.status ?? null,
    version: token?.version ?? null,
  }));
}

// ---------------------------------------------------------------------------
// Schema view — canonical row + collapsible column legend.
// ---------------------------------------------------------------------------

function SchemaView({ componentSlug }: { componentSlug: string }) {
  const { data, isLoading, mutate } = useSchemaRow("component", componentSlug);
  const source = useMemo(
    () => (data ? prettyJson(data.row) : ""),
    [data],
  );

  return (
    <CodeShell
      language="schema"
      path={data ? `components/${componentSlug}` : null}
      source={source}
      loading={isLoading}
      onRefresh={() => void mutate()}
      beforeEditor={
        data ? <ColumnsLegend schema={data} /> : null
      }
    />
  );
}

interface ColumnsLegendProps {
  schema: SchemaRow;
}

/**
 * Collapsible legend showing the columns metadata for the schema-row
 * payload. Collapsed by default — most designers want the JSON, not
 * the column reference.
 */
function ColumnsLegend({ schema }: ColumnsLegendProps) {
  const [open, setOpen] = useState(false);
  return (
    <div
      className="rounded-md border bg-muted/30 text-xs"
      data-testid="code-resource-columns-legend"
    >
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-1.5 px-2 py-1.5 text-left text-muted-foreground hover:text-foreground"
        aria-expanded={open}
        data-testid="code-resource-columns-toggle"
      >
        {open ? (
          <ChevronDown className="size-3" aria-hidden />
        ) : (
          <ChevronRight className="size-3" aria-hidden />
        )}
        <span className="font-mono uppercase tracking-wider">
          {schema.columns.length} columns
        </span>
        {schema.updated_at ? (
          <span className="ml-auto font-mono text-[10px]">
            v{schema.version ?? "?"} · {schema.updated_at}
          </span>
        ) : null}
      </button>
      {open ? (
        <ul className="divide-y border-t">
          {schema.columns.map((col) => (
            <li
              key={col.name}
              className="flex items-center gap-2 px-2 py-1 font-mono text-[11px]"
              data-testid={`code-resource-column-${col.name}`}
            >
              <span className="min-w-0 flex-1 truncate text-foreground">
                {col.name}
              </span>
              <span className="text-muted-foreground">{col.type}</span>
              {col.nullable ? (
                <span className="text-surface-warning-foreground">null</span>
              ) : null}
              {col.is_jsonb ? (
                <span className="text-surface-info-foreground">jsonb</span>
              ) : null}
              {col.fk_to ? (
                <span className="text-surface-success-foreground">→ {col.fk_to}</span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Story view — *.stories.tsx source from the schema repo on disk.
// ---------------------------------------------------------------------------

function StoryView({ componentSlug }: { componentSlug: string }) {
  const { data, isLoading, mutate } = useComponentStories(componentSlug);
  const exists = data?.exists ?? false;

  return (
    <CodeShell
      language="story"
      path={data?.path ?? null}
      source={data?.source ?? ""}
      loading={isLoading}
      onRefresh={() => void mutate()}
      emptyState={
        !isLoading && data && !exists ? (
          <EmptyState
            testId="code-resource-story-empty"
            title="No stories file found."
            body={
              <>
                Expected at{" "}
                <code className="font-mono text-foreground">{data.path}</code>.
                Add a <code className="font-mono">.stories.tsx</code> file in
                the design-system schema repo.
              </>
            }
          />
        ) : undefined
      }
    />
  );
}

// ---------------------------------------------------------------------------
// Small primitives — empty state + JSON pretty-printer.
// ---------------------------------------------------------------------------

interface EmptyStateProps {
  testId: string;
  title: string;
  body: React.ReactNode;
}

function EmptyState({ testId, title, body }: EmptyStateProps) {
  return (
    <div
      className="flex h-full min-h-0 flex-col items-start justify-center gap-1 rounded-md border border-dashed bg-muted/20 p-4 text-sm"
      data-testid={testId}
    >
      <p className="font-medium">{title}</p>
      <p className="text-xs text-muted-foreground">{body}</p>
    </div>
  );
}

function prettyJson(value: unknown): string {
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}
