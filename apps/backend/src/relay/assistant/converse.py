"""Turn retrieved evidence into a direct answer without inventing facts."""

from __future__ import annotations

import re

from relay.assistant.coverage import question_aspects
from relay.assistant.policies import relate_policies
from relay.assistant.presentation import material_gap_sentences, wants_detailed_answer
from relay.assistant.schemas import EvidenceConflict, EvidencePack
from relay.knowledge.terms import content_tokens

_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_OVERVIEW = re.compile(
    r"\b(?:what does|what do|summarise|summarize|overview|tell me about|what(?:'s| is) our)\b",
    re.IGNORECASE,
)
_LIST_ALL = re.compile(r"\b(all|every|each|list|enumerate|breakdown|full)\b", re.IGNORECASE)
_HARD_QUALIFICATION = re.compile(
    r"\b(unless|except|exception|subject to|local law|statutory|expire|expires|expired|"
    r"override|must be used|provided that)\b",
    re.IGNORECASE,
)
_LIMIT_RULE = re.compile(
    r"\b(up to|at most|at least|no more than|maximum of|limited to)\b",
    re.IGNORECASE,
)
_PROCEDURE = re.compile(
    r"\b(submit|notify|portal|as soon as|should be|before a request|request of)\b",
    re.IGNORECASE,
)
_CONCISE_FACTS = 4
_CONCISE_QUALIFICATIONS = 3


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
    if wants_detailed_answer(pack.question) and re.search(r"\bmatrix\b", pack.question, re.IGNORECASE):
        quantified = False
        for item in bundle.items:
            if item.kept and _markdown_tables(item.excerpt):
                quantified = True
                break
        if not quantified:
            blocks.append(
                "The selected document does not include a matrix of measured values, categories, or qualifying conditions."
            )
    if not blocks:
        return "The available documents do not establish that."
    if wants_detailed_answer(pack.question):
        return "\n\n".join(blocks)
    return _dedupe_sentences(" ".join(blocks))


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


def answer_copies_source_structure(question: str, answer: str, excerpts: tuple[str, ...] | list[str]) -> bool:
    """True when an ordinary answer still pastes headings, tables, or unrequested columns."""

    if wants_detailed_answer(question) or not (answer or "").strip():
        return False
    if (answer or "").count("|") >= 4:
        return True
    if re.search(r"(?m)^#{1,6}\s+\S", answer):
        return True
    if _repeats_table_labels(answer, excerpts):
        return True
    verbatim = 0
    for excerpt in excerpts:
        for raw in excerpt.splitlines():
            line = raw.strip()
            if len(line) >= 70 and not line.startswith("|") and not line.startswith("#") and line.lower() in answer.lower():
                verbatim += 1
        for header, rows in _markdown_tables(excerpt):
            asked = set(_fact_column_indexes(question, header, rows))
            for index, name in enumerate(header):
                if index == 0 or index in asked:
                    continue
                label = name.strip()
                if len(label) < 4:
                    continue
                if re.search(rf"(?<![A-Za-z]){re.escape(label)}\s*:", answer, re.IGNORECASE):
                    return True
    bold = re.findall(r"\*\*([^*]+)\*\*", answer)
    if len(bold) >= 2 and len({item.lower() for item in bold}) < len(bold):
        return True
    return verbatim >= 2


def _repeats_table_labels(answer: str, excerpts: tuple[str, ...] | list[str]) -> bool:
    """A run of 'Label: value' sentences is still a pasted matrix, not a written answer."""

    labels = re.findall(r"(?:^|(?<=[.!?])\s)([A-Za-z][^:\n]{0,48}):\s+\S", answer or "")
    if len(labels) < 3:
        return False
    row_labels: set[str] = set()
    for excerpt in excerpts:
        for _header, rows in _markdown_tables(excerpt):
            for row in rows:
                if row and row[0].strip():
                    row_labels.add(row[0].strip().lower())
    matched = [label for label in labels if label.strip().lower() in row_labels]
    return len(matched) >= 3


def _excerpt_block(excerpt: str, section: str | None, question: str) -> str:
    pieces: list[str] = []
    detailed = wants_detailed_answer(question)
    for header, rows in _markdown_tables(excerpt):
        chosen = _matching_rows(question, rows)
        if not chosen and _is_quantified_table(rows) and (detailed or _OVERVIEW.search(question)):
            chosen = rows
        if not detailed:
            chosen = _cap_overview_rows(question, chosen)
        rendered = ""
        if chosen and detailed:
            rendered = _render_table(header, chosen)
        elif chosen:
            rendered = _render_facts(question, header, chosen)
        if rendered:
            pieces.append(rendered)
    covered = "\n".join(pieces).lower()
    if detailed or not pieces:
        sentences = _supporting_sentences(excerpt, question)
        extra = [sentence for sentence in sentences if sentence.lower() not in covered]
        if pieces:
            extra = extra[:2]
    else:
        extra = _qualification_sentences(excerpt, covered)
    if extra:
        body = " ".join(_finish(sentence) for sentence in extra)
        heading = (section or "").strip()
        if detailed and heading and heading.lower() not in body.lower() and heading.lower() not in covered:
            body = f"**{heading}**\n{body}"
        pieces.append(body)
    return "\n\n".join(pieces)


def _dedupe_sentences(text: str) -> str:
    kept: list[str] = []
    norms: list[str] = []
    for sentence in _SENTENCE.split(text):
        cleaned = " ".join(sentence.split()).strip()
        if not cleaned:
            continue
        norm = cleaned.lower().rstrip(".")
        if any(norm == previous or (len(norm) >= 24 and (norm in previous or previous in norm)) for previous in norms):
            continue
        norms.append(norm)
        kept.append(cleaned if cleaned[-1:] in ".!?" else f"{cleaned}.")
    return " ".join(kept)


