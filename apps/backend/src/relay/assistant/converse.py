"""Turn retrieved evidence into a direct answer without inventing facts."""

from __future__ import annotations

import re

from relay.assistant.coverage import question_aspects
from relay.assistant.policies import relate_policies
from relay.assistant.presentation import material_gap_sentences, wants_detailed_answer
from relay.assistant.schemas import EvidenceConflict, EvidencePack
from relay.knowledge.terms import content_tokens

_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def document_prose(pack: EvidencePack, conflicts: tuple[EvidenceConflict, ...]) -> str:
    """Write a readable answer from excerpt sentences and tables. Do not invent facts."""

    bundle = pack.documents
    if bundle is None or not bundle.items:
        return "The available documents do not establish that."
    blocks: list[str] = []
    seen: set[str] = set()
    for item in bundle.items:
        if not item.kept:
            continue
        block = _excerpt_block(item.excerpt, item.section, pack.question)
        key = " ".join(block.lower().split())
        if not block or key in seen:
            continue
        seen.add(key)
        blocks.append(block)
    relation = _relation(pack)
    if relation and relation not in "\n".join(blocks):
        blocks.append(relation)
    for gap in material_gap_sentences(pack):
        if gap.lower() not in "\n".join(blocks).lower():
            blocks.append(gap)
    for conflict in conflicts:
        if conflict.classification in {"genuine_contradiction", "apparent_discrepancy"} and conflict.summary:
            if conflict.summary not in "\n".join(blocks):
                blocks.append(conflict.summary)
    if not blocks:
        return "The available documents do not establish that."
    return "\n\n".join(blocks)


def suggest_questions(pack: EvidencePack, conflicts: tuple[EvidenceConflict, ...]) -> tuple[str, ...]:
    if pack.route in {"clarification", "unsupported"}:
        return ()
    found: list[str] = []
    if pack.documents is not None and pack.documents.coverage_gaps:
        found.append("What should I check for the part that is not covered?")
    if pack.documents is not None and pack.documents.truncated_markers and question_aspects(pack.question):
        found.append("Is there more detail on that requirement?")
    relation = relate_policies(_document_pairs(pack), _structured_amounts(pack))
    if relation.kind == "conflict":
        found.append("Which of these documents should take precedence?")
    if pack.structured is not None and pack.structured.rows and _asks_why(pack.question):
        found.extend(_remaining_breakdowns(pack))
    unique: list[str] = []
    for item in found:
        if item not in unique:
            unique.append(item)
    return tuple(unique[:2])


def _remaining_breakdowns(pack: EvidencePack) -> list[str]:
    """Offer one supported grouping that the current result has not already applied."""

    applied = _applied_dimensions(pack)
    if "department" not in applied:
        return ["Break that down by department."]
    if "vendor" not in applied:
        return ["Break that down by vendor."]
    if "period" not in applied:
        return ["Break that down by quarter."]
    return []


def _applied_dimensions(pack: EvidencePack) -> set[str]:
    structured = pack.structured
    if structured is None:
        return set()
    found: set[str] = set()
    if structured.continuity is not None:
        found.update(structured.continuity.group_by)
        if structured.continuity.grain in {"quarter", "month", "year", "day"}:
            found.add("period")
    for column in structured.result_columns:
        if column.key in {"department", "vendor", "project", "period"}:
            found.add(column.key)
    filters = " ".join(structured.applied_filters).lower()
    for name in ("department", "vendor", "project"):
        if name in filters:
            found.add(name)
    return found


def _relation(pack: EvidencePack) -> str:
    return relate_policies(_document_pairs(pack), _structured_amounts(pack)).text


def _document_pairs(pack: EvidencePack) -> tuple[tuple[str, str], ...]:
    if pack.documents is None:
        return ()
    return tuple((item.filename, item.excerpt) for item in pack.documents.items)


def _structured_amounts(pack: EvidencePack) -> tuple[str, ...]:
    structured = pack.structured
    if structured is None:
        return ()
    amounts: list[str] = []
    for item in structured.aggregations:
        if item.value is None:
            continue
        currency = f"{item.currency} " if item.currency else ""
        amounts.append(f"{currency}{item.value}".strip())
    return tuple(amounts)


def _asks_why(question: str) -> bool:
    return bool(re.search(r"\bwhy\b", question, re.IGNORECASE))


