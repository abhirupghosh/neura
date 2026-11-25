"use client";

import { useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";

import { Button } from "@/components/ui/button";
import { DataLoadError } from "@/components/ui/data-load-error";
import { EmptyState } from "@/components/ui/empty-state";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import {
  useInsightExamples,
  type ClarityExampleItem,
  type InsightExampleItem,
  type InsightPanelKey,
  type ProductivityWindow,
  type ReviewExampleItem,
  type SessionExampleItem,
  type ThemeItem,
  type UserScope,
} from "@/lib/api/productivity";

import { Segmented } from "../picker";
import { ClarityExample } from "./clarity-example";
import { lensMeta, PANEL_META } from "./insight-meta";
import { ReviewExample } from "./review-example";
import { SessionExample } from "./session-example";
import { ThemeExample } from "./theme-example";

interface Props {
  panel: InsightPanelKey;
  lens: string;
  /** Selected bar key; the drawer is open while this is set. */
  selectedKey: string | undefined;
  /** Display label for the key (from the insight rows). */
  keyLabel: string | undefined;
  scope: UserScope;
  window: ProductivityWindow;
  enabled: boolean;
  onClose: () => void;
  pageSize?: number;
}

/**
 * Level 3 of an insight panel: the examples behind one bar, paginated
 * with a cursor stack (the API only pages forward).
 */
export function InsightDrawer({
  panel,
  lens,
  selectedKey,
  keyLabel,
  scope,
  window,
  enabled,
  onClose,
  pageSize = 10,
}: Props) {
  const open = Boolean(selectedKey);
  const meta = lensMeta(panel, lens);
  const title = selectedKey ? (keyLabel ?? selectedKey) : PANEL_META[panel].name;

  return (
    <Sheet open={open} onOpenChange={(next) => !next && onClose()}>
      <SheetContent
        side="right"
        className="w-full gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-xl"
        data-testid="insight-drawer"
      >
        <SheetHeader className="border-b pr-12">
          <p className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
            {PANEL_META[panel].name} · {meta.label}
          </p>
          <SheetTitle className="font-heading text-h6 [text-wrap:balance]">{title}</SheetTitle>
          <SheetDescription className="text-xs">{drawerDescription(panel, lens)}</SheetDescription>
        </SheetHeader>
        {open && selectedKey ? (
          <DrawerBody
            // Remount per key so the cursor stack resets.
            key={`${panel}:${lens}:${selectedKey}`}
            panel={panel}
            lens={lens}
            selectedKey={selectedKey}
            scope={scope}
            window={window}
            enabled={enabled}
            pageSize={pageSize}
          />
        ) : null}
      </SheetContent>
    </Sheet>
  );
}

function DrawerBody({
  panel,
  lens,
  selectedKey,
  scope,
  window,
  enabled,
  pageSize,
}: {
  panel: InsightPanelKey;
  lens: string;
  selectedKey: string;
  scope: UserScope;
  window: ProductivityWindow;
  enabled: boolean;
  pageSize: number;
}) {
  const [stack, setStack] = useState<(string | null)[]>([null]);
  const [order, setOrder] = useState<"asc" | "desc">("asc");
  const cursor = stack[stack.length - 1];
  const { data, error, isLoading, mutate } = useInsightExamples(
    scope,
    {
      panel,
      lens,
      key: selectedKey,
      order: panel === "clarity" ? order : undefined,
      from: window.from,
      to: window.to,
      limit: pageSize,
      cursor,
    },
    enabled,
  );
  const page = stack.length;

  let body;
  if (error) {
    body = <DataLoadError what="these examples" onRetry={() => void mutate()} />;
  } else if (isLoading || !data) {
    body = (
      <div className="flex flex-col gap-3" data-testid="drawer-skeleton">
        <Skeleton className="h-28 w-full" />
        <Skeleton className="h-28 w-full" />
        <Skeleton className="h-28 w-full" />
      </div>
    );
  } else if (data.items.length === 0) {
    body = (
      <EmptyState
        variant="bare"
        title="No examples in this window"
        description="Try a longer date range."
      />
    );
  } else {
    body = (
      <ol className="flex flex-col gap-3" data-testid="insight-examples">
        {data.items.map((item, i) => renderExample(panel, lens, item, i))}
      </ol>
    );
  }

  return (
    <>
      {panel === "clarity" ? (
        <div className="border-b px-4 py-2">
          <Segmented
            label="Show"
            value={order}
            options={["asc", "desc"] as const}
            optionLabel={(o) => (o === "asc" ? "Lowest scores first" : "Highest scores first")}
            onChange={(o) => {
              setOrder(o);
              setStack([null]);
            }}
          />
        </div>
      ) : null}
      <div className="min-h-0 flex-1 overflow-y-auto p-4">{body}</div>
      <div className="flex items-center justify-between gap-2 border-t px-4 py-3">
        <Button
          variant="outline"
          size="sm"
          disabled={page <= 1}
          onClick={() => setStack((s) => s.slice(0, -1))}
        >
          <ChevronLeft aria-hidden className="size-3.5" /> Previous
        </Button>
        <span className="text-xs text-muted-foreground" style={{ fontVariantNumeric: "tabular-nums" }}>
          Page {page}
        </span>
        <Button
          variant="outline"
          size="sm"
          disabled={!data?.next_cursor}
          onClick={() => data?.next_cursor && setStack((s) => [...s, data.next_cursor])}
        >
          Next <ChevronRight aria-hidden className="size-3.5" />
        </Button>
      </div>
    </>
  );
}

function drawerDescription(panel: InsightPanelKey, lens: string): string {
  if (panel === "clarity") {
    return lens === "task_type"
      ? "Prompts for this kind of task. Compare the low scorers with the high ones."
      : "Prompts that missed this habit. Switch to highest scores to see ones that got it right.";
  }
  if (panel === "sessions") return "How these sessions started and how they ended.";
  if (lens === "themes") return "The comments behind this theme, and a draft you can adapt.";
  if (lens === "unattributed") return "Comments with no linked session, and why none was found.";
  return "Each comment next to the prompt that started the work.";
}

function renderExample(panel: InsightPanelKey, lens: string, item: InsightExampleItem, i: number) {
  if (panel === "clarity") {
    const it = item as ClarityExampleItem;
    return <ClarityExample key={`${it.session_id}:${it.prompt_index}:${i}`} item={it} />;
  }
  if (panel === "sessions") {
    const it = item as SessionExampleItem;
    return <SessionExample key={`${it.session_id}:${i}`} item={it} />;
  }
  if (lens === "themes") {
    const it = item as ThemeItem;
    return <ThemeExample key={`${it.id}:${i}`} item={it} />;
  }
  const it = item as ReviewExampleItem;
  return <ReviewExample key={`${it.comment_id}:${i}`} item={it} />;
}
