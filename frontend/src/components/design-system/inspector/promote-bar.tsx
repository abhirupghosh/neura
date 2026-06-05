/**
 * Status dropdown + "Save revision" action bar. Both write-back paths
 * are stubbed in v1; the bar fires a toast so designers can see the
 * intended affordance without the writer role wired up.
 */
"use client";

import { useReducer } from "react";
import { Save } from "lucide-react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { BlockStatus, DSComponent } from "@/lib/design-system/types";
import { useInspectorToast } from "./toast";

const STATUSES: BlockStatus[] = [
  "draft",
  "proposed",
  "approved",
  "rejected",
  "deprecated",
];

interface PromoteBarProps {
  component: DSComponent;
}

function pendingStatusReducer(
  _state: BlockStatus,
  status: BlockStatus,
): BlockStatus {
  return status;
}

export function PromoteBar({ component }: PromoteBarProps) {
  return (
    <PromoteBarControls
      key={`${component.id}:${component.status}`}
      component={component}
    />
  );
}

function PromoteBarControls({ component }: PromoteBarProps) {
  const [pending, dispatch] = useReducer(
    pendingStatusReducer,
    component.status,
  );
  const { showToast } = useInspectorToast();

  const dirty = pending !== component.status;

  return (
    <div
      className="flex flex-wrap items-center gap-3 rounded-lg border bg-card px-3 py-2"
      data-testid="inspector-promote-bar"
    >
      <span className="text-[11px] uppercase tracking-wider text-muted-foreground">
        Status
      </span>
      <select
        value={pending}
        onChange={(e) => dispatch(e.target.value as BlockStatus)}
        className={cn(
          "h-8 rounded-md border border-input bg-background px-2 text-xs font-mono uppercase",
          "focus:outline-none focus:ring-2 focus:ring-ring",
          dirty && "ring-2 ring-surface-warning-border",
        )}
        data-testid="promote-status-select"
      >
        {STATUSES.map((s) => (
          <option key={s} value={s}>
            {s}
          </option>
        ))}
      </select>
      {dirty ? (
        <span className="font-mono text-[10px] text-surface-warning-foreground">
          {component.status} -&gt; {pending}
        </span>
      ) : null}

      <div className="ml-auto flex items-center gap-2">
        <span className="hidden text-[10px] text-muted-foreground sm:inline">
          v1 read-only. Write-back ships in v2.
        </span>
        <Button
          type="button"
          size="sm"
          onClick={() =>
            showToast(
              "Write-back coming in v2 (design_system_editor role).",
              "info",
            )
          }
          data-testid="promote-save-revision"
        >
          <Save className="mr-1.5 size-3.5" />
          Save revision
        </Button>
      </div>
    </div>
  );
}