def _excerpt_block(excerpt: str, section: str | None, question: str) -> str:
    pieces: list[str] = []
    table = _markdown_table(excerpt)
    if table is not None:
        header, rows = table
        chosen = _matching_rows(question, rows)
        rendered = _render_table(header, chosen) if chosen else ""
        if rendered:
            pieces.append(rendered)
    sentences = _supporting_sentences(excerpt, question)
    covered = "\n".join(pieces).lower()
    extra = [sentence for sentence in sentences if sentence.lower() not in covered]
    if pieces:
        extra = extra[:2]
    if extra:
        body = " ".join(_finish(sentence) for sentence in extra)
        heading = (section or "").strip()
        if heading and heading.lower() not in body.lower() and heading.lower() not in covered:
            body = f"**{heading}**\n{body}"
        pieces.append(body)
    return "\n\n".join(pieces)


def _markdown_table(excerpt: str) -> tuple[list[str], list[list[str]]] | None:
    lines = [line.strip() for line in excerpt.splitlines() if line.strip().startswith("|")]
    if len(lines) < 3:
        return None
    header = _cells(lines[0])
    if not re.search(r"-{3,}", lines[1]):
        return None
    rows = [_cells(line) for line in lines[2:]]
    rows = [row for row in rows if any(cell and set(cell) - set("-: ") for cell in row)]
    if len(header) < 2 or not rows:
        return None
    return header, rows


def _cells(line: str) -> list[str]:
    return [part.strip() for part in line.strip().strip("|").split("|")]


def _matching_rows(question: str, rows: list[list[str]]) -> list[list[str]]:
    named = [row for row in rows if row and row[0] and row[0].lower() in question.lower()]
    if named:
        return named
    wanted = content_tokens(question)
    if not wanted:
        return rows[:8]
    scored = [(len(content_tokens(" ".join(row)) & wanted), row) for row in rows]
    best = max(score for score, _row in scored)
    if best <= 0:
        return []
    close = [row for score, row in scored if score >= best]
    if len(close) == 1 and best >= 2:
        return close
    return [row for score, row in scored if score > 0][:12] or []


def _render_table(header: list[str], rows: list[list[str]]) -> str:
    blocks: list[str] = []
    for row in rows:
        title = row[0].strip() if row else ""
        if not title:
            continue
        lines = [f"**{title}**"]
        for index, cell in enumerate(row[1:], start=1):
            value = cell.strip()
            if not value or set(value) <= set("-: "):
                continue
            label = header[index].strip() if index < len(header) else ""
            if label:
                lines.append(f"- {label}: {value}")
            else:
                lines.append(f"- {value}")
        if len(lines) == 1:
            continue
        blocks.append("\n".join(lines))
    if not blocks:
        return ""
    if len(blocks) == 1:
        return blocks[0]
    return "The available policy text lists the following:\n\n" + "\n\n".join(blocks)


def _supporting_sentences(excerpt: str, question: str) -> list[str]:
    lines: list[str] = []
    for raw in excerpt.splitlines():
        line = raw.strip()
        if not line or line.startswith("|") or line.startswith("#") or set(line) <= set("#-*: "):
            continue
        lines.append(line)
    text = " ".join(lines)
    sentences = [part.strip() for part in _SENTENCE.split(text) if part.strip()]
    if not sentences:
        return []
    wanted = content_tokens(question)
    if not wanted:
        return sentences[:4]
    matched = [sentence for sentence in sentences if content_tokens(sentence) & wanted]
    qualifications = [
        sentence
        for sentence in sentences
        if re.search(r"\b(unless|except|subject to|pro-rated|prorated|provided)\b", sentence, re.IGNORECASE)
        and sentence not in matched
    ]
    chosen = matched + qualifications or sentences
    limit = 12 if wants_detailed_answer(question) else 4
    if wants_detailed_answer(question):
        return chosen[:limit]
    head = chosen[:limit]
    extra = [
        sentence
        for sentence in chosen[limit:]
        if re.search(r"\b(unless|except|subject to|pro-rated|prorated|provided)\b", sentence, re.IGNORECASE)
    ]
    return head + extra[:2]


def _finish(sentence: str) -> str:
    text = " ".join(sentence.split()).strip().rstrip(".")
    if not text:
        return ""
    return text + "."
