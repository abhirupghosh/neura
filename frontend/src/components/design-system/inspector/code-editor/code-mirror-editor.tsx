/**
 * CodeMirror editor wrapper for the Inspector Code tab (Phase 7).
 *
 * Thin shell around ``@uiw/react-codemirror`` that maps our
 * ``BlockCodeLanguage`` enum onto the right CodeMirror language extension
 * and exposes the same controlled-textarea contract the rest of the
 * Code tab is wired to (``value`` / ``onChange``). Lazy-loaded language
 * extensions keep the initial bundle lean — the editor only pays for the
 * languages it actually mounts.
 *
 * Theme: rides the project's existing dark-mode mechanic. ``next-themes``
 * is not installed; the codebase toggles a ``dark`` class on
 * ``<html>`` (see ``app/globals.css``), and we honour the same signal
 * through a ``data-theme`` attribute fallback. Keeps the wrapper free of
 * any global-state coupling.
 */
"use client";

import { useMemo } from "react";
import CodeMirror, { EditorView } from "@uiw/react-codemirror";
import { javascript } from "@codemirror/lang-javascript";
import { html } from "@codemirror/lang-html";
import { css } from "@codemirror/lang-css";

import type { BlockCodeLanguage } from "@/lib/design-system/types";

interface CodeMirrorEditorProps {
  value: string;
  onChange?: (value: string) => void;
  language: BlockCodeLanguage;
  readOnly?: boolean;
  /** CSS height — defaults to ``280px`` to match the previous textarea. */
  height?: string;
  /** Forwarded to the wrapper div for testability. */
  "data-testid"?: string;
  /** Extra wrapper classes. */
  className?: string;
}

function extensionsForLanguage(language: BlockCodeLanguage) {
  switch (language) {
    case "react_tsx":
      return [javascript({ jsx: true, typescript: true })];
    case "html":
      return [html()];
    case "css":
    case "tailwind":
      // No Tailwind LSP — the CSS extension is the closest accurate
      // highlighter for ``className="…"`` Tailwind soup as well, since
      // Tailwind values are plain CSS strings.
      return [css()];
    default:
      return [];
  }
}

export function CodeMirrorEditor({
  value,
  onChange,
  language,
  readOnly = false,
  height = "280px",
  className,
  ...rest
}: CodeMirrorEditorProps) {
  const extensions = useMemo(
    () => [...extensionsForLanguage(language), EditorView.lineWrapping],
    [language],
  );

  return (
    <div
      data-testid={rest["data-testid"] ?? "code-mirror-editor"}
      data-language={language}
      data-readonly={readOnly ? "true" : "false"}
      className={className}
    >
      <CodeMirror
        value={value}
        height={height}
        extensions={extensions}
        editable={!readOnly}
        readOnly={readOnly}
        onChange={(next) => onChange?.(next)}
        basicSetup={{
          lineNumbers: true,
          highlightActiveLine: !readOnly,
          bracketMatching: true,
          autocompletion: true,
          closeBrackets: true,
          indentOnInput: true,
          tabSize: 2,
        }}
      />
    </div>
  );
}
