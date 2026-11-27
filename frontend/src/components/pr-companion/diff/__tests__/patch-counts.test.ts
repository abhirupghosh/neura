import { describe, expect, it } from "vitest";

import { visibleChangeCounts } from "../patch-counts";

describe("visibleChangeCounts", () => {
  it("counts the painted lines instead of a stale additions field", () => {
    const counts = visibleChangeCounts({
      additions: 3,
      deletions: 1,
      patch:
        "@@ -1,3 +1,5 @@\n export function resolve(id) {\n-  return null;\n+  if (!id) return null;\n+  return lookup(id);\n }\n",
    });
    expect(counts).toEqual({ additions: 2, deletions: 1 });
  });

  it("keeps the file counts when there is no patch", () => {
    expect(visibleChangeCounts({ additions: 4, deletions: 2, patch: null })).toEqual({
      additions: 4,
      deletions: 2,
    });
  });
});
