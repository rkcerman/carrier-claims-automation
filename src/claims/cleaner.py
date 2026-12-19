"""Carrier-agnostic HTML5 cleanup for tracking pages."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup, Comment, Tag

MAX_RAW_HTML_BYTES = 256 * 1024  # 256 KB
MAX_CLEANED_CHARS = 16_000

_CHROME_TAGS = frozenset(
    {"script", "style", "noscript", "header", "footer", "nav", "aside", "form", "iframe", "template"}
)
_HIDDEN_STYLE_RE = re.compile(
    r"(?:display\s*:\s*none|visibility\s*:\s*hidden)",
    re.IGNORECASE,
)


def _is_hidden_tag(tag: Tag) -> bool:
    if tag.has_attr("hidden"):
        return True
    style = tag.get("style")
    if isinstance(style, str) and _HIDDEN_STYLE_RE.search(style):
        return True
    return False


def clean_tracking_html(
    raw_html: str,
    *,
    max_raw_bytes: int = MAX_RAW_HTML_BYTES,
    max_cleaned_chars: int = MAX_CLEANED_CHARS,
) -> str:
    """Strip HTML5 chrome and hidden noise while keeping <main> and inline <svg>.

    No carrier-specific selectors or class-name blacklists are used so the reader
    stays carrier-agnostic. Full inline <svg> subtrees (including <circle fill=...>
    and <text> nodes) are preserved for SVG-based status timelines (e.g. Doručto).
    """
    encoded_len = len(raw_html.encode("utf-8"))
    if encoded_len > max_raw_bytes:
        raise ValueError(
            f"Raw HTML exceeds size cap ({encoded_len} bytes > {max_raw_bytes} bytes)"
        )

    soup = BeautifulSoup(raw_html, "html.parser")

    # Remove HTML comments anywhere in the document.
    for comment in list(soup.find_all(string=lambda node: isinstance(node, Comment))):
        comment.extract()

    # Remove chrome / embedded / template tags.
    for tag in list(soup.find_all(_CHROME_TAGS)):
        tag.decompose()

    # Remove explicitly hidden elements (guarding against decomposed descendants).
    for tag in list(soup.find_all(True)):
        if tag.decomposed:
            continue
        if _is_hidden_tag(tag):
            tag.decompose()

    root = soup.find("main") or soup.find("body") or soup
    cleaned = str(root).strip()
    # Collapse excess blank lines without disturbing inline SVG structure or attributes.
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)

    if len(cleaned) > max_cleaned_chars:
        raise ValueError(
            f"Cleaned HTML exceeds length cap ({len(cleaned)} chars > {max_cleaned_chars} chars)"
        )
    return cleaned
