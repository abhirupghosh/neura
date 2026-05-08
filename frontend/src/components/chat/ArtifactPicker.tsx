"use client";

import useSWR from "swr";
import { FileText, Library, Plus, X } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { listArtifacts } from "@/lib/api";
import type { Artifact } from "@/lib/types";
import { cn } from "@/lib/utils";

export function ArtifactPicker({
  projectId,
  selected,
  onChange,
  disabled = false,
}: {
  projectId?: string | null;
  selected: Artifact[];
  onChange: (artifacts: Artifact[]) => void;
  disabled?: boolean;
}) {
  const { data: userArtifacts = [] } = useSWR(["artifacts", "user"], () =>
    listArtifacts({ scope: "user" })
  );
  const { data: projectArtifacts = [] } = useSWR(
    projectId ? ["artifacts", "project", projectId] : null,
    () => listArtifacts({ scope: "project", projectId: projectId || undefined })
  );
  const artifacts = [...projectArtifacts, ...userArtifacts];
  const selectedIds = new Set(selected.map((artifact) => artifact.id));

  function toggle(artifact: Artifact) {
    if (selectedIds.has(artifact.id)) {
      onChange(selected.filter((item) => item.id !== artifact.id));
    } else {
      onChange([...selected, artifact]);
    }
  }

  return (
    <div className="flex min-w-0 items-center gap-1">
      <Popover>
        <PopoverTrigger asChild>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="h-8 w-8"
            aria-label="Attach artifact"
            disabled={disabled}
          >
            <Plus className="h-4 w-4" />
          </Button>
        </PopoverTrigger>
        <PopoverContent align="start" className="w-80 p-2">
          <div className="px-2 pb-2 text-xs font-medium text-[#667066]">Artifacts</div>
          <div className="max-h-72 overflow-auto">
            {artifacts.length === 0 ? (
              <div className="px-2 py-8 text-center text-sm text-[#667066]">
                No files or prompts yet.
              </div>
            ) : (
              artifacts.map((artifact) => (
                <button
                  key={artifact.id}
                  type="button"
                  className={cn(
                    "flex w-full items-center gap-3 rounded-md px-2 py-2 text-left text-sm hover:bg-[#eef2ed]",
                    selectedIds.has(artifact.id) && "bg-[#eef2ed]"
                  )}
                  onClick={() => toggle(artifact)}
                >
                  {artifact.kind === "file" ? (
                    <FileText className="h-4 w-4 shrink-0 text-[#667066]" />
                  ) : (
                    <Library className="h-4 w-4 shrink-0 text-[#667066]" />
                  )}
                  <span className="min-w-0 flex-1">
                    <span className="block truncate font-medium text-[#202420]">
                      {artifact.name}
                    </span>
                    <span className="block text-xs capitalize text-[#667066]">
                      {artifact.scope} {artifact.kind}
                    </span>
                  </span>
                  <Badge variant="outline" className="shrink-0 text-[10px] capitalize">
                    {artifact.kind}
                  </Badge>
                </button>
              ))
            )}
          </div>
        </PopoverContent>
      </Popover>
      {selected.slice(0, 2).map((artifact) => (
        <button
          key={artifact.id}
          type="button"
          className="flex max-w-32 items-center gap-1 rounded-full border border-[#d6ddd4] px-2 py-1 text-xs text-[#58645c]"
          onClick={() => toggle(artifact)}
        >
          <span className="truncate">{artifact.name}</span>
          <X className="h-3 w-3 shrink-0" />
        </button>
      ))}
      {selected.length > 2 && (
        <span className="text-xs text-[#667066]">+{selected.length - 2}</span>
      )}
    </div>
  );
}
