"""The page's colours stay readable: every text colour on the backgrounds it is used on passes
WCAG AA (4.5:1), in the dark theme and in the light one. The pairs mirror styles.css."""

import re
from pathlib import Path

import pytest

CSS = (Path(__file__).parents[1] / "src/sextant/web/static/styles.css").read_text(encoding="utf-8")
AA_TEXT = 4.5
AA_UI = 3.0  # the focus ring and other non-text marks

# (text colour, background) as they appear in the stylesheet.
TEXT_PAIRS = [
    *[(fg, bg) for fg in ("text", "text-2", "text-3", "signal") for bg in ("bg", "bg-2")],
    ("text", "bg-3"),
    ("on-signal", "signal-fill"),
    ("alto", "alto-bg"),
    ("duda", "duda-bg"),
    ("legit", "legit-bg"),
    ("bajo", "bajo-bg"),
    ("ok", "legit-bg"),
    *[("text", bg) for bg in ("alto-bg", "duda-bg", "legit-bg", "bajo-bg")],
    *[(fg, "bg-2") for fg in ("alto", "duda", "legit", "ok", "bad")],
    ("add", "add-bg"),
    ("del", "del-bg"),
    ("text-3", "bg"),
]
UI_PAIRS = [("focus", "bg"), ("focus", "bg-2")]


def themes() -> dict[str, dict[str, str]]:
    dark_block = re.search(r":root\s*{(.*?)}", CSS, re.DOTALL).group(1)
    light_block = re.search(
        r"prefers-color-scheme:\s*light\)\s*{\s*:root\s*{(.*?)}", CSS, re.DOTALL
    ).group(1)

    def tokens(block: str) -> dict[str, str]:
        return dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", block))

    dark = tokens(dark_block)
    return {"oscuro": dark, "claro": dark | tokens(light_block)}


def luminance(hex_colour: str) -> float:
    channels = [int(hex_colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize("theme", ["oscuro", "claro"])
def test_text_colours_pass_aa(theme):
    colours = themes()[theme]
    failing = [
        f"{fg} sobre {bg}: {contrast(colours[fg], colours[bg]):.2f}"
        for fg, bg in TEXT_PAIRS
        if contrast(colours[fg], colours[bg]) < AA_TEXT
    ]
    assert failing == []


@pytest.mark.parametrize("theme", ["oscuro", "claro"])
def test_the_focus_ring_is_visible(theme):
    colours = themes()[theme]
    assert all(contrast(colours[fg], colours[bg]) >= AA_UI for fg, bg in UI_PAIRS)


def test_the_known_ratio():
    assert round(contrast("#000000", "#ffffff"), 1) == 21.0
