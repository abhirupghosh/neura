"""Structured logging configuration using structlog."""

from __future__ import annotations

import logging
import os
import sys
from typing import Any

import structlog


def add_agent_slot(logger: Any, method_name: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    """Add agent_slot to log events when running in an agent environment."""
    slot = os.environ.get("AGENT_SLOT", "")
    if slot:
        event_dict["agent_slot"] = slot
    return event_dict


def setup_logging(log_level: str = "INFO") -> None:
    """Configure structlog with a JSON processor chain.

    Args:
        log_level: The logging level string (DEBUG, INFO, WARNING, ERROR).
    """
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.StackInfoRenderer(),
            structlog.dev.set_exc_info,
            structlog.processors.TimeStamper(fmt="iso"),
            add_agent_slot,
            # Plain-text traceback in an "exception" field: no frame locals, which can hold
            # payloads and credentials, and no multi-line output for the log shipper to split.
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            logging.getLevelName(log_level.upper())
        ),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(file=sys.stderr),
        cache_logger_on_first_use=True,
    )