def _cap_overview_rows(question: str, rows: list[list[str]]) -> list[list[str]]:
    """A broad overview keeps the leading facts. A named row or a list request keeps its matches."""

    if len(rows) <= _CONCISE_FACTS or _LIST_ALL.search(question) or _OVERVIEW.search(question) is None:
        return rows
    named = [row for row in rows if row and row[0] and row[0].lower() in question.lower()]
    if named:
        return rows
    return rows[:_CONCISE_FACTS]


def _is_quantified_table(rows: list[list[str]]) -> bool:
    """A matrix of measured facts, not a key-value document-control sheet."""

    if not rows:
        return False
    quantified = 0
    for row in rows:
        for cell in row[1:]:
            if re.search(r"\d", cell or "") and re.search(r"[A-Za-z]{3,}", cell or ""):
                quantified += 1
                break
    return quantified / len(rows) >= 0.5


def _fact_column_indexes(question: str, header: list[str], rows: list[list[str]]) -> list[int]:
    """Columns the question asks for, otherwise the column that states the measured fact."""

    question_tokens = content_tokens(question)
    asked: list[int] = []
    for index, name in enumerate(header):
        if index == 0:
            continue
        if _related(question_tokens, content_tokens(name)):
            asked.append(index)
    if asked:
        return asked
    if len(header) <= 1:
        return []

    def score(index: int) -> tuple[int, int]:
        cells = [row[index] for row in rows if index < len(row)]
        digits = sum(1 for cell in cells if re.search(r"\d", cell or ""))
        return digits, -index

    best = max(range(1, len(header)), key=score)
    if score(best)[0] == 0:
        return [1]
    return [best]


def _related(left: set[str], right: set[str]) -> bool:
    if left & right:
        return True
    for one in left:
        for other in right:
            if len(one) >= 5 and len(other) >= 5 and (one.startswith(other[:5]) or other.startswith(one[:5])):
                return True
    return False


def _render_facts(question: str, header: list[str], rows: list[list[str]]) -> str:
    indexes = _fact_column_indexes(question, header, rows)
    sentences: list[str] = []
    for row in rows:
        label = row[0].strip() if row else ""
        if not label:
            continue
        values: list[str] = []
        for index in indexes:
            if index >= len(row):
                continue
            value = row[index].strip()
            if not value or set(value) <= set("-: "):
                continue
            name = header[index].strip() if index < len(header) else ""
            if len(indexes) > 1 and name:
                values.append(f"{name}: {value}")
            else:
                values.append(value)
        if values:
            sentences.append((label, "; ".join(values)))
    return _connect_facts(sentences)


def _connect_facts(facts: list[tuple[str, str]]) -> str:
    """One sentence that states each measured fact, instead of pasted row labels."""

    clauses = [f"{label} is {value}" for label, value in facts if label and value]
    if not clauses:
        return ""
    if len(clauses) == 1:
        return _finish(clauses[0])
    return _finish(", ".join(clauses[:-1]) + ", and " + clauses[-1])


def _qualification_sentences(excerpt: str, covered: str) -> list[str]:
    """Limits and exceptions that change the answer, ahead of general cautions."""

    numeric: list[tuple[int, str]] = []
    other: list[tuple[int, str]] = []
    for index, sentence in enumerate(_prose_sentences(excerpt)):
        if sentence.lower() in covered:
            continue
        if "=" in sentence:
            continue
        hard = _HARD_QUALIFICATION.search(sentence) is not None
        if _PROCEDURE.search(sentence) and not hard:
            continue
        if not hard and _LIMIT_RULE.search(sentence) is None:
            continue
        bucket = numeric if re.search(r"\d", sentence) else other
        bucket.append((index, sentence))
    ranked = numeric[:_CONCISE_QUALIFICATIONS]
    for item in other:
        if len(ranked) >= _CONCISE_QUALIFICATIONS:
            break
        ranked.append(item)
    ranked.sort(key=lambda item: item[0])
    return [sentence for _index, sentence in ranked]


def _prose_sentences(excerpt: str) -> list[str]:
    lines: list[str] = []
    in_example = False
    for raw in excerpt.splitlines():
        line = raw.strip()
        if line.startswith("#"):
            in_example = "example" in line.lower()
            continue
        if in_example or not line or line.startswith("|") or set(line) <= set("#-*: "):
            continue
        lines.append(line)
    text = " ".join(lines)
    return [part.strip() for part in _SENTENCE.split(text) if part.strip()]


def _markdown_tables(excerpt: str) -> list[tuple[list[str], list[list[str]]]]:
    """Each header-plus-separator block is its own table. Later tables are not merged."""

    lines = excerpt.splitlines()
    tables: list[tuple[list[str], list[list[str]]]] = []
    index = 0
    while index < len(lines):
        current = lines[index].strip()
        following = lines[index + 1].strip() if index + 1 < len(lines) else ""
        if current.startswith("|") and _is_separator(following):
            header = _cells(current)
            index += 2
            rows: list[list[str]] = []
            while index < len(lines) and lines[index].strip().startswith("|") and not _is_separator(lines[index]):
                row = _cells(lines[index])
                if any(cell and set(cell) - set("-: ") for cell in row):
                    rows.append(row)
                index += 1
            if len(header) >= 2 and rows:
                tables.append((header, rows))
            continue
        index += 1
    return tables


def _is_separator(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith("|") and re.search(r"-{3,}", stripped) is not None and re.search(r"[A-Za-z0-9]", stripped) is None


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
