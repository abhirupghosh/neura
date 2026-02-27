"""Convert standard Markdown to Slack mrkdwn format.

Key differences handled:
- **bold** → *bold*
- *italic* → _italic_
- [text](url) → <url|text>
- # Heading → *Heading*
- ~~strike~~ → ~strike~
- ```code``` preserved as-is (Slack supports fenced code blocks)
- Bullet lists: - item → • item
"""

from __future__ import annotations

import re

# Sentinel that won't appear in real text, used during multi-pass conversion
_BOLD_OPEN = "\x00B\x00"
_BOLD_CLOSE = "\x00b\x00"

_RE_IMAGE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
_RE_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_RE_BOLD_DOUBLE_STAR = re.compile(r"\*\*(.+?)\*\*")
_RE_BOLD_DOUBLE_UNDER = re.compile(r"__(.+?)__")
_RE_ITALIC_STAR = re.compile(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)")
_RE_STRIKE = re.compile(r"~~(.+?)~~")
_RE_HEADER = re.compile(r"^#{1,6}\s+(.+)$", re.MULTILINE)
_RE_HR = re.compile(r"^[-*_]{3,}\s*$", re.MULTILINE)
_RE_BULLET = re.compile(r"^(\s*)[-*]\s+", re.MULTILINE)


def _convert_block(text: str) -> str:
    """Apply markdown → mrkdwn transformations to a non-code text block."""
    # Images before links (![...] would otherwise match [...])
    text = _RE_IMAGE.sub(r"<\2|\1>", text)
    # Links: [text](url) → <url|text>
    text = _RE_LINK.sub(r"<\2|\1>", text)

    # Bold → placeholder (to prevent italic pass from clobbering)
    text = _RE_BOLD_DOUBLE_STAR.sub(rf"{_BOLD_OPEN}\1{_BOLD_CLOSE}", text)
    text = _RE_BOLD_DOUBLE_UNDER.sub(rf"{_BOLD_OPEN}\1{_BOLD_CLOSE}", text)

    # Italic *text* → _text_ (only single stars remaining)
    text = _RE_ITALIC_STAR.sub(r"_\1_", text)

    # Restore bold placeholders → Slack bold *text*
    text = text.replace(_BOLD_OPEN, "*").replace(_BOLD_CLOSE, "*")

    # Strikethrough
    text = _RE_STRIKE.sub(r"~\1~", text)
    # Headers
    text = _RE_HEADER.sub(r"*\1*", text)
    # Horizontal rules
    text = _RE_HR.sub("───────────────────────", text)
    # Bullet lists
    text = _RE_BULLET.sub(r"\1• ", text)
    return text


def md_to_slack(text: str) -> str:
    """Convert Markdown text to Slack mrkdwn format.

    Preserves fenced code blocks (```...```) without transformation.
    """
    if not text:
        return text

    # Split on fenced code blocks to avoid transforming code
    parts = re.split(r"(```[\s\S]*?```)", text)

    result: list[str] = []
    for i, part in enumerate(parts):
        if i % 2 == 1:
            # Inside a fenced code block — keep as-is
            result.append(part)
        else:
            result.append(_convert_block(part))

    return "".join(result)
