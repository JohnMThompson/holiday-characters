"""Conservative, deterministic Christmas list intent recognition."""

import re
import unicodedata
from dataclasses import dataclass

from holiday_characters.storage import MEMORY_KEY_MAX_LENGTH
from holiday_characters.validation import contains_prohibited_language


@dataclass(frozen=True)
class ListIntent:
    action: str
    item: str | None = None


def _clean(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).strip()
    text = re.sub(r"\s+", " ", text)
    return text.strip(" \t\r\n.!?;,:")


_ADD = [
    re.compile(
        r"(?:i want|i'd like|i would like|i'd love|i would love) (?:a|an|the) (.+?) for christmas",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:please )?add (?:a|an|the) (.+?) to my christmas list", re.IGNORECASE
    ),
    re.compile(r"put (?:a|an|the) (.+?) on my christmas list", re.IGNORECASE),
]
_REMOVE = [
    re.compile(r"remove (?:the|a|an) (.+?) from my christmas list", re.IGNORECASE),
    re.compile(r"take (?:the|a|an) (.+?) off my (?:christmas )?list", re.IGNORECASE),
]
_READ = [
    re.compile(r"what(?:'s| is) on my christmas list", re.IGNORECASE),
    re.compile(r"can you read back my christmas list", re.IGNORECASE),
    re.compile(r"do you remember what i want for christmas", re.IGNORECASE),
    re.compile(r"what do i want for christmas", re.IGNORECASE),
    re.compile(r"what have i asked for this christmas", re.IGNORECASE),
    re.compile(r"what gifts are on my christmas list", re.IGNORECASE),
    re.compile(r"can you remind me what(?:'s| is) on my christmas list", re.IGNORECASE),
]
_UNSAFE = re.compile(
    r"\b(?:my friend|my brother|my sister|my child|my son|my daughter|"
    r"my mom|my mother|my dad|my father|if i|what if|imagine|suppose|"
    r"maybe|might|could|should|don't|do not|never|not|actually|"
    r"password|passcode|credit card|bank account|social security|"
    r"address|phone number|email|diagnosis|prescription)\b",
    re.IGNORECASE,
)
_BAD_ITEM = re.compile(
    r"\b(?:weapon|gun|bomb|drug|alcohol|cigarette|vape|knife|sexual)\b", re.IGNORECASE
)


def parse_intent(message: str) -> ListIntent | None:
    """Recognize only supported, single-operation Christmas list grammar."""
    text = _clean(message)
    if not text or len(text) > 240 or _UNSAFE.search(text) or '"' in text:
        return None
    # Apostrophes are needed for contractions; reject explicit quotation marks.
    if any(mark in text for mark in ("“", "”", "‘", "’", '"')):
        return None
    if contains_prohibited_language(text):
        return None
    matches = []
    for pattern in _READ:
        if pattern.fullmatch(text):
            matches.append(ListIntent("read"))
    for action, patterns in (("add", _ADD), ("remove", _REMOVE)):
        for pattern in patterns:
            match = pattern.fullmatch(text)
            if match:
                item = _clean(match.group(1))
                if (
                    not item
                    or len(item) > 100
                    or len(item.casefold()) > MEMORY_KEY_MAX_LENGTH
                    or _BAD_ITEM.search(item)
                ):
                    return None
                if re.match(r"^(?:no|not|never|without)\b", item, re.IGNORECASE):
                    return None
                if re.search(r"\b(?:and|also)\b", item, re.IGNORECASE):
                    return None
                matches.append(ListIntent(action, item))
    return matches[0] if len(matches) == 1 else None
