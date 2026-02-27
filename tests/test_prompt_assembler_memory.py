"""Tests for PromptAssembler memory context injection (NEURA-303)."""

from __future__ import annotations

import pytest

from neura.agents.prompt_assembler import PromptAssembler
from neura.memory.chat_memory import ChatMemoryStore
from neura.memory.repo_memory import RepoMemoryStore
from neura.memory.store import MemoryScope, MemoryStore
from neura.memory.user_memory import UserMemoryStore


@pytest.fixture
async def memory_store() -> MemoryStore:
    """Return a MemoryStore with pre-populated data."""
    user_store = UserMemoryStore()
    chat_store = ChatMemoryStore()
    repo_store = RepoMemoryStore()
    store = MemoryStore(
        user_store=user_store,
        chat_store=chat_store,
        repo_store=repo_store,
    )

    # User memories
    await store.write(
        MemoryScope.USER,
        "U1",
        "python",
        context={"user_id": "U1", "memory_key": "preferred_language"},
    )
    await store.write(
        MemoryScope.USER,
        "U1",
        "concise",
        context={"user_id": "U1", "memory_key": "output_style"},
    )

    # Chat memories
    await store.write(
        MemoryScope.CHAT,
        "C1:ts1",
        "API design",
        context={"memory_key": "topic"},
    )

    # Repo memories
    await store.write(
        MemoryScope.REPO,
        "acme/app",
        "use black formatter",
        context={"repo_owner": "acme", "repo_name": "app", "memory_key": "formatter"},
    )
    await store.write(
        MemoryScope.REPO,
        "acme/app",
        "prefer async/await",
        context={"repo_owner": "acme", "repo_name": "app", "memory_key": "coding_style"},
    )

    return store


@pytest.fixture
def assembler(memory_store: MemoryStore) -> PromptAssembler:
    return PromptAssembler(
        system_prompt="You are a helpful assistant.",
        memory_store=memory_store,
    )


class TestBuildMemoryContext:
    async def test_returns_repo_context(
        self,
        assembler: PromptAssembler,
    ) -> None:
        repo_ctx, user_ctx, memories = await assembler.build_memory_context(
            repo="acme/app",
        )
        assert repo_ctx is not None
        assert "formatter" in repo_ctx
        assert "black" in repo_ctx

    async def test_returns_user_context(
        self,
        assembler: PromptAssembler,
    ) -> None:
        repo_ctx, user_ctx, memories = await assembler.build_memory_context(
            user_id="U1",
        )
        assert user_ctx is not None
        assert "preferred_language" in user_ctx
        assert "python" in user_ctx

    async def test_returns_chat_memories(
        self,
        assembler: PromptAssembler,
    ) -> None:
        repo_ctx, user_ctx, memories = await assembler.build_memory_context(
            chat_id="C1:ts1",
        )
        assert memories is not None
        assert any("[chat]" in m for m in memories)

    async def test_all_contexts(
        self,
        assembler: PromptAssembler,
    ) -> None:
        repo_ctx, user_ctx, memories = await assembler.build_memory_context(
            user_id="U1",
            chat_id="C1:ts1",
            repo="acme/app",
        )
        assert repo_ctx is not None
        assert user_ctx is not None
        assert memories is not None
        assert any("[repo]" in m for m in memories)
        assert any("[user]" in m for m in memories)
        assert any("[chat]" in m for m in memories)

    async def test_no_memory_store(self) -> None:
        assembler = PromptAssembler(system_prompt="test")
        repo_ctx, user_ctx, memories = await assembler.build_memory_context(
            user_id="U1",
        )
        assert repo_ctx is None
        assert user_ctx is None
        assert memories is None

    async def test_empty_contexts(
        self,
        assembler: PromptAssembler,
    ) -> None:
        repo_ctx, user_ctx, memories = await assembler.build_memory_context()
        assert repo_ctx is None
        assert user_ctx is None
        assert memories is None

    async def test_nonexistent_user(
        self,
        assembler: PromptAssembler,
    ) -> None:
        repo_ctx, user_ctx, memories = await assembler.build_memory_context(
            user_id="U999",
        )
        # No memories for this user, so user_context should be None
        assert user_ctx is None


class TestAssembleWithMemoryContext:
    async def test_assemble_with_memory_context(
        self,
        assembler: PromptAssembler,
    ) -> None:
        repo_ctx, user_ctx, memories = await assembler.build_memory_context(
            user_id="U1",
            repo="acme/app",
        )
        prompt = assembler.assemble(
            task="Fix the bug",
            repo_context=repo_ctx,
            user_context=user_ctx,
            memories=memories,
        )
        assert "You are a helpful assistant." in prompt
        assert "Fix the bug" in prompt
        assert "formatter" in prompt
        assert "preferred_language" in prompt
