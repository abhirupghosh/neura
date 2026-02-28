"""Core project model with immutable Linear/Notion bindings."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field


class Project(BaseModel):
    """Core project model with immutable Linear/Notion bindings.

    Uses Pydantic BaseModel (not SQLAlchemy ORM) since the DB layer
    uses raw SQL via aiomysql.  The ``update()`` helper enforces
    immutability of ``linear_project_id`` and ``notion_root_page_id``
    after initial creation.
    """

    project_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    project_slug: str
    linear_project_id: str
    notion_root_page_id: str
    workspace_root: str = ""
    branch_name: str = ""
    allowed_notion_page_ids: list[str] = Field(default_factory=list)
    repo_bindings: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
    )

    # Private attrs to track initial creation values for immutability checks
    _initial_linear_project_id: str | None = None
    _initial_notion_root_page_id: str | None = None

    model_config = {"arbitrary_types_allowed": True}

    def model_post_init(self, __context: Any) -> None:
        """Capture initial immutable field values after construction."""
        object.__setattr__(self, "_initial_linear_project_id", self.linear_project_id)
        object.__setattr__(self, "_initial_notion_root_page_id", self.notion_root_page_id)

    def update(self, **kwargs: Any) -> Project:
        """Create an updated copy, enforcing immutability on bound IDs.

        Raises ``ValueError`` if the caller attempts to change
        ``linear_project_id`` or ``notion_root_page_id`` to a different
        value.  Setting them to the *same* value is a no-op and allowed.
        """
        if "linear_project_id" in kwargs and kwargs["linear_project_id"] != self.linear_project_id:
            raise ValueError(
                "linear_project_id is immutable after creation. "
                f"Cannot change from '{self.linear_project_id}' "
                f"to '{kwargs['linear_project_id']}'"
            )
        if (
            "notion_root_page_id" in kwargs
            and kwargs["notion_root_page_id"] != self.notion_root_page_id
        ):
            raise ValueError(
                "notion_root_page_id is immutable after creation. "
                f"Cannot change from '{self.notion_root_page_id}' "
                f"to '{kwargs['notion_root_page_id']}'"
            )
        return self.model_copy(update=kwargs)
