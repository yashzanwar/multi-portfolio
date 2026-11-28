"""Structured logging with a redaction filter for broker credentials."""

import logging
import re
import sys
from collections.abc import MutableMapping
from typing import Any

import structlog

_SENSITIVE_KEYS = (
    "access_token",
    "jwtToken",
    "feedToken",
    "refreshToken",
    "api_secret",
    "api_key",
    "totp",
    "checksum",
    "password",
    "authorization",
    "client_secret",
    "request_token",
)

_SENSITIVE_PATTERN = re.compile(
    r"(" + "|".join(re.escape(k) for k in _SENSITIVE_KEYS) + r")([\"'\s:=]+)([^\s,\"'}]+)",
    re.IGNORECASE,
)


class RedactionFilter(logging.Filter):
    """Strip token material from every log record before it is emitted."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            record.msg = self._redact(str(record.msg))
            record.args = tuple(
                self._redact(str(arg)) if isinstance(arg, str) else arg for arg in record.args
            )
        else:
            record.msg = self._redact(str(record.msg))
        return True

    @staticmethod
    def _redact(text: str) -> str:
        return _SENSITIVE_PATTERN.sub(lambda m: f"{m.group(1)}{m.group(2)}<redacted>", text)


def _redact_event_dict(
    logger: Any, method: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    """structlog processor: redact sensitive values in the event and kwargs."""
    for key in list(event_dict):
        value = event_dict[key]
        if key.lower() in _SENSITIVE_KEYS:
            event_dict[key] = "<redacted>"
        elif isinstance(value, str):
            event_dict[key] = RedactionFilter._redact(value)
    return event_dict


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(RedactionFilter())

    logging.basicConfig(level=level, handlers=[handler], force=True)

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            _redact_event_dict,
            structlog.dev.ConsoleRenderer()
            if sys.stderr.isatty()
            else structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(getattr(logging, level)),
        logger_factory=structlog.PrintLoggerFactory(sys.stdout),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> Any:
    return structlog.get_logger(name)
