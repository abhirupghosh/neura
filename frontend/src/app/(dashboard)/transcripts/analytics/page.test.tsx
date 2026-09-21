/**
 * Analytics page tests for the two filters that must not lie.
 *
 * 1. Repo options. `filters.repo` is threaded straight through as the
 *    agg `repo_name`, which the CAGGs only ever populate from a
 *    session's *primary* repo. An extra-only key therefore matches
 *    zero rows by construction, so offering one puts a legitimate-
 *    looking choice in the dropdown that empties every chart.
 *
 * 2. User filter. `?user_id=` can name anybody. Reading someone
 *    else's rows needs the admin role; without it the filter is
 *    dropped at this single choke point (so the chip strip, the
 *    Composer and the preset all agree) and the page says so.
 *
 * The presets themselves are stubbed out — this is about what the
 * page hands them, not what they draw with it.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import type { ComposerState } from "@/lib/composer";
import type { TelemetryReposResponse } from "@/lib/api/telemetry";

const OWN_USER = "ownuser1-aaaa";
const OTHER_USER = "otheruser-bbbb";

const mocks = vi.hoisted(() => ({
  search: "",
  canReadOrg: false,
  ownUserId: undefined as string | undefined,
  repos: undefined as TelemetryReposResponse | undefined,
  presetState: undefined as ComposerState | undefined,
  composerRepoOptions: [] as string[],
  composerCanReadOrg: undefined as boolean | undefined,
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: () => {}, push: () => {} }),
  useSearchParams: () => new URLSearchParams(mocks.search),
  usePathname: () => "/transcripts/analytics",
}));

vi.mock("@/lib/api/telemetry", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/telemetry")>();
  return {
    ...actual,
    useTelemetryRepos: () => ({ data: mocks.repos }),
  };
});

vi.mock("@/lib/api/telemetry-agg", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/lib/api/telemetry-agg")>();
  return {
    ...actual,
    useCanReadOrg: () => mocks.canReadOrg,
    useOwnUserId: () => mocks.ownUserId,
  };
});

// Stub the presets: we assert on the state handed down, not on charts.
vi.mock("../_components/presets", () => ({
  PRESET_COMPONENTS: new Proxy(
    {},
    {
      get: () =>
        function StubPreset({ state }: { state: ComposerState }) {
          mocks.presetState = state;
          return <div data-testid="preset" />;
        },
    },
  ),
}));

// Capture what the Composer is offered without rendering Radix.
vi.mock("../_components/composer", () => ({
  Composer: ({
    repoOptions,
    canReadOrg,
  }: {
    repoOptions?: string[];
    canReadOrg?: boolean;
  }) => {
    mocks.composerRepoOptions = repoOptions ?? [];
    mocks.composerCanReadOrg = canReadOrg;
    return <div data-testid="composer" />;
  },
}));

// Imported after the mock factories (hoisted by vitest).
import AnalyticsPage from "./page";

function repo(repo_key: string, is_primary?: boolean) {
  return {
    repo_key,
    session_count: 1,
    last_event_at: "2026-05-29T00:00:00Z",
    tools: [],
    repo_full_name: null,
    repo_owner: null,
    matched: false,
    ambiguous: false,
    ...(is_primary === undefined ? {} : { is_primary }),
  };
}

let container: HTMLDivElement;
let root: Root;

// happy-dom has no Web Animations API; the ScrollArea this page wraps
// its preset in calls `getAnimations()` on a timer after mount.
if (typeof Element.prototype.getAnimations !== "function") {
  Element.prototype.getAnimations = () => [];
}

beforeEach(() => {
  mocks.search = "";
  mocks.canReadOrg = false;
  mocks.ownUserId = OWN_USER;
  mocks.repos = undefined;
  mocks.presetState = undefined;
  mocks.composerRepoOptions = [];
  mocks.composerCanReadOrg = undefined;
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(async () => {
  await act(async () => {
    root.unmount();
  });
  container.remove();
});

async function mount(): Promise<string> {
  await act(async () => {
    root.render(<AnalyticsPage />);
  });
  return container.textContent ?? "";
}

describe("analytics repo filter options", () => {
  it("drops extra-only repos, which can never match a CAGG row", async () => {
    mocks.repos = {
      repos: [repo("neura", true), repo("agent-skills", false)],
    };
    await mount();
    expect(mocks.composerRepoOptions).toEqual(["neura"]);
  });

  it("drops the unattributed sentinel", async () => {
    mocks.repos = { repos: [repo("__none__", true), repo("neura", true)] };
    await mount();
    expect(mocks.composerRepoOptions).toEqual(["neura"]);
  });

  it("keeps a repo from a backend that omits the flag", async () => {
    mocks.repos = { repos: [repo("legacy-backend")] };
    await mount();
    expect(mocks.composerRepoOptions).toEqual(["legacy-backend"]);
  });

  it("offers nothing while the repo list is still loading", async () => {
    mocks.repos = undefined;
    await mount();
    expect(mocks.composerRepoOptions).toEqual([]);
  });
});

describe("analytics user filter without the admin role", () => {
  it("drops a foreign user_id and names it in a notice", async () => {
    mocks.search = `user_id=${OTHER_USER}`;
    const text = await mount();
    expect(mocks.presetState?.filters.user).toBeUndefined();
    expect(text).toContain("Showing your own sessions");
    expect(text).toContain(OTHER_USER.slice(0, 8));
    // The chip strip reads the same sanitised state, so it cannot
    // advertise a filter the page is not applying. With no surviving
    // filter it renders nothing at all — "Clear all" is its tell.
    expect(text).not.toContain("Clear all");
  });

  it("keeps the caller's own user_id", async () => {
    mocks.search = `user_id=${OWN_USER}`;
    const text = await mount();
    expect(mocks.presetState?.filters.user).toBe(OWN_USER);
    expect(text).not.toContain("Showing your own sessions");
  });

  it("fails closed while the capability probe is still in flight", async () => {
    // `ownUserId` undefined means "we don't know yet" — assume foreign
    // rather than render another engineer's id over the caller's rows.
    mocks.ownUserId = undefined;
    mocks.search = `user_id=${OTHER_USER}`;
    await mount();
    expect(mocks.presetState?.filters.user).toBeUndefined();
  });
});

describe("analytics user filter with the admin role", () => {
  beforeEach(() => {
    mocks.canReadOrg = true;
  });

  it("passes a foreign user_id straight through", async () => {
    mocks.search = `user_id=${OTHER_USER}`;
    const text = await mount();
    expect(mocks.presetState?.filters.user).toBe(OTHER_USER);
    expect(text).not.toContain("Showing your own sessions");
  });
});

/**
 * Nothing on this page may imply org-wide data to someone whose
 * queries are all `scope=self`. That is a copy problem, not a query
 * problem — the queries were already correct — so these assert on
 * rendered text: the subtitle, the preset names in the rail and the
 * active heading, and the scope note above the preset.
 *
 * Note what is deliberately *not* asserted: that the string "admin"
 * never appears. Naming the role that would widen the view is the
 * honest part; it is claiming the view is already wide that is not.
 */
