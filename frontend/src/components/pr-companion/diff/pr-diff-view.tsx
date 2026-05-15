"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import useSWR from "swr";
import {
  Columns2,
  FileText,
  Maximize2,
  Minimize2,
  Moon,
  Rows3,
  Sun,
  SunMoon,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { fetchPRFiles } from "@/lib/api/pr-diff";

import { PrDiffError } from "./pr-diff-error";
import { PrDiffFile, type DiffStyle, type ThemeType } from "./pr-diff-file";
import { PrDiffLoading } from "./pr-diff-loading";
import { PrFileTree } from "./pr-file-tree";
import { useMediaQuery } from "./use-media-query";

interface PrDiffViewProps {
  owner: string;
  repo: string;
  prNumber: number;
}

export function PrDiffView({ owner, repo, prNumber }: PrDiffViewProps) {
  const { data, error, isLoading } = useSWR(
    ["pr-files", owner, repo, prNumber],
    () => fetchPRFiles(owner, repo, prNumber),
    { revalidateOnFocus: false }
  );

  // Auto-switch to unified below 900px. The user toggle still wins when set
  // explicitly via the buttons.
  const isNarrow = useMediaQuery("(max-width: 899px)");
  const [diffStyleOverride, setDiffStyleOverride] = useState<DiffStyle | null>(null);
  const effectiveDiffStyle: DiffStyle =
    diffStyleOverride ?? (isNarrow ? "unified" : "split");

  const [themeType, setThemeType] = useState<ThemeType>("system");
  const [expanded, setExpanded] = useState(true);
  const [activeFileId, setActiveFileId] = useState<string | undefined>();

  const containerRef = useRef<HTMLDivElement | null>(null);
  const fileRefs = useRef<Map<string, HTMLElement>>(new Map());

  const handleSelect = useCallback((fileId: string) => {
    setActiveFileId(fileId);
    const target =
      fileRefs.current.get(fileId) ??
      (typeof document !== "undefined" ? document.getElementById(fileId) : null);
    if (target) {
      target.scrollIntoView({ behavior: "smooth", block: "start" });
    } else if (typeof window !== "undefined") {
      window.location.hash = fileId;
    }
  }, []);

  // Track the most-visible file for breadcrumb / file-tree highlight.
  useEffect(() => {
    if (typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries
          .filter((entry) => entry.isIntersecting)
          .sort((a, b) => b.intersectionRatio - a.intersectionRatio);
        if (visible[0]?.target?.id) {
          setActiveFileId(visible[0].target.id);
        }
      },
      { rootMargin: "-40% 0px -55% 0px", threshold: [0, 0.25, 0.5, 1] }
    );
    fileRefs.current.forEach((node) => observer.observe(node));
    return () => observer.disconnect();
  }, [data]);

  const registerRef = useCallback((fileId: string) => {
    return (node: HTMLElement | null) => {
      if (node) {
        fileRefs.current.set(fileId, node);
      } else {
        fileRefs.current.delete(fileId);
      }
    };
  }, []);

  const files = useMemo(() => data?.files ?? [], [data]);

  if (isLoading) {
    return <PrDiffLoading />;
  }
  if (error) {
    return (
      <PrDiffError message={error instanceof Error ? error.message : undefined} />
    );
  }
  if (files.length === 0) {
    return (
      <div className="rounded-lg border bg-card p-6 text-center text-sm text-muted-foreground">
        No changed files in this PR.
      </div>
    );
  }

  return (
    <section
      ref={containerRef}
      aria-labelledby="pr-diff-heading"
      data-testid="pr-diff-view"
      className="rounded-lg border bg-card p-4 text-card-foreground"
    >
      <header className="flex flex-wrap items-start justify-between gap-3 border-b pb-3">
        <div className="flex min-w-0 items-start gap-2">
          <div className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-md bg-muted">
            <FileText className="size-4 text-muted-foreground" aria-hidden />
          </div>
          <div className="min-w-0">
            <h2 id="pr-diff-heading" className="text-base font-semibold">
              Diff
            </h2>
            <p className="mt-0.5 text-sm text-muted-foreground">
              {files.length} changed {files.length === 1 ? "file" : "files"}.{" "}
              Syntax-highlighted preview via @pierre/diffs.
            </p>
          </div>
          {data?.has_more ? (
            <Badge variant="outline" className="ml-2 text-[10px]">
              First page only
            </Badge>
          ) : null}
        </div>
        <DiffToolbar
          diffStyle={effectiveDiffStyle}
          setDiffStyle={setDiffStyleOverride}
          themeType={themeType}
          setThemeType={setThemeType}
          expanded={expanded}
          toggleExpanded={() => setExpanded((prev) => !prev)}
        />
      </header>

      <div className="mt-4 grid gap-4 lg:grid-cols-[260px_minmax(0,1fr)]">
        <aside className="lg:sticky lg:top-4 lg:max-h-[calc(100vh-6rem)]">
          <PrFileTree
            files={files}
            activeFileId={activeFileId}
            onSelect={handleSelect}
          />
        </aside>
        <div className="min-w-0 space-y-3">
          {files.map((file, index) => {
            const fileId = `file-${index}`;
            return (
              <PrDiffFile
                key={fileId}
                ref={registerRef(fileId)}
                fileId={fileId}
                file={file}
                diffStyle={effectiveDiffStyle}
                themeType={themeType}
                expanded={expanded}
              />
            );
          })}
        </div>
      </div>
    </section>
  );
}

