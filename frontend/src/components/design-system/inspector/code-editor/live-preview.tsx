/**
 * Live preview for the Inspector Code tab (Phase 7).
 *
 * Two render paths:
 *  - ``react_tsx``: Sandpack-based isolated iframe with Tailwind preloaded
 *    via CDN. The user's source ships verbatim as ``/App.tsx``; a thin
 *    ``/index.tsx`` entry imports it and renders with the props dict the
 *    Props panel hands us.
 *  - ``html``: simple sandboxed ``<iframe srcDoc>``. No JS execution
 *    required beyond what the markup itself does.
 *  - ``css`` / ``tailwind``: no live preview surface — show an empty state
 *    explaining that those languages need a component to mount inside.
 *
 * Debounce: editor → preview re-render runs after a 300ms quiet window so
 * the iframe doesn't thrash on every keystroke.
 *
 * Errors out of Sandpack are caught with an Error Boundary so a malformed
 * source doesn't crash the entire tab.
 */
"use client";

import {
  Component as ReactComponent,
  type ReactNode,
  useEffect,
  useMemo,
  useState,
} from "react";
import {
  Sandpack,
  type SandpackFiles,
} from "@codesandbox/sandpack-react";

import type { BlockCodeLanguage } from "@/lib/design-system/types";

interface LivePreviewProps {
  code: string;
  language: BlockCodeLanguage;
  props?: Record<string, unknown>;
  /** Override the height of the preview surface (defaults to ``280px``). */
  height?: string;
}

const TAILWIND_CDN = "https://cdn.tailwindcss.com";

// ---------------------------------------------------------------------------
// Error boundary
// ---------------------------------------------------------------------------

class PreviewErrorBoundary extends ReactComponent<
  { children: ReactNode },
  { error: Error | null }
> {
  state = { error: null as Error | null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidUpdate(prevProps: { children: ReactNode }) {
    if (prevProps.children !== this.props.children && this.state.error) {
      // New source → clear stale error so the user can recover by editing.
      this.setState({ error: null });
    }
  }

  render() {
    if (this.state.error) {
      return (
        <div
          className="flex h-full items-start gap-2 rounded-md border border-destructive/40 bg-destructive/5 p-3 text-xs text-destructive"
          data-testid="live-preview-error"
        >
          <span className="font-mono">{this.state.error.message}</span>
        </div>
      );
    }
    return this.props.children;
  }
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function useDebounced<T>(value: T, ms: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const handle = setTimeout(() => setDebounced(value), ms);
    return () => clearTimeout(handle);
  }, [value, ms]);
  return debounced;
}

function buildIndex(propsJson: string): string {
  return `import React from "react";
import { createRoot } from "react-dom/client";
import App from "./App";

const props = ${propsJson};

const el = document.getElementById("root");
if (el) {
  createRoot(el).render(React.createElement(App, props));
}
`;
}

function buildIndexHtml(): string {
  return `<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <script src="${TAILWIND_CDN}"></script>
    <style>
      body { margin: 0; font-family: ui-sans-serif, system-ui, sans-serif; }
    </style>
  </head>
  <body>
    <div id="root"></div>
  </body>
</html>
`;
}

function safePropsJson(props: Record<string, unknown> | undefined): string {
  try {
    return JSON.stringify(props ?? {});
  } catch {
    return "{}";
  }
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export function LivePreview({
  code,
  language,
  props,
  height = "280px",
}: LivePreviewProps) {
  const debouncedCode = useDebounced(code, 300);
  const debouncedProps = useDebounced(props, 300);

  const sandpackFiles = useMemo<SandpackFiles | null>(() => {
    if (language !== "react_tsx") return null;
    return {
      "/App.tsx": { code: debouncedCode || "export default function App(){return null;}\n" },
      "/index.tsx": { code: buildIndex(safePropsJson(debouncedProps)) },
      "/public/index.html": { code: buildIndexHtml() },
    };
  }, [debouncedCode, debouncedProps, language]);

  if (language === "react_tsx") {
    return (
      <PreviewErrorBoundary>
        <div
          className="overflow-hidden rounded-md border bg-background"
          data-testid="live-preview-react"
          style={{ height }}
        >
          {sandpackFiles ? (
            <Sandpack
              template="react-ts"
              files={sandpackFiles}
              customSetup={{
                dependencies: {
                  react: "^18.0.0",
                  "react-dom": "^18.0.0",
                },
                entry: "/index.tsx",
              }}
              options={{
                showNavigator: false,
                showTabs: false,
                showLineNumbers: false,
                showInlineErrors: true,
                editorHeight: 0,
                editorWidthPercentage: 0,
                wrapContent: true,
                recompileMode: "delayed",
                recompileDelay: 300,
              }}
              theme="auto"
            />
          ) : null}
        </div>
      </PreviewErrorBoundary>
    );
  }

  if (language === "html") {
    return (
      <iframe
        title="HTML live preview"
        sandbox="allow-scripts"
        srcDoc={debouncedCode}
        className="w-full rounded-md border bg-background"
        style={{ height }}
        data-testid="live-preview-html"
      />
    );
  }

  // css / tailwind — no host component to mount.
  return (
    <div
      className="flex items-center justify-center rounded-md border border-dashed bg-muted/30 p-4 text-xs text-muted-foreground"
      style={{ height }}
      data-testid="live-preview-empty"
    >
      Live preview is only available for <code className="font-mono">react_tsx</code>{" "}
      and <code className="font-mono">html</code> sources.
    </div>
  );
}
