/**
 * What the reader is scanning for in one transcript.
 *
 * The conversation stays the full session on All. The other lenses keep
 * only that kind of row, so a long tool-heavy session can be read as the
 * prompts, the replies, the spawns, or the briefs that opened a subagent.
 */

import type {
  ConversationBlock,
  ConversationModel,
  ConversationPrompt,
  ConversationRow,
} from "./model";

export type ReadingLens = "all" | "human" | "agent" | "spawns" | "briefs";

export const READING_LENSES: { id: ReadingLens; label: string }[] = [
  { id: "all", label: "All" },
  { id: "human", label: "Human" },
  { id: "agent", label: "Agent" },
  { id: "spawns", label: "Spawns" },
  { id: "briefs", label: "Briefs" },
];

export interface LensCounts {
  human: number;
  agent: number;
  spawns: number;
  briefs: number;
}

/** A prompt a person typed. Unknown is Codex and Grok, which send no userType. */
export function isHumanPrompt(prompt: ConversationPrompt | null): boolean {
  if (!prompt || prompt.injected) return false;
  const speaker = prompt.speaker;
  return speaker === "human" || speaker === "unknown" || speaker === null;
}

function isSpawnBlock(block: ConversationBlock): boolean {
  return (
    block.kind === "subagent" || (block.kind === "tool" && block.toolClass === "subagent")
  );
}

export function readingLensCounts(model: ConversationModel): LensCounts {
  const counts: LensCounts = { human: 0, agent: 0, spawns: 0, briefs: 0 };
  for (const turn of model.turns) {
    if (isHumanPrompt(turn.prompt)) counts.human += 1;
    if (turn.prompt?.speaker === "parent_agent" && !turn.prompt.injected) counts.briefs += 1;
    for (const block of turn.blocks) {
      if (block.kind === "text") counts.agent += 1;
      if (isSpawnBlock(block)) counts.spawns += 1;
    }
  }
  return counts;
}

function noteSeq(map: Map<number, number>, seq: number, index: number) {
  if (!map.has(seq)) map.set(seq, index);
}

/** Rows the lens keeps, and a seq → row index over only those rows. */
export function applyReadingLens(
  rows: ConversationRow[],
  lens: ReadingLens,
): { rows: ConversationRow[]; rowIndexBySeq: Map<number, number> } {
  const kept = lens === "all" ? rows : rows.filter((row) => rowMatches(row, lens));
  const exploded = lens === "spawns" ? explodeSpawnWalls(kept) : kept;
  const rowIndexBySeq = new Map<number, number>();
  exploded.forEach((row, index) => {
    if (row.kind === "prompt" && row.turn.prompt) {
      noteSeq(rowIndexBySeq, row.turn.prompt.seq, index);
      return;
    }
    if (row.kind === "block") {
      noteSeq(rowIndexBySeq, row.block.seq, index);
      if (row.block.kind === "tool" && row.block.result) {
        noteSeq(rowIndexBySeq, row.block.result.seq, index);
      }
      return;
    }
    if (row.kind !== "wall") return;
    for (const entry of row.wall.entries) {
      for (const member of entry.members) {
        noteSeq(rowIndexBySeq, member.seq, index);
        if (member.kind === "tool" && member.result) {
          noteSeq(rowIndexBySeq, member.result.seq, index);
        }
      }
    }
  });
  return { rows: exploded, rowIndexBySeq };
}

function rowMatches(row: ConversationRow, lens: Exclude<ReadingLens, "all">): boolean {
  if (lens === "human") return row.kind === "prompt" && isHumanPrompt(row.turn.prompt);
  if (lens === "briefs") {
    return row.kind === "prompt" && row.turn.prompt?.speaker === "parent_agent" && !row.turn.prompt.injected;
  }
  if (lens === "agent") return row.kind === "block" && row.block.kind === "text";
  if (row.kind === "block") return isSpawnBlock(row.block);
  if (row.kind === "wall") return row.wall.entries.some((entry) => isSpawnBlock(entry.block));
  return false;
}

/** A spawn folded into a tool wall comes back out as its own row. */
function explodeSpawnWalls(rows: ConversationRow[]): ConversationRow[] {
  const out: ConversationRow[] = [];
  for (const row of rows) {
    if (row.kind !== "wall") {
      out.push(row);
      continue;
    }
    for (const entry of row.wall.entries) {
      if (!isSpawnBlock(entry.block)) continue;
      out.push({
        kind: "block",
        rowId: `row-${entry.block.id}`,
        turnIndex: row.turnIndex,
        turn: row.turn,
        block: entry.block,
        isFirstBlock: false,
        isLastBlock: false,
      });
    }
  }
  return out;
}

export function emptyLensCopy(lens: ReadingLens, counts: LensCounts): string {
  if (lens === "human" && counts.human === 0 && counts.briefs > 0) {
    return "No human messages. This session opens with an agent brief, not something a person typed.";
  }
  if (lens === "human") return "No human messages in this session.";
  if (lens === "agent") return "No agent messages in this session.";
  if (lens === "spawns") return "No subagent spawns in this session.";
  if (lens === "briefs") return "No agent briefs in this session.";
  return "";
}
