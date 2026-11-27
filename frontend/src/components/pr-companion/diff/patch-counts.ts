/** Counts the lines the diff actually paints, so the badge matches the hunk. */
export function visibleChangeCounts(file: {
  additions: number;
  deletions: number;
  patch?: string | null;
}): { additions: number; deletions: number } {
  if (!file.patch) return { additions: file.additions, deletions: file.deletions };
  let additions = 0;
  let deletions = 0;
  for (const line of file.patch.split("\n")) {
    if (line.startsWith("+++") || line.startsWith("---") || line.startsWith("@@")) continue;
    if (line.startsWith("+")) additions += 1;
    else if (line.startsWith("-")) deletions += 1;
  }
  return { additions, deletions };
}
