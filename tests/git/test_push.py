"""Tests for neura.git.push — git push from worktree."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from neura.git.push import (
    BranchProtectionError,
    PushError,
    _validate_branch_name,
    push_branch,
)


class TestBranchValidation:
    def test_protected_branch_main_rejected(self) -> None:
        with pytest.raises(BranchProtectionError, match="protected branch"):
            _validate_branch_name("main")

    def test_protected_branch_master_rejected(self) -> None:
        with pytest.raises(BranchProtectionError, match="protected branch"):
            _validate_branch_name("master")

    def test_protected_branch_staging_rejected(self) -> None:
        with pytest.raises(BranchProtectionError, match="protected branch"):
            _validate_branch_name("staging")

    def test_protected_branch_production_rejected(self) -> None:
        with pytest.raises(BranchProtectionError, match="protected branch"):
            _validate_branch_name("production")

    def test_protected_branch_develop_rejected(self) -> None:
        with pytest.raises(BranchProtectionError, match="protected branch"):
            _validate_branch_name("develop")

    def test_protected_branch_case_insensitive(self) -> None:
        with pytest.raises(BranchProtectionError, match="protected branch"):
            _validate_branch_name("Main")

    def test_neura_branch_allowed(self) -> None:
        _validate_branch_name("neura/project/my-project-abc123")  # Should not raise

    def test_feature_branch_allowed(self) -> None:
        _validate_branch_name("feature/my-feature")  # Should not raise

    def test_simple_branch_allowed(self) -> None:
        _validate_branch_name("fix-bug-123")  # Should not raise

    def test_nested_protected_name_in_path_rejected(self) -> None:
        """A branch like 'origin/main' should be rejected."""
        with pytest.raises(BranchProtectionError, match="protected branch"):
            _validate_branch_name("origin/main")


class TestPushBranch:
    @pytest.fixture()
    def mock_subprocess(self):
        """Mock asyncio.create_subprocess_exec."""
        mock_proc = AsyncMock()
        mock_proc.returncode = 0
        mock_proc.communicate = AsyncMock(
            return_value=(b"Everything up-to-date\n", b"")
        )
        with patch(
            "neura.git.push.asyncio.create_subprocess_exec",
            return_value=mock_proc,
        ) as mock:
            yield mock, mock_proc

    @pytest.mark.asyncio
    async def test_successful_push(self, mock_subprocess) -> None:
        mock_exec, _mock_proc = mock_subprocess
        result = await push_branch("/tmp/worktree", "neura/my-branch")
        assert "up-to-date" in result
        # Verify git push command was called
        call_args = mock_exec.call_args[0]
        assert "push" in call_args
        assert "origin" in call_args
        assert "HEAD:neura/my-branch" in call_args

    @pytest.mark.asyncio
    async def test_push_passes_cwd(self, mock_subprocess) -> None:
        mock_exec, _mock_proc = mock_subprocess
        await push_branch("/tmp/worktree", "neura/my-branch")
        call_args = mock_exec.call_args[0]
        assert "-C" in call_args
        assert "/tmp/worktree" in call_args

    @pytest.mark.asyncio
    async def test_force_push_uses_force_with_lease(
        self, mock_subprocess
    ) -> None:
        mock_exec, _ = mock_subprocess
        await push_branch("/tmp/worktree", "neura/my-branch", force=True)
        call_args = mock_exec.call_args[0]
        assert "--force-with-lease" in call_args

    @pytest.mark.asyncio
    async def test_non_force_push_omits_force_flag(
        self, mock_subprocess
    ) -> None:
        mock_exec, _ = mock_subprocess
        await push_branch("/tmp/worktree", "neura/my-branch", force=False)
        call_args = mock_exec.call_args[0]
        assert "--force-with-lease" not in call_args
        assert "--force" not in call_args

    @pytest.mark.asyncio
    async def test_protected_branch_rejected(self) -> None:
        with pytest.raises(BranchProtectionError):
            await push_branch("/tmp/worktree", "main")

    @pytest.mark.asyncio
    async def test_retry_on_transient_failure(self) -> None:
        """Test retry logic: fail twice, succeed on third."""
        call_count = 0

        async def mock_exec(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            mock_proc = AsyncMock()
            if call_count < 3:
                mock_proc.returncode = 128
                mock_proc.communicate = AsyncMock(
                    return_value=(b"", b"Connection timed out")
                )
            else:
                mock_proc.returncode = 0
                mock_proc.communicate = AsyncMock(
                    return_value=(b"Success", b"")
                )
            return mock_proc

        with patch(
            "neura.git.push.asyncio.create_subprocess_exec",
            side_effect=mock_exec,
        ):
            result = await push_branch(
                "/tmp/worktree",
                "neura/my-branch",
                retries=3,
                backoff_base=0.01,
            )
            assert result == "Success"
            assert call_count == 3

    @pytest.mark.asyncio
    async def test_auth_failure_no_retry(self) -> None:
        """Auth failures should not be retried."""
        call_count = 0

        async def mock_exec(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            mock_proc = AsyncMock()
            mock_proc.returncode = 128
            mock_proc.communicate = AsyncMock(
                return_value=(b"", b"Authentication failed")
            )
            return mock_proc

        with (
            patch(
                "neura.git.push.asyncio.create_subprocess_exec",
                side_effect=mock_exec,
            ),
            pytest.raises(PushError, match="Authentication failed"),
        ):
            await push_branch(
                "/tmp/worktree",
                "neura/my-branch",
                retries=3,
                backoff_base=0.01,
            )
        assert call_count == 1

    @pytest.mark.asyncio
    async def test_rejected_push_no_retry_without_force(self) -> None:
        """Rejected pushes should not be retried unless force=True."""
        call_count = 0

        async def mock_exec(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            mock_proc = AsyncMock()
            mock_proc.returncode = 1
            mock_proc.communicate = AsyncMock(
                return_value=(b"", b"rejected (non-fast-forward)")
            )
            return mock_proc

        with (
            patch(
                "neura.git.push.asyncio.create_subprocess_exec",
                side_effect=mock_exec,
            ),
            pytest.raises(PushError, match="rejected"),
        ):
            await push_branch(
                "/tmp/worktree",
                "neura/my-branch",
                retries=3,
                backoff_base=0.01,
            )
        assert call_count == 1

    @pytest.mark.asyncio
    async def test_exhausted_retries_raises(self) -> None:
        """All retries exhausted should raise PushError."""

        async def mock_exec(*args, **kwargs):
            mock_proc = AsyncMock()
            mock_proc.returncode = 128
            mock_proc.communicate = AsyncMock(
                return_value=(b"", b"Connection reset by peer")
            )
            return mock_proc

        with (
            patch(
                "neura.git.push.asyncio.create_subprocess_exec",
                side_effect=mock_exec,
            ),
            pytest.raises(PushError, match="Connection reset"),
        ):
            await push_branch(
                "/tmp/worktree",
                "neura/my-branch",
                retries=2,
                backoff_base=0.01,
            )

    @pytest.mark.asyncio
    async def test_permission_failure_no_retry(self) -> None:
        """Permission errors should not be retried."""

        async def mock_exec(*args, **kwargs):
            mock_proc = AsyncMock()
            mock_proc.returncode = 128
            mock_proc.communicate = AsyncMock(
                return_value=(b"", b"Permission denied (publickey)")
            )
            return mock_proc

        with (
            patch(
                "neura.git.push.asyncio.create_subprocess_exec",
                side_effect=mock_exec,
            ),
            pytest.raises(PushError, match="Authentication failed"),
        ):
            await push_branch(
                "/tmp/worktree",
                "neura/my-branch",
                retries=3,
                backoff_base=0.01,
            )