interface DiffToolbarProps {
  diffStyle: DiffStyle;
  setDiffStyle: (style: DiffStyle | null) => void;
  themeType: ThemeType;
  setThemeType: (theme: ThemeType) => void;
  expanded: boolean;
  toggleExpanded: () => void;
}

function DiffToolbar({
  diffStyle,
  setDiffStyle,
  themeType,
  setThemeType,
  expanded,
  toggleExpanded,
}: DiffToolbarProps) {
  return (
    <div className="flex flex-wrap items-center gap-1.5" role="toolbar" aria-label="Diff controls">
      <div className="inline-flex overflow-hidden rounded-md border" role="group" aria-label="Diff style">
        <button
          type="button"
          data-testid="diff-style-split"
          onClick={() => setDiffStyle("split")}
          aria-pressed={diffStyle === "split"}
          className={cn(
            "inline-flex items-center gap-1 px-2 py-1 text-xs hover:bg-muted",
            diffStyle === "split" && "bg-muted font-medium"
          )}
        >
          <Columns2 className="size-3.5" aria-hidden />
          Split
        </button>
        <button
          type="button"
          data-testid="diff-style-unified"
          onClick={() => setDiffStyle("unified")}
          aria-pressed={diffStyle === "unified"}
          className={cn(
            "inline-flex items-center gap-1 border-l px-2 py-1 text-xs hover:bg-muted",
            diffStyle === "unified" && "bg-muted font-medium"
          )}
        >
          <Rows3 className="size-3.5" aria-hidden />
          Unified
        </button>
      </div>
      <div className="inline-flex overflow-hidden rounded-md border" role="group" aria-label="Theme">
        <ThemeToggleButton
          icon={Sun}
          label="Light"
          active={themeType === "light"}
          onClick={() => setThemeType("light")}
        />
        <ThemeToggleButton
          icon={SunMoon}
          label="System"
          active={themeType === "system"}
          onClick={() => setThemeType("system")}
          bordered
        />
        <ThemeToggleButton
          icon={Moon}
          label="Dark"
          active={themeType === "dark"}
          onClick={() => setThemeType("dark")}
          bordered
        />
      </div>
      <Button variant="outline" size="sm" onClick={toggleExpanded}>
        {expanded ? (
          <>
            <Minimize2 className="size-3.5" aria-hidden />
            Collapse all
          </>
        ) : (
          <>
            <Maximize2 className="size-3.5" aria-hidden />
            Expand all
          </>
        )}
      </Button>
    </div>
  );
}

function ThemeToggleButton({
  icon: Icon,
  label,
  active,
  onClick,
  bordered = false,
}: {
  icon: React.ComponentType<{ className?: string; "aria-hidden"?: boolean }>;
  label: string;
  active: boolean;
  onClick: () => void;
  bordered?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      title={label}
      className={cn(
        "inline-flex items-center gap-1 px-2 py-1 text-xs hover:bg-muted",
        bordered && "border-l",
        active && "bg-muted font-medium"
      )}
    >
      <Icon className="size-3.5" aria-hidden />
      <span className="sr-only">{label}</span>
    </button>
  );
}
