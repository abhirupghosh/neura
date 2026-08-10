/**
 * Website-inquiry API client + SWR hooks for `/inquiries` (project 030).
 *
 * Mirrors the shapes returned by
 * `src/neura/server/api_website_inquiries.py`:
 *
 *   GET /api/website-inquiries?limit=&offset=&status=&form_type=
 *     → { inquiries: WebsiteInquiry[]; total; limit; offset; next_offset }
 *
 *   GET /api/website-inquiries/{id}
 *     → WebsiteInquiryDetail (adds context + posthog_snapshot)
 *
 * All fetches route through the Next.js server-side proxy at
 * `/api/proxy/*`, which injects the API auth token — the browser never
 * sees it.
 *
 * The PostHog links are **not** assembled here. The backend derives
 * them from the stored context (ignoring the client-supplied replay URL
 * outright), so the project id, the host, and the id-encoding rules live
 * in exactly one place.
 */

import useSWR from "swr";

import { fetcherWithRetry } from "./fetcher-with-retry";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type WebsiteInquiryFormType = "demo" | "contact";

export type WebsiteInquiryProcessingStatus =
  | "pending"
  | "snapshot_done"
  | "snapshot_skipped"
  | "snapshot_failed";

/** One row of the inquiries table. */
export interface WebsiteInquiry {
  id: string;
  request_id: string;
  form_type: WebsiteInquiryFormType;
  name: string;
  work_email: string;
  company: string;
  systems: string | null;
  topic: string | null;
  message: string | null;
  processing_status: WebsiteInquiryProcessingStatus;
  received_at: string;
  submitted_at: string | null;
  page_path: string | null;
  referrer: string | null;
  attribution: Record<string, string>;
  posthog_replay_url: string | null;
  posthog_person_url: string | null;
  has_snapshot: boolean;
  /**
   * Tri-state. `true`/`false` = the snapshot job asked PostHog and got
   * an answer; `null` = it has not asked yet (it runs ~30 minutes after
   * submission). See `replayLinkState`.
   */
  has_session_recording: boolean | null;
}

/** One event inside a stored PostHog interaction snapshot. */
export interface PostHogSnapshotEvent {
  uuid?: string | null;
  event?: string | null;
  timestamp?: string | null;
  url?: string | null;
  pathname?: string | null;
  session_id?: string | null;
}

/** The `posthog_snapshot` JSONB written by the deferred pull job. */
export interface PostHogSnapshot {
  schemaVersion?: number;
  distinctId?: string | null;
  sessionId?: string | null;
  hasSessionRecording?: boolean;
  personEventCount?: number;
  personEvents?: PostHogSnapshotEvent[];
  sessionEventCount?: number;
  sessionEvents?: PostHogSnapshotEvent[];
}

export interface WebsiteInquiryDetail extends WebsiteInquiry {
  context: Record<string, unknown>;
  posthog_snapshot: PostHogSnapshot | null;
  posthog_snapshot_at: string | null;
  created_at: string;
}

export interface WebsiteInquiryListResponse {
  inquiries: WebsiteInquiry[];
  total: number;
  limit: number;
  offset: number;
  /** `null` on the last page — the "Load more" affordance reads this. */
  next_offset: number | null;
}

// ---------------------------------------------------------------------------
// Transport
// ---------------------------------------------------------------------------

export class WebsiteInquiryApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
    this.name = "WebsiteInquiryApiError";
  }
}

async function fetcher<T>(path: string): Promise<T> {
  return fetcherWithRetry<T, WebsiteInquiryApiError>(
    path,
    (status, body) => new WebsiteInquiryApiError(status, body),
  );
}

/** Page size the table requests. */
export const INQUIRIES_PAGE_SIZE = 50;

export interface UseWebsiteInquiriesOptions {
  limit?: number;
  offset?: number;
  status?: WebsiteInquiryProcessingStatus | null;
  formType?: WebsiteInquiryFormType | null;
}

/**
 * Build the proxy URL for one page. Exported so the page's load-more
 * accumulator can key its own SWR entries identically, and so the
 * query-string assembly is unit-testable without a network.
 */
export function inquiriesPath(opts: UseWebsiteInquiriesOptions = {}): string {
  const {
    limit = INQUIRIES_PAGE_SIZE,
    offset = 0,
    status = null,
    formType = null,
  } = opts;
  const qs = new URLSearchParams();
  qs.set("limit", String(limit));
  qs.set("offset", String(offset));
  if (status) qs.set("status", status);
  if (formType) qs.set("form_type", formType);
  return `/api/proxy/website-inquiries?${qs.toString()}`;
}

/**
 * One page of inquiries, newest first.
 *
 * Pages are composed client-side: the page owning this hook keeps the
 * accumulated rows in state and re-invokes with the next `offset`, the
 * same shape `/transcripts` uses for its cursor pages.
 */
export function useWebsiteInquiries(opts: UseWebsiteInquiriesOptions = {}) {
  return useSWR<WebsiteInquiryListResponse, WebsiteInquiryApiError>(
    inquiriesPath(opts),
    fetcher,
    {
      revalidateOnFocus: false,
      dedupingInterval: 5000,
      // The SWR key is the offset, so paging swaps keys. Without this,
      // `data` goes `undefined` the instant "Load more" is clicked: the
      // button (rendered from `data.next_offset`) unmounts mid-click and
      // the list looks like it ended, and the "N inquiries" count blanks.
      // Keeping the previous page's data means the UI only ever grows.
      keepPreviousData: true,
    },
  );
}

