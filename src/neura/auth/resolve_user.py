"""Resolve external identities (Slack user, GitHub login) to Neura user_id."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from neura.db.repositories.user_github_tokens_repo import UserGitHubTokensRepository
    from neura.db.repositories.user_slack_tokens_repo import UserSlackTokensRepository


async def resolve_neura_user_id(
    *,
    slack_user_id: str = "",
    github_user_id: str = "",
    user_slack_tokens_repo: UserSlackTokensRepository | None = None,
    user_github_tokens_repo: UserGitHubTokensRepository | None = None,
) -> str | None:
    """Resolve an external identity to a Neura ``user_id``.

    Returns ``None`` when the identity cannot be mapped (user not connected).
    """
    if slack_user_id and user_slack_tokens_repo:
        row = await user_slack_tokens_repo.get_by_slack_user_id(slack_user_id)
        if row:
            return row["user_id"]
    if github_user_id and user_github_tokens_repo:
        row = await user_github_tokens_repo.get_by_github_user_id(github_user_id)
        if row:
            return row["user_id"]
    return None
