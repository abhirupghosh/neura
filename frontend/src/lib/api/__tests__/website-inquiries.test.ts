import { describe, expect, it } from "vitest";

import {
  INQUIRIES_PAGE_SIZE,
  inquiriesPath,
  inquiryExcerpt,
  processingStatusLabel,
  processingStatusTone,
  replayLinkState,
  type WebsiteInquiry,
} from "@/lib/api/website-inquiries";

const REPLAY_URL =
  "https://us.posthog.com/project/12345/replay/0198c0de-eeee-7fff-8000-111111111111";

function inquiry(overrides: Partial<WebsiteInquiry> = {}): WebsiteInquiry {
  return {
    id: "0a2ed0b7-25f4-49ef-9b1d-7fd58bcfd9fa",
    request_id: "3f2f1a9e-7c4d-4e8a-9b6a-1c2d3e4f5a6b",
    form_type: "demo",
    name: "Ada Lovelace",
    work_email: "ada@example.com",
    company: "Analytical Engines Ltd",
    systems: "Salesforce, SAP ECC",
    topic: null,
    message: null,
    processing_status: "pending",
    received_at: "2026-08-09T12:00:05Z",
    submitted_at: "2026-08-09T12:00:00Z",
    page_path: "/book-a-demo",
    referrer: "https://www.linkedin.com/",
    attribution: { utm_source: "linkedin" },
    posthog_replay_url: null,
    posthog_person_url: null,
    has_snapshot: false,
    has_session_recording: null,
    ...overrides,
  };
}

