/**
 * `SessionDigestPanel` contracts (telemetry migration 025).
 *
 * The panel shares the conversation's fixed-height column, so what is pinned
 * here is that it costs nothing when there is no digest (the common case),
 * stays to a line or two until asked, and links only where it should.
 */

import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import { useTelemetrySessionDigest, type TelemetrySessionDigest } from "@/lib/api/telemetry";

import { SessionDigestPanel } from "./session-digest-panel";

vi.mock("next/link", () => ({
  default: ({
    children,
    href,
    className,
    ...rest
  }: {
    children: React.ReactNode;
    href: string;
    className?: string;
  } & Record<string, unknown>) => (
    <a href={href} className={className} {...(rest as Record<string, string>)}>
      {children}
    </a>
  ),
}));

vi.mock("@/lib/api/telemetry", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api/telemetry")>(
    "@/lib/api/telemetry",
  );
  return { ...actual, useTelemetrySessionDigest: vi.fn() };
});

const useDigestMock = vi.mocked(useTelemetrySessionDigest);

function digest(overrides: Partial<TelemetrySessionDigest> = {}): TelemetrySessionDigest {
  return {
    session_id: "root",
    family_root_session_id: "root",
    is_root: true,
    title: "Repair the alembic head",
    goal: "Unblock the telemetry migrations.",
    outcome: "shipped",
    summary_md: "# Repair the alembic head\n",
    decisions: [{ what: "Rebase", why: "two heads diverged", alternatives_rejected: ["merge"] }],
    dead_ends: [{ tried: "alembic stamp", why_failed: "hid the real head" }],
    gotchas: [{ symptom: "Multiple heads", cause: "parallel branches", fix: "rebase" }],
    follow_ups: ["Add a CI check"],
    artifacts: {
      repos: [],
      branches: [],
      prs: [
        {
          repo: "abhirupghosh/neura",
          number: 412,
          url: "https://github.com/abhirupghosh/neura/pull/412",
          confidence: "high",
        },
        { repo: "x/y", number: 9, url: "javascript:alert(1)", confidence: "low" },
      ],
      commits: [],
      files_touched: [],
    },
    model: "moonshotai/kimi-k3",
    prompt_version: "1",
    generated_at: "2026-09-20T12:00:00Z",
    source_watermark: "2026-09-20T11:00:00Z",
    source_sessions: 3,
    family_started_at: "2026-09-20T10:00:00Z",
    family_last_activity_at: "2026-09-20T11:00:00Z",
    ...overrides,
  };
}

function mockDigest(data: TelemetrySessionDigest | undefined): void {
  useDigestMock.mockReturnValue({ data } as ReturnType<typeof useTelemetrySessionDigest>);
}

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(async () => {
  await act(async () => {
    root.unmount();
  });
  container.remove();
  vi.clearAllMocks();
});

async function mount(): Promise<void> {
  await act(async () => {
    root.render(<SessionDigestPanel sessionId="root" />);
  });
}

function q(testId: string): HTMLElement | null {
  return container.querySelector<HTMLElement>(`[data-testid='${testId}']`);
}

