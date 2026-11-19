/**
 * Token grammar for the Reviews inbox filter bar.
 *
 * Same shape as GitHub and Linear filters: `author:dev`, `repo:owner/name`,
 * `state:closed`, `severity:P1` (or `severity:P0,P1`), `confidence>3`
 * (also `>=`, `<`, `<=`, `:`). Anything else is free text, matched
 * client-side against the PR title, repo and number. Pure, so parsing and
 * suggestions are unit-tested without a DOM.
 */
import type { ReviewInboxParams, ReviewSeverity } from "@/lib/api/reviews";

import { SEVERITIES } from "./verdict";

export type FilterField = "author" | "repo" | "state" | "severity" | "confidence";
export type FilterOp = ":" | ">" | ">=" | "<" | "<=";
export type InboxState = "open" | "closed" | "all";

export interface FilterToken {
  field: FilterField;
  op: FilterOp;
  value: string;
}

export interface ParsedFilter {
  tokens: FilterToken[];
  /** Free text left over after the tokens, single-spaced. */
  text: string;
}

export const FILTER_FIELDS: readonly FilterField[] = [
  "author",
  "repo",
  "state",
  "severity",
  "confidence",
];

const SEVERITY_VALUES = SEVERITIES;
const STATE_VALUES: readonly InboxState[] = ["open", "closed", "all"];
const REPO_RE = /^[A-Za-z0-9_.-]{1,100}\/[A-Za-z0-9_.-]{1,100}$/;
const TOKEN_RE = /^(author|repo|state|severity|confidence)(>=|<=|:|>|<)(.*)$/i;

/** Split on whitespace, keeping `"quoted values"` (and `field:"quoted"`) whole. */
export function splitQuery(input: string): string[] {
  const out: string[] = [];
  let cur = "";
  let quoted = false;
  for (const ch of input) {
    if (ch === '"') {
      quoted = !quoted;
      continue;
    }
    if (!quoted && /\s/.test(ch)) {
      if (cur) out.push(cur);
      cur = "";
      continue;
    }
    cur += ch;
  }
  if (cur) out.push(cur);
  return out;
}

/** One token from `field op value`, or null when it is not a valid filter. */
export function parseToken(word: string): FilterToken | null {
  const m = TOKEN_RE.exec(word);
  if (!m) return null;
  const field = m[1].toLowerCase() as FilterField;
  const op = m[2] as FilterOp;
  const value = m[3].trim();
  if (!value) return null;
  if (field === "confidence") {
    const n = Number(value);
    if (!Number.isInteger(n) || n < 0 || n > 5) return null;
    return { field, op, value: String(n) };
  }
  if (op !== ":") return null;
  if (field === "severity") {
    const levels = value
      .split(",")
      .map((v) => v.trim().toUpperCase())
      .filter(Boolean);
    if (levels.length === 0 || levels.some((v) => !SEVERITY_VALUES.includes(v as ReviewSeverity))) {
      return null;
    }
    return { field, op, value: Array.from(new Set(levels)).join(",") };
  }
  if (field === "state") {
    const v = value.toLowerCase();
    return STATE_VALUES.includes(v as InboxState) ? { field, op, value: v } : null;
  }
  if (field === "repo") return REPO_RE.test(value) ? { field, op, value: value.toLowerCase() } : null;
  return { field, op, value: value.slice(0, 100) };
}

export function parseFilterQuery(input: string): ParsedFilter {
  const tokens: FilterToken[] = [];
  const text: string[] = [];
  for (const word of splitQuery(input)) {
    const token = parseToken(word);
    if (token) tokens.push(token);
    else text.push(word);
  }
  return { tokens, text: text.join(" ") };
}

export function formatToken(token: FilterToken): string {
  const value = /\s/.test(token.value) ? `"${token.value}"` : token.value;
  return `${token.field}${token.op}${value}`;
}

/** Human chip label: "author is dev", "confidence > 3". */
export function tokenLabel(token: FilterToken): { field: string; op: string; value: string } {
  const op =
    token.op === ":" ? (token.field === "severity" && token.value.includes(",") ? "in" : "is") : token.op;
  return { field: token.field, op, value: token.value.replace(/,/g, ", ") };
}

/**
 * Replace tokens of the same field (last one wins), except confidence where a
 * `>` and a `<` bound can both stand.
 */
export function addToken(tokens: FilterToken[], token: FilterToken): FilterToken[] {
  const lower = token.op === ">" || token.op === ">=";
  const upper = token.op === "<" || token.op === "<=";
  const kept = tokens.filter((t) => {
    if (t.field !== token.field) return true;
    if (token.field !== "confidence") return false;
    const tLower = t.op === ">" || t.op === ">=";
    const tUpper = t.op === "<" || t.op === "<=";
    if (token.op === ":" || t.op === ":") return false;
    return (lower && tUpper) || (upper && tLower);
  });
  return [...kept, token];
}


