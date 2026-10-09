"""Explicit imports so each kind's ``@register`` fires at boot.

Per ADR-0020 §2 the registry is populated by import-side effect.
Listing every kind module here means a missed import is a missed
registration — much easier to catch in code review than a silent
side-effect ordering bug from a ``pkgutil.iter_modules`` walk.
"""

from __future__ import annotations

from neura.automations.kinds import deployment_evidence as _deployment_evidence  # noqa: F401
from neura.automations.kinds import github_ship_brief as _github_ship_brief  # noqa: F401
from neura.automations.kinds import meeting_brief as _meeting_brief  # noqa: F401
from neura.automations.kinds import notion_daily_digest as _notion_daily_digest  # noqa: F401
from neura.automations.kinds import source_refresh as _source_refresh  # noqa: F401
from neura.automations.kinds import todo_daily_brief as _todo_daily_brief  # noqa: F401
