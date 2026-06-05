/**
 * Inspector "Code" tab, read + edit + version-pick for the
 * ``block_code`` table (migration 007, REST API shipped in Phase 2).
 *
 * Per design-IDE Phase 4: every block in the hierarchy
 * (component / section / screen / page / flow) can carry up to four
 * implementations, ``react_tsx`` / ``html`` / ``css`` / ``tailwind``, * each with a full revision chain. This tab is the canonical UI for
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

import {
  useCallback,
  useEffect,
  useEffectEvent,
  useMemo,
  useReducer,
  useRef,
} from "react";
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
  DSComponent,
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
  /** Block slug, segment in the per-kind URL. */
  slug: string;
}

interface CodeTabState {
  language: BlockCodeLanguage;
  selectedVersionId: string | null;
  editing: boolean;
  draftSource: string;
  draftStatus: BlockStatus;
  saving: boolean;
  saveError: string | null;
  propsValue: Record<string, unknown>;
}

type CodeTabAction =
  | { type: "initialiseLanguage"; language: BlockCodeLanguage }
  | { type: "selectLanguage"; language: BlockCodeLanguage }
  | { type: "selectVersion"; versionId: string | null }
  | { type: "beginEdit"; source: string; status: BlockStatus }
  | { type: "cancelEdit" }
  | { type: "draftSource"; source: string }
  | { type: "draftStatus"; status: BlockStatus }
  | { type: "saveStarted" }
  | { type: "saveSucceeded" }
  | { type: "saveFailed"; message: string }
  | { type: "resetProps"; propsValue: Record<string, unknown> }
  | { type: "propsChanged"; propsValue: Record<string, unknown> };

function initialCodeTabState(): CodeTabState {
  return {
    language: "react_tsx",
    selectedVersionId: null,
    editing: false,
    draftSource: "",
    draftStatus: "draft",
    saving: false,
    saveError: null,
    propsValue: {},
  };
}

function codeTabReducer(
  state: CodeTabState,
  action: CodeTabAction,
): CodeTabState {
  switch (action.type) {
    case "initialiseLanguage":
      return { ...state, language: action.language };
    case "selectLanguage":
      return {
        ...state,
        language: action.language,
        selectedVersionId: null,
        editing: false,
      };
    case "selectVersion":
      return { ...state, selectedVersionId: action.versionId };
    case "beginEdit":
      return {
        ...state,
        draftSource: action.source,
        draftStatus: action.status,
        saveError: null,
        editing: true,
      };
    case "cancelEdit":
      return { ...state, editing: false, draftSource: "", saveError: null };
    case "draftSource":
      return { ...state, draftSource: action.source };
    case "draftStatus":
      return { ...state, draftStatus: action.status };
    case "saveStarted":
      return { ...state, saving: true, saveError: null };
    case "saveSucceeded":
      return {
        ...state,
        saving: false,
        editing: false,
        selectedVersionId: null,
      };
    case "saveFailed":
      return { ...state, saving: false, saveError: action.message };
    case "resetProps":
    case "propsChanged":
      return { ...state, propsValue: action.propsValue };
  }
}

