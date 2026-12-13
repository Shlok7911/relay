"""Token helpers shared by claim checks, reranking, and keyword search.

Stopwords follow the common English list so a question word cannot dominate
overlap, and so a PostgreSQL tsquery is not built from a lexeme the English
configuration will discard.
"""

import re

STOPWORDS = frozenset(
    """
    a an the of to in on for and or is are was were be been being
    within must that this with from by as at it its not no do does did
    if when what which who how their they them these those into over
    under per each than then also only can will just should would could
    about after before above below between through during further once
    here there all any both few more most other some such nor own same
    too very have has had having i me my we our you your he she her him
    but because until while off out up down again
    """.split()
)

NEGATIONS = frozenset({"not", "no", "never", "none", "neither", "without", "cannot", "cant"})

_TOKEN = re.compile(r"[a-z0-9]+")
_IDENTIFIER = re.compile(r"\b[A-Z]{2,}(?:[-/][A-Z0-9]+)+\b")
_ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_NUMBER_WORDS = {
    "zero": "0",
    "one": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
    "ten": "10",
    "eleven": "11",
    "twelve": "12",
    "thirteen": "13",
    "fourteen": "14",
    "fifteen": "15",
    "sixteen": "16",
    "seventeen": "17",
    "eighteen": "18",
    "nineteen": "19",
    "twenty": "20",
    "thirty": "30",
    "forty": "40",
    "fifty": "50",
    "sixty": "60",
    "seventy": "70",
    "eighty": "80",
    "ninety": "90",
}
_UNITS = frozenset(
    """
    day days hour hours week weeks year years percent percentage
    minute minutes character characters eur usd gbp
    """.split()
)


def tokens(text: str) -> list[str]:
    return _TOKEN.findall(expand_number_words(text).lower())


def expand_number_words(text: str) -> str:
    """Replace quantity words only when they modify a unit.

    'thirty days' becomes '30 days'. Sentence-leading words such as 'One
    policy' are left unchanged so they are not treated as the number 1.
    """

    if not text:
        return text
    words = "|".join(sorted(_NUMBER_WORDS, key=len, reverse=True))
    units = "|".join(sorted(_UNITS, key=len, reverse=True))
    pattern = rf"\b({words})\b(?=\s+(?:{units})\b)"

    def _replace(match: re.Match[str]) -> str:
        return _NUMBER_WORDS[match.group(0).lower()]

    return re.sub(pattern, _replace, text, flags=re.IGNORECASE)


def identifiers(text: str) -> set[str]:
    return {match.group(0).upper() for match in _IDENTIFIER.finditer(text)}


def iso_dates(text: str) -> set[str]:
    return set(_ISO_DATE.findall(text))


def stem(token: str) -> str:
    if len(token) > 4 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def content_tokens(text: str) -> set[str]:
    kept: set[str] = set()
    for token in tokens(text):
        if token in STOPWORDS:
            continue
        if len(token) >= 4 or any(character.isdigit() for character in token):
            kept.add(stem(token))
    return kept


def claim_tokens(text: str) -> set[str]:
    """Content tokens plus negations, so 'not reimbursable' is not treated as 'reimbursable'."""

    unit_stems = {stem(token) for token in _UNITS}
    kept: set[str] = set()
    for token in tokens(text):
        if token in NEGATIONS:
            kept.add(token)
            continue
        if token in STOPWORDS:
            continue
        if token in _UNITS or stem(token) in unit_stems:
            kept.add(stem(token))
            continue
        if len(token) >= 4 or any(character.isdigit() for character in token):
            kept.add(stem(token))
    return kept


def unit_tokens(text: str) -> set[str]:
    stems = {stem(token) for token in _UNITS}
    return {stem(token) for token in tokens(text) if token in _UNITS or stem(token) in stems}


def keyword_query(text: str, *, limit: int = 24) -> str | None:
    """OR-join question terms for ``to_tsquery``.

    ``plainto_tsquery`` requires every word, which drops a long question that
    no single passage contains in full. Terms are limited to letters and
    digits so the query cannot carry tsquery operators.
    """

    chosen: list[str] = []
    seen: set[str] = set()
    for token in tokens(text):
        if token in STOPWORDS or token in seen:
            continue
        if len(token) < 3 and not any(character.isdigit() for character in token):
            continue
        seen.add(token)
        chosen.append(token)
        if len(chosen) >= limit:
            break
    if not chosen:
        return None
    return " | ".join(chosen)
