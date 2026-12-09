"""Conservative lexical guard for generated claims of persistent memory changes."""

import re

_LIST_REFERENCE = re.compile(
    r"\b(?:your|the)\s+(?:current\s+)?(?:christmas\s+)?(?:wish\s+)?list\b",
    re.IGNORECASE,
)
_LIST_ACTION = re.compile(
    r"\b(?:add(?:ed)?|put|place(?:d)?|remov(?:e|ed)|tak(?:e|en)|took|"
    r"cross(?:ed)?\s+off|sav(?:e|ed)|stor(?:e|ed)|updat(?:e|ed)|"
    r"chang(?:e|ed)|delet(?:e|ed)|contain(?:s|ed)?|includ(?:e|es|ed)|addition)\b",
    re.IGNORECASE,
)
_PERSISTENT_CLAIM = re.compile(
    r"\b(?:i|we)(?:\s+(?:have|will)|['’](?:ve|ll))?\s+"
    r"(?:just\s+)?(?:made\s+a\s+note(?:\s+of\s+it)?|written\s+down|"
    r"saved\s+(?:that|your|the fact)|stored\s+(?:that|your|the fact)|"
    r"recorded\s+(?:that|your|the fact)|noted\s+(?:that|your|the fact)|"
    r"remember(?:ed)?\s+(?:that\s+)?(?:you|your)|"
    r"will\s+remember\s+that)\b",
    re.IGNORECASE,
)
_PASSIVE_LIST_CLAIM = re.compile(
    r"\b(?:it|that|this)\s+(?:is|['’]s|has been)\s+(?:now\s+)?"
    r"(?:added|saved|stored|removed|updated)\b",
    re.IGNORECASE,
)
_UNSUPPORTED_RECALL_CLAIM = re.compile(
    r"\byou\s+(?:mentioned|said|told\s+me|asked\s+for|wanted)\b",
    re.IGNORECASE,
)
_USER_FACT_OPERATION = re.compile(
    r"\b(?:i|we)(?:\s+(?:have|will)|['’](?:ve|ll))?\s+"
    r"(?:just\s+)?(?:add(?:ed)?|remov(?:e|ed)|updat(?:e|ed)|chang(?:e|ed)|"
    r"sav(?:e|ed)|stor(?:e|ed)|record(?:ed)?|not(?:e|ed))\b"
    r".{0,120}\b(?:your|you|my)\b.{0,80}\b(?:favorite|preference|memory|"
    r"profile|detail|information|address|birthday|name|cookie|wish|note|record)\b",
    re.IGNORECASE,
)


def claims_persistent_memory_change(response: str) -> bool:
    """Flag likely claims that generated text changed or unsupportedly recalls user data.

    This is a narrow lexical safeguard, not a semantic classifier. Deterministic
    application handlers bypass it because their responses are backed by storage.
    """
    if (
        _PERSISTENT_CLAIM.search(response)
        or _PASSIVE_LIST_CLAIM.search(response)
        or _UNSUPPORTED_RECALL_CLAIM.search(response)
        or _USER_FACT_OPERATION.search(response)
    ):
        return True
    return bool(_LIST_REFERENCE.search(response) and _LIST_ACTION.search(response))
