"""The order-free words shared by `cync red 40`, `cync set ...`, and `cync fade ...`."""

from __future__ import annotations

import difflib
import re
from typing import Any

from .colors import NAMED_COLORS, parse_percent, parse_rgb

# Tunable-white tone: 0 is the bulb's warmest white and 100 its coolest.
WHITE_TONES = {"warm": 0, "warm-white": 0, "white": 50, "neutral": 50, "neutral-white": 50,
               "cool": 100, "cool-white": 100}
STEPS = {"brighter": 20, "up": 20, "dimmer": -20, "down": -20}
DURATION_UNITS = {"s": 1.0, "m": 60.0, "h": 3600.0}

_LABELS = {"on": "power", "brightness": "brightness", "look": "color", "duration": "time"}


def is_number(value: str) -> bool:
    try:
        float(value)
        return True
    except ValueError:
        return False


def is_step(token: str) -> bool:
    return bool(re.fullmatch(r"[+-]\d+(\.\d+)?%?", token)) or token.lower() in STEPS


def is_duration(token: str) -> bool:
    return token[-1:].lower() in DURATION_UNITS and is_number(token[:-1])


def parse_duration(value: str) -> float:
    """Read a fade duration in seconds. Accepts 8, 30s, 5m, or 1.5m."""
    text = value.strip().lower()
    multiplier = DURATION_UNITS.get(text[-1:], 1.0)
    if text[-1:] in DURATION_UNITS:
        text = text[:-1].strip()
    if not is_number(text):
        raise ValueError("fade duration must be a number of seconds, or a value with s, m, or h, such as 8, 30s, 5m, or 1.5m")
    result = float(text) * multiplier
    if not 0.2 <= result <= 600:
        raise ValueError("fade duration must be from 0.2 to 600 seconds (10 minutes)")
    return result


def _parse_word(token: str) -> tuple[str, dict[str, Any]] | None:
    """Return (kind, settings) for one word, or None when it is not a light setting."""
    word = token.lower()
    if word in {"on", "off"}:
        return "on", {"on": word == "on"}
    if is_step(token):
        step = STEPS.get(word)
        if step is None:
            step = (-1 if token[0] == "-" else 1) * parse_percent(token[1:], name="brightness step")
        return "brightness", {"brightness_step": step}
    if is_number(token.removesuffix("%")):
        return "brightness", {"brightness": parse_percent(token, name="brightness")}
    if is_duration(token):
        return "duration", {"duration": parse_duration(token)}
    if word in WHITE_TONES:
        return "look", {"white": WHITE_TONES[word]}
    try:
        return "look", {"rgb": list(parse_rgb(token))}
    except ValueError:
        return None


def _join_words(tokens: list[str]) -> list[str]:
    """Read `warm white` as one word, like `warm-white`."""
    joined: list[str] = []
    for token in tokens:
        if joined and token.lower() == "white" and f"{joined[-1].lower()}-white" in WHITE_TONES:
            joined[-1] += "-" + token
        else:
            joined.append(token)
    return joined


def is_setting(token: str) -> bool:
    try:
        return _parse_word(token) is not None
    except ValueError:
        return True  # A recognizable word with an out-of-range value.


def suggest(token: str, extra: list[str]) -> str:
    words = [*NAMED_COLORS, *WHITE_TONES, *STEPS, "on", "off", *extra]
    match = difflib.get_close_matches(token.lower(), words, n=1, cutoff=0.7)
    return f"; did you mean `{match[0]}`?" if match else ""


def parse_settings(tokens: list[str], *, fade: bool = False) -> dict[str, Any]:
    """Combine words in any order. A fade reads its second bare number as seconds."""
    seen: dict[str, str] = {}
    values: dict[str, Any] = {}
    for token in _join_words(tokens):
        if fade and "brightness" in seen and "duration" not in seen and is_number(token) and not is_step(token):
            parsed = ("duration", {"duration": parse_duration(token)})
        else:
            parsed = _parse_word(token)
        if parsed is None:
            raise ValueError(f"Unknown color or setting {token!r}{suggest(token, [])}")
        kind, settings = parsed
        if kind in seen:
            raise ValueError(f"Choose one {_LABELS[kind]}: got both {seen[kind]!r} and {token!r}")
        seen[kind] = token
        values.update(settings)
    return values
