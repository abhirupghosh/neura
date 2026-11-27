/**
 * Render tests for the facet rail itself.
 *
 * `SessionFacets` is pure apart from one `useState` for the mobile
 * disclosure, so it mounts straight from synthetic `TelemetryRepo[]` — no SWR
 * provider, no fetch mock. `repo-card.test.tsx` exercises the same rail
 * through `TranscriptsPage`; these cases go at the component directly so the
 * rail's own anatomy is locked independently of the page composition.
 *
 * What is under test here is the round-2 critique of the rail: the label is
 * the bare repo name (the owner only when it disambiguates), the full
 * identity survives in `title`/`aria-label`, the count lives in a fixed
 * tabular-nums column, "Not linked" is a facet-row-shaped disclosure rather
 * than a caption, no navigation action hides inside a filter control, and the
 * Person lock explains itself.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import { UNATTRIBUTED_REPO_KEY, type TelemetryRepo } from "@/lib/api/telemetry";

import {
  SessionFacets,
  countActiveFacets,
  defaultSessionFacets,
  isNarrowed,
  notLinkedCountTitle,
  notLinkedSessionCount,
  repoFacetCount,
  repoFacetCountTitle,
  type SessionFacetValue,
} from "../session-facets";

function makeRepo(overrides: Partial<TelemetryRepo> = {}): TelemetryRepo {
  return {
    repo_key: "neura",
    repo_full_name: "abhirupghosh/neura",
    repo_owner: "abhirupghosh",
    matched: true,
    ambiguous: false,
    session_count: 12,
    last_event_at: "2026-09-20T10:00:00Z",
    tools: ["claude"],
    ...overrides,
  };
}

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

async function mountRail(
  repos: TelemetryRepo[],
  value: SessionFacetValue = defaultSessionFacets(),
): Promise<void> {
  await mount(
    <SessionFacets repos={repos} value={value} onChange={() => {}} />,
  );
}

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
});

function repoRow(repoKey: string): HTMLElement | null {
  return container.querySelector(
    `[data-testid='session-facet-repo'][data-repo-key='${repoKey}']`,
  );
}

describe("SessionFacets — repo label", () => {
  it("shows the bare repo name and keeps the full identity on hover and in the a11y name", async () => {
    // The rail is 240px wide; rendering `owner/repo` truncated every repo in
    // one org to the same "abhirupghosh/sai…" prefix. The name gets the width,
    // the full identity stays reachable without it.
    await mountRail([makeRepo()]);

    const row = repoRow("neura");
    expect(row).not.toBeNull();
    expect(row?.textContent).toContain("neura");
    expect(row?.textContent).not.toContain("abhirupghosh/");
    expect(row?.getAttribute("title")).toBe("abhirupghosh/neura");
    expect(row?.getAttribute("aria-label")).toBe("abhirupghosh/neura");
  });

  it("adds the owner line only to repos whose bare name collides", async () => {
    await mountRail([
      makeRepo({
        repo_key: "widget-a",
        repo_full_name: "abhirupghosh/widget",
        repo_owner: "abhirupghosh",
      }),
      makeRepo({
        repo_key: "widget-b",
        repo_full_name: "Acme/widget",
        repo_owner: "Acme",
      }),
      makeRepo({
        repo_key: "solo",
        repo_full_name: "abhirupghosh/solo",
        repo_owner: "abhirupghosh",
      }),
    ]);

    const ownerOf = (repoKey: string) =>
      repoRow(repoKey)?.querySelector(
        "[data-testid='session-facet-repo-owner']",
      )?.textContent;

    expect(ownerOf("widget-a")).toBe("abhirupghosh");
    expect(ownerOf("widget-b")).toBe("Acme");
    // The uncontested repo spends none of the rail's width on its owner.
    expect(ownerOf("solo")).toBeUndefined();
  });
});

describe("SessionFacets — no navigation inside a filter", () => {
  it("renders no GitHub link anywhere in the rail", async () => {
    // A navigation action on a filter control steals width from the label it
    // annotates and fires a different verb than every other row. repo →
    // GitHub belongs in the repo page header.
    await mountRail([
      makeRepo(),
      makeRepo({
        repo_key: "unmatched",
        repo_full_name: null,
        repo_owner: null,
        matched: false,
      }),
    ]);

    const anchors = Array.from(container.querySelectorAll("a"));
    expect(
      anchors.filter((a) => /on GitHub/.test(a.getAttribute("aria-label") ?? "")),
    ).toHaveLength(0);
    expect(
      container.querySelectorAll("a[href^='https://github.com/']"),
    ).toHaveLength(0);
  });
});

describe("SessionFacets — count column", () => {
  it("prints the count in a fixed, right-aligned tabular-nums column", async () => {
    await mountRail([makeRepo({ session_count: 1234 })]);

    const count = repoRow("neura")?.querySelector(
      "[data-testid='session-facet-repo-count']",
    ) as HTMLElement | null;
    expect(count?.textContent).toBe("1234");
    expect(count?.className).toContain("w-9");
    expect(count?.className).toContain("shrink-0");
    expect(count?.className).toContain("text-right");
    expect(count?.className).toContain("feel-tabular");
  });
});

describe("SessionFacets — Not linked disclosure", () => {
  it("renders as a facet row with its own count column and reveals its rows when opened", async () => {
    await mountRail([
      makeRepo(),
      makeRepo({
        repo_key: "mystery-folder",
        repo_full_name: null,
        repo_owner: null,
        matched: false,
      }),
      makeRepo({
        repo_key: UNATTRIBUTED_REPO_KEY,
        repo_full_name: null,
        repo_owner: null,
        matched: false,
        session_count: 3,
      }),
    ]);

    const details = container.querySelector(
      "[data-testid='session-facet-not-linked']",
    ) as HTMLDetailsElement | null;
    expect(details).not.toBeNull();
    // `group-open:` on the chevron only works if `group` is on the <details>.
    expect(details?.className).toContain("group");
    expect(details?.open).toBeFalsy();

    const summary = details?.querySelector("summary") as HTMLElement | null;
    // Facet-row shaped: same padding, same height, same hover fill as a repo
    // row above it — this is one more way to narrow, not fine print.
    expect(summary?.className).toContain("list-none");
    expect(summary?.className).toContain("hover:bg-accent");
    expect(summary?.className).toContain("min-h-10");

    // The count is its own element in the same w-9 column as the linked
    // rows, not glued to the label text — and it carries that column's
    // unit: sessions (12 + 3), not the two repos behind the disclosure.
    // Shown as "2" under rows reading 12 and 1234, the same pixels said
    // "almost nothing is unattributed" about fifteen sessions.
    const count = summary?.querySelector(
      "[data-testid='session-facet-not-linked-count']",
    ) as HTMLElement | null;
    expect(count?.textContent).toBe("15");
    expect(count?.getAttribute("title")).toBe(
      "15 top-level sessions across 2 unlinked repos",
    );
    expect(count?.className).toContain("w-9");
    expect(count?.className).toContain("feel-tabular");

    // The unattributed bucket sorts last and is only named once opened.
    expect(repoRow(UNATTRIBUTED_REPO_KEY)?.textContent).toContain(
      "Unattributed",
    );
    await act(async () => {
      details!.open = true;
    });
    expect(details?.open).toBe(true);
    expect(repoRow("mystery-folder")).not.toBeNull();
  });
});

describe("SessionFacets — selection vs hover", () => {
  /**
   * A row's hover fill must never be the selected fill. Selection is the
   * accent wash. Unselected hover stays at accent/60.
   *
   * jsdom resolves no Tailwind, so this reads class tokens.
   */
  function fills(row: HTMLElement | null): {
    resting: string | undefined;
    hover: string | undefined;
  } {
    const classes = [...(row?.classList ?? [])];
    return {
      resting: classes.find((c) => c === "bg-primary-strong" || c === "bg-accent"),
      hover: classes.find((c) => c.startsWith("hover:bg-")),
    };
  }

  it("keeps the unselected hover off the selected coral", async () => {
    await mountRail([makeRepo()]);
    const { resting, hover } = fills(repoRow("neura"));
    expect(resting).toBeUndefined();
    expect(hover).toBe("hover:bg-accent/60");
    expect(hover).not.toContain("primary-strong");
  });

  it("still responds to the pointer on the selected row", async () => {
    await mountRail([makeRepo()], {
      ...defaultSessionFacets(),
      repoKey: "neura",
    });
    const row = repoRow("neura");
    expect(row?.getAttribute("aria-pressed")).toBe("true");
    const { resting, hover } = fills(row);
    expect(resting).toBe("bg-accent");
    expect(hover).toBe("hover:bg-accent");
    expect(hover).not.toBe(resting);
  });
});

