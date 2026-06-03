"use client";

import { Fragment, useMemo } from "react";

/**
 * Tiny markdown renderer for the proposal + seed-handoff docs.
 *
 * We deliberately avoid pulling in `react-markdown` here - the docs we render
 * are authored by the design-system team and use a controlled subset of
 * markdown. Supporting that subset directly keeps the bundle lean and the
 * rendering deterministic for Playwright assertions.
 *
 * Handles:
 *   - ATX headings `#`, `##`, `###`, `####`
 *   - Paragraphs (consecutive non-empty lines)
 *   - Fenced code blocks (```lang ... ```), language label rendered as caption
 *   - Inline code (`foo`)
 *   - Bold (**foo**), italics (*foo*)
 *   - Bulleted lists (`- ` or `* `)
 *   - Numbered lists (`1. `, `2. `, ...)
 *   - Block quotes (`> `)
 *   - Horizontal rules (`---`)
 *   - Inline links (`[text](url)`)
 *
 * It does NOT try to be a full CommonMark renderer. Anything more exotic
 * falls through as paragraph text.
 */

interface MarkdownProps {
  source: string;
  className?: string;
}

type Token =
  | { kind: "heading"; level: 1 | 2 | 3 | 4; text: string }
  | { kind: "paragraph"; text: string }
  | { kind: "ul"; items: string[] }
  | { kind: "ol"; items: string[] }
  | { kind: "code"; lang: string; body: string }
  | { kind: "quote"; text: string }
  | { kind: "hr" };

function tokenize(source: string): Token[] {
  const lines = source.replace(/\r\n?/g, "\n").split("\n");
  const out: Token[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    // Blank
    if (line.trim() === "") {
      i += 1;
      continue;
    }

    // Fenced code
    const fence = /^```(\w*)\s*$/.exec(line);
    if (fence) {
      const lang = fence[1] ?? "";
      const body: string[] = [];
      i += 1;
      while (i < lines.length && !/^```\s*$/.test(lines[i])) {
        body.push(lines[i]);
        i += 1;
      }
      // skip closing fence
      if (i < lines.length) i += 1;
      out.push({ kind: "code", lang, body: body.join("\n") });
      continue;
    }

    // Heading
    const heading = /^(#{1,4})\s+(.+?)\s*#*\s*$/.exec(line);
    if (heading) {
      const level = heading[1].length as 1 | 2 | 3 | 4;
      out.push({ kind: "heading", level, text: heading[2] });
      i += 1;
      continue;
    }

    // Horizontal rule
    if (/^\s*---\s*$/.test(line)) {
      out.push({ kind: "hr" });
      i += 1;
      continue;
    }

    // Quote - collapse contiguous '> ' lines
    if (line.startsWith("> ")) {
      const buf: string[] = [];
      while (i < lines.length && lines[i].startsWith("> ")) {
        buf.push(lines[i].slice(2));
        i += 1;
      }
      out.push({ kind: "quote", text: buf.join(" ") });
      continue;
    }

    // Unordered list
    if (/^[-*]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^[-*]\s+/.test(lines[i])) {
        const item = lines[i].replace(/^[-*]\s+/, "");
        // Accumulate continuation lines (indented or non-list, non-blank)
        let j = i + 1;
        const cont: string[] = [item];
        while (
          j < lines.length &&
          lines[j].trim() !== "" &&
          !/^[-*]\s+/.test(lines[j]) &&
          !/^\d+\.\s+/.test(lines[j]) &&
          !/^#{1,4}\s+/.test(lines[j]) &&
          !/^```/.test(lines[j])
        ) {
          cont.push(lines[j].replace(/^\s+/, ""));
          j += 1;
        }
        items.push(cont.join(" "));
        i = j;
      }
      out.push({ kind: "ul", items });
      continue;
    }

    // Ordered list
    if (/^\d+\.\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\d+\.\s+/.test(lines[i])) {
        const item = lines[i].replace(/^\d+\.\s+/, "");
        let j = i + 1;
        const cont: string[] = [item];
        while (
          j < lines.length &&
          lines[j].trim() !== "" &&
          !/^[-*]\s+/.test(lines[j]) &&
          !/^\d+\.\s+/.test(lines[j]) &&
          !/^#{1,4}\s+/.test(lines[j]) &&
          !/^```/.test(lines[j])
        ) {
          cont.push(lines[j].replace(/^\s+/, ""));
          j += 1;
        }
        items.push(cont.join(" "));
        i = j;
      }
      out.push({ kind: "ol", items });
      continue;
    }

    // Paragraph - accumulate non-blank, non-special lines
    const para: string[] = [line];
    let j = i + 1;
    while (
      j < lines.length &&
      lines[j].trim() !== "" &&
      !/^[-*]\s+/.test(lines[j]) &&
      !/^\d+\.\s+/.test(lines[j]) &&
      !/^#{1,4}\s+/.test(lines[j]) &&
      !/^```/.test(lines[j]) &&
      !/^>\s/.test(lines[j]) &&
      !/^\s*---\s*$/.test(lines[j])
    ) {
      para.push(lines[j]);
      j += 1;
    }
    out.push({ kind: "paragraph", text: para.join(" ") });
    i = j;
  }

  return out;
}

/**
 * Render a fragment of inline markdown - bold, italic, code, links.
 * The order matters: we match longer constructs first to keep regex naive
 * but unambiguous. Anything we don't match falls through as text.
 */
function renderInline(text: string, keyBase: string): React.ReactNode {
  // Token slot regex with named groups
  const pattern =
    /(\*\*([^*]+)\*\*)|(\*([^*]+)\*)|(`([^`]+)`)|(\[([^\]]+)\]\(([^)]+)\))/g;
  const parts: React.ReactNode[] = [];
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let i = 0;

  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) {
      parts.push(text.slice(lastIndex, match.index));
    }
    const key = `${keyBase}-${i++}`;

    if (match[1]) {
      parts.push(<strong key={key}>{match[2]}</strong>);
    } else if (match[3]) {
      parts.push(<em key={key}>{match[4]}</em>);
    } else if (match[5]) {
      parts.push(
        <code
          key={key}
          className="rounded bg-muted px-1 py-0.5 font-mono text-[0.85em]"
        >
          {match[6]}
        </code>,
      );
    } else if (match[7]) {
      parts.push(
        <a
          key={key}
          href={match[9]}
          target="_blank"
          rel="noreferrer noopener"
          className="text-primary underline-offset-2 hover:underline"
        >
          {match[8]}
        </a>,
      );
    }

    lastIndex = match.index + match[0].length;
  }

  if (lastIndex < text.length) {
    parts.push(text.slice(lastIndex));
  }

  return parts.length === 0 ? text : parts;
}

