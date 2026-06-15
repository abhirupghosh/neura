"use client";

import { useMemo, useState } from "react";
import { Hash, Loader2, Lock, Plus, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  IntegrationRow,
  IntegrationSection,
} from "@/components/projects/integration-section";
import { addIntegration, deleteIntegration, getSlackChannels } from "@/lib/api";
import type {
  ProjectIntegration,
  SlackChannel,
  SlackIntegrationConfig,
} from "@/lib/types";
import { cn } from "@/lib/utils";

interface SlackChannelsSectionProps {
  projectId: string;
  bindings: ProjectIntegration[];
  onChanged: () => Promise<void> | void;
}

export function SlackChannelsSection({
  projectId,
  bindings,
  onChanged,
}: SlackChannelsSectionProps) {
  const [adding, setAdding] = useState(false);
  const [channels, setChannels] = useState<SlackChannel[]>([]);
  const [channelsLoading, setChannelsLoading] = useState(false);
  const [search, setSearch] = useState("");
  const [busy, setBusy] = useState(false);
  const [removingId, setRemovingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const boundChannelIds = useMemo(
    () =>
      new Set(
        bindings
          .map((b) => (b.config as SlackIntegrationConfig)?.channel_id)
          .filter(Boolean),
      ),
    [bindings],
  );

  const filteredChannels = useMemo(() => {
    const q = search.trim().toLowerCase();
    return channels.filter((c) => {
      if (boundChannelIds.has(c.id)) return false;
      if (!q) return true;
      return c.name.toLowerCase().includes(q);
    });
  }, [channels, search, boundChannelIds]);

  const openPicker = async () => {
    setAdding(true);
    setError(null);
    if (channels.length === 0) {
      setChannelsLoading(true);
      try {
        setChannels(await getSlackChannels());
      } catch (err) {
        setError(
          err instanceof Error ? err.message : "Failed to load channels",
        );
      } finally {
        setChannelsLoading(false);
      }
    }
  };

  const closePicker = () => {
    setAdding(false);
    setSearch("");
  };

  const handleAdd = async (channel: SlackChannel) => {
    setBusy(true);
    setError(null);
    try {
      await addIntegration(projectId, {
        type: "slack",
        channel_id: channel.id,
        channel_name: channel.name,
      });
      await onChanged();
      closePicker();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to add channel");
    } finally {
      setBusy(false);
    }
  };

  const handleRemove = async (binding: ProjectIntegration) => {
    setRemovingId(binding.id);
    setError(null);
    try {
      await deleteIntegration(projectId, binding.id);
      await onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to remove channel");
    } finally {
      setRemovingId(null);
    }
  };

  return (
    <IntegrationSection
      icon={Hash}
      title="Slack channels"
      description="Channels this project listens to and posts in."
      count={bindings.length}
      error={error}
      emptyLabel="No Slack channels connected."
      addControl={
        adding ? (
          <div className="space-y-2 rounded-md border p-3">
            <div className="flex items-center gap-2">
              <Input
                autoFocus
                placeholder="Search channels"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                disabled={busy}
              />
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                aria-label="Cancel"
                onClick={closePicker}
                disabled={busy}
              >
                <X className="size-4" />
              </Button>
            </div>
            <ScrollArea className="h-44 overflow-hidden rounded-md border [&_[data-slot=scroll-area-viewport]>div]:!block">
              {channelsLoading ? (
                <div className="flex h-full items-center justify-center gap-2 p-6 text-sm text-muted-foreground">
                  <Loader2 className="size-4 animate-spin" />
                  Loading channels
                </div>
              ) : filteredChannels.length === 0 ? (
                <div className="flex h-full items-center justify-center p-6 text-center text-sm text-muted-foreground">
                  {search
                    ? "No channels match your search."
                    : "No more channels available to add."}
                </div>
              ) : (
                <div className="p-1">
                  {filteredChannels.map((channel) => (
                    <button
                      type="button"
                      key={channel.id}
                      className={cn(
                        "feel-press flex w-full items-center gap-2 rounded-sm px-3 py-2 text-left text-sm",
                        "hover:bg-accent/50",
                      )}
                      onClick={() => handleAdd(channel)}
                      disabled={busy}
                    >
                      {channel.is_private ? (
                        <Lock className="size-4 shrink-0 text-muted-foreground" />
                      ) : (
                        <Hash className="size-4 shrink-0 text-muted-foreground" />
                      )}
                      <span className="min-w-0 flex-1 truncate font-medium">
                        {channel.name}
                      </span>
                      {channel.num_members > 0 && (
                        <span className="feel-tabular text-xs text-muted-foreground">
                          {channel.num_members}
                        </span>
                      )}
                      <Plus className="size-4 shrink-0 text-muted-foreground" />
                    </button>
                  ))}
                </div>
              )}
            </ScrollArea>
          </div>
        ) : (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={openPicker}
          >
            <Plus className="mr-1 size-4" />
            Add channel
          </Button>
        )
      }
    >
      {bindings.map((binding) => {
        const config = binding.config as SlackIntegrationConfig;
        const name = config.channel_name || config.channel_id;
        return (
          <IntegrationRow
            key={binding.id}
            title={binding.label || `#${name}`}
            subtitle={<span className="font-mono">{config.channel_id}</span>}
            leading={
              <span className="inline-flex items-center rounded-[3px] bg-source-slack-bg px-1.5 py-0.5 text-[11px] font-medium text-source-slack-fg">
                Slack
              </span>
            }
            onRemove={() => handleRemove(binding)}
            removing={removingId === binding.id}
            removeLabel={`Remove #${name}`}
          />
        );
      })}
    </IntegrationSection>
  );
}
