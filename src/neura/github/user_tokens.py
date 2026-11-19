"""Per-user GitHub App user access tokens: encrypted storage, refresh, revocation.

The only place a stored user token is decrypted. Callers get an
:class:`ActiveCredential` for the duration of one GitHub call and never see
ciphertext or refresh tokens. Tokens are Fernet-encrypted with
``GITHUB_TOKEN_ENCRYPTION_KEY`` (:mod:`neura.github.crypto`) before they reach
``user_github_tokens``.

Refresh is serialized per user with a ``SELECT ... FOR UPDATE`` row lock, because
GitHub refresh tokens are single use: two concurrent refreshes would burn the
token and make the second request look revoked.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import structlog

from neura.config import get_settings
from neura.errors import CredentialDecryptionError
from neura.github import user_auth
from neura.github.crypto import EncryptionKeyUnavailable, decrypt_token, encrypt_token

logger = structlog.get_logger(__name__)

# Refresh this long before GitHub's stated expiry so an action never races it.
REFRESH_SKEW = timedelta(minutes=5)

# OAuth error codes after which this user's refresh token is dead for good.
# ``incorrect_client_credentials`` is deliberately absent: it means Neura's App
# secret is wrong (an operator problem), not that the user's grant is gone, so it
# is treated as transient and fixing the secret restores every user.
_DEAD_REFRESH_CODES = frozenset({"bad_refresh_token", "unauthorized"})

ConnectionState = Literal["not_connected", "active", "reconnect_required"]


class GitHubUserTokenError(Exception):
    """Base for token-store failures; ``code`` is stable and safe to show."""

    code = "github_token_error"

    def __init__(self, message: str, *, reason: str | None = None) -> None:
        self.reason = reason
        super().__init__(message)


class GitHubUserNotConnected(GitHubUserTokenError):  # noqa: N818 - domain name, not an "Error"
    code = "github_not_connected"


class GitHubUserReconnectRequired(GitHubUserTokenError):  # noqa: N818
    code = "github_reconnect_required"


class GitHubUserTokenUnavailable(GitHubUserTokenError):  # noqa: N818
    """Transient: GitHub could not be reached to refresh. The token is kept."""

    code = "github_unavailable"


class GitHubAccountInUse(GitHubUserTokenError):  # noqa: N818
    code = "github_account_in_use"


class GitHubConnectionSuperseded(GitHubUserTokenError):  # noqa: N818
    """A connection made after this flow started is stored; the older flow loses."""

    code = "connection_superseded"


@dataclass(frozen=True)
class ConnectionStatus:
    """What the API may show about a connection. Never carries a token."""

    state: ConnectionState
    github_login: str | None = None
    github_user_id: int | None = None
    reason: str | None = None
    access_token_expires_at: datetime | None = None
    refresh_token_expires_at: datetime | None = None
    connected_at: datetime | None = None


@dataclass(frozen=True)
class ActiveCredential:
    """A usable user token for one action."""

    user_id: str
    github_login: str
    access_token: str = field(repr=False)
    # The stored ciphertext this token came from: lets a later GitHub rejection mark
    # exactly this credential dead, not a replacement saved in the meantime.
    ciphertext: str = field(default="", repr=False, compare=False)


@dataclass(frozen=True)
class DisconnectResult:
    had_connection: bool
    revoked_on_github: bool
    github_login: str | None = None


def _aware(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


class GitHubUserTokenService:
    """Store, hand out, refresh and revoke one Neura user's GitHub user token."""

    def __init__(
        self,
        repo: Any,
        *,
        now: Callable[[], datetime] | None = None,
        load_credentials: Callable[[], Awaitable[user_auth.AppOAuthCredentials]] | None = None,
    ) -> None:
        self._repo = repo
        self._now = now or (lambda: datetime.now(UTC))
        self._load_credentials = load_credentials or user_auth.load_app_oauth_credentials

    # ------------------------------------------------------------------ status

    def _status_from_row(self, row: dict[str, Any] | None) -> ConnectionStatus:
        if not row:
            return ConnectionStatus(state="not_connected")
        state: ConnectionState = "active" if row.get("status") == "active" else "reconnect_required"
        reason = row.get("status_reason") if state != "active" else None
        refresh_exp = _aware(row.get("refresh_token_expires_at"))
        if state == "active" and refresh_exp is not None and refresh_exp <= self._now():
            access_exp = _aware(row.get("access_token_expires_at"))
            if access_exp is not None and access_exp <= self._now():
                state, reason = "reconnect_required", "refresh_expired"
        return ConnectionStatus(
            state=state,
            github_login=row.get("github_login"),
            github_user_id=row.get("github_user_id"),
            reason=reason,
            access_token_expires_at=_aware(row.get("access_token_expires_at")),
            refresh_token_expires_at=refresh_exp,
            connected_at=_aware(row.get("created_at")),
        )

    async def status(self, user_id: str) -> ConnectionStatus:
        return self._status_from_row(await self._repo.get(user_id))

    # ------------------------------------------------------------------ store

    async def store(
        self,
        *,
        user_id: str,
        client_id: str,
        identity: user_auth.GitHubUserIdentity,
        tokens: user_auth.UserTokenSet,
        flow_started_at: datetime | None = None,
    ) -> ConnectionStatus:
        """Bind a freshly authorized GitHub account to ``user_id``.

        With ``flow_started_at`` a stored connection made after that moment is not
        overwritten (``GitHubConnectionSuperseded``): an older, slower flow must not
        replace the user's newer connection.

        Refuses a GitHub account already bound to another Neura user. Reconnecting
        a different GitHub account revokes the previous account's grant, only after
        the replacement is saved, so a failed switch leaves the old connection working.
        """
        owner = await self._repo.get_by_github_user_id(identity.id)
        if owner and owner.get("user_id") != user_id:
            raise GitHubAccountInUse(
                "This GitHub account is already connected to another Neura user."
            )
        previous = await self._repo.get(user_id)
        if previous and previous.get("github_user_id") == identity.id:
            # A retry of a completion whose earlier attempt already stored this exact
            # token (then answered 503): it is this flow's own row, not a newer one.
            try:
                same = decrypt_token(previous["access_token_encrypted"]) == tokens.access_token
            except CredentialDecryptionError:
                same = False
            if same and previous.get("status") == "active":
                logger.info("github_user_tokens.store_already_done", user_id=user_id)
                return self._status_from_row(previous)
            if same:
                # This flow's own row, retired (marked) when its store had to be undone;
                # the caller re-checked the cutoff, so it may be activated again.
                flow_started_at = None
        try:
            row = await self._repo.upsert(
                user_id=user_id,
                github_user_id=identity.id,
                github_login=identity.login,
                client_id=client_id,
                access_token_encrypted=encrypt_token(tokens.access_token),
                access_token_expires_at=tokens.access_token_expires_at,
                refresh_token_encrypted=(
                    encrypt_token(tokens.refresh_token) if tokens.refresh_token else None
                ),
                refresh_token_expires_at=tokens.refresh_token_expires_at,
                replace_if_created_before=flow_started_at,
            )
        except Exception as exc:
            if "uq_user_github_tokens_github_user" in str(exc):
                raise GitHubAccountInUse(
                    "This GitHub account is already connected to another Neura user."
                ) from None
            raise
        if not row:
            raise GitHubConnectionSuperseded("A newer GitHub connection is already stored.")
        if previous and previous.get("github_user_id") != identity.id:
            # The replacement is committed: nothing below may raise, or the caller would
            # treat the switch as unsaved and replay it. Skip the revoke when a
            # concurrent switch already moved the row back to the previous account
            # (revoking would kill that newer connection), and also when that check
            # cannot be made: a dangling grant is safer than revoking a live one.
            try:
                current = await self._repo.get(user_id)
            except Exception:  # noqa: BLE001 - post-commit cleanup is best effort
                logger.warning(
                    "github_user_tokens.switch_revoke_skipped",
                    user_id=user_id,
                    reason="recheck_failed",
                    exc_info=True,
                )
            else:
                if current and current.get("github_user_id") == previous.get("github_user_id"):
                    logger.info(
                        "github_user_tokens.switch_revoke_skipped",
                        user_id=user_id,
                        reason="moved_back",
                    )
                else:
                    try:
                        await self._revoke_row_best_effort(previous)
                    except Exception:  # noqa: BLE001 - never fail a committed switch
                        logger.warning(
                            "github_user_tokens.switch_revoke_failed",
                            user_id=user_id,
                            exc_info=True,
                        )
        logger.info("github_user_tokens.stored", user_id=user_id, github_login=identity.login)
        return self._status_from_row(row)

    # ------------------------------------------------------------------ use

    def _needs_refresh(self, row: dict[str, Any]) -> bool:
        expires = _aware(row.get("access_token_expires_at"))
        return expires is not None and expires - self._now() <= REFRESH_SKEW

    @staticmethod
    def _credential(row: dict[str, Any]) -> ActiveCredential:
        return ActiveCredential(
            user_id=str(row["user_id"]),
            github_login=str(row.get("github_login") or ""),
            access_token=decrypt_token(row["access_token_encrypted"]),
            ciphertext=str(row["access_token_encrypted"]),
        )

    @staticmethod
    def _check_active(row: dict[str, Any] | None) -> dict[str, Any]:
        if not row:
            raise GitHubUserNotConnected("Your GitHub account isn't connected.")
        if row.get("status") != "active":
            raise GitHubUserReconnectRequired(
                "Your GitHub connection needs to be renewed.",
                reason=row.get("status_reason"),
            )
        return row

    async def credential(
        self, user_id: str, *, force_refresh: bool = False, rejected: str | None = None
    ) -> ActiveCredential:
        """Return a usable token, refreshing it first when it is about to expire.

        ``force_refresh`` is for a GitHub 401 on a token we believed valid; ``rejected``
        is that token's ciphertext, so a replacement saved since is used, not refreshed.
        """
        row = self._check_active(await self._repo.get(user_id))
        if not force_refresh and not self._needs_refresh(row):
            try:
                return self._credential(row)
            except CredentialDecryptionError as exc:
                # Key rotated or ciphertext corrupt: the user has to authorize again.
                # A missing or malformed key is the server's problem, not the token's.
                raise await self._decrypt_failure(
                    user_id, exc, ciphertext=row["access_token_encrypted"]
                ) from None
        return await self._refresh(
            user_id,
            seen_ciphertext=(
                rejected if force_refresh and rejected else row["access_token_encrypted"]
            ),
            forced=force_refresh,
        )

    async def _refresh(
        self, user_id: str, *, seen_ciphertext: str, forced: bool = False
    ) -> ActiveCredential:
        failure: GitHubUserTokenError | None = None
        result: ActiveCredential | None = None
        async with self._repo.transaction():
            row = self._check_active(await self._repo.get_for_update(user_id))
            if row["access_token_encrypted"] != seen_ciphertext and not self._needs_refresh(row):
                # Another request refreshed while we waited for the lock.
                try:
                    return self._credential(row)
                except CredentialDecryptionError as exc:
                    failure = await self._decrypt_failure(
                        user_id, exc, ciphertext=row["access_token_encrypted"]
                    )
            else:
                failure, result = await self._refresh_locked(user_id, row, forced=forced)
        # Raise only after the transaction committed the reconnect mark.
        if failure is not None:
            raise failure
        assert result is not None
        return result

    async def _refresh_locked(
        self, user_id: str, row: dict[str, Any], *, forced: bool = False
    ) -> tuple[GitHubUserTokenError | None, ActiveCredential | None]:
        now = self._now()
        encrypted_refresh = row.get("refresh_token_encrypted")
        if not encrypted_refresh:
            expires = _aware(row.get("access_token_expires_at"))
            if expires is None:
                # Non-expiring token that GitHub rejected (force_refresh): it is dead.
                return await self._dead(user_id, "token_rejected"), None
            return await self._dead(user_id, "no_refresh_token"), None
        refresh_exp = _aware(row.get("refresh_token_expires_at"))
        if refresh_exp is not None and refresh_exp <= now:
            return await self._dead(user_id, "refresh_expired"), None
        try:
            creds = await self._load_credentials()
        except user_auth.GitHubUserAuthNotConfigured:
            return self._still_valid_or(
                row,
                GitHubUserTokenUnavailable("GitHub App user authorization is not configured"),
                forced=forced,
            )
        if creds.client_id != row.get("client_id"):
            return await self._dead(user_id, "app_changed"), None
        try:
            refresh_token = decrypt_token(encrypted_refresh)
        except CredentialDecryptionError as exc:
            return await self._decrypt_failure(
                user_id, exc, ciphertext=row["access_token_encrypted"]
            ), None
        try:
            tokens = await user_auth.refresh_tokens(
                creds=creds, refresh_token=refresh_token, now=now
            )
        except user_auth.GitHubUserAuthError as exc:
            if exc.code in _DEAD_REFRESH_CODES:
                return await self._dead(user_id, "refresh_rejected"), None
            logger.warning("github_user_tokens.refresh_failed", user_id=user_id, code=exc.code)
            return self._still_valid_or(
                row, GitHubUserTokenUnavailable("Could not refresh the GitHub token"), forced=forced
            )
        updated = await self._repo.update_tokens(
            user_id=user_id,
            access_token_encrypted=encrypt_token(tokens.access_token),
            access_token_expires_at=tokens.access_token_expires_at,
            refresh_token_encrypted=(
                encrypt_token(tokens.refresh_token) if tokens.refresh_token else encrypted_refresh
            ),
            refresh_token_expires_at=(
                tokens.refresh_token_expires_at if tokens.refresh_token else refresh_exp
            ),
            refreshed_at=now,
        )
        if not updated:
            return GitHubUserNotConnected("Your GitHub account isn't connected."), None
        logger.info("github_user_tokens.refreshed", user_id=user_id)
        return None, ActiveCredential(
            user_id=user_id,
            github_login=str(row.get("github_login") or ""),
            access_token=tokens.access_token,
            ciphertext=str(updated.get("access_token_encrypted") or ""),
        )

    def _still_valid_or(
        self, row: dict[str, Any], failure: GitHubUserTokenError, *, forced: bool = False
    ) -> tuple[GitHubUserTokenError | None, ActiveCredential | None]:
        """After a transient refresh failure, keep using a token that has not expired yet.

        Not after a forced refresh: GitHub just rejected that token.
        """
        expires = _aware(row.get("access_token_expires_at"))
        if not forced and expires is not None and expires > self._now():
            try:
                return None, self._credential(row)
            except CredentialDecryptionError:
                return failure, None
        return failure, None

    async def _decrypt_failure(
        self, user_id: str, exc: CredentialDecryptionError, *, ciphertext: str | None = None
    ) -> GitHubUserTokenError:
        if isinstance(exc, EncryptionKeyUnavailable):
            logger.warning("github_user_tokens.encryption_key_unavailable", user_id=user_id)
            return GitHubUserTokenUnavailable(
                "GitHub connections are not configured on this server"
            )
        # Only the ciphertext that failed: a reconnect saved meanwhile stays usable.
        return await self._dead(user_id, "decrypt_failed", ciphertext=ciphertext)

    async def _dead(
        self, user_id: str, reason: str, *, ciphertext: str | None = None
    ) -> GitHubUserReconnectRequired:
        if ciphertext is None:
            await self._repo.mark_reconnect_required(user_id, reason)
        else:
            await self._repo.mark_reconnect_required(user_id, reason, ciphertext=ciphertext)
        logger.info("github_user_tokens.reconnect_required", user_id=user_id, reason=reason)
        return GitHubUserReconnectRequired(
            "Your GitHub connection needs to be renewed.", reason=reason
        )

    async def mark_reconnect_required(
        self, user_id: str, reason: str, *, ciphertext: str | None = None
    ) -> None:
        """GitHub rejected a token we had just refreshed: stop using it.

        With ``ciphertext`` only that credential is marked, so a reconnect that saved
        a new token while the rejected request was in flight stays usable.
        """
        if not ciphertext:
            await self._dead(user_id, reason)
            return
        marked = await self._repo.mark_reconnect_required(user_id, reason, ciphertext=ciphertext)
        logger.info(
            "github_user_tokens.reconnect_required",
            user_id=user_id,
            reason=reason,
            superseded=not marked,
        )

    # ------------------------------------------------------------------ disconnect

    async def _revoke_row_best_effort(
        self, row: dict[str, Any], *, access_token: str | None = None
    ) -> bool:
        if get_settings().OUTBOUND_DRY_RUN:
            # Preview databases can be production restores: never revoke a real grant.
            logger.info(
                "outbound.dry_run", suppressed="github_grant_revoke", user_id=row.get("user_id")
            )
            return False
        try:
            token = access_token or decrypt_token(row["access_token_encrypted"])
            creds = await self._load_credentials()
        except Exception:  # noqa: BLE001 - revocation is best effort
            logger.warning("github_user_tokens.revoke_skipped", user_id=row.get("user_id"))
            return False
        return await user_auth.revoke_grant(creds=creds, access_token=token)

    @staticmethod
    def _same_connection(a: dict[str, Any] | None, b: dict[str, Any] | None) -> bool:
        """Whether two reads are one GitHub authorization (a refresh may rotate tokens).

        ``created_at`` restarts on every connect (see the repository's ``upsert``), so
        a new value means a fresh connection, even to the same GitHub account.
        """
        return (
            a is not None
            and b is not None
            and a.get("github_user_id") == b.get("github_user_id")
            and a.get("created_at") == b.get("created_at")
        )

    async def revoke_token_only(self, user_id: str, access_token: str) -> bool:
        """Revoke one token Neura will not keep, best effort, leaving the grant alone.

        For refused or discarded pending connections. GitHub's grant revoke would kill
        every token of the App and user, including a fresh connection of the same
        account (here or in another Neura user); a token revoke cannot.
        """
        if get_settings().OUTBOUND_DRY_RUN:
            logger.info("outbound.dry_run", suppressed="github_token_revoke", user_id=user_id)
            return False
        try:
            creds = await self._load_credentials()
        except Exception:  # noqa: BLE001 - revocation is best effort
            logger.warning("github_user_tokens.token_revoke_skipped", user_id=user_id)
            return False
        return await user_auth.revoke_token(creds=creds, access_token=access_token)

    async def discard_token(self, user_id: str, access_token: str) -> bool:
        """Delete the stored row if it holds ``access_token``. Returns whether it did.

        A row whose token cannot be decrypted is deleted too: it is unusable anyway,
        and it may be the one this call is meant to remove.
        """
        row = await self._repo.get(user_id)
        if row is None:
            return False
        try:
            held: str | None = decrypt_token(row["access_token_encrypted"])
        except CredentialDecryptionError:
            held = None
        if held is not None and held != access_token:
            return False
        return await self._repo.delete(user_id, ciphertext=row["access_token_encrypted"])

    async def retire_token(self, user_id: str, access_token: str) -> str:
        """Make sure no active row holds ``access_token``. Returns what it did.

        Deletes the row holding it (one retry), and if that keeps failing marks it
        ``reconnect_required`` (scoped to its ciphertext): an inactive row is never
        used for an action or a refresh. ``"deleted"``, ``"marked"`` or ``"absent"``;
        raises only when the row could be neither deleted nor marked.
        """
        row = await self._repo.get(user_id)
        if row is None:
            return "absent"
        try:
            held: str | None = decrypt_token(row["access_token_encrypted"])
        except CredentialDecryptionError:
            held = None
        if held is not None and held != access_token:
            return "absent"
        ciphertext = row["access_token_encrypted"]
        for _ in range(2):
            try:
                await self._repo.delete(user_id, ciphertext=ciphertext)
                return "deleted"
            except Exception:  # noqa: BLE001 - retried once, then the mark below
                logger.warning("github_user_tokens.retire_delete_failed", user_id=user_id)
        await self._repo.mark_reconnect_required(user_id, "superseded", ciphertext=ciphertext)
        logger.warning("github_user_tokens.retired_by_mark", user_id=user_id)
        return "marked"

    async def disconnect(self, user_id: str) -> DisconnectResult:
        """Revoke the grant on GitHub (best effort), then delete the local row.

        The row is deleted even when GitHub cannot be reached, so Neura never keeps
        a token after the user asked to disconnect. Under ``OUTBOUND_DRY_RUN`` GitHub
        is not called at all (no refresh, no revoke); only the local row is deleted.

        Disconnect wins over a connect that lands while it runs: once it reports
        success, Neura holds no token for the user. Whatever row is stored after the
        revoke is deleted. A row for the same GitHub account is dead anyway (its
        tokens were minted at the callback, before the revoke, and GitHub's grant
        revoke kills every token of that App and user); a row for another account
        has its own grant revoked too.
        """
        original = await self._repo.get(user_id)
        if not original:
            return DisconnectResult(had_connection=False, revoked_on_github=False)
        row = original
        refreshed: str | None = None
        if (
            not get_settings().OUTBOUND_DRY_RUN
            and row.get("status") == "active"
            and self._needs_refresh(row)
        ):
            # An expired access token cannot authorize the revoke; refresh first. Any
            # failure here (GitHub, or the App credentials loader) only costs the
            # remote revoke; the local delete below still happens.
            cred: ActiveCredential | None = None
            try:
                cred = await self.credential(user_id)
            except Exception:  # noqa: BLE001 - disconnect must not be blocked
                logger.warning("github_user_tokens.disconnect_refresh_failed", user_id=user_id)
            current = await self._repo.get(user_id)
            if current is not None and self._same_connection(original, current):
                row = current  # the stored row holds the refreshed token
            elif cred is not None and (
                current is None or cred.ciphertext != current.get("access_token_encrypted")
            ):
                # The refresh rotated the original connection, then a connect replaced
                # the row: that token, held only here, can still revoke the original.
                # (If it is the newer row's token, it is not used for the original.)
                refreshed = cred.access_token
        revoked = await self._revoke_row_best_effort(row, access_token=refreshed)
        revoked_accounts = {row.get("github_user_id")}
        for _ in range(3):
            current = await self._repo.get(user_id)
            if current is None:
                break
            account = current.get("github_user_id")
            if account not in revoked_accounts:
                # Another account connected while this ran: revoke its grant as well.
                logger.info("github_user_tokens.disconnect_overrode_connect", user_id=user_id)
                revoked = await self._revoke_row_best_effort(current) and revoked
                revoked_accounts.add(account)
            if await self._repo.delete(user_id, ciphertext=current["access_token_encrypted"]):
                break
        else:
            # Still racing after three rounds: delete unconditionally. Reporting a
            # disconnect while a row is stored would break the guarantee above.
            if await self._repo.delete(user_id):
                logger.warning("github_user_tokens.disconnect_forced_delete", user_id=user_id)
                revoked = False  # whatever landed last was not revoked
        logger.info("github_user_tokens.disconnected", user_id=user_id, revoked=revoked)
        return DisconnectResult(
            had_connection=True,
            revoked_on_github=revoked,
            github_login=row.get("github_login"),
        )
