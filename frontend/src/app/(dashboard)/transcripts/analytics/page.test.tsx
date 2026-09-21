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
  Composer: ({ repoOptions }: { repoOptions?: string[] }) => {
    mocks.composerRepoOptions = repoOptions ?? [];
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
