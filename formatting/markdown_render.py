"""Convert a tight Markdown subset into HTML.

The Narrator is instructed to emit only this subset:

- ``**bold**``           — emphasis on names, key items, critical events
- ``*italic*`` / ``_italic_`` — atmosphere, sounds, inner thoughts
- ```` `code` ````       — short written text the player reads
- Blank lines separate paragraphs

Anything else is treated as literal text.
"""

from __future__ import annotations

import re
from html import escape

_CODE_SPAN_RE = re.compile(r"`([^`\n]+)`")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*", re.DOTALL)
_ITALIC_STAR_RE = re.compile(r"(?<!\*)\*(?!\s)([^*\n]+?)(?<!\s)\*(?!\*)")
_ITALIC_UNDER_RE = re.compile(r"(?<![A-Za-z0-9_])_(?!\s)([^_\n]+?)(?<!\s)_(?![A-Za-z0-9_])")
_PARAGRAPH_SPLIT_RE = re.compile(r"\n\s*\n")


def to_html(md: str) -> str:
    """Render Markdown into standalone HTML with <p> paragraphs."""
    if not md:
        return ""
    paragraphs = (para.strip() for para in _PARAGRAPH_SPLIT_RE.split(md.strip()))
    return "\n".join(f"<p>{_render_inline(para)}</p>" for para in paragraphs if para)


def _render_inline(chunk: str) -> str:
    """Escape ``chunk`` and wrap its code, bold and italic spans in HTML tags."""
    parts: list[str] = []
    # Splitting on a capturing group puts the code bodies at odd positions.
    for index, body in enumerate(_CODE_SPAN_RE.split(chunk)):
        escaped = escape(body, quote=False)
        if index % 2:
            parts.append(f"<code>{escaped}</code>")
            continue
        escaped = _BOLD_RE.sub(r"<strong>\1</strong>", escaped)
        escaped = _ITALIC_STAR_RE.sub(r"<em>\1</em>", escaped)
        parts.append(_ITALIC_UNDER_RE.sub(r"<em>\1</em>", escaped))
    return "".join(parts)
