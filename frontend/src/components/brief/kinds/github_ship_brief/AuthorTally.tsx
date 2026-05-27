"use client";

import type { AuthorTallyBlock } from "@/types/automations";

import { registerBlock } from "../../registry";

/**
 * Author leaderboard for the ship window. We render a compact table —
 * the rows are small enough that they don't need card chrome and
 * tabular alignment helps the eye scan across additions/deletions.
 *
 * Rows are presented in the order the backend returned them; the agent
 * is responsible for sorting (typically by PR count descending).
 */
export function AuthorTally({ block }: { block: AuthorTallyBlock }) {
  if (block.rows.length === 0) {
    return null;
  }

  return (
    <section
      data-testid="author-tally"
      className="rounded-lg border bg-card p-4 shadow-sm"
    >
      <h3 className="text-sm font-semibold text-foreground">Contributors</h3>
      <table className="mt-3 w-full text-sm">
        <thead>
          <tr className="text-left text-[11px] uppercase tracking-wide text-muted-foreground">
            <th className="pb-2 font-medium">Author</th>
            <th className="pb-2 text-right font-medium">PRs</th>
            <th className="pb-2 text-right font-medium">Lines</th>
          </tr>
        </thead>
        <tbody>
          {block.rows.map((row) => (
            <tr
              key={row.author}
              data-testid="author-tally-row"
              className="border-t border-border/60"
            >
              <td className="py-1.5 font-medium text-foreground">@{row.author}</td>
              <td className="py-1.5 text-right tabular-nums text-foreground">
                {row.pr_count}
              </td>
              <td className="py-1.5 text-right text-xs tabular-nums">
                <span className="text-emerald-600 dark:text-emerald-400">
                  +{row.additions.toLocaleString()}
                </span>
                {" / "}
                <span className="text-rose-600 dark:text-rose-400">
                  -{row.deletions.toLocaleString()}
                </span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

registerBlock<AuthorTallyBlock>(
  "github_ship_brief",
  1,
  "github_ship_brief.author_tally",
  AuthorTally
);
