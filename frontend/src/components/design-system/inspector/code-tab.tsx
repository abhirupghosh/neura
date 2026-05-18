/**
 * Inspector "Code" tab — read + edit + version-pick for the
 * ``block_code`` table (migration 007, REST API shipped in Phase 2).
 *
 * Per design-IDE Phase 4: every block in the hierarchy
 * (component / section / screen / page / flow) can carry up to four
 * implementations — ``react_tsx`` / ``html`` / ``css`` / ``tailwind`` —
 * each with a full revision chain. This tab is the canonical UI for
 * picking a language, browsing prior versions, and saving a new
 * version (which the backend stamps as ``status='draft'`` and tags
 * with the per-user email via the proxy).
 *
 * Phase 7 upgrades the editing surface:
 *   - Real CodeMirror editor (syntax highlighting, line numbers,
 *     bracket matching) replaces the styled ``<Textarea>``.
 *   - Sandpack-based live preview pane renders ``react_tsx`` (and a
 *     sandboxed iframe handles ``html``).
 *   - Components with a ``props_schema`` expose a structured props
 *     panel; prop edits flow straight into the preview and a
 *     "Copy as JSX" action mints the current prop set.
 *
 * The contract consumed by ``detail-tabs.tsx`` (`<CodeTab kind, slug />`)
 * is intentionally unchanged.
 */
"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useSWRConfig } from "swr";
import { Save, History, FileCode2, Loader2 } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  blockCodeKey,
  saveBlockCode,
  useBlockCode,
  useBlockCodeHistory,
} from "@/lib/design-system/block-code";
import { DesignSystemFetchError } from "@/lib/design-system/fetcher";
import { useComponent } from "@/lib/design-system/hooks";
import { BLOCK_CODE_LANGUAGES } from "@/lib/design-system/types";
import type {
  BlockCode,
  BlockCodeKind,
  BlockCodeLanguage,
  BlockStatus,
} from "@/lib/design-system/types";
import { useInspectorToast } from "./toast";
import { CodeMirrorEditor } from "./code-editor/code-mirror-editor";
import { LivePreview } from "./code-editor/live-preview";
import { PropsPanel } from "./code-editor/props-panel";
import { ViewCodeButtons } from "./view-code-buttons";

const LANGUAGE_LABEL: Record<BlockCodeLanguage, string> = {
  react_tsx: "React (.tsx)",
  html: "HTML",
  css: "CSS",
  tailwind: "Tailwind",
};

const STATUS_OPTIONS: BlockStatus[] = [
  "draft",
  "proposed",
  "approved",
  "rejected",
  "deprecated",
];

interface CodeTabProps {
  /** Singular block kind this tab is editing (component / section / …). */
  kind: BlockCodeKind;
  /** Block slug — segment in the per-kind URL. */
  slug: string;
}

function formatStamp(iso: string | null | undefined): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString(undefined, {
      year: "numeric",
      month: "short",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return iso;
  }
}

function pickInitialLanguage(rows: BlockCode[] | undefined): BlockCodeLanguage {
  if (!rows || rows.length === 0) return "react_tsx";
  const has = (lang: BlockCodeLanguage) =>
    rows.some((r) => r.language === lang && r.is_current);
  if (has("react_tsx")) return "react_tsx";
  return rows[0].language as BlockCodeLanguage;
}

