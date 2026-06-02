export interface SourceEvidence {
  id: string
  sourceSystem: string
  sourceLabel?: string
  metadata?: string
  timestamp?: string
  excerpt: string
  sourceUrl?: string
  confidence?: number
  status?: "default" | "low-confidence" | "contradicted"
  askerVisibility?: {
    visible?: boolean | null
    label?: string | null
    reason?: string | null
  } | null
}

const DEFAULT_EXCERPT_LIMIT = 200
const EVIDENCE_TIMESTAMP_FORMATTER = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "short",
})

export function getSourceLabel(evidence: SourceEvidence) {
  return (evidence.sourceLabel || evidence.sourceSystem).toLocaleLowerCase()
}

export function getSourceTone(sourceSystem: string) {
  const normalized = sourceSystem.toLocaleLowerCase()

  if (normalized.includes("slack")) return "slack"
  if (normalized.includes("github")) return "github"
  if (normalized.includes("linear")) return "linear"
  if (normalized.includes("notion")) return "notion"
  if (normalized.includes("outlook") || normalized.includes("calendar")) {
    return "outlook"
  }
  if (normalized.includes("teams")) return "teams"
  if (normalized.includes("figma")) return "figma"
  if (normalized.includes("railway")) return "railway"
  if (normalized.includes("manual")) return "manual"

  return "default"
}

export function getExcerptPreview(
  excerpt: string,
  limit = DEFAULT_EXCERPT_LIMIT
) {
  if (excerpt.length <= limit) {
    return {
      isTruncated: false,
      text: excerpt,
    }
  }

  return {
    isTruncated: true,
    text: `${excerpt.slice(0, limit).trimEnd()}...`,
  }
}

export function formatEvidenceTimestamp(timestamp?: string) {
  if (!timestamp) return "timestamp unavailable"

  const date = new Date(timestamp)
  if (Number.isNaN(date.getTime())) return timestamp

  return EVIDENCE_TIMESTAMP_FORMATTER.format(date)
}
