"""Unit tests for generic HTML5 cleaner including inline SVG preservation."""

from __future__ import annotations

from pathlib import Path

import pytest

from claims.cleaner import clean_tracking_html

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "tracking"


def test_strips_chrome_comments_and_hidden_elements() -> None:
    raw = """<!doctype html>
    <html><head><style>.x{color:red}</style><script>alert(1)</script></head>
    <body>
      <header><nav><a href="/">Home</a></nav></header>
      <aside>Sidebar promo</aside>
      <main>
        <!-- secret injection comment -->
        <p>Visible status</p>
        <div class="hero-ad">Kept because no class blacklist</div>
        <div hidden>Hidden attr text</div>
        <span style="display: none;">Inline hidden</span>
        <span style="visibility:hidden">Inline visibility hidden</span>
        <iframe src="https://evil.example"></iframe>
        <template><p>Template noise</p></template>
        <form><input name="x"/></form>
        <noscript>Enable JS</noscript>
      </main>
      <footer>Copyright</footer>
    </body></html>"""

    cleaned = clean_tracking_html(raw)
    assert "Visible status" in cleaned
    assert "hero-ad" in cleaned
    for forbidden in (
        "alert(1)", "color:red", "Home", "Sidebar promo", "secret injection",
        "Hidden attr text", "Inline hidden", "Inline visibility hidden",
        "evil.example", "Template noise", "<form", "Enable JS", "Copyright",
    ):
        assert forbidden not in cleaned


def test_preserves_doructo_inline_svg_timeline() -> None:
    raw = (DATA_DIR / "DT9100112.html").read_text(encoding="utf-8")
    cleaned = clean_tracking_html(raw)
    assert "<svg" in cleaned
    assert 'aria-label="Průběh zásilky"' in cleaned
    assert 'fill="#00a86b"' in cleaned
    assert "U kurýra" in cleaned
    assert "Doručto s.r.o." not in cleaned  # footer stripped


def test_enforces_raw_size_and_cleaned_length_caps() -> None:
    with pytest.raises(ValueError, match="size cap"):
        clean_tracking_html("<main>" + ("x" * 300_000) + "</main>", max_raw_bytes=256 * 1024)

    with pytest.raises(ValueError, match="length cap"):
        clean_tracking_html("<main>" + ("a" * 20_000) + "</main>", max_cleaned_chars=1000)