describe("analytics scope copy without the admin role", () => {
  const SCOPE_NOTE = "Showing your sessions. Org comparison requires an admin role.";

  it("makes no team claim anywhere on the page", async () => {
    const text = await mount();
    expect(text).toContain("Charts over your coding sessions.");
    // No "team" in any register — not the subtitle, not the preset
    // rail, not the active preset's heading.
    expect(text).not.toMatch(/team/i);
    expect(text).not.toContain("Team productivity");
    // …and the landing preset is named for what it actually shows.
    expect(text).toContain("My activity");
  });

  it("renders the scope note exactly once, above the preset", async () => {
    await mount();
    const notes = Array.from(container.querySelectorAll("p")).filter(
      (el) => el.textContent === SCOPE_NOTE,
    );
    expect(notes).toHaveLength(1);
    // Above the active preset, not after it: the reader should know
    // whose numbers these are before reading any of them.
    const preset = container.querySelector('[data-testid="preset"]');
    expect(
      notes[0].compareDocumentPosition(preset!) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it("renders the note for every preset, not just one", async () => {
    for (const preset of [
      "team-productivity",
      "tool-skill-roadmap",
      "failure-mining",
      "per-engineer-coaching",
    ]) {
      mocks.search = `preset=${preset}`;
      const text = await mount();
      expect(text).toContain(SCOPE_NOTE);
    }
  });

  it("tells the Composer the user filter is not available", async () => {
    // The chip itself is asserted in `_components/composer.test.tsx`;
    // this pins that the page hands down the role that locks it, so
    // the two cannot disagree about who may filter.
    await mount();
    expect(mocks.composerCanReadOrg).toBe(false);
  });

  it("has no RECENT rail section", async () => {
    // With four presets a most-recently-used list is a second copy of
    // the rail a few pixels below the rail.
    await mount();
    const headings = Array.from(container.querySelectorAll("h3")).map(
      (el) => el.textContent,
    );
    expect(headings).toContain("Presets");
    expect(headings).not.toContain("Recent");
  });
});

describe("analytics scope copy with the admin role", () => {
  beforeEach(() => {
    mocks.canReadOrg = true;
  });

  it("restores the team wording and the live user filter", async () => {
    const text = await mount();
    expect(text).toContain("Charts over the team's coding sessions.");
    expect(text).toContain("Team productivity");
    expect(text).not.toContain("My activity");
    // An admin's view really is org-wide, so the self-scope note
    // would be a false statement rather than a redundant one.
    expect(text).not.toContain(
      "Showing your sessions. Org comparison requires an admin role.",
    );
    expect(mocks.composerCanReadOrg).toBe(true);
  });
});