describe("SessionFacets — Person", () => {
  it("is a locked You chip under Mine, pointing at Team", async () => {
    await mountRail([makeRepo()]);

    const person = container.querySelector(
      "[data-testid='session-facet-person']",
    );
    expect(person?.tagName).toBe("SPAN");
    expect(person?.textContent).toContain("You");
    expect(person?.getAttribute("aria-disabled")).toBe("true");
    expect(person?.className).toContain("bg-accent");
    expect(person?.className).toContain("text-sidebar-accent-foreground");
    expect(person?.className).toContain("h-8");
    expect(person?.getAttribute("title")).toBe(
      "Switch to Team to see and filter by teammates.",
    );
  });

  it("lists every teammate under Team and selects one", async () => {
    const onChange = vi.fn();
    await mount(
      <SessionFacets
        repos={[makeRepo()]}
        value={defaultSessionFacets()}
        onChange={onChange}
        scope="team"
        team={[
          { user_id: "u1", name: "Abhirup" },
          { user_id: "u2", name: "Jordan" },
        ]}
      />,
    );
    expect(container.querySelector("[data-testid='session-facet-person']")).toBeNull();
    const everyone = container.querySelector("[data-testid='session-facet-person-all']");
    expect(everyone?.getAttribute("aria-pressed")).toBe("true");
    const members = Array.from(
      container.querySelectorAll("[data-testid='session-facet-person-member']"),
    );
    expect(members.map((m) => m.textContent)).toEqual(["Abhirup", "Jordan"]);

    await act(async () => {
      members[1].dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ userId: "u2" }));
  });

  it("sizes All repos and Everyone to the label, like Tool and Date", async () => {
    await mount(
      <SessionFacets
        repos={[makeRepo()]}
        value={defaultSessionFacets()}
        onChange={() => {}}
        scope="team"
        team={[{ user_id: "u1", name: "Abhirup" }]}
      />,
    );

    for (const id of ["session-facet-repo-all", "session-facet-person-all"]) {
      const choice = container.querySelector(`[data-testid='${id}']`);
      expect(choice?.getAttribute("aria-pressed")).toBe("true");
      expect(choice?.className).toContain("bg-accent");
      expect(choice?.className).toContain("text-sidebar-accent-foreground");
      expect(choice?.className).not.toContain("bg-primary-strong");
      expect(choice?.className).not.toContain("w-full");
      expect(choice?.parentElement?.className).toContain("w-fit");
      expect(choice?.parentElement?.className).toContain("h-8");
      expect(choice?.parentElement?.className).toContain("border-foreground/70");
    }

    const signal = container.querySelector("[data-testid='session-facet-has-errors']");
    const mark = signal?.parentElement?.querySelector("span[aria-hidden]");
    expect(mark?.className).toContain("border-foreground/70");
    expect(mark?.className).not.toContain("border-muted-foreground");

    const tool = container.querySelector("[data-testid='session-facet-tool-all']");
    expect(tool?.className).toContain("bg-accent");
    expect(tool?.parentElement?.className).toContain("border-foreground/70");

    const filters = container.querySelector("[data-testid='session-facets-mobile-toggle']");
    expect(filters?.className).toContain("h-11");
  });
});

