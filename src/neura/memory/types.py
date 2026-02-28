"""Cascading memory types for layered context injection (NEURA-341).

Memory is organised into four layers:

- **L0** -- Issue-level (scratchpad, recent run notes)
- **L1** -- Project-level (scratchpad, decisions / ADR)
- **L2** -- Repo-level (repo notes, ``agent.yaml`` constraints)
- **L3** -- Org-level (organisation-wide conventions)
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class MemoryLayer:
    """A single layer of cascading memory.

    Attributes:
        level: One of ``"L0"``, ``"L1"``, ``"L2"``, ``"L3"``.
        content: The textual content of this layer.
        source: Provenance tag, e.g. ``"issue_scratchpad"``.
    """

    level: str
    content: str
    source: str


@dataclass
class CascadedMemory:
    """Collection of memory layers for prompt context injection."""

    layers: list[MemoryLayer] = field(default_factory=list)

    def to_prompt_context(self) -> str:
        """Format all layers as a structured context string for prompt injection.

        Returns:
            Formatted string with layer headers and content, or ``""``
            when every layer is empty.
        """
        if not self.layers:
            return ""

        sections: list[str] = []
        for layer in self.layers:
            if layer.content.strip():
                header = f"[{layer.level}] {layer.source}"
                sections.append(f"### {header}\n{layer.content}")

        if not sections:
            return ""

        return "## Project Memory Context\n\n" + "\n\n".join(sections)

    def add_layer(self, level: str, content: str, source: str) -> None:
        """Append a memory layer."""
        self.layers.append(
            MemoryLayer(level=level, content=content, source=source)
        )

    @property
    def is_empty(self) -> bool:
        """``True`` when no layers contain non-whitespace content."""
        return not any(layer.content.strip() for layer in self.layers)