export function CodeTab({ kind, slug }: CodeTabProps) {
  const { mutate } = useSWRConfig();
  const { showToast } = useInspectorToast();

  const { data: currentRows, isLoading, error } = useBlockCode(kind, slug);
  // For components, pull the full row so we can expose ``props_schema`` +
  // ``default_props`` to the structured props panel. Other kinds get
  // ``undefined`` and the panel renders its empty state.
  const { data: componentRow } = useComponent(
    kind === "component" ? slug : null,
  );

  const [language, setLanguage] = useState<BlockCodeLanguage>("react_tsx");
  const [languageInitialised, setLanguageInitialised] = useState(false);
  useEffect(() => {
    if (!languageInitialised && currentRows) {
      setLanguage(pickInitialLanguage(currentRows));
      setLanguageInitialised(true);
    }
  }, [currentRows, languageInitialised]);

  const { data: historyRows } = useBlockCodeHistory(kind, slug, language);

  const currentForLanguage = useMemo<BlockCode | undefined>(
    () =>
      (currentRows ?? []).find(
        (row) => row.language === language && row.is_current,
      ),
    [currentRows, language],
  );

  const [selectedVersionId, setSelectedVersionId] = useState<string | null>(
    null,
  );
  useEffect(() => {
    setSelectedVersionId(null);
    setEditing(false);
  }, [language]);

  const activeRow = useMemo<BlockCode | undefined>(() => {
    if (selectedVersionId && historyRows) {
      const hit = historyRows.find((row) => row.id === selectedVersionId);
      if (hit) return hit;
    }
    return currentForLanguage;
  }, [selectedVersionId, historyRows, currentForLanguage]);

  const viewingHistory = Boolean(
    selectedVersionId &&
      currentForLanguage &&
      selectedVersionId !== currentForLanguage.id,
  );

  const [editing, setEditing] = useState(false);
  const [draftSource, setDraftSource] = useState<string>("");
  const [draftStatus, setDraftStatus] = useState<BlockStatus>("draft");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  // Props panel state. Seeded with ``default_props`` and re-seeded when
  // the underlying component flips.
  const [propsValue, setPropsValue] = useState<Record<string, unknown>>({});
  useEffect(() => {
    if (componentRow?.default_props) {
      setPropsValue({ ...(componentRow.default_props as Record<string, unknown>) });
    } else {
      setPropsValue({});
    }
  }, [componentRow?.id, componentRow?.default_props]);

  const beginEdit = useCallback(
    (seedSource: string, seedStatus: BlockStatus = "draft") => {
      setDraftSource(seedSource);
      setDraftStatus(seedStatus);
      setSaveError(null);
      setEditing(true);
    },
    [],
  );

  const cancelEdit = useCallback(() => {
    setEditing(false);
    setDraftSource("");
    setSaveError(null);
  }, []);

  const performSave = useCallback(async () => {
    if (!draftSource.trim()) {
      setSaveError("Source can't be empty.");
      return;
    }
    setSaving(true);
    setSaveError(null);
    try {
      await saveBlockCode(kind, slug, language, {
        source: draftSource,
        status: draftStatus,
      });
      await Promise.all([
        mutate(blockCodeKey.list(kind, slug)),
        mutate(blockCodeKey.history(kind, slug, language)),
        mutate(blockCodeKey.history(kind, slug)),
      ]);
      setEditing(false);
      setSelectedVersionId(null);
      showToast("Code saved as a new draft version.", "success");
    } catch (err) {
      if (err instanceof DesignSystemFetchError) {
        if (err.status === 401) {
          setSaveError(
            "You need to sign in to edit code for this block. Reload the page once you're signed in.",
          );
        } else if (err.status === 403) {
          setSaveError(
            "This session is using the shared service token — writing code requires a per-user Better Auth session.",
          );
        } else if (err.status === 422 || err.status === 400) {
          setSaveError(
            `Server rejected the payload (${err.status}). ${describeDetail(err.detail)}`,
          );
        } else {
          setSaveError(`Save failed (${err.status}). Try again in a moment.`);
        }
      } else {
        setSaveError("Save failed — network error. Try again.");
      }
    } finally {
      setSaving(false);
    }
  }, [
    draftSource,
    draftStatus,
    kind,
    slug,
    language,
    mutate,
    showToast,
  ]);

  useEffect(() => {
    if (!editing) return;
    function onKey(e: KeyboardEvent) {
      const isMod = e.metaKey || e.ctrlKey;
      if (isMod && e.key.toLowerCase() === "s") {
        e.preventDefault();
        if (!saving) void performSave();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [editing, performSave, saving]);

  // ---------- Render ----------

  if (error) {
    return (
      <div
        className="rounded-md border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive"
        data-testid="inspector-tab-code-error"
      >
        Failed to load code for{" "}
        <code className="font-mono">{slug}</code>:{" "}
        {(error as Error).message}
      </div>
    );
  }

  if (isLoading && !currentRows) {
    return (
      <div
        className="flex items-center gap-2 text-xs text-muted-foreground"
        data-testid="inspector-tab-code-loading"
      >
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
        Loading code…
      </div>
    );
  }

  const languagesWithCode = new Set(
    (currentRows ?? []).filter((r) => r.is_current).map((r) => r.language),
  );

  const previewSource = editing ? draftSource : activeRow?.source ?? "";
  const showPropsPanel =
    kind === "component" && Boolean(componentRow?.props_schema);

  return (
    <div
      className="flex flex-col gap-3"
      data-testid="inspector-tab-code"
      data-kind={kind}
      data-slug={slug}
    >
      {/* NEURA-544: pop one of the four code views out into a full-width
          workbench resource tab. Components-only — the other block
          kinds don't have stories/schema/token routes wired through
          the workbench tabs (yet). */}
      {kind === "component" ? (
        <ViewCodeButtons slug={slug} name={componentRow?.name ?? slug} />
      ) : null}

      {/* Top control row: language picker + version dropdown + edit toggle */}
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex items-center gap-1.5 text-[11px] uppercase tracking-wider text-muted-foreground">
          <FileCode2 className="h-3.5 w-3.5" />
          Language
          <select
            value={language}
            onChange={(e) => setLanguage(e.target.value as BlockCodeLanguage)}
            className="h-7 rounded-md border border-input bg-background px-1.5 text-xs font-mono normal-case tracking-normal"
            data-testid="code-language-select"
          >
            {BLOCK_CODE_LANGUAGES.map((lang) => (
              <option key={lang} value={lang}>
                {LANGUAGE_LABEL[lang]}
                {languagesWithCode.has(lang) ? " •" : ""}
              </option>
            ))}
          </select>
        </label>

        {(historyRows?.length ?? 0) > 0 ? (
          <label className="flex items-center gap-1.5 text-[11px] uppercase tracking-wider text-muted-foreground">
            <History className="h-3.5 w-3.5" />
            Version
            <select
              value={selectedVersionId ?? currentForLanguage?.id ?? ""}
              onChange={(e) =>
                setSelectedVersionId(
                  e.target.value === (currentForLanguage?.id ?? "")
                    ? null
                    : e.target.value,
                )
              }
              className="h-7 rounded-md border border-input bg-background px-1.5 text-xs font-mono normal-case tracking-normal"
              data-testid="code-version-select"
              disabled={editing}
            >
              {(historyRows ?? []).map((row) => (
                <option key={row.id} value={row.id}>
                  v{row.version}
                  {row.is_current ? " (current)" : ""} —{" "}
                  {formatStamp(row.created_at)}
                </option>
              ))}
            </select>
          </label>
        ) : null}

        <div className="ml-auto flex items-center gap-2">
          {editing ? (
            <>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={cancelEdit}
                disabled={saving}
                data-testid="code-cancel"
              >
                Cancel
              </Button>
              <Button
                type="button"
                size="sm"
                onClick={() => void performSave()}
                disabled={saving}
                data-testid="code-save"
              >
                {saving ? (
                  <>
                    <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                    Saving…
                  </>
                ) : (
                  <>
                    <Save className="mr-1.5 h-3.5 w-3.5" />
                    Save version
                  </>
                )}
              </Button>
            </>
          ) : (
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() =>
                beginEdit(
                  activeRow?.source ?? "",
                  activeRow?.status ?? "draft",
                )
              }
              data-testid="code-edit-toggle"
            >
              {activeRow ? "Edit" : "Add code"}
            </Button>
          )}
        </div>
      </div>

      {/* History banner. */}
      {viewingHistory && activeRow ? (
        <div
          className="flex flex-wrap items-center gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs"
          data-testid="code-history-banner"
        >
          <Badge variant="outline" className="font-mono text-[10px]">
            v{activeRow.version}
          </Badge>
          <span>
            Viewing an older version — created by{" "}
            <span className="font-mono">
              {activeRow.created_by ?? "unknown"}
            </span>{" "}
            on {formatStamp(activeRow.created_at)}.
          </span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="ml-auto"
            onClick={() => beginEdit(activeRow.source, "draft")}
            data-testid="code-restore"
          >
            Restore as current
          </Button>
        </div>
      ) : null}

      {/* Save error surface. */}
      {saveError ? (
        <div
          className="rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-xs text-destructive"
          data-testid="code-save-error"
        >
          {saveError}
        </div>
      ) : null}

      {/* Empty state. */}
      {!editing && !activeRow ? (
        <div
          className="flex flex-col items-start gap-2 rounded-md border border-dashed bg-muted/30 p-4 text-sm"
          data-testid="code-empty"
        >
          <p className="font-medium">
            No <span className="font-mono">{language}</span> code stored for
            this block yet.
          </p>
          <p className="text-xs text-muted-foreground">
            Add a <code className="font-mono">{language}</code>{" "}
            implementation to make this block runnable in the workshop.
          </p>
          <Button
            type="button"
            size="sm"
            onClick={() => beginEdit("", "draft")}
            data-testid="code-empty-add"
          >
            Add {LANGUAGE_LABEL[language]}
          </Button>
        </div>
      ) : null}

      {/* Three-column editor surface — Editor / Preview / Props. Stacks
          vertically below 1200px via the responsive grid template. */}
      {editing || activeRow ? (
        <div
          className="grid gap-3"
          style={{
            gridTemplateColumns: showPropsPanel
              ? "minmax(0, 1fr) minmax(0, 1fr) minmax(220px, 0.6fr)"
              : "minmax(0, 1fr) minmax(0, 1fr)",
          }}
          data-testid="code-tab-grid"
        >
          {/* Column 1 — Editor */}
          <div className="flex min-w-0 flex-col gap-2">
            {editing ? (
              <CodeMirrorEditor
                value={draftSource}
                onChange={setDraftSource}
                language={language}
                data-testid="code-editor"
              />
            ) : activeRow ? (
              <CodeMirrorEditor
                value={activeRow.source}
                language={language}
                readOnly
                data-testid="code-viewer"
              />
            ) : null}

            {editing ? (
              <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
                <label className="flex items-center gap-1.5">
                  <span className="uppercase tracking-wider">Status</span>
                  <select
                    value={draftStatus}
                    onChange={(e) =>
                      setDraftStatus(e.target.value as BlockStatus)
                    }
                    className="h-7 rounded-md border border-input bg-background px-1.5 text-xs font-mono uppercase"
                    data-testid="code-status-select"
                  >
                    {STATUS_OPTIONS.map((s) => (
                      <option key={s} value={s}>
                        {s}
                      </option>
                    ))}
                  </select>
                </label>
                <span className="ml-auto">
                  <kbd className="rounded border bg-muted px-1 py-0.5 font-mono text-[10px]">
                    ⌘S
                  </kbd>{" "}
                  saves a new version
                </span>
              </div>
            ) : null}
          </div>

          {/* Column 2 — Live preview */}
          <div className="flex min-w-0 flex-col gap-2">
            <h4 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
              Preview
            </h4>
            <LivePreview
              code={previewSource}
              language={language}
              props={propsValue}
            />
          </div>

          {/* Column 3 — Props panel (components only). */}
          {showPropsPanel ? (
            <div className="flex min-w-0 flex-col gap-2">
              <PropsPanel
                propsSchema={
                  componentRow?.props_schema as
                    | Record<string, unknown>
                    | null
                    | undefined
                }
                defaultProps={
                  (componentRow?.default_props as Record<string, unknown>) ??
                  null
                }
                value={propsValue}
                onChange={setPropsValue}
                componentName={componentRow?.name ?? "Component"}
                componentSlug={
                  kind === "component" ? componentRow?.slug : undefined
                }
              />
            </div>
          ) : null}
        </div>
      ) : null}

      {/* Footer meta. */}
      {activeRow && !editing ? (
        <footer className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
          <Badge variant="outline" className="font-mono text-[10px]">
            v{activeRow.version}
          </Badge>
          <span className="font-mono uppercase">{activeRow.status}</span>
          <span>·</span>
          <span>{formatStamp(activeRow.created_at)}</span>
          {activeRow.created_by ? (
            <>
              <span>·</span>
              <span>
                by{" "}
                <span className="font-mono">{activeRow.created_by}</span>
              </span>
            </>
          ) : null}
        </footer>
      ) : null}
    </div>
  );
}

function describeDetail(detail: unknown): string {
  if (!detail) return "";
  if (typeof detail === "string") return detail;
  if (typeof detail === "object") {
    const obj = detail as { message?: unknown; detail?: unknown };
    if (typeof obj.message === "string") return obj.message;
    if (typeof obj.detail === "string") return obj.detail;
  }
  try {
    return JSON.stringify(detail);
  } catch {
    return "";
  }
}
