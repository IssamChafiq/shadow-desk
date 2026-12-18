"""Structured JSON logging.

Every log line is one JSON object appended to ``var/logs/shadowdesk.jsonl``.
Correlation ids (``request_id`` now; ``run_id`` and ``session_id`` from later
milestones) are bound with :func:`structlog.contextvars.bind_contextvars` and
merged into every line emitted while they are bound.
"""

from __future__ import annotations

import atexit
from pathlib import Path
from typing import TextIO

import structlog

LOG_FILE_NAME = "shadowdesk.jsonl"

_log_stream: TextIO | None = None


def configure_logging(logs_dir: Path) -> Path:
    """Send structlog output to a JSON-lines file in ``logs_dir``; return the file path."""
    global _log_stream
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / LOG_FILE_NAME
    if _log_stream is not None and not _log_stream.closed:
        _log_stream.close()
    _log_stream = log_path.open("a", encoding="utf-8", buffering=1)  # line-buffered
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.dict_tracebacks,
            structlog.processors.JSONRenderer(),
        ],
        logger_factory=structlog.WriteLoggerFactory(file=_log_stream),
        cache_logger_on_first_use=False,
    )
    return log_path


@atexit.register
def _close_log_stream() -> None:
    if _log_stream is not None and not _log_stream.closed:
        _log_stream.close()


def get_logger(name: str) -> structlog.typing.FilteringBoundLogger:
    logger: structlog.typing.FilteringBoundLogger = structlog.get_logger(name)
    return logger
