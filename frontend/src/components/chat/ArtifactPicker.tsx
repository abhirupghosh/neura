"use client";

import { useState } from "react";
import useSWR from "swr";
import { FileText, Library, Plus, X } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import { useIsMobile } from "@/hooks/use-is-mobile";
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
  const [open, setOpen] = useState(false);
  const isMobile = useIsMobile();
  const { data: userData } = useSWR(["artifacts", "user"], () =>
    listArtifacts({ scope: "user" })
  );
  const { data: projectData } = useSWR(
    projectId ? ["artifacts", "project", projectId] : null,
    () => listArtifacts({ scope: "project", projectId: projectId || undefined })
  );
  const userArtifacts = Array.isArray(userData) ? userData : [];
  const projectArtifacts = Array.isArray(projectData) ? projectData : [];
  const artifacts = [...projectArtifacts, ...userArtifacts];
  const selectedIds = new Set(selected.map((artifact) => artifact.id));

  function toggle(artifact: Artifact) {
    if (selectedIds.has(artifact.id)) {
      onChange(selected.filter((item) => item.id !== artifact.id));
    } else {
      onChange([...selected, artifact]);
    }
  }

  const triggerButton = (
    <Button
      type="button"
      variant="ghost"
      size="icon"
      className="size-11 shrink-0 md:size-8"
      aria-label="Attach artifact"
      disabled={disabled}
    >
      <Plus className="size-4" />
    </Button>
  );

  const list = (
    <div className="max-h-[60dvh] overflow-auto md:max-h-72">
      {artifacts.length === 0 ? (
        <div className="px-2 py-8 text-center text-sm text-muted-foreground">
          No files or prompts yet.
        </div>
      ) : (
        artifacts.map((artifact) => (
          <button
            key={artifact.id}
            type="button"
            className={cn(
              "flex w-full items-center gap-3 rounded-md px-2 py-2.5 text-left text-sm hover:bg-accent hover:text-accent-foreground md:py-2",
              selectedIds.has(artifact.id) && "bg-accent text-accent-foreground"
            )}
            onClick={() => toggle(artifact)}
          >
            {artifact.kind === "file" ? (
              <FileText className="size-4 shrink-0 text-muted-foreground" />
            ) : (
              <Library className="size-4 shrink-0 text-muted-foreground" />
            )}
            <span className="min-w-0 flex-1">
              <span className="block truncate font-medium text-foreground">
                {artifact.name}
              </span>
              <span className="block text-xs capitalize text-muted-foreground">
                {artifact.scope} {artifact.kind}
              </span>
            </span>
            <Badge variant="outline" className="shrink-0">
              <span className="text-3xs capitalize">{artifact.kind}</span>
            </Badge>
          </button>
        ))
      )}
    </div>
  );

  return (
    <div className="flex min-w-0 items-center gap-1">
      {isMobile ? (
        <Sheet open={open} onOpenChange={setOpen}>
          <SheetTrigger asChild>{triggerButton}</SheetTrigger>
          <SheetContent
            side="bottom"
            data-testid="artifact-picker-sheet"
            className="max-h-[85dvh] rounded-t-10px px-2"
          >
            <div className="flex min-h-0 flex-col pb-safe">
              <SheetHeader className="pb-2">
                <SheetTitle className="text-base">Artifacts</SheetTitle>
                <SheetDescription className="sr-only">
                  Attach files or prompts to your message.
                </SheetDescription>
              </SheetHeader>
              {list}
            </div>
          </SheetContent>
        </Sheet>
      ) : (
        <Popover open={open} onOpenChange={setOpen}>
          <PopoverTrigger asChild>{triggerButton}</PopoverTrigger>
          <PopoverContent
            align="start"
            data-testid="artifact-picker-popover"
            className="w-80 p-2"
          >
            <div className="px-2 pb-2 text-xs font-medium text-muted-foreground">
              Artifacts
            </div>
            {list}
          </PopoverContent>
        </Popover>
      )}
      {selected.slice(0, 2).map((artifact) => (
        <button
          key={artifact.id}
          type="button"
          className="hidden max-w-32 items-center gap-1 rounded-full border px-2 py-1 text-xs text-muted-foreground hover:bg-accent hover:text-accent-foreground sm:flex"
          onClick={() => toggle(artifact)}
        >
          <span className="truncate">{artifact.name}</span>
          <X className="size-3 shrink-0" />
        </button>
      ))}
      {selected.length > 0 && (
        <span className="text-xs text-muted-foreground sm:hidden">
          {selected.length} attached
        </span>
      )}
      {selected.length > 2 && (
        <span className="hidden text-xs text-muted-foreground sm:inline">
          +{selected.length - 2}
        </span>
      )}
    </div>
  );
}
