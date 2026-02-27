"""Response formatting helpers for GitHub comments."""

from __future__ import annotations

_DEFAULT_GITHUB_COMMENT_LIMIT = 65536


def format_review_response(analysis: str, suggestions: list[str]) -> str:
    """Format agent analysis and suggestions into GitHub-friendly markdown.

    Args:
        analysis: The main analysis text.
        suggestions: A list of actionable suggestions.

    Returns:
        A markdown-formatted string for posting as a GitHub comment.
    """
    parts = ["## Code Review\n", analysis]
    if suggestions:
        parts.append("\n### Suggestions\n")
        for suggestion in suggestions:
            parts.append(f"- {suggestion}")
    return "\n".join(parts)


def format_error_response(error: str) -> str:
    """Format an error message for posting as a GitHub comment.

    Args:
        error: The error description.

    Returns:
        A markdown-formatted error string.
    """
    return (
        f"> **Error:** {error}\n\n"
        "_The automated review could not be completed. Please review manually._"
    )


def truncate_to_github_limit(text: str, limit: int = _DEFAULT_GITHUB_COMMENT_LIMIT) -> str:
    """Truncate text to fit within GitHub's comment size limit.

    Args:
        text: The text to truncate.
        limit: Maximum character count (default 65536).

    Returns:
        The original text if within limit, otherwise truncated with a notice.
    """
    if len(text) <= limit:
        return text
    suffix = "\n\n---\n_Response truncated due to GitHub comment size limit._"
    return text[: limit - len(suffix)] + suffix
