"""Narrow scaffolding contract for an omitted Canvas HTML entrypoint."""

from __future__ import annotations

import re

# Only the canonical Canvas IDs and an explicit typed lookup from the entry source.
# Do not infer from arbitrary DOM IDs, rewrite user code, or replace supplied HTML.
_TYPED_LOOKUP = re.compile(
    r"^\s*(?:const|let|var)\s+[A-Za-z_$][\w$]*\s*=\s*document\.getElementById\(\s*(['\"])(game|game-canvas)\1\s*\)\s+as\s+HTMLCanvasElement\b",
    re.M,
)
_DYNAMIC = re.compile(r"document\.createElement\s*\(\s*(['\"])canvas\1\s*\)")
MARKER = 'data-gameforge-scaffold="typed-canvas"'


def materialize_typed_canvas(index_html: str, source_files: dict[str, str]) -> str:
    """Add one expected Canvas only if the omitted index has an unambiguous typed contract."""
    entry = source_files.get("src/main.ts", "") or source_files.get("src/main.js", "")
    # Exclude obvious comments. Only a declaration at line start qualifies.
    entry = re.sub(r"/\*.*?\*/", "", entry, flags=re.S)
    if _DYNAMIC.search(entry):
        return index_html
    ids = {m.group(2) for m in _TYPED_LOOKUP.finditer(entry)}
    if len(ids) != 1:
        return index_html
    target = next(iter(ids))
    marker = '<div id="root"></div>'
    if index_html.count(marker) != 1:
        return index_html
    return index_html.replace(
        marker, f'<div id="root"><canvas id="{target}" {MARKER}></canvas></div>', 1
    )
