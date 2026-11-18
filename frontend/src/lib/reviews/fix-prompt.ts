/**
 * "Fix in agent" text: the prompt a user pastes into their coding agent.
 *
 * Uses the reviewer's own `fix_prompt` when the finding has one and falls
 * back to the title, location and body. Several findings become one numbered
 * prompt. Pure; the copy button only calls `navigator.clipboard`.
 */
import type { ReviewPanelFinding } from "@/lib/api/reviews";

import { isUnresolved, severityRank } from "./verdict";

type FixFinding = Pick<
  ReviewPanelFinding,
  "severity" | "title" | "path" | "start_line" | "end_line" | "status"
> &
  Partial<Pick<ReviewPanelFinding, "fix_prompt" | "body" | "explanation_md">>;

export function findingLocation(f: Pick<ReviewPanelFinding, "path" | "start_line" | "end_line">): string {
  return f.end_line && f.end_line !== f.start_line
    ? `${f.path}:${f.start_line}-${f.end_line}`
    : `${f.path}:${f.start_line}`;
}

function findingInstruction(f: FixFinding): string {
  const prompt = (f.fix_prompt ?? "").trim();
  if (prompt) return prompt;
  const detail = (f.body ?? f.explanation_md ?? "").trim();
  return detail ? `${f.title}\n\n${detail}` : f.title;
}

export function fixPromptForFinding(f: FixFinding, pr?: { repo: string; number: number }): string {
  const where = pr ? ` in ${pr.repo}#${pr.number}` : "";
  return [
    `Fix this code review finding${where}.`,
    "",
    `[${f.severity}] ${f.title} (${findingLocation(f)})`,
    "",
    findingInstruction(f),
  ].join("\n");
}

/** One prompt for every unresolved finding, most severe first. Empty when none. */
export function fixPromptForFindings(
  findings: FixFinding[],
  pr?: { repo: string; number: number }
): string {
  const open = findings
    .filter(isUnresolved)
    .sort((a, b) => severityRank(a.severity) - severityRank(b.severity));
  if (open.length === 0) return "";
  if (open.length === 1) return fixPromptForFinding(open[0], pr);
  const where = pr ? ` in ${pr.repo}#${pr.number}` : "";
  const items = open.map(
    (f, i) =>
      `${i + 1}. [${f.severity}] ${f.title} (${findingLocation(f)})\n\n${indent(findingInstruction(f))}`
  );
  return [`Fix these ${open.length} code review findings${where}.`, "", items.join("\n\n")].join("\n");
}

function indent(text: string): string {
  return text
    .split("\n")
    .map((line) => (line ? `   ${line}` : line))
    .join("\n");
}

/**
 * Copy text that may still be loading. With `ClipboardItem` the write starts
 * inside the click (Safari requires the user gesture) and resolves later;
 * otherwise the text is awaited first. False when nothing was copied.
 */
export async function copyText(text: string | Promise<string>): Promise<boolean> {
  try {
    if (typeof text !== "string" && typeof ClipboardItem !== "undefined" && navigator.clipboard?.write) {
      const blob = text.then((t) => {
        if (!t) throw new Error("nothing to copy");
        return new Blob([t], { type: "text/plain" });
      });
      await navigator.clipboard.write([new ClipboardItem({ "text/plain": blob })]);
      return true;
    }
    const value = await text;
    if (!value) return false;
    await navigator.clipboard.writeText(value);
    return true;
  } catch {
    return false;
  }
}
