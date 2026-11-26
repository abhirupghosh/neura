"use client";

import { useState } from "react";

import {
  CheckCircle2Icon,
  ClockIcon,
  Loader2Icon,
  RefreshCwIcon,
  TriangleAlertIcon,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { StatusBadge } from "@/components/ui/status-badge";
import type { NotionSyncStatus } from "@/lib/api";
import type { NotionIntegrationConfig, ProjectIntegration } from "@/lib/types";

import { NotionPagePicker } from "./notion-page-picker";

function formatTimestamp(value: string | null): string {
  if (!value) return "never";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString();
}

interface NotionWorkspaceCardProps {
  projectId: string;
  integration: ProjectIntegration;
  status: NotionSyncStatus | null;
  statusLoading: boolean;
  resyncing: boolean;
  removing: boolean;
  onResync: () => void;
  onRemove: () => void;
  onPageIdsChange: (pageIds: string[]) => Promise<void>;
}

export function NotionWorkspaceCard({
  projectId,
  integration,
  status,
  statusLoading,
  resyncing,
  removing,
  onResync,
  onRemove,
  onPageIdsChange,
}: NotionWorkspaceCardProps) {
  const [pickerOpen, setPickerOpen] = useState(false);

  const config = integration.config as NotionIntegrationConfig;
  const label =
    integration.label?.trim() ||
    config.workspace_name?.trim() ||
    config.workspace_id ||
    "Notion workspace";
  const selectedPageIds = config.page_ids ?? [];
  const scopeLabel =
    selectedPageIds.length > 0
      ? `${selectedPageIds.length} page${selectedPageIds.length === 1 ? "" : "s"} selected`
      : "All accessible pages";

  const failed = status?.failed_events ?? 0;
  const pending = status?.pending_events ?? 0;
  const processed = status?.processed_events ?? 0;

  return (
    <Card className="gap-0 py-0">
      <CardHeader className="flex flex-row items-start justify-between gap-3 border-b px-4 py-3">
        <div className="min-w-0 space-y-1">
          <div className="flex items-center gap-2">
            <span className="inline-flex items-center rounded-3px bg-source-notion-bg px-1.5 py-0.5 text-2xs font-medium text-source-notion-fg">
              Notion
            </span>
            <h4 className="truncate text-sm font-medium text-foreground">{label}</h4>
          </div>
          <p className="truncate text-xs text-muted-foreground">
            Workspace ID: {config.workspace_id}
          </p>
        </div>
        <Button
          variant="ghost"
          size="xs"
          onClick={onRemove}
          disabled={removing}
          className="group/remove"
        >
          <span className="text-muted-foreground group-hover/remove:text-destructive">
            {removing ? <Loader2Icon className="animate-spin" /> : "Remove"}
          </span>
        </Button>
      </CardHeader>

      <CardContent className="space-y-4 px-4 py-3">
        {/* Sync status */}
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs">
          {statusLoading ? (
            <span className="inline-flex items-center gap-1.5 text-muted-foreground">
              <Loader2Icon className="size-3 animate-spin" /> Loading sync status…
            </span>
          ) : (
            <>
              <span className="inline-flex items-center gap-1.5 text-muted-foreground">
                <CheckCircle2Icon className="size-3.5 text-surface-success-foreground" />
                {processed} ingested
              </span>
              {pending > 0 && (
                <span className="inline-flex items-center gap-1.5 text-muted-foreground">
                  <ClockIcon className="size-3.5 text-surface-warning-foreground" />
                  {pending} pending
                </span>
              )}
              {failed > 0 && (
                <span className="inline-flex items-center gap-1.5 text-muted-foreground">
                  <TriangleAlertIcon className="size-3.5 text-surface-error-foreground" />
                  {failed} failed
                </span>
              )}
              <span className="text-muted-foreground">
                Last sync: {formatTimestamp(status?.last_processed_at ?? null)}
              </span>
            </>
          )}
        </div>

        {/* Scope + actions */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <StatusBadge tone="neutral">{scopeLabel}</StatusBadge>
          </div>
          <div className="flex items-center gap-2">
            <Button variant="outline" size="xs" onClick={() => setPickerOpen(true)}>
              Choose pages
            </Button>
            <Button
              variant="secondary"
              size="xs"
              onClick={onResync}
              disabled={resyncing}
            >
              {resyncing ? (
                <Loader2Icon className="animate-spin" />
              ) : (
                <RefreshCwIcon />
              )}
              Resync
            </Button>
          </div>
        </div>
      </CardContent>

      <NotionPagePicker
        open={pickerOpen}
        onOpenChange={setPickerOpen}
        projectId={projectId}
        integrationId={integration.id}
        workspaceLabel={label}
        initialSelected={selectedPageIds}
        onConfirm={onPageIdsChange}
      />
    </Card>
  );
}
