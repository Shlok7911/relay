"""User-facing answer text. Citation markers stay on the citation objects."""

from __future__ import annotations

import re

from relay.assistant.coverage import question_aspects
from relay.assistant.schemas import EvidencePack

_MARKER = re.compile(r"[ \t]*\[\d+\]")
_GENERIC_LIMITATION = re.compile(
    r"retrieved excerpts?|retrieved passages?|retrieved text|continuation beyond|"
    r"stops before the passage|similarity score|evidence supplied|evidence was supplied|"
    r"does not prove a policy|not evidence that a policy|cannot be treated as proof|"
    r"no continuation|was not supplied|not in the retrieved",
    re.IGNORECASE,
)
_SUPPLIED_SUBJECT = re.compile(
    r"\bno\s+(.+?)\s+evidence was supplied\b",
    re.IGNORECASE,
)


_EMPTY_SECTION = re.compile(
    r"\n{0,2}(?:#{1,3}[ \t]*)?(?:document sources|how this was calculated|how the sources relate)[ \t]*"
    r"(?:\n+[ \t]*[-*][ \t]*)+",
    re.IGNORECASE,
)
_EMPTY_BULLETS = re.compile(r"(?:\n+[ \t]*[-*][ \t]*){2,}\s*$")


_CLASSIFICATION_LEAK = re.compile(
    r",?\s*classified as [a-z_]+(?=\s*[.!]|$)",
    re.IGNORECASE,
)
_MISSING_LABEL = re.compile(r"\bmissing evidence:\s*", re.IGNORECASE)


def strip_empty_sections(text: str) -> str:
    """Drop headings and bullets that do not contain a source or a calculation."""

    cleaned = _EMPTY_SECTION.sub("", text or "")
    cleaned = _EMPTY_BULLETS.sub("", cleaned)
    cleaned = _CLASSIFICATION_LEAK.sub("", cleaned)
    cleaned = _MISSING_LABEL.sub("", cleaned)
    sentences = re.split(r"(?<=[.!?])\s+", cleaned)
    kept: list[str] = []
    seen: set[str] = set()
    for sentence in sentences:
        item = sentence.strip()
        key = item.lower()
        if not item or key in seen:
            continue
        seen.add(key)
        kept.append(item)
    return " ".join(kept).strip()


def detach_citation_markers(text: str) -> str:
    """Remove marker tokens after citations have been built from them."""

    cleaned = _MARKER.sub("", text)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r" +([.,;:!?])", r"\1", cleaned)
    cleaned = re.sub(r"[ \t]+\n", "\n", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def is_generic_limitation(text: str) -> bool:
    return bool(_GENERIC_LIMITATION.search(text))


def plain_coverage_gap(gap: str) -> str:
    lowered = gap.lower()
    if "procurement" in lowered:
        return "The available documents do not establish the procurement requirement."
    if "financial approval" in lowered or "approval authority" in lowered:
        return "The available documents do not establish the financial approval authority for this amount."
    if "approval" in lowered:
        return "The available documents do not establish the approval requirement."
    return ""


def salvage_limitation(text: str) -> str | None:
    """Turn a retrieval-flavoured warning into a plain gap, or drop it."""

    cleaned = " ".join(text.split()).strip()
    if not cleaned:
        return None
    if not is_generic_limitation(cleaned):
        return cleaned
    supplied = _SUPPLIED_SUBJECT.search(cleaned)
    if supplied:
        subject = supplied.group(1).strip(" .")
        if subject:
            return f"The available documents do not establish the {subject}."
    rewritten = plain_coverage_gap(cleaned)
    return rewritten or None


def material_gap_sentences(pack: EvidencePack) -> tuple[str, ...]:
    """Gaps that change what the user can rely on. Generic truncation is omitted."""

    documents = pack.documents
    if documents is None:
        return ()
    found: list[str] = []
    for gap in documents.coverage_gaps:
        plain = plain_coverage_gap(gap)
        if plain and plain not in found:
            found.append(plain)
    if not documents.truncated_markers or not question_aspects(pack.question):
        return tuple(found)
    corpus = "\n".join(item.excerpt for item in documents.items if item.kept).lower()
    aspects = {item.key for item in question_aspects(pack.question)}
    if "procurement" in aspects and "three written" not in corpus and "written bid" not in corpus:
        found.append("The available documents do not include the full procurement requirement.")
    if "approval" in aspects and not any(term in corpus for term in ("approv", "controller", "authority")):
        found.append("The available documents do not include the full approval requirement.")
    return tuple(dict.fromkeys(found))


def document_answer_is_partial(pack: EvidencePack) -> bool:
    return bool(material_gap_sentences(pack))


def present_limitations(
    items: tuple[str, ...] | list[str],
    pack: EvidencePack,
    answer: str,
) -> tuple[str, ...]:
    """Keep limitations that add something the answer has not already said."""

    answer_l = answer.lower()
    kept: list[str] = []
    for item in (*items, *pack.missing_notes, *material_gap_sentences(pack)):
        plain = salvage_limitation(item)
        if plain is None or plain in kept:
            continue
        if plain.lower() in answer_l or _already_stated(plain, answer_l):
            continue
        if "no matching records" in plain.lower() and any(
            phrase in answer_l for phrase in ("no ", "were found", "was found", "nothing was found")
        ):
            continue
        kept.append(plain)
    return tuple(kept)


def _already_stated(limitation: str, answer_l: str) -> bool:
    lowered = limitation.lower()
    for phrase in (
        "procurement requirement",
        "financial approval authority",
        "approval requirement",
        "do not establish",
        "do not include the full",
    ):
        if phrase in lowered and phrase in answer_l:
            return True
    return False
