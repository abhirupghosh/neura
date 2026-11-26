"use client";

import { useCallback, useEffect, useState } from "react";

import { DatabaseIcon, FileTextIcon, Loader2Icon, SearchIcon } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { searchNotionWorkspace, type NotionPickerItem } from "@/lib/api";

interface NotionPagePickerProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  projectId: string;
  integrationId: string;
  workspaceLabel: string;
  initialSelected: string[];
  onConfirm: (pageIds: string[]) => Promise<void>;
}

export function NotionPagePicker({
  open,
  onOpenChange,
  projectId,
  integrationId,
  workspaceLabel,
  initialSelected,
  onConfirm,
}: NotionPagePickerProps) {
  const [query, setQuery] = useState("");
  const [items, setItems] = useState<NotionPickerItem[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const runSearch = useCallback(
    async (q: string) => {
      setLoading(true);
      setError(null);
      try {
        const res = await searchNotionWorkspace(projectId, integrationId, { q });
        setItems(res.results);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to load pages");
        setItems([]);
      } finally {
        setLoading(false);
      }
    },
    [projectId, integrationId]
  );

  // Reset + initial browse whenever the dialog opens.
  useEffect(() => {
    if (!open) return;
    setQuery("");
    setSelected(new Set(initialSelected));
    void runSearch("");
  }, [open, initialSelected, runSearch]);

  // Debounced search as the query changes (while open).
  useEffect(() => {
    if (!open) return;
    const handle = setTimeout(() => void runSearch(query), 300);
    return () => clearTimeout(handle);
  }, [query, open, runSearch]);

  const toggle = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  };

  const handleConfirm = async () => {
    setSaving(true);
    setError(null);
    try {
      await onConfirm(Array.from(selected));
      onOpenChange(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save selection");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Choose pages to ingest</DialogTitle>
          <DialogDescription>
            Select the pages and databases from{" "}
            <span className="font-medium text-foreground">{workspaceLabel}</span> to
            ingest. Leave everything unchecked to ingest all accessible pages.
          </DialogDescription>
        </DialogHeader>

        <div className="flex h-9 items-center border border-border-default bg-bg-field-area focus-within:ring-1 focus-within:ring-button-border-focus">
          <SearchIcon className="pointer-events-none ml-2.5 size-4 shrink-0 text-muted-foreground" />
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search Notion pages & databases…"
            variant="unstyled"
            className="-ml-1.5 h-full min-w-0 flex-1"
            aria-label="Search Notion pages"
          />
        </div>

        {error && (
          <p className="text-xs text-surface-error-foreground" role="alert">
            {error}
          </p>
        )}

        <ScrollArea className="h-72 rounded-md border">
          {loading ? (
            <div className="flex h-72 items-center justify-center text-muted-foreground">
              <Loader2Icon className="size-5 animate-spin" />
            </div>
          ) : items.length === 0 ? (
            <EmptyState
              title="No pages found"
              description={
                query
                  ? "Try a different search term."
                  : "This workspace token can't see any pages yet."
              }
            />
          ) : (
            <ul className="divide-y">
              {items.map((item) => {
                const isSelected = selected.has(item.id);
                return (
                  <li key={item.id}>
                    <label className="flex cursor-pointer items-center gap-3 px-3 py-2 hover:bg-accent">
                      <Checkbox
                        checked={isSelected}
                        onCheckedChange={() => toggle(item.id)}
                        aria-label={`Select ${item.title}`}
                      />
                      {item.object === "database" ? (
                        <DatabaseIcon className="size-4 shrink-0 text-muted-foreground" />
                      ) : (
                        <FileTextIcon className="size-4 shrink-0 text-muted-foreground" />
                      )}
                      <span className="min-w-0 flex-1 truncate text-sm text-foreground">
                        {item.title || "Untitled"}
                      </span>
                      <span className="shrink-0 text-2xs text-muted-foreground">
                        {item.object}
                      </span>
                    </label>
                  </li>
                );
              })}
            </ul>
          )}
        </ScrollArea>

        <DialogFooter className="items-center sm:justify-between">
          <span className="text-xs text-muted-foreground">
            {selected.size} selected
          </span>
          <div className="flex gap-2">
            <Button variant="ghost" size="sm" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button size="sm" onClick={handleConfirm} disabled={saving}>
              {saving && <Loader2Icon className="animate-spin" />}
              Save selection
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
