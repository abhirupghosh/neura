"use client";

import { useCallback, useEffect, useState } from "react";

import { Loader2Icon } from "lucide-react";

import { EmptyState } from "@/components/ui/empty-state";
import {
  deleteIntegration,
  getNotionSyncStatus,
  listIntegrations,
  resyncNotionWorkspace,
  updateIntegration,
  type NotionSyncStatus,
} from "@/lib/api";
import type { ProjectIntegration } from "@/lib/types";

import { NotionAddWorkspace } from "./notion-add-workspace";
import { NotionWorkspaceCard } from "./notion-workspace-card";

export interface NotionIntegrationSectionProps {
  projectId: string;
}

/**
 * Self-contained Notion integration manager for a project.
 *
 * Lists the project's Notion workspace bindings (multi-binding, ADR 0026),
 * each with add/remove, a page/database picker (writes selected page IDs
 * back into the binding config via PATCH), a sync-status readout, and a
 * manual Resync trigger. Fetches its own data — drop it in with just a
 * `projectId`.
 */
export function NotionIntegrationSection({ projectId }: NotionIntegrationSectionProps) {
  const [integrations, setIntegrations] = useState<ProjectIntegration[]>([]);
  const [statuses, setStatuses] = useState<Record<string, NotionSyncStatus>>({});
  const [loading, setLoading] = useState(true);
  const [statusLoading, setStatusLoading] = useState<Record<string, boolean>>({});
  const [resyncing, setResyncing] = useState<Record<string, boolean>>({});
  const [removing, setRemoving] = useState<Record<string, boolean>>({});
  const [error, setError] = useState<string | null>(null);

  const loadStatus = useCallback(
    async (integrationId: string) => {
      setStatusLoading((prev) => ({ ...prev, [integrationId]: true }));
      try {
        const status = await getNotionSyncStatus(projectId, integrationId);
        setStatuses((prev) => ({ ...prev, [integrationId]: status }));
      } catch {
        // Non-fatal: the card falls back to "never" when status is absent.
      } finally {
        setStatusLoading((prev) => ({ ...prev, [integrationId]: false }));
      }
    },
    [projectId]
  );

  const loadIntegrations = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const all = await listIntegrations(projectId);
      const notion = all.filter((i) => i.integration_type === "notion");
      setIntegrations(notion);
      await Promise.all(notion.map((i) => loadStatus(i.id)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load Notion workspaces");
    } finally {
      setLoading(false);
    }
  }, [projectId, loadStatus]);

  useEffect(() => {
    void loadIntegrations();
  }, [loadIntegrations]);

  const handleResync = async (integrationId: string) => {
    setResyncing((prev) => ({ ...prev, [integrationId]: true }));
    setError(null);
    try {
      await resyncNotionWorkspace(projectId, integrationId);
      // Refresh the status shortly after — ingestion runs in the background.
      await loadStatus(integrationId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to trigger resync");
    } finally {
      setResyncing((prev) => ({ ...prev, [integrationId]: false }));
    }
  };

  const handleRemove = async (integrationId: string) => {
    setRemoving((prev) => ({ ...prev, [integrationId]: true }));
    setError(null);
    try {
      await deleteIntegration(projectId, integrationId);
      setIntegrations((prev) => prev.filter((i) => i.id !== integrationId));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to remove workspace");
      setRemoving((prev) => ({ ...prev, [integrationId]: false }));
    }
  };

  const handlePageIdsChange = async (integrationId: string, pageIds: string[]) => {
    const updated = await updateIntegration(projectId, integrationId, {
      page_ids: pageIds,
    });
    setIntegrations((prev) =>
      prev.map((i) => (i.id === integrationId ? updated : i))
    );
  };

  return (
    <section className="space-y-4">
      <div className="space-y-1">
        <h3 className="text-sm font-medium text-foreground">Notion workspaces</h3>
        <p className="text-xs text-muted-foreground">
          Connect one or more Notion workspaces. Pick which pages to ingest and
          trigger a resync at any time.
        </p>
      </div>

      {error && (
        <p className="text-xs text-surface-error-foreground" role="alert">
          {error}
        </p>
      )}

      {loading ? (
        <div className="flex items-center justify-center py-8 text-muted-foreground">
          <Loader2Icon className="size-5 animate-spin" />
        </div>
      ) : integrations.length === 0 ? (
        <EmptyState
          title="No Notion workspaces connected"
          description="Add a workspace to start ingesting its pages into this project."
          action={<NotionAddWorkspace projectId={projectId} onAdded={() => void loadIntegrations()} />}
        />
      ) : (
        <div className="space-y-3">
          {integrations.map((integration) => (
            <NotionWorkspaceCard
              key={integration.id}
              projectId={projectId}
              integration={integration}
              status={statuses[integration.id] ?? null}
              statusLoading={Boolean(statusLoading[integration.id])}
              resyncing={Boolean(resyncing[integration.id])}
              removing={Boolean(removing[integration.id])}
              onResync={() => void handleResync(integration.id)}
              onRemove={() => void handleRemove(integration.id)}
              onPageIdsChange={(pageIds) =>
                handlePageIdsChange(integration.id, pageIds)
              }
            />
          ))}
          <NotionAddWorkspace
            projectId={projectId}
            onAdded={() => void loadIntegrations()}
          />
        </div>
      )}
    </section>
  );
}

export default NotionIntegrationSection;
