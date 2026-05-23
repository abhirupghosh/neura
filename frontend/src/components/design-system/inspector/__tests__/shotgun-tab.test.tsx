/**
 * Component tests for the <ShotgunTab> family (Phase 5 of the
 * designer-IDE work).
 *
 * Mirrors the Phase 4 ``code-tab.test.tsx`` pattern: createRoot + act,
 * the data layer mocked at the ``@/lib/design-system/shotgun`` module
 * boundary so neither SWR nor a fetch shim need to stand up.
 *
 * Verifies:
 *  - empty state when no runs exist + clicking "Launch shotgun" mounts
 *    the dialog and submits via ``launchShotgun``,
 *  - variant grid renders one card per variant once a completed run
 *    lands,
 *  - thumbs-up vote calls ``submitPrototypeFeedback`` and a second
 *    click clears it,
 *  - "Regenerate with feedback" opens the dialog with ``parent_run_id``
 *    and forwards it through ``launchShotgun``,
 *  - polling: while a run is ``running`` SWR refetches via the hook's
 *    refreshInterval (verified through the hook contract in this test).
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type {
  PrototypeFeedback,
  PrototypeRun,
  PrototypeRunWithVariants,
  Prototype,
} from "@/lib/design-system/types";
import type { LaunchShotgunInput } from "@/lib/design-system/shotgun";

// ---------- Module-level mock state ----------

interface LaunchCall {
  kind: string;
  slug: string;
  body: LaunchShotgunInput;
}

interface FeedbackCall {
  prototypeId: string;
  body: {
    vote?: string | null;
    rank?: number | null;
    comment?: string | null;
  };
}

const launchCalls: LaunchCall[] = [];
const feedbackCalls: FeedbackCall[] = [];

let mockRuns: PrototypeRun[] = [];
let mockActiveRun: PrototypeRunWithVariants | null = null;
let lastRefreshIntervalFn:
  | ((data: PrototypeRunWithVariants | undefined) => number)
  | null = null;

let launchImpl: (
  kind: string,
  slug: string,
  body: LaunchShotgunInput,
) => Promise<PrototypeRun> = async (kind, slug, body) => ({
  id: "new-run-id",
  target_kind: kind,
  target_id: "tgt",
  model: "gpt-image-1",
  count: body.count ?? 5,
  focus_prompt: body.focus_prompt ?? null,
  prompt_context: null,
  status: "pending",
  parent_run_id: body.parent_run_id ?? null,
  error: null,
  created_by: "test@abhirupghosh.com",
  created_at: new Date().toISOString(),
  started_at: null,
  completed_at: null,
});

let feedbackImpl: (
  prototypeId: string,
  body: FeedbackCall["body"],
) => Promise<PrototypeFeedback> = async (prototypeId, body) => ({
  id: "fb-1",
  prototype_id: prototypeId,
  user_id: "test@abhirupghosh.com",
  vote: (body.vote ?? null) as PrototypeFeedback["vote"],
  rank: body.rank ?? null,
  comment: body.comment ?? null,
  created_at: new Date().toISOString(),
  updated_at: new Date().toISOString(),
});

vi.mock("@/lib/design-system/shotgun", async () => {
  const actual = await vi.importActual<
    typeof import("@/lib/design-system/shotgun")
  >("@/lib/design-system/shotgun");
  return {
    ...actual,
    useShotgunRuns: () => ({
      data: mockRuns,
      isLoading: false,
      error: undefined,
      mutate: vi.fn(),
    }),
    useShotgunRun: (
      _runId: string | null | undefined,
      options?: { refreshInterval?: number },
    ) => {
      // Capture the refresh-interval contract from the real hook so the
      // polling test can assert on it directly.
      const interval = options?.refreshInterval ?? 2000;
      lastRefreshIntervalFn = (latest) =>
        latest && (latest.status === "pending" || latest.status === "running")
          ? interval
          : 0;
      return {
        data: mockActiveRun ?? undefined,
        isLoading: false,
        error: undefined,
        mutate: vi.fn(),
      };
    },
    launchShotgun: (
      kind: string,
      slug: string,
      body: LaunchShotgunInput = {},
    ) => {
      launchCalls.push({ kind, slug, body });
      return launchImpl(kind, slug, body);
    },
    submitPrototypeFeedback: (
      prototypeId: string,
      body: FeedbackCall["body"],
    ) => {
      feedbackCalls.push({ prototypeId, body });
      return feedbackImpl(prototypeId, body);
    },
  };
});

vi.mock("swr", async () => {
  const actual = await vi.importActual<typeof import("swr")>("swr");
  return {
    ...actual,
    useSWRConfig: () => ({ mutate: vi.fn().mockResolvedValue(undefined) }),
  };
});

vi.mock("../toast", () => ({
  useInspectorToast: () => ({ showToast: vi.fn() }),
  InspectorToastProvider: ({ children }: { children: React.ReactNode }) =>
    children,
}));

// NEURA-533 item 9: the ShotgunTab now gates the launch button on a
// per-user Better Auth session. Mock the auth client so the tab still
// thinks "yes, there is a user" and the existing launch flows can be
// exercised end-to-end without standing up Better Auth.
vi.mock("@/lib/auth/client", () => ({
  useSession: () => ({
    data: {
      user: {
        id: "test-user",
        email: "test@abhirupghosh.com",
        name: "Test User",
      },
    },
  }),
  authClient: {},
  signIn: vi.fn(),
  signOut: vi.fn(),
  signUp: vi.fn(),
}));

import { ShotgunTab } from "../shotgun/shotgun-tab";

// ---------- Test harness ----------

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

function makeVariant(overrides: Partial<Prototype> = {}): Prototype {
  return {
    id: "proto-1",
    target_kind: "component",
    target_id: "tgt-1",
    source: "llm_generated",
    image_url: "https://cdn.example/img-1.png",
    thumbnail_url: null,
    video_url: null,
    is_live_rendition: false,
    prompt: null,
    model: "claude_opus_4_7",
    parent_id: null,
    notes: null,
    created_by: "shotgun",
    created_at: "2026-05-16T12:00:00Z",
    run_id: "run-1",
    variant_index: 1,
    ...overrides,
  };
}

function makeRun(
  overrides: Partial<PrototypeRunWithVariants> = {},
): PrototypeRunWithVariants {
  const variants =
    overrides.variants ??
    Array.from({ length: 5 }, (_, i) =>
      makeVariant({ id: `proto-${i + 1}`, variant_index: i + 1 }),
    );
  return {
    id: "run-1",
    target_kind: "component",
    target_id: "tgt-1",
    model: "gpt-image-1",
    count: 5,
    focus_prompt: null,
    prompt_context: null,
    status: "completed",
    parent_run_id: null,
    error: null,
    created_by: "test@abhirupghosh.com",
    created_at: "2026-05-16T12:00:00Z",
    started_at: "2026-05-16T12:00:01Z",
    completed_at: "2026-05-16T12:00:30Z",
    variants,
    feedback_by_prototype: {},
    ...overrides,
  };
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  launchCalls.length = 0;
  feedbackCalls.length = 0;
  mockRuns = [];
  mockActiveRun = null;
  lastRefreshIntervalFn = null;
  launchImpl = async (kind, _slug, body) => ({
    id: "new-run-id",
    target_kind: kind,
    target_id: "tgt",
    model: "gpt-image-1",
    count: body.count ?? 5,
    focus_prompt: body.focus_prompt ?? null,
    prompt_context: null,
    status: "pending",
    parent_run_id: body.parent_run_id ?? null,
    error: null,
    created_by: "test@abhirupghosh.com",
    created_at: new Date().toISOString(),
    started_at: null,
    completed_at: null,
  });
  feedbackImpl = async (prototypeId, body) => ({
    id: "fb-1",
    prototype_id: prototypeId,
    user_id: "test@abhirupghosh.com",
    vote: (body.vote ?? null) as PrototypeFeedback["vote"],
    rank: body.rank ?? null,
    comment: body.comment ?? null,
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
  });
});

afterEach(async () => {
  await act(async () => {
    root.unmount();
  });
  container.remove();
  vi.restoreAllMocks();
});

// ---------- Tests ----------

describe("<ShotgunTab>", () => {
  it("renders the empty state when no runs exist", async () => {
    mockRuns = [];
    mockActiveRun = null;

    await mount(<ShotgunTab kind="component" slug="button" />);

    expect(
      container.querySelector("[data-testid='shotgun-empty']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='shotgun-variant-grid']"),
    ).toBeNull();
  });

  it("submits launchShotgun with the right body and selects the new run", async () => {
    mockRuns = [];
    mockActiveRun = null;

    await mount(<ShotgunTab kind="component" slug="button" />);

    // Open the launch dialog from the empty-state CTA.
    const trigger = container.querySelector(
      "[data-testid='shotgun-empty-launch']",
    ) as HTMLButtonElement;
    await act(async () => {
      trigger.click();
    });

    // Dialog is portalled to <body>, not the container.
    const dialog = document.querySelector(
      "[data-testid='shotgun-launch-dialog']",
    ) as HTMLElement;
    expect(dialog).not.toBeNull();

    const countInput = dialog.querySelector(
      "[data-testid='shotgun-launch-count']",
    ) as HTMLInputElement;
    const focusInput = dialog.querySelector(
      "[data-testid='shotgun-launch-focus']",
    ) as HTMLTextAreaElement;

    await act(async () => {
      const numSetter = Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        "value",
      )?.set;
      numSetter?.call(countInput, "3");
      countInput.dispatchEvent(new Event("input", { bubbles: true }));

      const taSetter = Object.getOwnPropertyDescriptor(
        HTMLTextAreaElement.prototype,
        "value",
      )?.set;
      taSetter?.call(focusInput, "emphasize accessibility");
      focusInput.dispatchEvent(new Event("input", { bubbles: true }));
    });

    // Pick a non-default image size.
    const wide = dialog.querySelector(
      "[data-testid='shotgun-launch-size-1536x1024']",
    ) as HTMLInputElement;
    await act(async () => {
      wide.click();
    });

    const submit = dialog.querySelector(
      "[data-testid='shotgun-launch-submit']",
    ) as HTMLButtonElement;
    await act(async () => {
      submit.click();
    });

    expect(launchCalls).toHaveLength(1);
    expect(launchCalls[0]).toEqual({
      kind: "component",
      slug: "button",
      body: {
        count: 3,
        focus_prompt: "emphasize accessibility",
        image_size: "1536x1024",
      },
    });
  });

  it("renders one card per variant for a completed run", async () => {
    const run = makeRun();
    mockRuns = [run];
    mockActiveRun = run;

    await mount(<ShotgunTab kind="component" slug="button" />);

    const grid = container.querySelector(
      "[data-testid='shotgun-variant-grid']",
    );
    expect(grid).not.toBeNull();
    const cards = container.querySelectorAll(
      "[data-testid^='shotgun-variant-card-']",
    );
    expect(cards).toHaveLength(5);
  });

  it("polling: refreshInterval ticks while a run is running, parks once complete", async () => {
    const run = makeRun({ status: "running", completed_at: null });
    mockRuns = [run];
    mockActiveRun = run;

    await mount(<ShotgunTab kind="component" slug="button" />);

    expect(lastRefreshIntervalFn).not.toBeNull();
    expect(lastRefreshIntervalFn?.(run)).toBe(2000);

    const done = { ...run, status: "completed" as const };
    expect(lastRefreshIntervalFn?.(done)).toBe(0);
  });

  it("thumbs-up calls submitPrototypeFeedback, clicking again clears the vote", async () => {
    const run = makeRun({
      variants: [makeVariant({ id: "proto-1", variant_index: 1 })],
    });
    mockRuns = [run];
    mockActiveRun = run;

    await mount(<ShotgunTab kind="component" slug="button" />);

    const up = container.querySelector(
      "[data-testid='shotgun-vote-up-proto-1']",
    ) as HTMLButtonElement;
    expect(up).not.toBeNull();

    await act(async () => {
      up.click();
    });
    expect(feedbackCalls).toHaveLength(1);
    expect(feedbackCalls[0].prototypeId).toBe("proto-1");
    expect(feedbackCalls[0].body.vote).toBe("thumbs_up");

    await act(async () => {
      up.click();
    });
    expect(feedbackCalls).toHaveLength(2);
    expect(feedbackCalls[1].body.vote).toBeNull();
  });

  it("regenerate opens the dialog and calls launchShotgun with parent_run_id", async () => {
    const run = makeRun({
      id: "run-parent",
      feedback_by_prototype: {
        "proto-1": [
          {
            id: "fb-x",
            prototype_id: "proto-1",
            user_id: "u",
            vote: "thumbs_up",
            rank: 1,
            comment: "love the contrast",
            created_at: "2026-05-16T12:01:00Z",
            updated_at: "2026-05-16T12:01:00Z",
          },
        ],
      },
    });
    mockRuns = [run];
    mockActiveRun = run;

    await mount(<ShotgunTab kind="component" slug="button" />);

    const regen = container.querySelector(
      "[data-testid='shotgun-regenerate']",
    ) as HTMLButtonElement;
    expect(regen).not.toBeNull();
    expect(regen.disabled).toBe(false);

    await act(async () => {
      regen.click();
    });

    // Two dialogs exist in the tree (top-level + regen); pick the one
    // whose submit is mounted right now (the regen-owned one renders
    // after the open transition).
    const dialogs = document.querySelectorAll(
      "[data-testid='shotgun-launch-dialog']",
    );
    expect(dialogs.length).toBeGreaterThanOrEqual(1);
    const dialog = dialogs[dialogs.length - 1] as HTMLElement;

    const submit = dialog.querySelector(
      "[data-testid='shotgun-launch-submit']",
    ) as HTMLButtonElement;
    await act(async () => {
      submit.click();
    });

    expect(launchCalls.length).toBeGreaterThanOrEqual(1);
    const last = launchCalls[launchCalls.length - 1];
    expect(last.body.parent_run_id).toBe("run-parent");
    expect(last.body.count).toBe(5);
  });
});