function InlineMarkdown({ text, slot }: { text: string; slot: string }) {
  const content = useMemo(() => renderInline(text, slot), [slot, text]);
  return <>{content}</>;
}

export function MarkdownRenderer({ source, className }: MarkdownProps) {
  const tokens = tokenize(source);

  return (
    <div
      className={
        "prose-sm flex max-w-none flex-col gap-3 text-sm leading-relaxed text-foreground " +
        (className ?? "")
      }
    >
      {tokens.map((tok, idx) => {
        const key = `tok-${idx}`;
        switch (tok.kind) {
          case "heading": {
            const sizes: Record<number, string> = {
              1: "text-2xl font-semibold tracking-tight",
              2: "text-xl font-semibold tracking-tight",
              3: "text-base font-semibold",
              4: "text-sm font-semibold uppercase tracking-wider text-muted-foreground",
            };
            const Tag = (`h${tok.level}` as unknown) as keyof React.JSX.IntrinsicElements;
            return (
              <Tag
                key={key}
                className={`${sizes[tok.level]} mt-3 first:mt-0`}
              >
                <InlineMarkdown text={tok.text} slot={key} />
              </Tag>
            );
          }
          case "paragraph":
            return (
              <p key={key} className="text-sm text-foreground/90">
                <InlineMarkdown text={tok.text} slot={key} />
              </p>
            );
          case "ul":
            return (
              <ul
                key={key}
                className="ml-5 list-disc space-y-1.5 text-sm text-foreground/90"
              >
                {tok.items.map((it, j) => (
                  <li key={`${key}-${j}`}>
                    <InlineMarkdown text={it} slot={`${key}-${j}`} />
                  </li>
                ))}
              </ul>
            );
          case "ol":
            return (
              <ol
                key={key}
                className="ml-5 list-decimal space-y-1.5 text-sm text-foreground/90"
              >
                {tok.items.map((it, j) => (
                  <li key={`${key}-${j}`}>
                    <InlineMarkdown text={it} slot={`${key}-${j}`} />
                  </li>
                ))}
              </ol>
            );
          case "code":
            return (
              <Fragment key={key}>
                {tok.lang ? (
                  <div className="-mb-2 mt-1 text-[10px] font-mono uppercase tracking-wider text-muted-foreground">
                    {tok.lang}
                  </div>
                ) : null}
                <pre className="overflow-x-auto rounded-md border bg-muted/50 p-3 text-xs leading-relaxed">
                  <code className="font-mono">{tok.body}</code>
                </pre>
              </Fragment>
            );
          case "quote":
            return (
              <blockquote
                key={key}
                className="border-l-2 border-primary/40 bg-primary/5 px-3 py-2 text-sm italic text-foreground/80"
              >
                <InlineMarkdown text={tok.text} slot={key} />
              </blockquote>
            );
          case "hr":
            return <hr key={key} className="my-2 border-border" />;
          default:
            return null;
        }
      })}
    </div>
  );
}
