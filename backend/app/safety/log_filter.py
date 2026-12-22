"""A logging processor that masks phone numbers and emails in every log line.

The rule is to never log personal data; this catches the mistakes, including in exception
text from third-party code. It runs on our own events and on stdlib records alike.
"""

from collections.abc import MutableMapping
from typing import Any

from app.safety.pii import redact


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {key: _clean(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_clean(item) for item in value]
    return value


def redact_pii(
    _logger: Any, _method: str, event: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    for key, value in event.items():
        event[key] = _clean(value)
    return event