describe("inquiriesPath", () => {
  it("defaults to the page size at offset 0", () => {
    expect(inquiriesPath()).toBe(
      `/api/proxy/website-inquiries?limit=${INQUIRIES_PAGE_SIZE}&offset=0`,
    );
  });

  it("routes through the Next proxy, never the backend directly", () => {
    // The API token lives on the server; a direct /api/website-inquiries
    // call from the browser would be unauthenticated.
    expect(inquiriesPath()).toMatch(/^\/api\/proxy\//);
  });

  it("carries the offset for a later page", () => {
    expect(inquiriesPath({ offset: 50 })).toContain("offset=50");
  });

  it("omits filters that are unset", () => {
    const path = inquiriesPath();
    expect(path).not.toContain("status=");
    expect(path).not.toContain("form_type=");
  });

  it("includes both filters when set", () => {
    const path = inquiriesPath({ status: "snapshot_done", formType: "contact" });
    expect(path).toContain("status=snapshot_done");
    expect(path).toContain("form_type=contact");
  });

  it("treats null filters as unset", () => {
    expect(inquiriesPath({ status: null, formType: null })).toBe(inquiriesPath());
  });
});

describe("processingStatusTone", () => {
  it("maps every backend status to a deliberate tone", () => {
    // `status-tone.ts` resolves none of the snapshot_* values, so an
    // implicit fallthrough would render three of four states identically.
    expect(processingStatusTone("snapshot_done")).toBe("success");
    expect(processingStatusTone("snapshot_failed")).toBe("error");
    expect(processingStatusTone("snapshot_skipped")).toBe("neutral");
    expect(processingStatusTone("pending")).toBe("warning");
  });

  it("gives each status a distinct human label", () => {
    const labels = (
      ["pending", "snapshot_done", "snapshot_skipped", "snapshot_failed"] as const
    ).map(processingStatusLabel);
    expect(new Set(labels).size).toBe(4);
    expect(labels).not.toContain("snapshot_done");
  });
});

describe("replayLinkState", () => {
  it("links the replay once PostHog confirms a recording exists", () => {
    const row = inquiry({
      posthog_replay_url: REPLAY_URL,
      has_session_recording: true,
    });
    expect(replayLinkState(row)).toBe("available");
  });

  it("refuses to link a session PostHog never recorded", () => {
    // PostHog mints a session id for every visitor, so this URL is
    // well-formed and still resolves to "Recording not found" — which
    // reads to a salesperson as a broken dashboard.
    const row = inquiry({
      posthog_replay_url: REPLAY_URL,
      has_session_recording: false,
    });
    expect(replayLinkState(row)).toBe("none");
  });

  it("marks the link provisional while nobody has checked", () => {
    // The snapshot job runs ~30 min after submission; until then `null`
    // means "unknown", and rendering it as "no recording" would be a lie
    // for the first half hour of every lead's life.
    const row = inquiry({
      posthog_replay_url: REPLAY_URL,
      has_session_recording: null,
    });
    expect(replayLinkState(row)).toBe("unconfirmed");
  });

  it("keeps `false` and `null` distinct", () => {
    const base = { posthog_replay_url: REPLAY_URL };
    expect(replayLinkState(inquiry({ ...base, has_session_recording: false }))).not.toBe(
      replayLinkState(inquiry({ ...base, has_session_recording: null })),
    );
  });

  it("has nothing to link when no session id was attached", () => {
    expect(replayLinkState(inquiry({ posthog_replay_url: null }))).toBe("none");
    expect(
      replayLinkState(inquiry({ posthog_replay_url: null, has_session_recording: true })),
    ).toBe("none");
  });

  it("never returns a linking state without a URL to link to", () => {
    // The component renders an anchor for `available` and `unconfirmed`;
    // an href of `null` would be a dead one.
    for (const flag of [true, false, null] as const) {
      const state = replayLinkState(
        inquiry({ posthog_replay_url: null, has_session_recording: flag }),
      );
      expect(state).toBe("none");
    }
  });
});

describe("inquiryExcerpt", () => {
  it("uses systems for a demo", () => {
    expect(inquiryExcerpt(inquiry())).toBe("Salesforce, SAP ECC");
  });

  it("uses message for a contact", () => {
    const row = inquiry({
      form_type: "contact",
      systems: null,
      message: "How do you handle PII redaction?",
    });
    expect(inquiryExcerpt(row)).toBe("How do you handle PII redaction?");
  });

  it("prefixes the topic when one was supplied", () => {
    expect(inquiryExcerpt(inquiry({ topic: "Triage" }))).toBe(
      "Triage — Salesforce, SAP ECC",
    );
  });

  it("returns an empty string when there is nothing to show", () => {
    expect(inquiryExcerpt(inquiry({ systems: null, topic: null }))).toBe("");
  });

  it("collapses newlines so the cell stays one line", () => {
    const row = inquiry({ systems: "Epic\n\nCerner   and\tMeditech" });
    expect(inquiryExcerpt(row)).toBe("Epic Cerner and Meditech");
  });

  it("truncates past the max with an ellipsis", () => {
    const row = inquiry({ systems: "x".repeat(300) });
    const out = inquiryExcerpt(row, 40);
    expect(out).toHaveLength(40);
    expect(out.endsWith("…")).toBe(true);
  });

  it("leaves a string exactly at the max untouched", () => {
    const row = inquiry({ systems: "y".repeat(40) });
    expect(inquiryExcerpt(row, 40)).toBe("y".repeat(40));
  });

  it("never splits an emoji at the truncation boundary", () => {
    // A naive slice counts UTF-16 code units, so cutting here lands
    // between the halves of the surrogate pair and paints U+FFFD in the
    // cell and the title tooltip.
    const row = inquiry({ systems: `${"a".repeat(9)}🎯 and more text` });
    const out = inquiryExcerpt(row, 11);
    expect(out).not.toContain("\uFFFD");
    // No lone surrogate survives — the property that actually matters.
    expect(out).toBe(Array.from(out).join(""));
    expect(out.endsWith("…")).toBe(true);
  });

  it("keeps multi-code-point graphemes whole", () => {
    const row = inquiry({ systems: `${"b".repeat(5)}👩‍💻👩‍💻👩‍💻 team` });
    const out = inquiryExcerpt(row, 8);
    expect(out).not.toContain("\uFFFD");
    expect(out).toBe(Array.from(out).join(""));
  });

  it("counts emoji as one unit rather than two", () => {
    // "🎯🎯🎯" is 3 graphemes but 6 UTF-16 code units; at max 4 it fits
    // whole under grapheme counting.
    const row = inquiry({ systems: "🎯🎯🎯" });
    expect(inquiryExcerpt(row, 4)).toBe("🎯🎯🎯");
  });

  it("handles non-ASCII text that needs no truncation", () => {
    const row = inquiry({ systems: "Salesforce, SAP ECC — ~40k tickets/month 🎯" });
    expect(inquiryExcerpt(row)).toBe("Salesforce, SAP ECC — ~40k tickets/month 🎯");
  });
});
