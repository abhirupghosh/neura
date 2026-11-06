import type { ReviewPanelEvent } from "@/lib/api/reviews";

import { eventLabel, shortSha } from "./review-format";

function eventDetail(event: ReviewPanelEvent): string | null {
  const p = event.payload ?? {};
  for (const key of ["fixed_sha", "sha", "head_sha"]) {
    const v = p[key];
    if (typeof v === "string" && /^[0-9a-f]{7,40}$/.test(v)) return shortSha(v);
  }
  const reason = p["reason"];
  return typeof reason === "string" ? reason : null;
}

function formatTime(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toISOString().slice(0, 16).replace("T", " ");
}

/** Event history of one finding, oldest first. */
export function ReviewFindingTimeline({ events }: { events: ReviewPanelEvent[] }) {
  return (
    <ol data-testid="review-finding-timeline" className="mt-2 space-y-0.5 border-l pl-3 text-xs">
      {events.map((e) => {
        const detail = eventDetail(e);
        return (
          <li key={e.seq} data-event={e.event} className="text-muted-foreground">
            <span className="font-medium text-foreground">{eventLabel(e.event)}</span>
            {detail ? <> · {detail}</> : null}
            {e.actor ? <> · {e.actor}</> : null}
            {e.created_at ? <> · {formatTime(e.created_at)} UTC</> : null}
          </li>
        );
      })}
    </ol>
  );
}
