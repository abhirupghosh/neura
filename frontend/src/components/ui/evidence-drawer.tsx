"use client"

import { ExternalLinkIcon } from "lucide-react"
import { useMemo, useState } from "react"

import { Button } from "@/components/ui/button"
import {
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet"
import {
  formatEvidenceTimestamp,
  getExcerptPreview,
  getSourceLabel,
  type SourceEvidence,
} from "@/components/ui/source-evidence"
import { cn } from "@/lib/utils"

interface EvidenceDrawerProps {
  sources: SourceEvidence[]
  selectedSourceId?: string
  title?: string
  description?: string
  onMarkWrong?: (source: SourceEvidence) => void
}

export function EvidenceDrawer({
  sources,
  selectedSourceId,
  title = "Evidence",
  description = "Review source metadata, excerpt, and correction actions.",
  onMarkWrong,
}: EvidenceDrawerProps) {
  const [expandedSourceIds, setExpandedSourceIds] = useState<Set<string>>(
    () => new Set()
  )
  const orderedSources = useMemo(() => {
    if (!selectedSourceId) return sources

    const selected = sources.find((source) => source.id === selectedSourceId)
    if (!selected) return sources

    return [
      selected,
      ...sources.filter((source) => source.id !== selectedSourceId),
    ]
  }, [selectedSourceId, sources])

  return (
    <SheetContent className="w-[min(100vw-2rem,420px)] gap-0 p-0 motion-reduce:transition-none motion-reduce:duration-0 sm:max-w-[420px]">
      <SheetHeader className="border-b px-5 py-4 text-left">
        <SheetTitle>{title}</SheetTitle>
        <SheetDescription>{description}</SheetDescription>
      </SheetHeader>

      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto overscroll-none px-5 py-4">
        {orderedSources.map((source) => {
          const isExpanded = expandedSourceIds.has(source.id)
          const excerpt = getExcerptPreview(source.excerpt)
          const sourceLabel = getSourceLabel(source)

          return (
            <article
              key={source.id}
              className={cn(
                "rounded-md border bg-card p-3 text-card-foreground",
                source.id === selectedSourceId && "border-ring"
              )}
            >
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-sm font-medium">{sourceLabel}</p>
                  <p className="text-xs text-muted-foreground">
                    {source.sourceSystem}
                    {source.metadata ? ` - ${source.metadata}` : ""}
                  </p>
                </div>
                <time className="shrink-0 text-right text-2xs leading-4 text-muted-foreground">
                  {formatEvidenceTimestamp(source.timestamp)}
                </time>
              </div>

              <p className="mt-3 text-sm leading-5">
                {isExpanded ? source.excerpt : excerpt.text}
              </p>

              {source.askerVisibility && (
                <div
                  className={cn(
                    "mt-3 rounded-md border px-3 py-2 text-xs",
                    source.askerVisibility.visible === true &&
                      "border-surface-success-border bg-surface-success text-surface-success-foreground",
                    source.askerVisibility.visible === false &&
                      "border-destructive/30 bg-destructive/10 text-destructive",
                    source.askerVisibility.visible == null &&
                      "border-border bg-muted text-muted-foreground"
                  )}
                >
                  <div className="font-medium">
                    {source.askerVisibility.label || "Asker visibility"}
                  </div>
                  {source.askerVisibility.reason && (
                    <div
                      className={cn(
                        "mt-1",
                        source.askerVisibility.visible === true &&
                          "text-surface-success-foreground/80"
                      )}
                    >
                      {source.askerVisibility.reason}
                    </div>
                  )}
                </div>
              )}

              {excerpt.isTruncated && (
                <Button
                  type="button"
                  variant="link"
                  size="xs"
                  className="mt-1 h-auto px-0 text-xs"
                  onClick={() => {
                    setExpandedSourceIds((current) => {
                      const next = new Set(current)
                      if (next.has(source.id)) {
                        next.delete(source.id)
                      } else {
                        next.add(source.id)
                      }
                      return next
                    })
                  }}
                >
                  {isExpanded ? "show less" : "show full"}
                </Button>
              )}

              <div className="mt-3 flex flex-wrap gap-2">
                {source.sourceUrl ? (
                  <Button asChild variant="outline" size="sm">
                    <a
                      href={source.sourceUrl}
                      target="_blank"
                      rel="noreferrer"
                      className="visited:text-text-secondary"
                    >
                      Open in source system
                      <ExternalLinkIcon aria-hidden className="size-3" />
                    </a>
                  </Button>
                ) : (
                  <Button type="button" variant="outline" size="sm" disabled>
                    Open in source system
                  </Button>
                )}
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => onMarkWrong?.(source)}
                >
                  Mark this as wrong
                </Button>
              </div>
            </article>
          )
        })}
      </div>
    </SheetContent>
  )
}
