"use client";

/**
 * Minimal markdown renderer for the Docs lens.
 *
 * Why not `react-markdown`? The schema-docs body uses a small, fixed
 * subset of CommonMark — headings (`##`, `###`), paragraphs, bullet
 * lists (with one level of nesting), pipe-tables, fenced/inline code,
 * `**bold**`, `*italic*`, `[link](url)`, and `---` rules. Pulling in
 * react-markdown + remark just for that adds ~80 KB. We render the
 * subset ourselves and keep the bundle lean.
 *
 * The renderer is intentionally conservative: anything it can't parse
 * falls through as a `<p>` so the worst case is "looks like prose with
 * stray asterisks" rather than a runtime crash.
 */

import * as React from "react";

import { cn } from "@/lib/utils";

interface MarkdownProps {
  /** Body markdown straight from `schema-docs.json`. */
  source: string;
  /** Optional class on the wrapper. */
  className?: string;
}

type Block =
  | { kind: "heading"; level: 2 | 3 | 4; text: string }
  | { kind: "paragraph"; text: string }
  | { kind: "list"; items: ListItem[]; ordered: boolean }
  | { kind: "code"; language: string | null; value: string }
  | { kind: "table"; headers: string[]; rows: string[][] }
  | { kind: "rule" }
  | { kind: "blockquote"; text: string };

interface ListItem {
  text: string;
  children: ListItem[];
}

/**
 * Split the raw markdown into a flat block list. We deliberately keep
 * the parser tiny — one pass, line-based, with a small state machine
 * for code fences, tables, and indented sub-bullets.
 */
