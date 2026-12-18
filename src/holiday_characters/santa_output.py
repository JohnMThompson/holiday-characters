"""Small character-specific cleanup for clear leading stage directions."""

import re
import unicodedata

_LEADING_PARENTHETICAL = re.compile(r"^\s*\(([^()\n]{1,100})\)\s*")
_STAGE_ACTIONS = frozenset(
    {
        "chuckle",
        "chuckles",
        "laugh",
        "laughs",
        "laughter",
        "sigh",
        "sighs",
        "pause",
        "smile",
        "smiles",
        "grin",
        "grins",
        "wink",
        "winks",
        "nod",
        "nods",
        "twinkle",
        "tone",
        "sound",
        "moment",
    }
)
_STAGE_ADJECTIVES = frozenset(
    {
        "amused",
        "appreciative",
        "brief",
        "contented",
        "delighted",
        "gentle",
        "hearty",
        "quiet",
        "reflective",
        "sincere",
        "slight",
        "small",
        "soft",
        "thoughtful",
        "warm",
        "wistful",
        "quick",
        "almost",
    }
)


def _is_clear_stage_direction(content: str) -> bool:
    words = re.findall(r"[a-z]+", content.casefold())
    if not words or len(words) > 14:
        return False
    if words[0] in {"he", "she", "santa"}:
        return len(words) > 1 and words[1] in _STAGE_ACTIONS
    if words[0] in _STAGE_ACTIONS:
        return True
    if words[0] not in {"a", "an"}:
        return False

    index = 1
    while index < len(words) and words[index] in _STAGE_ADJECTIVES:
        index += 1
    if index < len(words) and words[index] in _STAGE_ACTIONS:
        return True
    return words[1:] == ["hearty", "ho", "ho", "ho"]


def strip_leading_santa_stage_direction(text: str) -> tuple[str, int]:
    """Remove one clearly theatrical leading parenthesis, never inline prose."""
    match = _LEADING_PARENTHETICAL.match(text)
    if match and _is_clear_stage_direction(match.group(1)):
        return text[match.end() :].lstrip(), 1
    return text.strip(), 0


def has_letter_or_number(text: str) -> bool:
    """Return whether text contains language or a number, not only emoji/punct."""
    return any(unicodedata.category(character)[0] in {"L", "N"} for character in text)