function formatStamp(iso: string | null | undefined): string {
  if (!iso) return ",";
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

// ---------------------------------------------------------------------------
// Sub-components (same-file extraction to satisfy no-giant-component)
// ---------------------------------------------------------------------------

interface ControlRowProps {
  language: BlockCodeLanguage;
  selectedVersionId: string | null;
  editing: boolean;
  saving: boolean;
  languagesWithCode: Set<string>;
  historyRows: BlockCode[] | undefined;
  currentForLanguage: BlockCode | undefined;
  onSelectLanguage: (lang: BlockCodeLanguage) => void;
  onSelectVersion: (versionId: string | null) => void;
  onBeginEdit: () => void;
  onCancelEdit: () => void;
  onSave: () => void;
  activeRow: BlockCode | undefined;
}

function CodeTabControlRow({
  language,
  selectedVersionId,
  editing,
  saving,
  languagesWithCode,
  historyRows,
  currentForLanguage,
  onSelectLanguage,
  onSelectVersion,
  onBeginEdit,
  onCancelEdit,
  onSave,
  activeRow,
}: ControlRowProps) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <label className="flex items-center gap-1.5 text-[11px] uppercase tracking-wider text-muted-foreground">
        <FileCode2 className="size-3.5" />
        Language
        <select
          value={language}
          onChange={(e) => onSelectLanguage(e.target.value as BlockCodeLanguage)}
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
          <History className="size-3.5" />
          Version
          <select
            value={selectedVersionId ?? currentForLanguage?.id ?? ""}
            onChange={(e) =>
              onSelectVersion(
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
                {row.is_current ? " (current)" : ""} ,{" "}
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
              onClick={onCancelEdit}
              disabled={saving}
              data-testid="code-cancel"
            >
              Cancel
            </Button>
            <Button
              type="button"
              size="sm"
              onClick={onSave}
              disabled={saving}
              data-testid="code-save"
            >
              {saving ? (
                <>
                  <Loader2 className="mr-1.5 size-3.5 animate-spin" />
                  Saving…
                </>
              ) : (
                <>
                  <Save className="mr-1.5 size-3.5" />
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
            onClick={onBeginEdit}
            data-testid="code-edit-toggle"
          >
            {activeRow ? "Edit" : "Add code"}
          </Button>
        )}
      </div>
    </div>
  );
}

interface HistoryBannerProps {
  activeRow: BlockCode;
  onRestore: () => void;
}

function CodeTabHistoryBanner({ activeRow, onRestore }: HistoryBannerProps) {
  return (
    <div
      className="flex flex-wrap items-center gap-2 rounded-md border border-surface-warning-border bg-surface-warning px-3 py-2 text-xs"
      data-testid="code-history-banner"
    >
      <Badge variant="outline" className="font-mono text-[10px]">
        v{activeRow.version}
      </Badge>
      <span>
        Viewing an older version, created by{" "}
        <span className="font-mono">{activeRow.created_by ?? "unknown"}</span>{" "}
        on {formatStamp(activeRow.created_at)}.
      </span>
      <Button
        type="button"
        size="sm"
        variant="outline"
        className="ml-auto"
        onClick={onRestore}
        data-testid="code-restore"
      >
        Restore as current
      </Button>
    </div>
  );
}

interface EmptyStateProps {
  language: BlockCodeLanguage;
  onAdd: () => void;
}

function CodeTabEmptyState({ language, onAdd }: EmptyStateProps) {
  return (
    <div
      className="flex flex-col items-start gap-2 rounded-md border border-dashed bg-muted/30 p-4 text-sm"
      data-testid="code-empty"
    >
      <p className="font-medium">
        No <span className="font-mono">{language}</span> code stored for this block yet.
      </p>
      <p className="text-xs text-muted-foreground">
        Add a <code className="font-mono">{language}</code>{" "}
        implementation to make this block runnable in the workshop.
      </p>
      <Button type="button" size="sm" onClick={onAdd} data-testid="code-empty-add">
        Add {LANGUAGE_LABEL[language]}
      </Button>
    </div>
  );
}

interface EditorGridProps {
  editing: boolean;
  draftSource: string;
  draftStatus: BlockStatus;
  activeRow: BlockCode | undefined;
  language: BlockCodeLanguage;
  previewSource: string;
  propsValue: Record<string, unknown>;
  showPropsPanel: boolean;
  componentRow: DSComponent | undefined;
  kind: BlockCodeKind;
  onDraftSource: (source: string) => void;
  onDraftStatus: (status: BlockStatus) => void;
  onPropsChanged: (propsValue: Record<string, unknown>) => void;
}

function CodeTabEditorGrid({
  editing,
  draftSource,
  draftStatus,
  activeRow,
  language,
  previewSource,
  propsValue,
  showPropsPanel,
  componentRow,
  kind,
  onDraftSource,
  onDraftStatus,
  onPropsChanged,
}: EditorGridProps) {
  return (
    <div
      className="grid gap-3"
      style={{
        gridTemplateColumns: showPropsPanel
          ? "minmax(0, 1fr) minmax(0, 1fr) minmax(220px, 0.6fr)"
          : "minmax(0, 1fr) minmax(0, 1fr)",
      }}
      data-testid="code-tab-grid"
    >
      {/* Column 1, Editor */}
      <div className="flex min-w-0 flex-col gap-2">
        {editing ? (
          <CodeMirrorEditor
            value={draftSource}
            onChange={onDraftSource}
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
                onChange={(e) => onDraftStatus(e.target.value as BlockStatus)}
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

      {/* Column 2, Live preview */}
      <div className="flex min-w-0 flex-col gap-2">
        <h4 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
          Preview
        </h4>
        <LivePreview code={previewSource} language={language} props={propsValue} />
      </div>

      {/* Column 3, Props panel (components only). */}
      {showPropsPanel ? (
        <div className="flex min-w-0 flex-col gap-2">
          <PropsPanel
            propsSchema={
              componentRow?.props_schema as Record<string, unknown> | null | undefined
            }
            defaultProps={
              (componentRow?.default_props as Record<string, unknown>) ?? null
            }
            value={propsValue}
            onChange={onPropsChanged}
            componentName={componentRow?.name ?? "Component"}
            componentSlug={kind === "component" ? componentRow?.slug : undefined}
          />
        </div>
      ) : null}
    </div>
  );
}

interface FooterProps {
  activeRow: BlockCode;
}

function CodeTabFooter({ activeRow }: FooterProps) {
  return (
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
            by <span className="font-mono">{activeRow.created_by}</span>
          </span>
        </>
      ) : null}
    </footer>
  );
}

// ---------------------------------------------------------------------------
// Main export
// ---------------------------------------------------------------------------

export function CodeTab({ kind, slug }: CodeTabProps) {
  const { mutate } = useSWRConfig();
  const { showToast } = useInspectorToast();
  const [state, dispatch] = useReducer(
    codeTabReducer,
    undefined,
    initialCodeTabState,
  );

  const { data: currentRows, isLoading, error } = useBlockCode(kind, slug);
  // For components, pull the full row so we can expose ``props_schema`` +
  // ``default_props`` to the structured props panel. Other kinds get
  // ``undefined`` and the panel renders its empty state.
  const { data: componentRow } = useComponent(
    kind === "component" ? slug : null,
  );

  const blockKey = `${kind}\u0000${slug}`;
  const languageInitialisedForRef = useRef<string | null>(null);
  useEffect(() => {
    if (languageInitialisedForRef.current === blockKey || !currentRows) return;
    languageInitialisedForRef.current = blockKey;
    dispatch({
      type: "initialiseLanguage",
      language: pickInitialLanguage(currentRows),
    });
  }, [blockKey, currentRows]);

  const { data: historyRows } = useBlockCodeHistory(
    kind,
    slug,
    state.language,
  );

  const currentForLanguage = useMemo<BlockCode | undefined>(
    () =>
      (currentRows ?? []).find(
        (row) => row.language === state.language && row.is_current,
      ),
    [currentRows, state.language],
  );

  const activeRow = useMemo<BlockCode | undefined>(() => {
    if (state.selectedVersionId && historyRows) {
      const hit = historyRows.find((row) => row.id === state.selectedVersionId);
      if (hit) return hit;
    }
    return currentForLanguage;
  }, [state.selectedVersionId, historyRows, currentForLanguage]);

  const viewingHistory = Boolean(
    state.selectedVersionId &&
      currentForLanguage &&
      state.selectedVersionId !== currentForLanguage.id,
  );

  // Props panel state. Seeded with ``default_props`` and re-seeded when
  // the underlying component flips.
  const propsResetKey = `${componentRow?.id ?? ""}\u0000${JSON.stringify(componentRow?.default_props ?? null)}`;
  const syncedPropsResetKeyRef = useRef<string | null>(null);
  useEffect(() => {
    if (syncedPropsResetKeyRef.current === propsResetKey) return;
    syncedPropsResetKeyRef.current = propsResetKey;
    dispatch({
      type: "resetProps",
      propsValue: componentRow?.default_props
        ? { ...(componentRow.default_props as Record<string, unknown>) }
        : {},
    });
  }, [componentRow?.default_props, propsResetKey]);

  const beginEdit = useCallback(
    (seedSource: string, seedStatus: BlockStatus = "draft") => {
      dispatch({
        type: "beginEdit",
        source: seedSource,
        status: seedStatus,
      });
    },
    [],
  );

  const cancelEdit = useCallback(() => {
    dispatch({ type: "cancelEdit" });
  }, []);

  const performSave = useCallback(async () => {
    if (!state.draftSource.trim()) {
      dispatch({ type: "saveFailed", message: "Source can't be empty." });
      return;
    }
    dispatch({ type: "saveStarted" });
    try {
      await saveBlockCode(kind, slug, state.language, {
        source: state.draftSource,
        status: state.draftStatus,
      });
      await Promise.all([
        mutate(blockCodeKey.list(kind, slug)),
        mutate(blockCodeKey.history(kind, slug, state.language)),
        mutate(blockCodeKey.history(kind, slug)),
      ]);
      dispatch({ type: "saveSucceeded" });
      showToast("Code saved as a new draft version.", "success");
    } catch (err) {
      let message: string;
      if (err instanceof DesignSystemFetchError) {
        if (err.status === 401) {
          message =
            "You need to sign in to edit code for this block. Reload the page once you're signed in.";
        } else if (err.status === 403) {
          message =
            "This session is using the shared service token, writing code requires a per-user Better Auth session.";
        } else if (err.status === 422 || err.status === 400) {
          message = `Server rejected the payload (${err.status}). ${describeDetail(err.detail)}`;
        } else {
          message = `Save failed (${err.status}). Try again in a moment.`;
        }
      } else {
        message = "Save failed, network error. Try again.";
      }
      dispatch({ type: "saveFailed", message });
    }
  }, [
    kind,
    slug,
    state.draftSource,
    state.draftStatus,
    state.language,
    mutate,
    showToast,
  ]);

  const saveFromShortcut = useEffectEvent(() => {
    if (!state.saving) void performSave();
  });

  useEffect(() => {
    if (!state.editing) return;
    function onKey(e: KeyboardEvent) {
      const isMod = e.metaKey || e.ctrlKey;
      if (isMod && e.key.toLowerCase() === "s") {
        e.preventDefault();
        saveFromShortcut();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [state.editing]);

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
        <Loader2 className="size-3.5 animate-spin" />
        Loading code…
      </div>
    );
  }

  const languagesWithCode = new Set<string>();
  for (const row of currentRows ?? []) {
    if (row.is_current) languagesWithCode.add(row.language);
  }

  const previewSource = state.editing
    ? state.draftSource
    : activeRow?.source ?? "";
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
          workbench resource tab. Components-only, the other block
          kinds don't have stories/schema/token routes wired through
          the workbench tabs (yet). */}
      {kind === "component" ? (
        <ViewCodeButtons slug={slug} name={componentRow?.name ?? slug} />
      ) : null}

      {/* Top control row: language picker + version dropdown + edit toggle */}
      <CodeTabControlRow
        language={state.language}
        selectedVersionId={state.selectedVersionId}
        editing={state.editing}
        saving={state.saving}
        languagesWithCode={languagesWithCode}
        historyRows={historyRows}
        currentForLanguage={currentForLanguage}
        onSelectLanguage={(language) => dispatch({ type: "selectLanguage", language })}
        onSelectVersion={(versionId) => dispatch({ type: "selectVersion", versionId })}
        onBeginEdit={() => beginEdit(activeRow?.source ?? "", activeRow?.status ?? "draft")}
        onCancelEdit={cancelEdit}
        onSave={() => void performSave()}
        activeRow={activeRow}
      />

      {/* History banner. */}
      {viewingHistory && activeRow ? (
        <CodeTabHistoryBanner
          activeRow={activeRow}
          onRestore={() => beginEdit(activeRow.source, "draft")}
        />
      ) : null}

      {/* Save error surface. */}
      {state.saveError ? (
        <div
          className="rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-xs text-destructive"
          data-testid="code-save-error"
        >
          {state.saveError}
        </div>
      ) : null}

      {/* Empty state. */}
      {!state.editing && !activeRow ? (
        <CodeTabEmptyState
          language={state.language}
          onAdd={() => beginEdit("", "draft")}
        />
      ) : null}

      {/* Three-column editor surface, Editor / Preview / Props. Stacks
          vertically below 1200px via the responsive grid template. */}
      {state.editing || activeRow ? (
        <CodeTabEditorGrid
          editing={state.editing}
          draftSource={state.draftSource}
          draftStatus={state.draftStatus}
          activeRow={activeRow}
          language={state.language}
          previewSource={previewSource}
          propsValue={state.propsValue}
          showPropsPanel={showPropsPanel}
          componentRow={componentRow}
          kind={kind}
          onDraftSource={(source) => dispatch({ type: "draftSource", source })}
          onDraftStatus={(status) => dispatch({ type: "draftStatus", status })}
          onPropsChanged={(propsValue) => dispatch({ type: "propsChanged", propsValue })}
        />
      ) : null}

      {/* Footer meta. */}
      {activeRow && !state.editing ? (
        <CodeTabFooter activeRow={activeRow} />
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
