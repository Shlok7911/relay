"""User-facing answer text. Citation markers stay on the citation objects."""

from __future__ import annotations

import re

from relay.assistant.coverage import question_aspects
from relay.assistant.schemas import EvidencePack
from relay.knowledge.terms import content_tokens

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
    r"\n{0,2}(?:#{1,3}[ \t]*)?(?:\*\*)?(?:document sources|sources\s*(?:&|and)\s*evidence|"
    r"how this was calculated|how the sources relate)(?:\*\*)?[ \t]*"
    r"(?:\n+[ \t]*[-*][ \t]*(?=\n|$))+",
    re.IGNORECASE,
)
_EMPTY_BULLETS = re.compile(r"(?:\n+[ \t]*[-*][ \t]*){2,}\s*$")


_CLASSIFICATION_LEAK = re.compile(
    r",?\s*classified as [a-z_]+(?=\s*[.!]|$)",
    re.IGNORECASE,
)
_MISSING_LABEL = re.compile(r"\bmissing evidence:\s*", re.IGNORECASE)
_DETAIL_REQUEST = re.compile(
    r"\b(in detail|detailed explanation|comprehensive(?: summary)?|full breakdown|"
    r"step by step|walk me through|explain thoroughly|complete summary|"
    r"full matrix|complete matrix|entire matrix)\b"
    r"|\bfull\b.{0,48}\bmatrix\b",
    re.IGNORECASE,
)
_HEADING_LINE = re.compile(r"^(?:#{1,6}\s+\S.*|\*\*[^*]+\*\*)$")
_QUALIFICATION = re.compile(
    r"\b(unless|except|exception|subject to|pro-rated|prorated|provided that|only if|not including)\b",
    re.IGNORECASE,
)


_BOILERPLATE = re.compile(
    r"^(?:in summary|in conclusion|overall|to summarise|to summarize|as noted above|"
    r"it is (?:important|worth) to note|please note that|"
    r"(?:based on|according to) the (?:retrieved |available |supplied )?"
    r"(?:documents|document|policy|evidence|excerpts|information))\b",
    re.IGNORECASE,
)
_JOIN_PATH = re.compile(r"\b[\w.]+\s*->\s*[\w.]+")


def wants_detailed_answer(question: str) -> bool:
    """The user asked for a long explanation rather than a direct answer."""

    return _DETAIL_REQUEST.search(question or "") is not None


def prepare_claim(text: str, *, detailed: bool = False) -> str:
    """Drop a model heading or stock opening before a claim is checked against evidence."""

    lines = []
    for raw in (text or "").splitlines():
        stripped = raw.strip()
        if not stripped:
            continue
        if not detailed and _HEADING_LINE.match(stripped):
            continue
        lines.append(stripped)
    cleaned = " ".join(lines)
    if not detailed:
        cleaned = _BOILERPLATE.sub("", cleaned).strip(" ,;:-")
    return cleaned.strip()


def shape_generated_answer(question: str, answer: str) -> str:
    """Shorten a model answer that copied passages. A detailed request stays long.

    Qualifications that change the meaning are kept. This does not call a model.
    """

    detailed = wants_detailed_answer(question)
    lines = []
    for raw in (answer or "").splitlines():
        stripped = raw.strip()
        if not stripped:
            continue
        if not detailed and _HEADING_LINE.match(stripped):
            continue
        lines.append(stripped)
    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", " ".join(lines)) if part.strip()]
    if not sentences:
        return (answer or "").strip()
    kept: list[str] = []
    norms: list[set[str]] = []
    for sentence in sentences:
        if not detailed and _JOIN_PATH.search(sentence):
            continue
        if not detailed:
            trimmed = _BOILERPLATE.sub("", sentence).strip(" ,;:-")
            if not trimmed:
                continue
            sentence = trimmed
        tokens = content_tokens(sentence)
        if _repeats_sentence(tokens, norms):
            continue
        kept.append(sentence if sentence[-1:] in ".!?" else f"{sentence}.")
        norms.append(tokens)
    if not detailed:
        kept = _ordinary_sentences(kept, content_tokens(question))
    return " ".join(kept).strip() or (answer or "").strip()


def _repeats_sentence(tokens: set[str], previous: list[set[str]]) -> bool:
    if not tokens:
        return False
    for earlier in previous:
        if not earlier:
            continue
        if tokens == earlier:
            return True
        overlap = tokens & earlier
        if len(overlap) >= 4 and len(overlap) / min(len(tokens), len(earlier)) >= 0.8:
            return True
    return False


def _ordinary_sentences(sentences: list[str], question_tokens: set[str]) -> list[str]:
    """Keep the direct answer and every qualification. Drop extra background past four sentences."""

    if len(sentences) <= 4:
        return sentences
    chosen = {index for index, sentence in enumerate(sentences) if index == 0 or _QUALIFICATION.search(sentence)}
    ranked = sorted(
        (index for index in range(len(sentences)) if index not in chosen),
        key=lambda index: _question_overlap(sentences[index], question_tokens),
        reverse=True,
    )
    for index in ranked:
        if len(chosen) >= 4:
            break
        chosen.add(index)
    return [sentences[index] for index in sorted(chosen)]


def _question_overlap(sentence: str, question_tokens: set[str]) -> float:
    if not question_tokens:
        return 0.0
    return len(content_tokens(sentence) & question_tokens) / len(question_tokens)


def substantive_excerpt(text: str) -> bool:
    """True when a citation excerpt contains readable evidence, not an empty shell."""

    cleaned = re.sub(r"[#>*_`|]", " ", text or "")
    cleaned = re.sub(r"[-:.]{2,}", " ", cleaned)
    cleaned = " ".join(cleaned.split())
    words = re.findall(r"[A-Za-z]{2,}", cleaned)
    return len(words) >= 3 or (len(words) >= 2 and bool(re.search(r"\d", cleaned)))


def citation_is_present(filename: str | None, excerpt: str | None) -> bool:
    """A citation card needs a real filename and a passage that states a fact."""

    return bool((filename or "").strip()) and substantive_excerpt(excerpt or "")


def source_is_present(dataset_name: str | None, dataset_id: object) -> bool:
    """A structured source card needs the dataset that was actually queried."""

    return dataset_id is not None and bool((dataset_name or "").strip())


def collapse_repeated_passages(text: str) -> str:
    """Drop repeated headings and passages that restate an earlier block."""

    blocks = [block.strip() for block in re.split(r"\n\s*\n", text or "") if block.strip()]
    kept: list[str] = []
    norms: list[str] = []
    for block in blocks:
        norm = _normalize_block(block)
        if not norm:
            continue
        absorbed = False
        for index, previous in enumerate(norms):
            if norm == previous or norm in previous:
                absorbed = True
                break
            if previous in norm and len(previous) >= 40:
                kept[index] = block
                norms[index] = norm
                absorbed = True
                break
        if not absorbed:
            kept.append(block)
            norms.append(norm)
    return _drop_repeated_heading_lines("\n\n".join(kept))


def _normalize_block(text: str) -> str:
    without_markers = _MARKER.sub("", text)
    return " ".join(without_markers.lower().split())


def _drop_repeated_heading_lines(text: str) -> str:
    seen: set[str] = set()
    lines: list[str] = []
    for raw in text.splitlines():
        if _HEADING_LINE.match(raw.strip()):
            key = " ".join(raw.lower().split())
            if key in seen:
                continue
            seen.add(key)
        lines.append(raw)
    return "\n".join(lines).strip()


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
