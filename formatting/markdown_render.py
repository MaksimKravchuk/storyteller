"""Convert a tight Markdown subset into HTML.

The Narrator is instructed to emit only this subset:

- ``**bold**``           — emphasis on names, key items, critical events
- ``*italic*`` / ``_italic_`` — atmosphere, sounds, inner thoughts
- ```` `code` ````       — short written text the player reads
- Blank lines separate paragraphs

Anything else is treated as literal text. The converter is deterministic and
has no external dependencies.
"""

from __future__ import annotations

import re
from html import escape

_CODE_SPAN_RE = re.compile(r"`([^`\n]+)`")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*", re.DOTALL)
_ITALIC_STAR_RE = re.compile(r"(?<!\*)\*(?!\s)([^*\n]+?)(?<!\s)\*(?!\*)")
_ITALIC_UNDER_RE = re.compile(r"(?<![A-Za-z0-9_])_(?!\s)([^_\n]+?)(?<!\s)_(?![A-Za-z0-9_])")
_PARAGRAPH_SPLIT_RE = re.compile(r"\n\s*\n")

_KIND_TEXT = "text"
_KIND_CODE = "code"


def to_html(md: str) -> str:
    """Render Markdown into standalone HTML with <p> paragraphs."""
    if not md:
        return ""
    paragraphs = (para.strip() for para in _PARAGRAPH_SPLIT_RE.split(md.strip()))
    return "\n".join("<p>{0}</p>".format(_render_inline(para)) for para in paragraphs if para)


def _render_inline(chunk: str) -> str:
    """Escape ``chunk`` and wrap its code, bold and italic spans in HTML tags."""
    parts: list[str] = []
    for kind, body in _split_code_spans(chunk):
        escaped = escape(body, quote=False)
        if kind == _KIND_CODE:
            parts.append("<code>{0}</code>".format(escaped))
            continue
        escaped = _BOLD_RE.sub(r"<strong>\1</strong>", escaped)
        escaped = _ITALIC_STAR_RE.sub(r"<em>\1</em>", escaped)
        escaped = _ITALIC_UNDER_RE.sub(r"<em>\1</em>", escaped)
        parts.append(escaped)
    return "".join(parts)


def _split_code_spans(chunk: str) -> list[tuple[str, str]]:
    """Split ``chunk`` into ``(kind, body)`` segments around code spans."""
    segments: list[tuple[str, str]] = []
    cursor = 0
    for match in _CODE_SPAN_RE.finditer(chunk):
        segments.append((_KIND_TEXT, chunk[cursor : match.start()]))
        segments.append((_KIND_CODE, match.group(1)))
        cursor = match.end()
    segments.append((_KIND_TEXT, chunk[cursor:]))
    return segments