describe("SessionFacets — search mode", () => {
  it("adds the Speaker facet and idles the list-only signals", async () => {
    const onChange = vi.fn();
    await mount(
      <SessionFacets
        repos={[makeRepo()]}
        value={defaultSessionFacets()}
        onChange={onChange}
        mode="search"
      />,
    );
    const brief = container.querySelector(
      "[data-testid='session-facet-speaker-parent_agent']",
    );
    expect(brief?.textContent).toBe("Brief");
    await act(async () => {
      brief?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(onChange).toHaveBeenLastCalledWith(
      expect.objectContaining({ speaker: "parent_agent" }),
    );

    const blocked = container.querySelector(
      "[data-testid='session-facet-has-errors']",
    ) as HTMLInputElement | null;
    expect(blocked?.disabled).toBe(true);
    const pr = container.querySelector(
      "[data-testid='session-facet-has-issue-ref']",
    ) as HTMLInputElement | null;
    expect(pr?.disabled).toBe(false);
    expect(pr?.closest("label")?.textContent).toContain("Has linked PR");
  });

  it("hides the Speaker facet on the list", async () => {
    await mountRail([makeRepo()]);
    expect(
      container.querySelector("[data-testid='session-facet-speaker-any']"),
    ).toBeNull();
  });
});

describe("notLinkedSessionCount", () => {
  it("sums the same number each repo row prints", () => {
    const repos = [
      makeRepo({ repo_key: "a", session_count: 40, root_session_count: 18 }),
      makeRepo({ repo_key: "b", session_count: 7 }),
    ];
    // 18 (rolled-up) + 7 (no root count → the total), never 2.
    expect(notLinkedSessionCount(repos)).toBe(25);
    expect(notLinkedCountTitle(repos)).toBe(
      "25 top-level sessions across 2 unlinked repos",
    );
  });

  it("keeps the hover copy singular for one repo and one session", () => {
    const repos = [makeRepo({ repo_key: "a", session_count: 1 })];
    expect(notLinkedCountTitle(repos)).toBe(
      "1 top-level session across 1 unlinked repo",
    );
  });

  it("counts the orphans view's rows while that view is on", () => {
    const repos = [
      makeRepo({ repo_key: "a", session_count: 40, root_session_count: 18, orphan_root_count: 3 }),
      // An older backend without the column: zero, never the root count.
      makeRepo({ repo_key: "b", session_count: 7 }),
    ];
    expect(notLinkedSessionCount(repos, true)).toBe(3);
    expect(notLinkedCountTitle(repos, true)).toBe("3 runs across 2 unlinked repos");
  });
});

describe("repo counts follow the list's view", () => {
  const repo = makeRepo({
    repo_key: "neura",
    session_count: 30,
    root_session_count: 12,
    orphan_root_count: 2,
  });

  it("prints the people-started roots by default", () => {
    expect(repoFacetCount(repo)).toBe(12);
    expect(repoFacetCountTitle(repo)).toBe(
      "12 sessions people started · 18 agent runs on their parent's page or with no captured parent",
    );
  });

  it("prints the orphans with the orphans view on", () => {
    expect(repoFacetCount(repo, true)).toBe(2);
    expect(repoFacetCountTitle(repo, true)).toBe(
      "2 agent runs whose launching session was never captured",
    );
  });

  it("shows the orphans count on the rail rows when the toggle is on", async () => {
    await act(async () => {
      root.render(
        <SessionFacets
          repos={[{ ...repo, matched: true, repo_full_name: "abhirupghosh/neura" }]}
          value={{ ...defaultSessionFacets(), showOrphans: true }}
          onChange={() => {}}
          orphanCount={9}
        />,
      );
    });
    expect(
      container.querySelector("[data-testid='session-facet-repo-count']")?.textContent,
    ).toBe("2");
    expect(
      container.querySelector("[data-testid='session-facet-show-orphans-count']")?.textContent,
    ).toBe("9");
  });
});

async function typeInto(testId: string, value: string): Promise<void> {
  const input = container.querySelector(
    `[data-testid='${testId}']`,
  ) as HTMLInputElement | null;
  const setter = Object.getOwnPropertyDescriptor(
    window.HTMLInputElement.prototype,
    "value",
  )?.set;
  await act(async () => {
    setter?.call(input, value);
    input?.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

describe("SessionFacets — list scroll and search", () => {
  it("keeps the rail stuck and gives the repo rows their own scroll", async () => {
    await mountRail([makeRepo(), makeRepo({ repo_key: "glyphs", repo_full_name: "abhirupghosh/neura-glyphs" })]);

    const rail = container.querySelector("[data-testid='session-facets']");
    expect(rail?.className).toContain("lg:sticky");
    expect(rail?.className).toContain("lg:self-start");
    expect(rail?.className).toContain("lg:overflow-y-auto");

    const list = container.querySelector("[data-testid='session-facet-repo-list']");
    expect(list?.className).toContain("max-h-64");
    expect(list?.className).toContain("overflow-y-auto");
    // "All repos" stays outside the scroller so clearing the filter does not
    // require scrolling back to the top of a long list.
    expect(list?.contains(container.querySelector("[data-testid='session-facet-repo-all']"))).toBe(
      false,
    );
  });

  it("filters repos by name and opens a matching unlinked row", async () => {
    await mountRail([
      makeRepo(),
      makeRepo({
        repo_key: "glyphs",
        repo_full_name: "abhirupghosh/neura-glyphs",
      }),
      makeRepo({
        repo_key: "mystery-folder",
        repo_full_name: null,
        repo_owner: null,
        matched: false,
      }),
    ]);

    await typeInto("session-facet-repo-search", "glyphs");
    expect(repoRow("glyphs")).not.toBeNull();
    expect(repoRow("neura")).toBeNull();
    expect(
      container.querySelector("[data-testid='session-facet-repo-all']"),
    ).not.toBeNull();

    await typeInto("session-facet-repo-search", "mystery");
    const details = container.querySelector(
      "[data-testid='session-facet-not-linked']",
    ) as HTMLDetailsElement | null;
    expect(details?.open).toBe(true);
    expect(repoRow("mystery-folder")).not.toBeNull();
    expect(repoRow("glyphs")).toBeNull();

    await typeInto("session-facet-repo-search", "no-such-repo");
    expect(container.querySelector("[data-testid='session-facet-repo-empty']")?.textContent).toBe(
      "No matching repos",
    );
  });

  it("scrolls and filters the teammate list without hiding Everyone", async () => {
    await mount(
      <SessionFacets
        repos={[makeRepo()]}
        value={defaultSessionFacets()}
        onChange={() => {}}
        scope="team"
        team={[
          { user_id: "u1", name: "Abhirup" },
          { user_id: "u2", name: "Jordan" },
        ]}
      />,
    );

    const list = container.querySelector("[data-testid='session-facet-person-list']");
    expect(list?.className).toContain("max-h-64");
    expect(list?.className).toContain("overflow-y-auto");
    expect(
      list?.contains(container.querySelector("[data-testid='session-facet-person-all']")),
    ).toBe(false);

    await typeInto("session-facet-person-search", "arj");
    const members = Array.from(
      container.querySelectorAll("[data-testid='session-facet-person-member']"),
    );
    expect(members.map((member) => member.textContent)).toEqual(["Jordan"]);
  });
});

describe("SessionFacets — signal labels", () => {
  it("names what the error signal actually counts", async () => {
    // The predicate is hook blocks + tool denials + a detected stuck loop —
    // the same population the row's own chip calls "N blocked" / "stuck
    // loop". "Has errors" promised failed tool results too, which it has
    // never carried.
    await mountRail([makeRepo()]);

    const toggle = container.querySelector(
      "[data-testid='session-facet-has-errors']",
    );
    const label = toggle?.closest("label");
    expect(label?.textContent).toContain("Blocked or stuck");
    expect(label?.textContent).not.toContain("Has errors");
    expect(label?.getAttribute("title")).toBe(
      "Hook blocks, tool denials, or a detected stuck loop.",
    );
  });
});

describe("countActiveFacets / isNarrowed — search mode", () => {
  const untouched = { ...defaultSessionFacets(), since: undefined };

  it("does not count the untouched all-time search window", () => {
    expect(countActiveFacets(untouched, new Date(), "search")).toBe(0);
    // The list reads the same value as "All" — one step from its 30-day default.
    expect(countActiveFacets(untouched, new Date(), "list")).toBe(1);
  });

  it("counts a picked search window", () => {
    const week = { ...defaultSessionFacets(), since: new Date().toISOString() };
    expect(countActiveFacets(week, new Date(), "search")).toBe(1);
    expect(isNarrowed(week, "search")).toBe(true);
  });

  it("skips the list-only toggles while searching", () => {
    const toggles = { ...untouched, hasErrors: true, showOrphans: true };
    expect(countActiveFacets(toggles, new Date(), "search")).toBe(0);
    expect(isNarrowed(toggles, "search")).toBe(false);
    expect(countActiveFacets(toggles, new Date(), "list")).toBe(3);
    expect(isNarrowed(toggles, "list")).toBe(true);
  });

  it("treats the orphans view as narrowing the list", () => {
    // It swaps the list for the few runs with no captured parent, so an
    // empty answer must offer "Clear filters", never the install prompt.
    const orphans = { ...defaultSessionFacets(), showOrphans: true };
    expect(isNarrowed(orphans, "list")).toBe(true);
    expect(countActiveFacets(orphans, new Date(), "list")).toBe(1);
  });
});

