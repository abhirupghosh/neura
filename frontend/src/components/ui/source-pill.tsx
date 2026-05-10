"use client"

import { AlertTriangleIcon } from "lucide-react"

import { cn } from "@/lib/utils"
import {
  getSourceLabel,
  getSourceTone,
  type SourceEvidence,
} from "@/components/ui/source-evidence"

const sourceToneClasses: Record<string, string> = {
  default: "bg-source-default-bg text-source-default-fg",
  slack: "bg-source-slack-bg text-source-slack-fg",
  github: "bg-source-github-bg text-source-github-fg",
  linear: "bg-source-linear-bg text-source-linear-fg",
  notion: "bg-source-notion-bg text-source-notion-fg",
  outlook: "bg-source-outlook-bg text-source-outlook-fg",
  teams: "bg-source-teams-bg text-source-teams-fg",
  figma: "bg-source-figma-bg text-source-figma-fg",
  railway: "bg-source-railway-bg text-source-railway-fg",
  manual: "bg-source-manual-bg text-source-manual-fg",
}

interface SourcePillProps {
  evidence: SourceEvidence
  onOpen: (sourceId: string) => void
  className?: string
  openOnHover?: boolean
}

export function SourcePill({
  evidence,
  onOpen,
  className,
  openOnHover = true,
}: SourcePillProps) {
  const sourceTone = getSourceTone(evidence.sourceSystem)
  const isLowConfidence =
    evidence.status === "low-confidence" ||
    (typeof evidence.confidence === "number" && evidence.confidence < 0.9)
  const isContradicted = evidence.status === "contradicted"
  const label = getSourceLabel(evidence)

  return (
    <button
      type="button"
      aria-label={`Open ${label} evidence`}
      title={
        isContradicted
          ? "Sources disagree"
          : isLowConfidence
            ? "Low confidence source"
            : `Open ${label} evidence`
      }
      className={cn(
        "inline-flex h-3.5 shrink-0 items-center gap-0.5 rounded-[3px] px-1.5 text-[11px] leading-none font-medium whitespace-nowrap outline-none transition-[box-shadow,filter] hover:brightness-95 focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px] motion-reduce:transition-none",
        sourceToneClasses[sourceTone],
        isLowConfidence && "underline decoration-dotted underline-offset-2",
        className
      )}
      onClick={() => onOpen(evidence.id)}
      onPointerEnter={(event) => {
        if (openOnHover && event.pointerType === "mouse") {
          onOpen(evidence.id)
        }
      }}
    >
      {isContradicted && <AlertTriangleIcon aria-hidden className="size-2.5" />}
      {label}
    </button>
  )
}
