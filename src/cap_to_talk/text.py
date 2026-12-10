"""Text cleanup used immediately before desktop insertion."""

from __future__ import annotations

_REPLACEMENTS = {
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2013": "-",
    "\u2014": "-",
    "\u2026": "...",
    "\u00a0": " ",
}


def normalize_for_typing(text: str) -> str:
    """Normalize typography and put the text on one line.

    Typing a line break would press Enter, which sends a chat message or runs
    a terminal command, so line breaks and tabs become single spaces.
    """
    for old, new in _REPLACEMENTS.items():
        text = text.replace(old, new)
    return " ".join(text.split())


def strip_wrapping_quotes(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
        return text[1:-1].strip()
    return text
