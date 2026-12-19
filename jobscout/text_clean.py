"""HTML/text cleanup for job descriptions (stdlib only)."""

import html
import re

_SCRIPT_STYLE_RE = re.compile(
    r"<(script|style)\b[^>]*>.*?</\1\s*>", re.IGNORECASE | re.DOTALL
)
_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_HEADING_RE = re.compile(r"</?h[1-6]\b[^>]*>", re.IGNORECASE)
_LI_OPEN_RE = re.compile(r"<li\b[^>]*>", re.IGNORECASE)
_LI_CLOSE_RE = re.compile(r"</li\s*>", re.IGNORECASE)
_BLOCK_RE = re.compile(
    r"</?(?:p|div|section|article|header|footer|blockquote|table|tr|ul|ol)\b[^>]*>",
    re.IGNORECASE,
)
_TAG_RE = re.compile(r"<[^>]*>")
_INLINE_WS_RE = re.compile(r"[ \t\f\v]+")
_BLANK_LINES_RE = re.compile(r"\n{3,}")


_MOJIBAKE_MAP = (
    ("â€™", "'"),
    ("â€˜", "'"),
    ("â€œ", '"'),
    ("â€\x9d", '"'),
    ("â€”", "—"),
    ("â€“", "–"),
    ("â€¢", "•"),
    ("â€¦", "…"),
    ("Â ", " "),
)


def _fix_mojibake(text):
    """Fix common UTF-8-decoded-as-cp1252 sequences in legacy stored text."""
    for bad, good in _MOJIBAKE_MAP:
        if bad in text:
            text = text.replace(bad, good)
    return text


def _unescape_stable(text, passes=3):
    """Undo single- and multi-encoded entities (&amp;nbsp; -> &nbsp; -> space)."""
    for _ in range(passes):
        unescaped = html.unescape(text)
        if unescaped == text:
            break
        text = unescaped
    return text


def clean_job_description(raw, max_chars=4000):
    """Return readable plain text from (possibly double-encoded) HTML."""
    text = str(raw or "")
    text = _unescape_stable(text)
    text = _fix_mojibake(text)

    # Remove script/style blocks, including their inner text.
    text = _SCRIPT_STYLE_RE.sub(" ", text)

    # Convert structural tags to line breaks / bullets before stripping tags.
    text = _BR_RE.sub("\n", text)
    text = _HEADING_RE.sub("\n", text)
    text = _LI_OPEN_RE.sub("\n• ", text)
    text = _LI_CLOSE_RE.sub("\n", text)
    text = _BLOCK_RE.sub("\n", text)

    text = _TAG_RE.sub(" ", text)
    text = text.replace("\xa0", " ").replace("\u200b", "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    lines = [_INLINE_WS_RE.sub(" ", line).strip() for line in text.split("\n")]
    text = _BLANK_LINES_RE.sub("\n\n", "\n".join(lines)).strip()

    try:
        limit = max(0, int(max_chars))
    except (TypeError, ValueError):
        limit = 4000
    if len(text) > limit:
        clipped = text[:limit]
        cut = clipped.rfind(" ")
        if cut > limit * 0.6:
            clipped = clipped[:cut]
        text = clipped.rstrip()
    return text
