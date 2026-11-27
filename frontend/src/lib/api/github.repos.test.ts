import { describe, expect, it } from "vitest";

import { reposFromList } from "./github";

describe("reposFromList", () => {
  it("treats a missing list as no repositories", () => {
    expect(reposFromList(undefined)).toEqual([]);
    expect(reposFromList(null)).toEqual([]);
    expect(reposFromList({})).toEqual([]);
    expect(reposFromList({ repos: null })).toEqual([]);
  });

  it("keeps a real list", () => {
    const repos = [
      {
        repo_full_name: "platform/neura",
        open_pr_count: 1,
        closed_pr_count: 0,
        merged_pr_count: 0,
        total_pr_count: 1,
        last_activity_at: null,
        linked_project_ids: [],
      },
    ];
    expect(reposFromList({ repos })).toBe(repos);
  });
});
