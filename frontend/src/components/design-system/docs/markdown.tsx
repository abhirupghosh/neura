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
  | { id: string; kind: "heading"; level: 2 | 3 | 4; text: string }
  | { id: string; kind: "paragraph"; text: string }
  | { id: string; kind: "list"; items: ListItem[]; ordered: boolean }
  | { id: string; kind: "code"; language: string | null; value: string }
  | { id: string; kind: "table"; headers: string[]; rows: string[][] }
  | { id: string; kind: "rule" }
  | { id: string; kind: "blockquote"; text: string };

interface ListItem {
  id: string;
  text: string;
  children: ListItem[];
}

function stableKey(prefix: string, value: string, position: number): string {
  return `${prefix}-${position}-${value.slice(0, 48)}`;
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
      blocks.push({ id: stableKey("rule", line, i), kind: "rule" });
      i += 1;
      continue;
    }

    // Heading (## or ###).
    const heading = /^(#{2,4})\s+(.*)$/.exec(line);
    if (heading) {
      const level = heading[1].length as 2 | 3 | 4;
      blocks.push({
        id: stableKey("heading", heading[2].trim(), i),
        kind: "heading",
        level,
        text: heading[2].trim(),
      });
      i += 1;
      continue;
    }

    // Fenced code block.
    if (/^```/.test(line)) {
      const startLine = i;
      const lang = line.replace(/^```/, "").trim() || null;
      const buf: string[] = [];
      i += 1;
      while (i < lines.length && !/^```/.test(lines[i])) {
        buf.push(lines[i]);
        i += 1;
      }
      // Skip the closing fence.
      i += 1;
      blocks.push({
        id: stableKey("code", `${lang ?? ""}:${buf[0] ?? ""}`, startLine),
        kind: "code",
        language: lang,
        value: buf.join("\n"),
      });
      continue;
    }

    // Pipe table — look-ahead for the separator row.
    if (/^\|.*\|\s*$/.test(line) && i + 1 < lines.length) {
      const sep = lines[i + 1];
      if (/^\|?\s*:?-{2,}.*\|\s*$/.test(sep) || /^\|(\s*:?-+:?\s*\|)+\s*$/.test(sep)) {
        const startLine = i;
        const headers = splitTableRow(line);
        const rows: string[][] = [];
        i += 2;
        while (i < lines.length && /^\|.*\|\s*$/.test(lines[i])) {
          rows.push(splitTableRow(lines[i]));
          i += 1;
        }
        blocks.push({
          id: stableKey("table", headers.join("|"), startLine),
          kind: "table",
          headers,
          rows,
        });
        continue;
      }
    }

    // Blockquote.
    if (/^>\s?/.test(line)) {
      const startLine = i;
      const buf: string[] = [];
      while (i < lines.length && /^>\s?/.test(lines[i])) {
        buf.push(lines[i].replace(/^>\s?/, ""));
        i += 1;
      }
      blocks.push({
        id: stableKey("blockquote", buf.join(" "), startLine),
        kind: "blockquote",
        text: buf.join(" "),
      });
      continue;
    }

    // Bullet list — supports one level of indentation (two spaces or a tab).
    if (/^(\s*)([-*])\s+/.test(line)) {
      const startLine = i;
      const { items, next } = parseList(lines, i, false);
      blocks.push({
        id: stableKey("list", items[0]?.text ?? "", startLine),
        kind: "list",
        items,
        ordered: false,
      });
      i = next;
      continue;
    }
    if (/^(\s*)\d+\.\s+/.test(line)) {
      const startLine = i;
      const { items, next } = parseList(lines, i, true);
      blocks.push({
        id: stableKey("ordered-list", items[0]?.text ?? "", startLine),
        kind: "list",
        items,
        ordered: true,
      });
      i = next;
      continue;
    }

    // Otherwise — paragraph: gather contiguous non-empty, non-list lines.
    const startLine = i;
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
      blocks.push({
        id: stableKey("paragraph", buf.join(" "), startLine),
        kind: "paragraph",
        text: buf.join(" "),
      });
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
      top.push({ id: stableKey("li", text, i), text, children: [] });
      i += 1;
    } else if (top.length > 0) {
      // Nested under the previous top-level item.
      top[top.length - 1].children.push({ id: stableKey("li", text, i), text, children: [] });
      i += 1;
    } else {
      // Indented but no parent — treat as flat.
      top.push({ id: stableKey("li", text, i), text, children: [] });
      i += 1;
    }
  }

  return { items: top, next: i };
}

// ---------- Inline renderer ----------

interface InlineToken {
  id: string;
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
      const value = input.slice(lastIndex, match.index);
      tokens.push({ id: stableKey("inline-text", value, lastIndex), kind: "text", value });
    }
    const raw = match[0];
    if (match[1]) {
      const value = raw.slice(1, -1);
      tokens.push({ id: stableKey("inline-code", value, match.index), kind: "code", value });
    } else if (match[2]) {
      const linkM = /\[([^\]]+)\]\(([^)]+)\)/.exec(raw);
      if (linkM) {
        tokens.push({
          id: stableKey("inline-link", `${linkM[1]}:${linkM[2]}`, match.index),
          kind: "link",
          value: linkM[1],
          href: linkM[2],
        });
      } else {
        tokens.push({ id: stableKey("inline-text", raw, match.index), kind: "text", value: raw });
      }
    } else if (match[3]) {
      const value = raw.slice(2, -2);
      tokens.push({ id: stableKey("inline-bold", value, match.index), kind: "bold", value });
    } else if (match[4]) {
      const value = raw.slice(1, -1);
      tokens.push({ id: stableKey("inline-italic", value, match.index), kind: "italic", value });
    }
    lastIndex = match.index + raw.length;
  }

  if (lastIndex < input.length) {
    const value = input.slice(lastIndex);
    tokens.push({ id: stableKey("inline-text", value, lastIndex), kind: "text", value });
  }

  return tokens;
}

function Inline({ source, recursive = false }: { source: string; recursive?: boolean }) {
  if (recursive) {
    const recursiveTokens = tokenizeInline(source);
    if (recursiveTokens.length === 1 && recursiveTokens[0].kind === "text") {
      return <>{source}</>;
    }
    return <>{recursiveTokens.map((token) => <InlineTokenView key={token.id} token={token} />)}</>;
  }

  const tokens = tokenizeInline(source);
  return <>{tokens.map((token) => <InlineTokenView key={token.id} token={token} nested />)}</>;
}

function InlineTokenView({ token, nested = false }: { token: InlineToken; nested?: boolean }) {
  switch (token.kind) {
      case "code":
        return (
          <code
            className="rounded bg-muted px-1.5 py-0.5 font-mono text-[0.85em]"
          >
            {token.value}
          </code>
        );
      case "bold":
        return (
          <strong className={cn("font-semibold", !nested && "text-foreground")}>
            <Inline source={token.value} recursive />
          </strong>
        );
      case "italic":
        return (
          <em className="italic">
            <Inline source={token.value} recursive />
          </em>
        );
      case "link":
        return (
          <a
            href={token.href}
            target="_blank"
            rel="noreferrer"
            className="text-primary underline-offset-2 hover:underline"
          >
            {token.value}
          </a>
        );
      default:
        return <>{token.value}</>;
    }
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
      {items.map((it) => (
        <li key={it.id} className="pl-1">
          <span><Inline source={it.text} /></span>
          {it.children.length > 0 ? (
            <ul className="mt-1.5 list-[circle] space-y-1 pl-6 marker:text-muted-foreground/50">
              {it.children.map((c) => (
                <li key={c.id} className="pl-1">
                  <Inline source={c.text} />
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
      {blocks.map((b) => {
        switch (b.kind) {
          case "heading": {
            if (b.level === 2) {
              return (
                <h3
                  key={b.id}
                  className="mt-8 mb-3 text-lg font-semibold tracking-tight"
                >
                  <Inline source={b.text} />
                </h3>
              );
            }
            if (b.level === 3) {
              return (
                <h4
                  key={b.id}
                  className="mt-6 mb-2 text-[15px] font-semibold tracking-tight text-foreground"
                >
                  <Inline source={b.text} />
                </h4>
              );
            }
            return (
              <h5
                key={b.id}
                className="mt-5 mb-1.5 text-sm font-semibold text-foreground"
              >
                <Inline source={b.text} />
              </h5>
            );
          }
          case "paragraph":
            return (
              <p key={b.id} className="my-3">
                <Inline source={b.text} />
              </p>
            );
          case "list":
            return <ListItems key={b.id} items={b.items} ordered={b.ordered} />;
          case "code":
            return (
              <pre
                key={b.id}
                className="my-4 overflow-x-auto rounded-lg border bg-muted/50 px-4 py-3 text-[13px] leading-6"
              >
                <code className="font-mono">{b.value}</code>
              </pre>
            );
          case "rule":
            return (
              <hr key={b.id} className="my-8 border-t border-border/60" />
            );
          case "blockquote":
            return (
              <blockquote
                key={b.id}
                className="my-4 border-l-2 border-primary/40 bg-muted/30 px-4 py-2 text-muted-foreground italic"
              >
                <Inline source={b.text} />
              </blockquote>
            );
          case "table":
            return (
              <div
                key={b.id}
                className="my-4 overflow-x-auto rounded-lg border bg-card"
              >
                <table className="w-full border-collapse text-sm">
                  <thead>
                    <tr className="border-b bg-muted/40 text-left">
                      {b.headers.map((h, hi) => (
                        <th
                          key={stableKey("th", h, hi)}
                          className="px-3 py-2 font-semibold text-foreground"
                        >
                          <Inline source={h} />
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {b.rows.map((row, ri) => (
                      <tr
                        key={stableKey("tr", row.join("|"), ri)}
                        className="border-b last:border-b-0 align-top"
                      >
                        {row.map((cell, ci) => (
                          <td
                            key={stableKey("td", cell, ci)}
                            className="px-3 py-2 text-foreground/80"
                          >
                            <Inline source={cell} />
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
