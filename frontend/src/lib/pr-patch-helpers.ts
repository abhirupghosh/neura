/**
 * Helpers used by the PR diff renderer to decide which review threads
 * have an anchor line that still exists in the current patch and to
 * clean up bot-emitted markdown bodies before they hit Streamdown.
 *
 * Lives outside `components/pr-companion/` so it can be unit-tested
 * with Vitest without dragging in the React tree.
 */

/**
 * Compute the set of "new-file" (right-side) line numbers represented
 * in a unified-diff patch. Used to detect whether a thread that GitHub
 * anchored to `original_line: N` still maps to a line Pierre will
 * render — if the line dropped out of the hunks, Pierre silently
 * drops the annotation and the thread vanishes from the diff.
 *
 * Only RIGHT-side lines (context + additions) are tracked; LEFT-only
 * deletions are out of scope because outdated annotations from GitHub
 * almost always reference the additions side of an older patch.
 *
 * The function tolerates missing/empty patches and unfamiliar header
 * shapes (returns empty Set), and only parses `@@ -A,B +C,D @@`
 * boundaries — the rest of the lines are walked to extend each
 * hunk's range until the next header. Performance is O(N) where N
 * is the patch length.
 */
export function extractPatchRightLineNumbers(patch: string | null | undefined): Set<number> {
  const lines = new Set<number>();
  if (!patch) return lines;
  const HUNK = /^@@\s+-\d+(?:,\d+)?\s+\+(\d+)(?:,(\d+))?\s+@@/;
  let cursor: number | null = null;
  for (const raw of patch.split("\n")) {
    const match = HUNK.exec(raw);
    if (match) {
      cursor = Number.parseInt(match[1], 10);
      if (!Number.isFinite(cursor)) cursor = null;
      continue;
    }
    if (cursor == null) continue;
    if (raw.startsWith("+") && !raw.startsWith("+++")) {
      lines.add(cursor);
      cursor += 1;
    } else if (raw.startsWith("-") && !raw.startsWith("---")) {
      // deletion: does not advance the right-side cursor.
    } else if (raw.startsWith("\\")) {
      // "\ No newline at end of file" — skip without advancing.
    } else {
      // context line (starts with space) or anything else we should
      // count toward the right-side range.
      lines.add(cursor);
      cursor += 1;
    }
  }
  return lines;
}

/**
 * Old-file (left-side) line numbers in a unified-diff patch: context lines
 * and deletions. The left-side counterpart of
 * {@link extractPatchRightLineNumbers}, used to place review findings that
 * anchor on removed lines.
 */
export function extractPatchLeftLineNumbers(patch: string | null | undefined): Set<number> {
  const lines = new Set<number>();
  if (!patch) return lines;
  const HUNK = /^@@\s+-(\d+)(?:,\d+)?\s+\+\d+(?:,\d+)?\s+@@/;
  let cursor: number | null = null;
  for (const raw of patch.split("\n")) {
    const match = HUNK.exec(raw);
    if (match) {
      cursor = Number.parseInt(match[1], 10);
      if (!Number.isFinite(cursor)) cursor = null;
      continue;
    }
    if (cursor == null) continue;
    if (raw.startsWith("+")) {
      // addition: does not advance the left-side cursor.
    } else if (raw.startsWith("\\")) {
      // "\ No newline at end of file"
    } else {
      // deletion or context line
      lines.add(cursor);
      cursor += 1;
    }
  }
  return lines;
}

/**
 * Decide whether a thread's anchor line is still present in the
 * supplied right-side line set. A thread is "in-patch" when either:
 *  - `line` is non-null and present (GitHub's live anchor), OR
 *  - `line` is null but `originalLine` is still inside the new patch.
 *
 * Threads with no anchor at all (`line == null && originalLine == null`)
 * are routed to the outdated fallback so they at least surface
 * somewhere instead of being silently dropped.
 */
export function isThreadAnchoredInPatch(
  thread: { line: number | null; originalLine: number | null },
  rightLines: Set<number>,
): boolean {
  const live = thread.line;
  if (live != null && rightLines.has(live)) return true;
  const original = thread.originalLine;
  if (live == null && original != null && rightLines.has(original)) return true;
  return false;
}

/**
 * Strip fenced code blocks whose body is empty / whitespace-only from a
 * markdown comment body. Bots like Devin Review emit ``` ```suggestion\n\n``` ```
 * markers as placeholders even when there is no suggested replacement,
 * which Streamdown renders as a tall grey ghost box. We drop those
 * fences before handing the markdown off to the renderer.
 *
 * Non-empty fences and inline code are preserved verbatim — the regex
 * only matches fenced blocks with no non-whitespace content between
 * the opening fence (with optional language tag) and the closing
 * fence. Both ``` and ~~~ fences are supported.
 */
export function stripEmptyFencedCodeBlocks(body: string): string {
  if (!body) return body;
  // (?:^|\n) — start of body or newline-anchored
  // ``` or ~~~ — opening fence, capture so the closing fence matches
  // [^\n]* — optional language tag (e.g. "suggestion")
  // [\s]*? — only whitespace inside, lazily
  // \1   — closing fence matches opening fence char
  // (?=\n|$) — followed by newline or EOF
  const pattern = /(?:^|\n)(```|~~~)[^\n]*\n[\s]*?\1(?=\n|$)/g;
  return body.replace(pattern, "");
}