describe("SessionDigestPanel", () => {
  it("renders nothing without a digest", async () => {
    mockDigest(undefined);
    await mount();
    expect(container.innerHTML).toBe("");
    expect(useDigestMock).toHaveBeenCalledWith("root");
  });

  it("shows title, outcome, goal and PR links collapsed", async () => {
    mockDigest(digest());
    await mount();
    expect(q("session-digest-title")?.textContent).toBe("Repair the alembic head");
    expect(q("digest-outcome")?.textContent).toBe("Shipped");
    expect(q("session-digest-goal")?.textContent).toBe("Unblock the telemetry migrations.");
    const prs = container.querySelectorAll("[data-testid='session-digest-pr']");
    // A non-GitHub URL is never rendered as a link.
    expect(prs).toHaveLength(1);
    expect(prs[0].getAttribute("href")).toBe(
      "https://github.com/abhirupghosh/neura/pull/412",
    );
    expect(prs[0].getAttribute("rel")).toContain("noopener");
    expect(q("session-digest-details")).toBeNull();
    expect(q("session-digest-family-link")).toBeNull();
  });

  it("opens the details on demand", async () => {
    mockDigest(digest());
    await mount();
    const toggle = q("session-digest-toggle");
    expect(toggle?.getAttribute("aria-expanded")).toBe("false");
    await act(async () => {
      toggle?.click();
    });
    expect(toggle?.getAttribute("aria-expanded")).toBe("true");
    const details = q("session-digest-details");
    expect(details?.id).toBe(toggle?.getAttribute("aria-controls"));
    expect(q("session-digest-section-decisions")?.textContent).toContain(
      "Rebase — two heads diverged (rejected: merge)",
    );
    expect(q("session-digest-section-dead-ends")?.textContent).toContain("alembic stamp");
    expect(q("session-digest-section-gotchas")?.textContent).toContain(
      "Multiple heads — cause: parallel branches — fix: rebase",
    );
    expect(q("session-digest-section-follow-ups")?.textContent).toContain("Add a CI check");
    expect(q("session-digest-footer")?.textContent).toContain("of 3 sessions");
  });

  it("links a subagent's view to the family root", async () => {
    mockDigest(digest({ session_id: "child", is_root: false }));
    await mount();
    expect(q("session-digest-family-link")?.getAttribute("href")).toBe("/transcripts/root");
  });

  it("never counts a PR link it would not render", async () => {
    const github = (n: number) => ({
      repo: "a/b",
      number: n,
      url: `https://github.com/a/b/pull/${n}`,
      confidence: "high",
    });
    mockDigest(
      digest({
        decisions: [],
        dead_ends: [],
        gotchas: [],
        follow_ups: [],
        artifacts: {
          repos: [],
          branches: [],
          // Three renderable links and one that is not: no "+1 PRs", and with
          // nothing else to show there is no details toggle either.
          prs: [
            github(1),
            github(2),
            github(3),
            { repo: "x/y", number: 9, url: "https://evil.example/pull/9", confidence: "low" },
          ],
          commits: [],
          files_touched: [],
        },
      }),
    );
    await mount();
    expect(container.querySelectorAll("[data-testid='session-digest-pr']")).toHaveLength(3);
    expect(container.textContent).not.toContain("PRs");
    expect(q("session-digest-toggle")).not.toBeNull();
    await act(async () => {
      q("session-digest-toggle")?.click();
    });
    // The details list holds the three links only, no empty bullet.
    const listed = q("session-digest-section-pull-requests")?.querySelectorAll("li") ?? [];
    expect(listed).toHaveLength(3);
  });

  it("hides the toggle when the only details would be links it cannot render", async () => {
    mockDigest(
      digest({
        decisions: [],
        dead_ends: [],
        gotchas: [],
        follow_ups: [],
        artifacts: {
          repos: [],
          branches: [],
          prs: [{ repo: "x/y", number: 9, url: "javascript:alert(1)", confidence: "low" }],
          commits: [],
          files_touched: [],
        },
      }),
    );
    await mount();
    expect(q("session-digest-toggle")).toBeNull();
    expect(container.querySelectorAll("[data-testid='session-digest-pr']")).toHaveLength(0);
  });

  it("has no toggle when there is nothing more to show", async () => {
    mockDigest(
      digest({
        decisions: [],
        dead_ends: [],
        gotchas: [],
        follow_ups: [],
        artifacts: { repos: [], branches: [], prs: [], commits: [], files_touched: [] },
      }),
    );
    await mount();
    expect(q("session-digest-toggle")).toBeNull();
    expect(q("session-digest-title")).not.toBeNull();
  });
});

describe("DigestOutcomeBadge", () => {
  it("labels an outcome it does not know as unknown, prototype keys included", async () => {
    for (const outcome of ["merged", "toString", "constructor"]) {
      mockDigest(digest({ outcome }));
      await mount();
      expect(q("digest-outcome")?.textContent).toBe("Outcome unknown");
    }
  });
});
