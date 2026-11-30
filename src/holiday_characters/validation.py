"""Preliminary lexical output checks; this is not comprehensive moderation."""

import re
import unicodedata

# Maintainable starter list. Keep entries as lexical tokens/phrases so ordinary
# words containing the same letters (for example, "assistant") are not rejected.
PROHIBITED_TERMS = frozenset(
    [
        "fuck",
        "fucking",
        "fucked",
        "motherfucker",
        "shit",
        "bullshit",
        "piss",
        "bastard",
        "bitch",
        "asshole",
        "ass",
        "dick",
        "cock",
        "pussy",
        "cunt",
        "slut",
        "whore",
        "fag",
        "faggot",
        "nigger",
        "nigga",
        "kike",
        "chink",
        "spic",
        "retard",
        "retarded",
        "dyke",
        "cracker",
        "wetback",
        "cuntbag",
    ]
)


def normalize_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(re.findall(r"[^\W_]+", normalized, flags=re.UNICODE))


def contains_prohibited_language(text: str) -> bool:
    words = set(normalize_text(text).split())
    return bool(words & PROHIBITED_TERMS)


def is_valid_response(text: str) -> bool:
    return bool(text.strip()) and not contains_prohibited_language(text)
