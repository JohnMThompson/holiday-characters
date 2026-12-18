import pytest

from holiday_characters.emoji_filter import (
    SANTA_EMOJI_ALLOWLIST,
    filter_unapproved_santa_emoji,
    strip_unapproved_santa_emoji,
)


@pytest.mark.parametrize("emoji", SANTA_EMOJI_ALLOWLIST)
def test_exact_allowlisted_emoji_sequences_are_preserved(emoji):
    assert strip_unapproved_santa_emoji(f"Merry {emoji} Christmas!") == (
        f"Merry {emoji} Christmas!"
    )


def test_allowlist_has_exactly_the_approved_23_sequences():
    assert len(SANTA_EMOJI_ALLOWLIST) == 23
    assert len(set(SANTA_EMOJI_ALLOWLIST)) == 23


def test_unsupported_symbols_and_multicodepoint_sequences_are_removed_whole():
    reply = "A💀|B👨‍👩‍👧‍👦|C🇺🇸|D1️⃣|E👍🏽|F"

    assert strip_unapproved_santa_emoji(reply) == "A|B|C|D|E|F"


def test_disallowed_composite_does_not_leak_approved_components():
    reply = "x❤️‍🔥y"

    assert strip_unapproved_santa_emoji(reply) == "xy"


def test_variation_selectors_are_matched_exactly_without_rewriting():
    assert strip_unapproved_santa_emoji("☃️|❤️|❄️") == "☃️|❤️|❄️"
    assert strip_unapproved_santa_emoji("☃︎|❤︎|❄︎") == "||"
    assert strip_unapproved_santa_emoji("© and ©️") == "© and"


def test_ordinary_unicode_punctuation_numbers_and_nonlatin_text_are_kept():
    text = "Café — 123! Привет, مرحبًا؛ 你好。नमस्ते। क्‍ष"

    assert strip_unapproved_santa_emoji(text) == text


def test_allowed_and_disallowed_emoji_can_be_mixed_with_text():
    assert strip_unapproved_santa_emoji("Merry 你好, Zoë! 🦌💀🎅") == (
        "Merry 你好, Zoë! 🦌🎅"
    )


def test_filter_reports_removed_sequences_and_preserves_allowed_sequences():
    text, removed = filter_unapproved_santa_emoji("Ho ho! 💀 🎅")

    assert text == "Ho ho! 🎅"
    assert removed == 1


def test_orphan_emoji_components_are_removed_without_stripping_script_joiners():
    text = "A\ufe0f B\u200d क्‍ष"

    assert strip_unapproved_santa_emoji(text) == "A B\u200d क्‍ष"
