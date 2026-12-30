"""Terminal styling for help. It adds color to plain help text and never changes the layout."""

from __future__ import annotations

import os
import re

from .colors import NAMED_COLORS

_SWATCHES = {**NAMED_COLORS, "warm": (255, 170, 85), "neutral": (255, 222, 180), "cool": (195, 220, 255)}
_BANNER_STOPS = ((255, 70, 60), (255, 160, 0), (240, 220, 40), (50, 210, 110), (40, 170, 255), (150, 90, 255), (255, 70, 170))
_BANNER_WIDTH = 72

_COMMAND = re.compile(r"(?<![\w-])cync((?: [^\s,)`]+)+)")
_ROW = re.compile(r"( +)(\S+(?: \S+)*)(?=  |$)")
_SWATCH_CELL = re.compile(rf"   ({'|'.join(map(re.escape, _SWATCHES))})(?=  |$)")


def enabled(stream) -> bool:
    return (bool(getattr(stream, "isatty", lambda: False)())
            and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb")


def _foreground(rgb: tuple[int, int, int]) -> str:
    if os.environ.get("COLORTERM") in {"truecolor", "24bit"}:
        return "38;2;" + ";".join(map(str, rgb))
    # Older macOS Terminal versions have only the 256-color palette.
    red, green, blue = (0 if c < 48 else 1 if c < 115 else (c - 35) // 40 for c in rgb)
    return f"38;5;{16 + 36 * red + 6 * green + blue}"


def _wrap(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m"


def _word(word: str) -> str:
    """Bold a command word; a color is shown in that color, lightened if it is too dark to read."""
    name = word.strip("'").lower()
    if re.fullmatch(r"#[0-9a-f]{6}", name):
        rgb = tuple(int(name[i:i + 2], 16) for i in (1, 3, 5))
    elif name in _SWATCHES and name != "white":
        rgb = _SWATCHES[name]
    else:
        return _wrap(word, "1")
    if 0.3 * rgb[0] + 0.59 * rgb[1] + 0.11 * rgb[2] < 100:
        rgb = tuple(c + (255 - c) // 3 for c in rgb)
    return _wrap(word, "1;" + _foreground(rgb))


def _command(match: re.Match) -> str:
    return _wrap("cync", "2") + " " + " ".join(map(_word, match[1].split()))


def _banner() -> str:
    cells = []
    for index in range(_BANNER_WIDTH):
        position = index / (_BANNER_WIDTH - 1) * (len(_BANNER_STOPS) - 1)
        left = min(int(position), len(_BANNER_STOPS) - 2)
        part = position - left
        rgb = tuple(round(a + (b - a) * part) for a, b in zip(_BANNER_STOPS[left], _BANNER_STOPS[left + 1]))
        cells.append(f"\033[{_foreground(rgb)}m━")
    return "".join(cells) + "\033[0m"


def paint(text: str, *, banner: bool = False) -> str:
    """Color headings, commands, options, and color names in plain help text."""
    lines = text.splitlines()
    painted = []
    for index, line in enumerate(lines):
        following = lines[index + 1] if index + 1 < len(lines) else ""
        if line.startswith("usage: "):
            line = _wrap("usage:", "2") + line[6:]
        elif line and not line.startswith(" ") and following.startswith("  "):
            line = _wrap(line, "1;36")
        elif re.match(r" {3}\S", line) and _SWATCH_CELL.search(line):
            line = _SWATCH_CELL.sub(lambda m: _wrap("██", _foreground(_SWATCHES[m[1]])) + " " + m[1], line)
        elif _COMMAND.search(line):
            line = _COMMAND.sub(_command, line)
        elif (row := _ROW.match(line)) and row.end() < len(line):
            line = row[1] + _wrap(row[2], "1") + line[row.end():]
        painted.append(line)
    if banner:
        painted.insert(1, _banner())
    return "\n".join(painted) + "\n"