function parseBlocks(source: string): Block[] {
  // Normalize line endings and strip a trailing blank tail so the
  // walker doesn't emit a stray empty paragraph at the end.
  const lines = source.replace(/\r\n?/g, "\n").split("\n");
  const blocks: Block[] = [];

  let i = 0;
  while (i < lines.length) {
    const line = lines[i];

    // Blank line — flush nothing, advance.
    if (/^\s*$/.test(line)) {
      i += 1;
      continue;
    }

    // Horizontal rule.
    if (/^-{3,}$/.test(line.trim())) {
      blocks.push({ kind: "rule" });
      i += 1;
      continue;
    }

    // Heading (## or ###).
    const heading = /^(#{2,4})\s+(.*)$/.exec(line);
    if (heading) {
      const level = heading[1].length as 2 | 3 | 4;
      blocks.push({ kind: "heading", level, text: heading[2].trim() });
      i += 1;
      continue;
    }

    // Fenced code block.
    if (/^```/.test(line)) {
      const lang = line.replace(/^```/, "").trim() || null;
      const buf: string[] = [];
      i += 1;
      while (i < lines.length && !/^```/.test(lines[i])) {
        buf.push(lines[i]);
        i += 1;
      }
      // Skip the closing fence.
      i += 1;
      blocks.push({ kind: "code", language: lang, value: buf.join("\n") });
      continue;
    }

    // Pipe table — look-ahead for the separator row.
    if (/^\|.*\|\s*$/.test(line) && i + 1 < lines.length) {
      const sep = lines[i + 1];
      if (/^\|?\s*:?-{2,}.*\|\s*$/.test(sep) || /^\|(\s*:?-+:?\s*\|)+\s*$/.test(sep)) {
        const headers = splitTableRow(line);
        const rows: string[][] = [];
        i += 2;
        while (i < lines.length && /^\|.*\|\s*$/.test(lines[i])) {
          rows.push(splitTableRow(lines[i]));
          i += 1;
        }
        blocks.push({ kind: "table", headers, rows });
        continue;
      }
    }

    // Blockquote.
    if (/^>\s?/.test(line)) {
      const buf: string[] = [];
      while (i < lines.length && /^>\s?/.test(lines[i])) {
        buf.push(lines[i].replace(/^>\s?/, ""));
        i += 1;
      }
      blocks.push({ kind: "blockquote", text: buf.join(" ") });
      continue;
    }

    // Bullet list — supports one level of indentation (two spaces or a tab).
    if (/^(\s*)([-*])\s+/.test(line)) {
      const { items, next } = parseList(lines, i, false);
      blocks.push({ kind: "list", items, ordered: false });
      i = next;
      continue;
    }
    if (/^(\s*)\d+\.\s+/.test(line)) {
      const { items, next } = parseList(lines, i, true);
      blocks.push({ kind: "list", items, ordered: true });
      i = next;
      continue;
    }

    // Otherwise — paragraph: gather contiguous non-empty, non-list lines.
    const buf: string[] = [];
    while (
      i < lines.length &&
      !/^\s*$/.test(lines[i]) &&
      !/^(#{2,4})\s+/.test(lines[i]) &&
      !/^-{3,}$/.test(lines[i].trim()) &&
      !/^```/.test(lines[i]) &&
      !/^(\s*)([-*])\s+/.test(lines[i]) &&
      !/^(\s*)\d+\.\s+/.test(lines[i]) &&
      !/^>\s?/.test(lines[i]) &&
      !/^\|.*\|\s*$/.test(lines[i])
    ) {
      buf.push(lines[i]);
      i += 1;
    }
    if (buf.length > 0) {
      blocks.push({ kind: "paragraph", text: buf.join(" ") });
    }
  }

  return blocks;
}

function splitTableRow(row: string): string[] {
  // Strip leading/trailing pipes, split, trim cells.
  return row
    .replace(/^\s*\|/, "")
    .replace(/\|\s*$/, "")
    .split("|")
    .map((c) => c.trim());
}

function parseList(
  lines: string[],
  start: number,
  ordered: boolean,
): { items: ListItem[]; next: number } {
  const top: ListItem[] = [];
  let i = start;
  const pattern = ordered ? /^(\s*)(\d+)\.\s+(.*)$/ : /^(\s*)([-*])\s+(.*)$/;

  while (i < lines.length) {
    const m = pattern.exec(lines[i]);
    if (!m) break;
    const indent = m[1].length;
    const text = m[3];

    if (indent === 0) {
      top.push({ text, children: [] });
      i += 1;
    } else if (top.length > 0) {
      // Nested under the previous top-level item.
      top[top.length - 1].children.push({ text, children: [] });
      i += 1;
    } else {
      // Indented but no parent — treat as flat.
      top.push({ text, children: [] });
      i += 1;
    }
  }

  return { items: top, next: i };
}

// ---------- Inline renderer ----------

interface InlineToken {
  kind: "text" | "code" | "bold" | "italic" | "link";
  value: string;
  href?: string;
}

/**
 * One-pass inline tokenizer. Order: code spans first (so we don't try to
 * style markup inside `props_schema` JSON), then links, then bold, then italic.
 */
function tokenizeInline(input: string): InlineToken[] {
  const tokens: InlineToken[] = [];

  const inlinePattern =
    /(`[^`]+`)|(\[[^\]]+\]\([^)]+\))|(\*\*[^*]+\*\*)|(\*[^*\s][^*]*?\*)/g;

  let lastIndex = 0;
  let match: RegExpExecArray | null;

  while ((match = inlinePattern.exec(input)) !== null) {
    if (match.index > lastIndex) {
      tokens.push({ kind: "text", value: input.slice(lastIndex, match.index) });
    }
    const raw = match[0];
    if (match[1]) {
      tokens.push({ kind: "code", value: raw.slice(1, -1) });
    } else if (match[2]) {
      const linkM = /\[([^\]]+)\]\(([^)]+)\)/.exec(raw);
      if (linkM) {
        tokens.push({ kind: "link", value: linkM[1], href: linkM[2] });
      } else {
        tokens.push({ kind: "text", value: raw });
      }
    } else if (match[3]) {
      tokens.push({ kind: "bold", value: raw.slice(2, -2) });
    } else if (match[4]) {
      tokens.push({ kind: "italic", value: raw.slice(1, -1) });
    }
    lastIndex = match.index + raw.length;
  }

  if (lastIndex < input.length) {
    tokens.push({ kind: "text", value: input.slice(lastIndex) });
  }

  return tokens;
}

function renderInline(input: string): React.ReactNode {
  const tokens = tokenizeInline(input);
  return tokens.map((t, idx) => {
    switch (t.kind) {
      case "code":
        return (
          <code
            key={idx}
            className="rounded bg-muted px-1.5 py-0.5 font-mono text-[0.85em]"
          >
            {t.value}
          </code>
        );
      case "bold":
        return (
          <strong key={idx} className="font-semibold text-foreground">
            {renderInlineRecursive(t.value)}
          </strong>
        );
      case "italic":
        return (
          <em key={idx} className="italic">
            {renderInlineRecursive(t.value)}
          </em>
        );
      case "link":
        return (
          <a
            key={idx}
            href={t.href}
            target="_blank"
            rel="noreferrer"
            className="text-primary underline-offset-2 hover:underline"
          >
            {t.value}
          </a>
        );
      default:
        return <React.Fragment key={idx}>{t.value}</React.Fragment>;
    }
  });
}

/**
 * Bold/italic content can hold inline code — re-tokenize once so e.g.
 * `**\`id\`** *(UUID, required)*` highlights the backticks.
 */
function renderInlineRecursive(input: string): React.ReactNode {
  const tokens = tokenizeInline(input);
  // Avoid infinite recursion: if no further inline markup was found,
  // emit plain text.
  if (tokens.length === 1 && tokens[0].kind === "text") {
    return input;
  }
  return tokens.map((t, idx) => {
    if (t.kind === "code") {
      return (
        <code
          key={idx}
          className="rounded bg-muted px-1.5 py-0.5 font-mono text-[0.85em]"
        >
          {t.value}
        </code>
      );
    }
    if (t.kind === "italic") {
      return (
        <em key={idx} className="italic">
          {t.value}
        </em>
      );
    }
    if (t.kind === "bold") {
      return (
        <strong key={idx} className="font-semibold">
          {t.value}
        </strong>
      );
    }
    if (t.kind === "link") {
      return (
        <a
          key={idx}
          href={t.href}
          target="_blank"
          rel="noreferrer"
          className="text-primary underline-offset-2 hover:underline"
        >
          {t.value}
        </a>
      );
    }
    return <React.Fragment key={idx}>{t.value}</React.Fragment>;
  });
}

// ---------- Block renderer ----------

function ListItems({ items, ordered }: { items: ListItem[]; ordered: boolean }) {
  const Tag = ordered ? "ol" : "ul";
  return (
    <Tag
      className={cn(
        "my-3 space-y-1.5 pl-6 text-[15px] leading-7",
        ordered ? "list-decimal" : "list-disc",
        "marker:text-muted-foreground/70",
      )}
    >
      {items.map((it, idx) => (
        <li key={idx} className="pl-1">
          <span>{renderInline(it.text)}</span>
          {it.children.length > 0 ? (
            <ul className="mt-1.5 list-[circle] space-y-1 pl-6 marker:text-muted-foreground/50">
              {it.children.map((c, ci) => (
                <li key={ci} className="pl-1">
                  {renderInline(c.text)}
                </li>
              ))}
            </ul>
          ) : null}
        </li>
      ))}
    </Tag>
  );
}

export function Markdown({ source, className }: MarkdownProps) {
  const blocks = React.useMemo(() => parseBlocks(source), [source]);

  return (
    <div className={cn("text-[15px] leading-7 text-foreground/90", className)}>
      {blocks.map((b, idx) => {
        switch (b.kind) {
          case "heading": {
            if (b.level === 2) {
              return (
                <h3
                  key={idx}
                  className="mt-8 mb-3 text-lg font-semibold tracking-tight"
                >
                  {renderInline(b.text)}
                </h3>
              );
            }
            if (b.level === 3) {
              return (
                <h4
                  key={idx}
                  className="mt-6 mb-2 text-[15px] font-semibold tracking-tight text-foreground"
                >
                  {renderInline(b.text)}
                </h4>
              );
            }
            return (
              <h5
                key={idx}
                className="mt-5 mb-1.5 text-sm font-semibold text-foreground"
              >
                {renderInline(b.text)}
              </h5>
            );
          }
          case "paragraph":
            return (
              <p key={idx} className="my-3">
                {renderInline(b.text)}
              </p>
            );
          case "list":
            return <ListItems key={idx} items={b.items} ordered={b.ordered} />;
          case "code":
            return (
              <pre
                key={idx}
                className="my-4 overflow-x-auto rounded-lg border bg-muted/50 px-4 py-3 text-[13px] leading-6"
              >
                <code className="font-mono">{b.value}</code>
              </pre>
            );
          case "rule":
            return (
              <hr key={idx} className="my-8 border-t border-border/60" />
            );
          case "blockquote":
            return (
              <blockquote
                key={idx}
                className="my-4 border-l-2 border-primary/40 bg-muted/30 px-4 py-2 text-muted-foreground italic"
              >
                {renderInline(b.text)}
              </blockquote>
            );
          case "table":
            return (
              <div
                key={idx}
                className="my-4 overflow-x-auto rounded-lg border bg-card"
              >
                <table className="w-full border-collapse text-sm">
                  <thead>
                    <tr className="border-b bg-muted/40 text-left">
                      {b.headers.map((h, hi) => (
                        <th
                          key={hi}
                          className="px-3 py-2 font-semibold text-foreground"
                        >
                          {renderInline(h)}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {b.rows.map((row, ri) => (
                      <tr
                        key={ri}
                        className="border-b last:border-b-0 align-top"
                      >
                        {row.map((cell, ci) => (
                          <td
                            key={ci}
                            className="px-3 py-2 text-foreground/80"
                          >
                            {renderInline(cell)}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            );
          default:
            return null;
        }
      })}
    </div>
  );
}
