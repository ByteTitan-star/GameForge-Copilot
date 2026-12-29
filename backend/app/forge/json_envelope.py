"""Shared, deliberately narrow Markdown fence handling for code JSON.

Unwrapping is not schema validation. Keep the existing parser recovery behavior
while letting continuation require a complete wrapper and strictly decoded JSON.
"""
from __future__ import annotations

import json
from typing import Any


def split_code_fence(raw: str) -> tuple[str, bool, bool]:
    """Return (body, fenced, complete_fence), matching the legacy parser split."""
    text = raw.strip()
    if not text.startswith("```"):
        return text, False, False
    first = text.find("\n")
    text = text[first + 1 :] if first >= 0 else text[3:]
    closed = text.rstrip().endswith("```")
    if closed:
        text = text.rstrip()[:-3].rstrip()
    return text, True, closed


def complete_json_object(raw: str) -> dict[str, Any] | None:
    """Strictly decode a whole plain/fenced JSON object, not a substring.

    A valid empty/invalid-schema object is structurally complete. The existing
    project parser, path checks, build and QA remain responsible for validity.
    """
    body, fenced, closed = split_code_fence(raw)
    if fenced and not closed:
        return None
    if not body.lstrip().startswith("{"):
        return None
    try:
        value = json.loads(body)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None
