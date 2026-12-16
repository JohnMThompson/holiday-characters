"""Santa's deliberately small, exact emoji allowlist.

No Unicode normalization is performed. Only the listed code-point sequences
survive; variation selectors, modifiers, flags, keycaps, tag sequences, and
ZWJ composites are treated as one emoji sequence and removed unless the whole
sequence is allowlisted. Detection uses Unicode pictograph blocks and known
BMP emoji-capable ranges rather than a complete versioned Emoji property
database; newly assigned emoji may need a range update.
"""

import re

SANTA_EMOJI_ALLOWLIST = (
    "🎄",
    "🎅",
    "🤶",
    "🎁",
    "❄️",
    "☃️",
    "⛄",
    "🦌",
    "🔔",
    "🕯️",
    "🧦",
    "🍪",
    "🥛",
    "🔥",
    "🛷",
    "✨",
    "🌟",
    "🌙",
    "😊",
    "😉",
    "😄",
    "❤️",
    "👋",
)
_ALLOWED = frozenset(SANTA_EMOJI_ALLOWLIST)

_EMOJI_BASE_RANGES = (
    (0x1F000, 0x1FAFF),
    (0x2300, 0x23FF),
    (0x2600, 0x27BF),
    (0x2B00, 0x2BFF),
)
_TEXT_DEFAULT_EMOJI_BASES = frozenset(
    {0x00A9, 0x00AE, 0x203C, 0x2049, 0x2122, 0x2139, 0x3030, 0x303D, 0x3297, 0x3299}
)
_REGIONAL_INDICATORS = range(0x1F1E6, 0x1F200)
_EMOJI_MODIFIERS = range(0x1F3FB, 0x1F400)
_VARIATION_SELECTORS = range(0xFE00, 0xFE10)
_EMOJI_TAGS = range(0xE0020, 0xE0080)
_KEYCAP_BASES = frozenset("#*0123456789")
_KEYCAP_MARK = "\u20e3"
_ZWJ = "\u200d"


def _is_emoji_base(text: str, index: int) -> bool:
    codepoint = ord(text[index])
    if codepoint in _TEXT_DEFAULT_EMOJI_BASES:
        return index + 1 < len(text) and text[index + 1] == "\ufe0f"
    return any(start <= codepoint <= end for start, end in _EMOJI_BASE_RANGES)


def _is_component(character: str) -> bool:
    codepoint = ord(character)
    return (
        codepoint in _VARIATION_SELECTORS
        or codepoint in _EMOJI_MODIFIERS
        or codepoint in _EMOJI_TAGS
    )


def _consume_emoji_component(text: str, index: int) -> int:
    """Return the end of one emoji base and its presentation components."""
    index += 1
    while index < len(text) and _is_component(text[index]):
        index += 1
    return index


def _consume_emoji_sequence(text: str, start: int) -> int:
    """Return the end of one emoji, flag, or pictographic ZWJ sequence."""
    codepoint = ord(text[start])
    if codepoint in _REGIONAL_INDICATORS:
        end = start + 1
        if end < len(text) and ord(text[end]) in _REGIONAL_INDICATORS:
            end += 1
        return end

    end = _consume_emoji_component(text, start)
    while end < len(text) and text[end] == _ZWJ:
        end += 1
        if end < len(text) and _is_emoji_base(text, end):
            end = _consume_emoji_component(text, end)
            continue
        # Include a dangling joiner so stripping its preceding emoji cannot
        # leave an orphan format character behind.
        break
    return end


def _keycap_end(text: str, start: int) -> int | None:
    if text[start] not in _KEYCAP_BASES:
        return None
    end = start + 1
    if end < len(text) and text[end] == "\ufe0f":
        end += 1
    return end + 1 if end < len(text) and text[end] == _KEYCAP_MARK else None


def filter_unapproved_santa_emoji(text: str) -> tuple[str, int]:
    """Remove unsupported emoji sequences and return the number removed.

    Allowlist matching is exact: no NFC/NFKC normalization or sequence
    rewriting can turn a disallowed composite into an approved emoji.
    """
    kept = []
    removed = 0
    index = 0
    while index < len(text):
        character = text[index]
        codepoint = ord(character)

        keycap_end = _keycap_end(text, index)
        if keycap_end is not None:
            index = keycap_end
            removed += 1
            continue

        if codepoint in _REGIONAL_INDICATORS or _is_emoji_base(text, index):
            end = _consume_emoji_sequence(text, index)
            sequence = text[index:end]
            if sequence in _ALLOWED:
                kept.append(sequence)
            else:
                removed += 1
            index = end
            continue

        if (
            codepoint in _VARIATION_SELECTORS
            or codepoint in _EMOJI_MODIFIERS
            or codepoint in _EMOJI_TAGS
            or character == _KEYCAP_MARK
        ):
            index += 1
            removed += 1
            continue

        if character == _ZWJ:
            previous_is_emoji = index > 0 and _is_emoji_base(text, index - 1)
            next_is_emoji = index + 1 < len(text) and _is_emoji_base(text, index + 1)
            if previous_is_emoji or next_is_emoji:
                index += 1
                removed += 1
                continue

        kept.append(character)
        index += 1

    cleaned = "".join(kept)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"[ \t]+([,.;:!?])", r"\1", cleaned)
    return cleaned.strip(), removed


def strip_unapproved_santa_emoji(text: str) -> str:
    """Remove unsupported emoji while preserving ordinary text."""
    return filter_unapproved_santa_emoji(text)[0]
