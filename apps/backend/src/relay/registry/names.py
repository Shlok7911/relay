"""Header normalization shared by the registry and the mapping engine."""

import re

_PUNCTUATION = re.compile(r"[^\w\s]", re.UNICODE)
_SEPARATORS = re.compile(r"[\s_]+")

STOP_TOKENS = frozenset({"id", "code", "number", "no", "name", "of", "the", "a", "an"})


def normalize_name(value: str) -> str:
    """Lowercase and remove punctuation, spaces, and underscores.

    ``Staff Code``, ``staff_code``, and ``staff code`` all become ``staffcode``.
    """

    cleaned = _PUNCTUATION.sub("", value.strip().lower())
    return _SEPARATORS.sub("", cleaned)


def name_tokens(value: str) -> frozenset[str]:
    cleaned = _PUNCTUATION.sub("", value.strip().lower())
    return frozenset(part for part in _SEPARATORS.split(cleaned) if part)