/** Server-side inbox params for the tokens. `state` comes from the Open/Closed toggle. */
export function tokensToParams(tokens: FilterToken[], state: InboxState): ReviewInboxParams {
  const params: ReviewInboxParams = { state };
  for (const t of tokens) {
    switch (t.field) {
      case "author":
        params.author = t.value;
        break;
      case "repo":
        params.repo = t.value;
        break;
      case "severity":
        params.severities = t.value.split(",") as ReviewSeverity[];
        break;
      case "confidence": {
        // Scores are 1-5. A bound outside that range is kept so
        // `paramsMatchNothing` can short-circuit the request.
        const n = Number(t.value);
        if (t.op === ">") params.minScore = n + 1;
        else if (t.op === ">=") params.minScore = n > 0 ? n : undefined;
        else if (t.op === "<") params.maxScore = n - 1;
        else if (t.op === "<=") params.maxScore = n;
        else {
          params.minScore = n > 0 ? n : undefined;
          params.maxScore = n;
        }
        break;
      }
      case "state":
        break;
    }
  }
  return params;
}

/** True when the params can match nothing (e.g. `confidence>5`); skip the request. */
export function paramsMatchNothing(params: ReviewInboxParams): boolean {
  if (params.minScore != null && params.minScore > 5) return true;
  if (params.maxScore != null && params.maxScore < 1) return true;
  return params.minScore != null && params.maxScore != null && params.minScore > params.maxScore;
}

/** Free-text match on title, repo, `#number` and author. */
/** The server's search limits (``MAX_INBOX_WORDS``, ``MAX_INBOX_QUERY_CHARS``). */
export const MAX_SEARCH_WORDS = 8;
export const MAX_SEARCH_CHARS = 300;

/**
 * Free text as the server searches it: lowercased, distinct words, at most
 * `MAX_SEARCH_WORDS`, within `MAX_SEARCH_CHARS`. The inbox filters its rows
 * with the same text so the two never disagree.
 */
export function searchText(text: string): string {
  const words = [...new Set(text.toLowerCase().split(/\s+/).filter(Boolean))];
  return words.slice(0, MAX_SEARCH_WORDS).join(" ").slice(0, MAX_SEARCH_CHARS).trim();
}

export function matchesText(
  item: { title: string | null; repo: string; pr_number: number; author: string | null },
  text: string
): boolean {
  const needle = text.trim().toLowerCase();
  if (!needle) return true;
  const hay = `${item.title ?? ""} ${item.repo} #${item.pr_number} ${item.author ?? ""}`.toLowerCase();
  return needle.split(/\s+/).every((w) => hay.includes(w));
}

export interface FilterSuggestion {
  /** Text that replaces the word being typed. */
  insert: string;
  /** Left column, e.g. "author:". */
  label: string;
  /** Muted example or hint. */
  hint: string;
  /** True when choosing it completes a token (add a chip); false for a template. */
  complete: boolean;
}

const TEMPLATES: FilterSuggestion[] = [
  { insert: "author:", label: "author:", hint: "author:octocat", complete: false },
  { insert: "repo:", label: "repo:", hint: "repo:abhirupghosh/platform", complete: false },
  { insert: "state:", label: "state:", hint: "state:closed", complete: false },
  { insert: "severity:", label: "severity:", hint: "severity:P1", complete: false },
  { insert: "confidence>", label: "confidence >", hint: "confidence>3", complete: false },
];

/**
 * Typeahead rows for the word being typed (the last whitespace-separated
 * word of the input). `known` feeds author and repo values.
 */
export function filterSuggestions(
  word: string,
  known: { authors: string[]; repos: string[] },
  max = 8
): FilterSuggestion[] {
  const w = word.trim();
  const m = /^(author|repo|state|severity|confidence)(>=|<=|:|>|<)?(.*)$/i.exec(w);
  if (!m || !m[2]) {
    const lw = w.toLowerCase();
    return TEMPLATES.filter((t) => t.insert.startsWith(lw) || lw === "").slice(0, max);
  }
  const field = m[1].toLowerCase() as FilterField;
  const op = m[2];
  const partial = m[3].toLowerCase();
  const values = (list: readonly string[]) =>
    list
      .filter((v) => v.toLowerCase().includes(partial))
      .slice(0, max)
      .map((v) => ({ insert: `${field}${op}${v}`, label: `${field}${op}${v}`, hint: "", complete: true }));
  switch (field) {
    case "author":
      return values(Array.from(new Set(known.authors)).sort());
    case "repo":
      return values(Array.from(new Set(known.repos)).sort());
    case "state":
      return values(STATE_VALUES);
    case "severity":
      return values(SEVERITY_VALUES);
    case "confidence":
      return ["1", "2", "3", "4", "5"]
        .filter((v) => v.startsWith(partial))
        .map((v) => ({
          insert: `confidence${op}${v}`,
          label: `confidence ${op} ${v}`,
          hint: "",
          complete: true,
        }));
  }
}