/** One inquiry in full. Pass `null` to skip fetching (closed drawer). */
export function useWebsiteInquiry(inquiryId: string | null) {
  const path = inquiryId
    ? `/api/proxy/website-inquiries/${encodeURIComponent(inquiryId)}`
    : null;
  return useSWR<WebsiteInquiryDetail, WebsiteInquiryApiError>(path, fetcher, {
    revalidateOnFocus: false,
  });
}

// ---------------------------------------------------------------------------
// Presentation helpers
// ---------------------------------------------------------------------------

/**
 * Tone for a `processing_status` pill.
 *
 * `status-tone.ts` resolves bare `pending` and `failed`, but none of
 * the `snapshot_*` values, so the mapping is explicit here rather than
 * silently falling through to `neutral` for three of the four states.
 */
export function processingStatusTone(
  status: WebsiteInquiryProcessingStatus,
): "success" | "warning" | "error" | "neutral" {
  switch (status) {
    case "snapshot_done":
      return "success";
    case "snapshot_failed":
      return "error";
    case "snapshot_skipped":
      return "neutral";
    case "pending":
    default:
      return "warning";
  }
}

/**
 * Which of the three replay affordances a row gets.
 *
 * - `available` — PostHog confirmed a recording; render the link.
 * - `none` — PostHog confirmed there is none (or there is no replay URL
 *   to point at). Render muted text, **not** a link: a link that lands
 *   on "Recording not found" reads as a broken feature.
 * - `unconfirmed` — nobody has checked yet. Render the link, but
 *   visibly provisional.
 */
export type ReplayLinkState = "available" | "none" | "unconfirmed";

/**
 * Resolve the replay affordance for one row.
 *
 * PostHog mints a session id for **every** visitor, whether or not a
 * session recording is ever captured — so a perfectly-formed replay URL
 * can point at a session that has no recording behind it. The snapshot
 * job resolves that (`posthog_snapshot.hasSessionRecording`) and the
 * backend surfaces it as `has_session_recording`; this is where that
 * tri-state becomes a rendering decision.
 *
 * Kept as a pure function so the rule is unit-testable without a render
 * harness — the components below just switch on the result.
 */
export function replayLinkState(
  inquiry: Pick<WebsiteInquiry, "has_session_recording" | "posthog_replay_url">,
): ReplayLinkState {
  if (inquiry.has_session_recording === false) return "none";
  // No session id was ever attached, so there is no link to render even
  // though nobody has ruled a recording out.
  if (!inquiry.posthog_replay_url) return "none";
  if (inquiry.has_session_recording === true) return "available";
  return "unconfirmed";
}

/** Tooltip for the `none` state — why a lead can have no replay. */
export const NO_RECORDING_HINT =
  "PostHog mints a session id for every visitor, even when no replay is captured — ad blockers, session-recording sampling, and bot-detected browsers all produce a session with no recording behind it.";

/** Tooltip for the `unconfirmed` state — why we are not sure yet. */
export const UNCONFIRMED_RECORDING_HINT =
  "Recording not confirmed yet — checked ~30 min after submission";

/** Short human label for a `processing_status`. */
export function processingStatusLabel(
  status: WebsiteInquiryProcessingStatus,
): string {
  switch (status) {
    case "snapshot_done":
      return "Snapshot ready";
    case "snapshot_failed":
      return "Snapshot failed";
    case "snapshot_skipped":
      return "No snapshot";
    case "pending":
    default:
      return "Pending";
  }
}

/**
 * The one-line excerpt the table shows: a demo's `systems`, a contact's
 * `message`, prefixed with `topic` when one was supplied. Returns an
 * empty string when there is nothing to show, so the caller can render
 * a dash rather than an empty cell.
 */
export function inquiryExcerpt(inquiry: WebsiteInquiry, max = 120): string {
  const body = inquiry.form_type === "demo" ? inquiry.systems : inquiry.message;
  const parts = [inquiry.topic, body].filter(
    (part): part is string => typeof part === "string" && part.trim() !== "",
  );
  const joined = parts.join(" — ").replace(/\s+/g, " ").trim();
  return truncateGraphemes(joined, max);
}

/**
 * Truncate to `max` user-perceived characters, never mid-character.
 *
 * `String.prototype.slice` counts UTF-16 code units, so cutting at an
 * arbitrary index can land between the halves of a surrogate pair and
 * leave a lone surrogate — which renders as "&#xFFFD;" in the cell and in the
 * `title` tooltip. Prospects write "~40k tickets/month 🎯" and emoji sit
 * exactly where a truncation boundary tends to fall.
 *
 * `Intl.Segmenter` is the correct tool (it keeps flags and ZWJ families
 * whole, not just surrogate pairs); `Array.from` is the code-point-level
 * fallback for runtimes without it.
 */
function truncateGraphemes(value: string, max: number): string {
  if (value.length <= max) return value;

  const units =
    typeof Intl !== "undefined" && "Segmenter" in Intl
      ? Array.from(
          new Intl.Segmenter(undefined, { granularity: "grapheme" }).segment(value),
          (segment) => segment.segment,
        )
      : Array.from(value);

  if (units.length <= max) return value;
  return `${units.slice(0, max - 1).join("").trimEnd()}…`;
}
