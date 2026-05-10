"use client"

import { useState } from "react"

import { EvidenceDrawer } from "@/components/ui/evidence-drawer"
import { Sheet } from "@/components/ui/sheet"
import { SourcePill } from "@/components/ui/source-pill"
import type { SourceEvidence } from "@/components/ui/source-evidence"
import { cn } from "@/lib/utils"

interface SourcePillGroupProps {
  sources: SourceEvidence[]
  className?: string
  maxVisible?: number
  drawerTitle?: string
  drawerDescription?: string
  openOnHover?: boolean
  onMarkWrong?: (source: SourceEvidence) => void
}

export function SourcePillGroup({
  sources,
  className,
  maxVisible = 2,
  drawerTitle,
  drawerDescription,
  openOnHover = true,
  onMarkWrong,
}: SourcePillGroupProps) {
  const [open, setOpen] = useState(false)
  const [selectedSourceId, setSelectedSourceId] = useState<string | undefined>(
    sources[0]?.id
  )
  const visibleSources = sources.slice(0, maxVisible)
  const hiddenSources = sources.slice(maxVisible)

  if (sources.length === 0) return null

  function openEvidence(sourceId?: string) {
    setSelectedSourceId(sourceId || sources[0]?.id)
    setOpen(true)
  }

  return (
    <span className={cn("inline-flex items-center gap-1 align-baseline", className)}>
      {visibleSources.map((source) => (
        <SourcePill
          key={source.id}
          evidence={source}
          openOnHover={openOnHover}
          onOpen={openEvidence}
        />
      ))}
      {hiddenSources.length > 0 && (
        <button
          type="button"
          aria-label={`Open ${hiddenSources.length} more evidence sources`}
          className="inline-flex h-3.5 shrink-0 items-center rounded-[3px] bg-source-default-bg px-1.5 text-[11px] leading-none font-medium whitespace-nowrap text-source-default-fg outline-none transition-[box-shadow,filter] hover:brightness-95 focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px] motion-reduce:transition-none"
          onClick={() => openEvidence(hiddenSources[0]?.id)}
          onPointerEnter={(event) => {
            if (openOnHover && event.pointerType === "mouse") {
              openEvidence(hiddenSources[0]?.id)
            }
          }}
        >
          +{hiddenSources.length}
        </button>
      )}

      <Sheet open={open} onOpenChange={setOpen}>
        <EvidenceDrawer
          sources={sources}
          selectedSourceId={selectedSourceId}
          title={drawerTitle}
          description={drawerDescription}
          onMarkWrong={onMarkWrong}
        />
      </Sheet>
    </span>
  )
}
