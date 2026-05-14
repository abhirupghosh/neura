"use client";

import Link from "next/link";
import { ExternalLink } from "lucide-react";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { GraphData, GraphNode } from "./types";
import { KIND_LABEL_DETAILED, STATUS_COLOR, STATUS_LABEL } from "./palette";

interface Props {
  graph: GraphData;
  nodeId: string | null;
  onClose: () => void;
  upstreamCount: number;
  downstreamCount: number;
}

function findNode(graph: GraphData, id: string | null): GraphNode | null {
  if (!id) return null;
  return graph.nodes.find((n) => n.id === id) ?? null;
}

/**
 * Side panel (Sheet on the right edge) that opens when a node is selected.
 * Surfaces enough context for a designer to decide whether to dive into
 * the Inspector — name, slug, status, category, prose, blast-radius counts,
 * and a hand-off button to /design-system/inspector/<slug>.
 */
export function GraphNodePanel({
  graph,
  nodeId,
  onClose,
  upstreamCount,
  downstreamCount,
}: Props) {
  const node = findNode(graph, nodeId);
  const open = Boolean(node);

  return (
    <Sheet
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
    >
      <SheetContent
        side="right"
        className="sm:max-w-md"
        data-testid="graph-node-panel"
      >
        {node && (
          <>
            <SheetHeader>
              <div className="flex items-center gap-2">
                <Badge variant="secondary" className="capitalize">
                  {KIND_LABEL_DETAILED[node.kind]}
                </Badge>
                <Badge
                  variant="outline"
                  className="gap-1.5"
                  data-testid="graph-node-panel-status"
                >
                  <span
                    className="inline-block size-2 rounded-full"
                    style={{ backgroundColor: STATUS_COLOR[node.status] }}
                  />
                  {STATUS_LABEL[node.status]}
                </Badge>
              </div>
              <SheetTitle data-testid="graph-node-panel-title">
                {node.label}
              </SheetTitle>
              <SheetDescription>
                <code className="rounded bg-muted px-1 py-0.5 text-[11px]">
                  {node.slug}
                </code>
                {node.category && (
                  <span className="ml-2 text-xs opacity-70">
                    category: {node.category}
                  </span>
                )}
              </SheetDescription>
            </SheetHeader>

            <div className="space-y-4 px-4 pb-4">
              {node.description && (
                <p className="text-sm text-foreground/90">{node.description}</p>
              )}

              <div className="grid grid-cols-2 gap-2 rounded-lg border bg-muted/40 p-3 text-xs">
                <div>
                  <div className="opacity-70">Upstream nodes</div>
                  <div className="text-lg font-semibold" data-testid="graph-upstream-count">
                    {Math.max(upstreamCount - 1, 0)}
                  </div>
                  <div className="opacity-60">
                    what would break if this changes
                  </div>
                </div>
                <div>
                  <div className="opacity-70">Downstream nodes</div>
                  <div
                    className="text-lg font-semibold"
                    data-testid="graph-downstream-count"
                  >
                    {Math.max(downstreamCount - 1, 0)}
                  </div>
                  <div className="opacity-60">
                    what this composes
                  </div>
                </div>
              </div>

              <Button asChild className="w-full" data-testid="graph-open-inspector">
                <Link href={`/design-system/inspector/${node.slug}`}>
                  Open in Inspector
                  <ExternalLink className="size-3.5" />
                </Link>
              </Button>
            </div>
          </>
        )}
      </SheetContent>
    </Sheet>
  );
}
