"""Deterministic conflict classification across document and structured evidence.

The synthesis model does not invent these labels. Classifications are computed
from retrieved passages and structured results only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from relay.assistant.schemas import (
    DocumentEvidenceItem,
    EvidenceConflict,
    EvidencePack,
    StructuredEvidenceBundle,
)
from relay.knowledge.grounding import detect_excerpt_conflicts
from relay.knowledge.retrieve import RetrievedChunk
from relay.knowledge.terms import claim_tokens, unit_tokens

_NUMBER = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?")
_ISO_CURRENCY = frozenset(
    {
        "usd",
        "eur",
        "gbp",
        "qar",
        "aed",
        "sar",
        "jpy",
        "cny",
        "inr",
        "aud",
        "cad",
        "chf",
        "kwd",
        "bhd",
        "omr",
        "egp",
        "sgd",
        "hkd",
    }
)
_SYMBOL_CURRENCY = {"$": "usd", "€": "eur", "£": "gbp"}
_QUARTER = re.compile(r"\bq\s*([1-4])\b", re.IGNORECASE)
_QUARTER_EQ = re.compile(r"\bquarter\s*=\s*([1-4])\b", re.IGNORECASE)
_YEAR = re.compile(
    r"(?:fy\s*|year\s*=\s*|(?:in|for|of|annual)\s+)?\b(20[1-3]\d)\b",
    re.IGNORECASE,
)
_ISO_DATE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
_ANNUAL = re.compile(r"\b(annual|annually|yearly|fiscal year|fy)\b", re.IGNORECASE)
_QUARTERLY = re.compile(r"\b(quarterly|quarter)\b", re.IGNORECASE)
_MONTHLY = re.compile(r"\b(monthly|month)\b", re.IGNORECASE)

_KIND_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("obligation", re.compile(r"\b(contract|obligation|obligated|agreement|clause)\b", re.IGNORECASE)),
    ("policy", re.compile(r"\b(policy|handbook|sop|entitled|reimbursable|shall|must)\b", re.IGNORECASE)),
    ("budget", re.compile(r"\b(budget|allocated|allocation|appropriation)\b", re.IGNORECASE)),
    ("expenditure", re.compile(r"\b(spent|spend|expenditure|expenses|expense|invoiced|paid)\b", re.IGNORECASE)),
    ("transaction", re.compile(r"\b(transaction|invoice|claim|receipt|payment)\b", re.IGNORECASE)),
)

_INCOMPARABLE_KINDS = frozenset(
    {
        ("policy", "transaction"),
        ("policy", "expenditure"),
        ("obligation", "transaction"),
        ("obligation", "expenditure"),
        ("budget", "expenditure"),
        ("budget", "transaction"),
        ("policy", "budget"),
        ("policy", "obligation"),
    }
)

# A census figure, not "90 employees must" or "22 employees receive".
_CENSUS_COUNT = re.compile(
    r"\b(?:employs|employing|workforce of|headcount of|headcount is|there are)\s+(?P<a>\d[\d,]*)\b"
    r"|\b(?P<b>\d[\d,]*)\s+(?:people|employees|staff|headcount)\b(?!\s+(?:must|should|shall|may|will|receive|who|are))",
    re.IGNORECASE,
)
_PLANNED_HEADCOUNT = re.compile(
    r"\b(planning baseline|planned headcount|forecast(?:ed)?(?:\s+headcount)?|target headcount|"
    r"budgeted headcount|allocated headcount|headcount allocation)\b",
    re.IGNORECASE,
)
_HISTORICAL_HEADCOUNT = re.compile(
    r"\b(historical headcount|previously employed|former headcount|as of\b|last year)\b",
    re.IGNORECASE,
)
_POLICY_TEXT = re.compile(r"\b(policy|handbook|sop|procedure|onboarding|probation)\b", re.IGNORECASE)
_BUDGET_TEXT = re.compile(r"\b(budget|allocation|allocated|appropriation)\b", re.IGNORECASE)
_DIRECTORY_COUNT = re.compile(
    r"\b(?:how many|number of|count of|headcount)\b.{0,48}\b(?:employees?|people|staff|headcount)\b"
    r"|\b(?:employee|staff|people|headcount)\s+counts?\b",
    re.IGNORECASE,
)
_COMPARISON_QUESTION = re.compile(
    r"\b(compare|versus|vs\.?|against|difference between|discrepan)\b",
    re.IGNORECASE,
)
_BY_DEPARTMENT = re.compile(r"\b(?:by|per|each|every)\s+departments?\b", re.IGNORECASE)
_DEPARTMENT_FILTER = re.compile(r"\bdepartment\s*=\s*([^,;]+)", re.IGNORECASE)


def census_count(text: str) -> float | None:
    """The workforce number in a sentence, ignoring nearby years and rule text."""

    match = _CENSUS_COUNT.search(text or "")
    if match is None:
        return None
    raw = match.group("a") or match.group("b")
    if raw is None:
        return None
    return float(raw.replace(",", ""))


def headcount_statement_role(filename: str, excerpt: str) -> str:
    """actual, planned, historical, policy, budget, or other.

    Policy days, budget allocations, and planning baselines are not current
    directory counts.
    """

    text = excerpt or ""
    name = filename or ""
    count = census_count(text)
    if count is not None and (_PLANNED_HEADCOUNT.search(text) or _PLANNED_HEADCOUNT.search(name)):
        return "planned"
    if count is not None and _HISTORICAL_HEADCOUNT.search(text):
        return "historical"
    if count is not None and _BUDGET_TEXT.search(text) and "headcount" in text.lower():
        return "budget"
    if count is not None:
        return "actual"
    if _POLICY_TEXT.search(name) or _POLICY_TEXT.search(text):
        return "policy"
    if _BUDGET_TEXT.search(name) or _BUDGET_TEXT.search(text):
        return "budget"
    if _PLANNED_HEADCOUNT.search(text) or _PLANNED_HEADCOUNT.search(name):
        return "planned"
    if _HISTORICAL_HEADCOUNT.search(text):
        return "historical"
    return "other"


def directory_count_question(question: str) -> bool:
    """A request for the employee directory count, not a comparison with a document."""

    if _COMPARISON_QUESTION.search(question or ""):
        return False
    if re.search(r"\b(policy|handbook|leave|contract|budget)\b", question or "", re.IGNORECASE):
        return False
    return _DIRECTORY_COUNT.search(question or "") is not None


@dataclass(frozen=True)
class _Period:
    grain: str
    year: int | None
    quarter: int | None
    label: str


@dataclass(frozen=True)
class _Fact:
    origin: str
    marker: int | None
    label: str
    value: float | None
    value_text: str
    currency: str | None
    period: _Period | None
    kind: str
    terms: frozenset[str]


def classify_conflicts(pack: EvidencePack) -> tuple[EvidenceConflict, ...]:
    found: list[EvidenceConflict] = []
    found.extend(_missing_conflicts(pack))
    found.extend(_document_pair_conflicts(pack))
    found.extend(_cross_source_conflicts(pack))
    if not found and pack.route == "hybrid":
        found.extend(_ambiguity_if_needed(pack))
    return tuple(_dedupe(found))


def _missing_conflicts(pack: EvidencePack) -> list[EvidenceConflict]:
    items: list[EvidenceConflict] = []
    for note in pack.missing_notes:
        items.append(
            EvidenceConflict(
                classification="missing_evidence",
                summary=note,
                document_markers=_document_markers(pack),
                structured_labels=_structured_labels(pack.structured),
            )
        )
    if pack.document_error is not None:
        items.append(
            EvidenceConflict(
                classification="missing_evidence",
                summary=pack.document_error.message,
                structured_labels=_structured_labels(pack.structured),
            )
        )
    if pack.structured_error is not None:
        items.append(
            EvidenceConflict(
                classification="missing_evidence",
                summary=pack.structured_error.message,
                document_markers=_document_markers(pack),
            )
        )
    return items


def _document_pair_conflicts(pack: EvidencePack) -> list[EvidenceConflict]:
    if pack.documents is None or len(pack.documents.items) < 2:
        return []
    chunks = tuple(_as_chunk(item) for item in pack.documents.items)
    found: list[EvidenceConflict] = []
    for conflict in detect_excerpt_conflicts(chunks, question=pack.question):
        left = _item_by_marker(pack.documents.items, conflict.evidence[0])
        right = _item_by_marker(pack.documents.items, conflict.evidence[1])
        if left is None or right is None:
            continue
        left_fact = _document_fact(left, pack.question)
        right_fact = _document_fact(right, pack.question)
        classification = _pair_classification(left_fact, right_fact)
        if classification == "verified_agreement":
            classification = "genuine_contradiction"
        found.append(
            _conflict(
                classification,
                conflict.summary,
                left_fact,
                right_fact,
            )
        )
    return found


def _cross_source_conflicts(pack: EvidencePack) -> list[EvidenceConflict]:
    if pack.documents is None or pack.structured is None:
        return []
    if not pack.documents.items or not pack.structured.has_records():
        return []
    doc_facts = [_document_fact(item, pack.question) for item in pack.documents.items]
    struct_facts = _structured_facts(pack.structured, pack.question)
    census = _structured_actual_headcount(pack.structured, pack.question)
    found: list[EvidenceConflict] = []
    paired = False
    skipped_incomparable = False
    for item, document in zip(pack.documents.items, doc_facts, strict=True):
        if document.value is None:
            continue
        for structured in struct_facts:
            if structured.value is None:
                continue
            if census and not _headcount_facts_comparable(item, document, structured, pack):
                skipped_incomparable = True
                continue
            if not _topics_overlap(document, structured, pack.question):
                continue
            paired = True
            found.append(
                _conflict(
                    _pair_classification(document, structured),
                    _pair_summary(document, structured),
                    document,
                    structured,
                )
            )
    if not paired and not skipped_incomparable and doc_facts and struct_facts:
        found.append(
            EvidenceConflict(
                classification="unresolved_ambiguity",
                summary=(
                    "Document passages and structured records could not be compared on the same "
                    "metric, period, and currency."
                ),
                document_markers=tuple(item.marker for item in pack.documents.items if item.marker),
                structured_labels=_structured_labels(pack.structured),
            )
        )
    return found


def _ambiguity_if_needed(pack: EvidencePack) -> list[EvidenceConflict]:
    if pack.structured is not None and pack.structured.status == "clarification_needed":
        question = pack.structured.clarification_question or "A structured constraint is missing."
        return [
            EvidenceConflict(
                classification="unresolved_ambiguity",
                summary=question,
                document_markers=_document_markers(pack),
                structured_labels=_structured_labels(pack.structured),
            )
        ]
    return []


def _pair_classification(left: _Fact, right: _Fact) -> str:
    if _kinds_incomparable(left.kind, right.kind):
        return "apparent_discrepancy"
    if left.currency and right.currency and left.currency != right.currency:
        return "apparent_discrepancy"
    if not _periods_comparable(left.period, right.period):
        return "apparent_discrepancy"
    if left.value is None or right.value is None:
        return "unresolved_ambiguity"
    if _values_agree(left.value, right.value):
        return "verified_agreement"
    return "genuine_contradiction"


def _pair_summary(left: _Fact, right: _Fact) -> str:
    classification = _pair_classification(left, right)
    left_desc = _fact_phrase(left)
    right_desc = _fact_phrase(right)
    if classification == "verified_agreement":
        return f"Document evidence and structured records agree: {left_desc}."
    if classification == "apparent_discrepancy":
        reasons: list[str] = []
        if _kinds_incomparable(left.kind, right.kind):
            reasons.append(f"{left.kind} versus {right.kind}")
        if left.currency and right.currency and left.currency != right.currency:
            reasons.append(f"{left.currency.upper()} versus {right.currency.upper()}")
        if not _periods_comparable(left.period, right.period):
            reasons.append("different reporting periods")
        reason = ", ".join(reasons) or "incomparable evidence types"
        return f"{left_desc} cannot be treated as the same fact as {right_desc} ({reason})."
    if classification == "genuine_contradiction":
        return (
            f"{left_desc} disagrees with {right_desc} for the same metric, currency, and period. "
            "The evidence does not establish which figure is authoritative."
        )
    return f"{left_desc} and {right_desc} cannot be compared with the available evidence."


def _fact_phrase(fact: _Fact) -> str:
    amount = fact.value_text
    if fact.currency and amount:
        amount = f"{fact.currency.upper()} {amount}"
    period = f" ({fact.period.label})" if fact.period else ""
    return f"{fact.label} {amount}{period}".strip()


def _document_fact(item: DocumentEvidenceItem, question: str) -> _Fact:
    census = census_count(item.excerpt)
    numbers = _amount_candidates(item.excerpt)
    value = census if census is not None else (numbers[0] if numbers else None)
    return _Fact(
        origin="document",
        marker=item.marker,
        label=f"[{item.marker}] {item.filename}",
        value=value,
        value_text=_format_number(value) if value is not None else "",
        currency=_currency(item.excerpt) or _currency(question),
        period=_period(item.excerpt) or _period(question),
        kind=_kind(item.excerpt) or _kind(question) or "other",
        terms=frozenset(claim_tokens(item.excerpt)),
    )


def _structured_facts(bundle: StructuredEvidenceBundle, question: str) -> list[_Fact]:
    labels = _structured_labels(bundle)
    label = labels[0] if labels else "structured data"
    period = _period(" ".join(bundle.applied_filters)) or _period(question)
    context = " ".join(
        (
            bundle.interpreted_intent or "",
            " ".join(bundle.applied_filters),
            " ".join(item.table_name or "" for item in bundle.sources),
            " ".join(item.dataset_name for item in bundle.sources),
            " ".join(item.label for item in bundle.aggregations),
        )
    )
    kind = _kind(context) or _kind(question) or "transaction"
    if _structured_actual_headcount(bundle, question):
        kind = "actual_headcount"
    facts: list[_Fact] = []
    for aggregation in bundle.aggregations:
        currency = (aggregation.currency or "").strip().lower() or None
        if currency and currency not in _ISO_CURRENCY:
            currency = None
        value = _as_float(aggregation.value)
        facts.append(
            _Fact(
                origin="structured",
                marker=None,
                label=f"{label} {aggregation.label}",
                value=value,
                value_text=_format_number(value) if value is not None else str(aggregation.value),
                currency=currency or _currency(context),
                period=period,
                kind=kind,
                terms=frozenset(claim_tokens(aggregation.label + " " + context)),
            )
        )
    if facts:
        return facts
    for row in bundle.rows:
        for key, raw in row.items():
            value = _as_float(raw)
            if value is None:
                continue
            facts.append(
                _Fact(
                    origin="structured",
                    marker=None,
                    label=f"{label} {key}",
                    value=value,
                    value_text=_format_number(value),
                    currency=_currency(str(row)) or _currency(context),
                    period=period,
                    kind=kind,
                    terms=frozenset(claim_tokens(f"{key} {context}")),
                )
            )
    return facts


def _structured_actual_headcount(bundle: StructuredEvidenceBundle, question: str) -> bool:
    """True when the structured result is a current employee-directory count."""

    if not directory_count_question(question) and not _DIRECTORY_COUNT.search(
        " ".join(
            (
                question,
                bundle.interpreted_intent or "",
                " ".join(item.label for item in bundle.aggregations),
                " ".join(item.table_name or "" for item in bundle.sources),
                " ".join(item.dataset_name for item in bundle.sources),
            )
        )
    ):
        return False
    blob = " ".join(
        (
            question,
            bundle.interpreted_intent or "",
            " ".join(item.label for item in bundle.aggregations),
            " ".join(item.column_name or "" for item in bundle.aggregations),
            " ".join(item.function for item in bundle.aggregations),
            " ".join(item.table_name or "" for item in bundle.sources),
            " ".join(item.dataset_name for item in bundle.sources),
        )
    ).lower()
    if not re.search(r"\b(employee|headcount|staff|people|directory)\b", blob):
        return False
    if bundle.aggregations and all(item.function not in {"count", "count_distinct"} and "count" not in item.label.lower() for item in bundle.aggregations):
        return False
    if re.search(r"\b(budget|spend|spent|invoice|expense|salary)\b", blob) and "employee" not in blob and "headcount" not in blob:
        return False
    return True


def _population_scope(text: str) -> str:
    lowered = text.lower()
    if _BY_DEPARTMENT.search(lowered):
        return "by_department"
    named = _DEPARTMENT_FILTER.search(text)
    if named:
        return "department:" + " ".join(named.group(1).split()).lower()
    named_prose = re.search(
        r"\b([A-Za-z][A-Za-z&]+(?:\s+[A-Za-z][A-Za-z&]+)?)\s+department\b",
        text,
        re.IGNORECASE,
    )
    if named_prose:
        return "department:" + " ".join(named_prose.group(1).split()).lower()
    leading = re.search(
        r"\b([A-Z][A-Za-z&]+(?:\s+[A-Z][A-Za-z&]+)?)\s+(?:currently\s+)?(?:employs|employing|has)\s+\d",
        text,
    )
    if leading and leading.group(1).lower() not in {"the", "company", "group", "northstar", "it"}:
        return "department:" + leading.group(1).lower()
    if re.search(r"\b(company-wide|company|across|organisation|organization|planning baseline)\b", lowered):
        return "company"
    if re.search(r"\b(employee|employees|headcount|staff|people)\b", lowered):
        located = re.search(
            r"\b(?:in|for)\s+(?:the\s+)?([A-Z][A-Za-z&]+(?:\s+[A-Z][A-Za-z&]+)?)\b",
            text,
        )
        if located and located.group(1).lower() not in {"the", "company", "total", "all"}:
            return "department:" + located.group(1).lower()
    return "unspecified"


def _structured_population_scope(bundle: StructuredEvidenceBundle, question: str) -> str:
    filters = " ".join(bundle.applied_filters)
    scoped = _population_scope(f"{question} {filters}")
    if scoped != "unspecified":
        return scoped
    if directory_count_question(question) and not _BY_DEPARTMENT.search(question):
        return "company"
    return "unspecified"


def _scopes_align(left: str, right: str) -> bool:
    if left == "unspecified" or right == "unspecified":
        return False
    return left == right


def _headcount_facts_comparable(
    item: DocumentEvidenceItem,
    document: _Fact,
    structured: _Fact,
    pack: EvidencePack,
) -> bool:
    """Compare only current headcounts of the same population and period."""

    role = headcount_statement_role(item.filename, item.excerpt)
    if role != "actual":
        return False
    bundle = pack.structured
    if bundle is None:
        return False
    doc_scope = _population_scope(f"{item.filename} {item.excerpt}")
    struct_scope = _structured_population_scope(bundle, pack.question)
    if not _scopes_align(doc_scope, struct_scope):
        return False
    if document.period is not None and structured.period is not None and not _periods_comparable(document.period, structured.period):
        return False
    if document.period is not None and document.period.year and structured.period is None:
        return False
    return True


def _topics_overlap(left: _Fact, right: _Fact, question: str) -> bool:
    topic = claim_tokens(question) - unit_tokens(question)
    if topic and (left.terms & topic) and (right.terms & topic):
        return True
    overlap = left.terms & right.terms
    if len(overlap) >= 1:
        return True
    return left.kind != "other" and left.kind == right.kind


def _kinds_incomparable(left: str, right: str) -> bool:
    pair = (left, right) if left <= right else (right, left)
    if left == right:
        return False
    return pair in _INCOMPARABLE_KINDS or (left, right) in _INCOMPARABLE_KINDS or (right, left) in _INCOMPARABLE_KINDS


def _periods_comparable(left: _Period | None, right: _Period | None) -> bool:
    if left is None or right is None:
        return True
    if left.grain == "unknown" or right.grain == "unknown":
        return left.label == right.label
    if left.grain != right.grain:
        return False
    if left.year and right.year and left.year != right.year:
        return False
    if left.grain == "quarter" and left.quarter and right.quarter and left.quarter != right.quarter:
        return False
    return True


def _values_agree(left: float, right: float) -> bool:
    if left == right:
        return True
    return abs(left - right) <= 0.005 or abs(left - right) / max(abs(left), abs(right), 1.0) < 1e-9


def _period(text: str) -> _Period | None:
    if not text:
        return None
    year = None
    years = [int(match.group(1)) for match in _YEAR.finditer(text)]
    if years:
        year = years[0]
    iso = _ISO_DATE.search(text)
    quarter_match = _QUARTER.search(text) or _QUARTER_EQ.search(text)
    if quarter_match or _QUARTERLY.search(text):
        quarter = int(quarter_match.group(1)) if quarter_match else None
        label = f"Q{quarter} {year}" if quarter and year else ("quarterly" if year is None else f"quarterly {year}")
        return _Period(grain="quarter", year=year, quarter=quarter, label=label)
    if iso:
        month = int(iso.group(2))
        year = int(iso.group(1))
        return _Period(grain="day", year=year, quarter=None, label=iso.group(0))
    if _ANNUAL.search(text) or (year and not _MONTHLY.search(text) and not _QUARTERLY.search(text)):
        if _ANNUAL.search(text) or year:
            label = f"annual {year}" if year else "annual"
            return _Period(grain="year", year=year, quarter=None, label=label)
    if _MONTHLY.search(text):
        return _Period(grain="month", year=year, quarter=None, label="monthly" if year is None else f"monthly {year}")
    return None


def _currency(text: str) -> str | None:
    if not text:
        return None
    for symbol, code in _SYMBOL_CURRENCY.items():
        if symbol in text:
            return code
    for match in re.finditer(r"\b([A-Za-z]{3})\b", text):
        token = match.group(1).lower()
        if token in _ISO_CURRENCY:
            return token
    return None


def _kind(text: str) -> str | None:
    for name, pattern in _KIND_PATTERNS:
        if pattern.search(text):
            return name
    return None


def _numbers(text: str) -> list[float]:
    found: list[float] = []
    for match in _NUMBER.finditer(text.replace(",", "")):
        value = _as_float(match.group(0))
        if value is None:
            continue
        if _ISO_DATE.fullmatch(match.group(0)):
            continue
        found.append(value)
    return found


def _amount_candidates(text: str) -> list[float]:
    numbers = _numbers(text)
    if not numbers:
        return []
    preferred = [value for value in numbers if value >= 100 or not float(value).is_integer()]
    if preferred:
        return preferred
    return numbers


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _format_number(value: float) -> str:
    if value.is_integer():
        return str(int(value))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _as_chunk(item: DocumentEvidenceItem) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=item.chunk_id,
        document_id=item.document_id,
        chunk_index=item.chunk_index,
        content=item.excerpt,
        filename=item.filename,
        page=item.page,
        section=item.section,
        similarity=item.similarity,
        marker=item.marker,
        version=item.version,
        effective_date=item.effective_date,
    )


def _item_by_marker(items: tuple[DocumentEvidenceItem, ...], marker: int) -> DocumentEvidenceItem | None:
    for item in items:
        if item.marker == marker:
            return item
    return None


def _document_markers(pack: EvidencePack) -> tuple[int, ...]:
    if pack.documents is None:
        return ()
    return tuple(item.marker for item in pack.documents.items if item.marker)


def _structured_labels(bundle: StructuredEvidenceBundle | None) -> tuple[str, ...]:
    if bundle is None:
        return ()
    return tuple(item.provenance_label for item in bundle.sources)


def _conflict(classification: str, summary: str, left: _Fact, right: _Fact) -> EvidenceConflict:
    markers = tuple(marker for marker in (left.marker, right.marker) if marker is not None)
    labels = tuple(label for origin, label in ((left.origin, left.label), (right.origin, right.label)) if origin == "structured")
    return EvidenceConflict(
        classification=classification,  # type: ignore[arg-type]
        summary=summary,
        document_markers=markers,
        structured_labels=labels or ((right.label,) if right.origin == "structured" else ()),
        left_value=left.value_text or None,
        right_value=right.value_text or None,
        left_currency=left.currency,
        right_currency=right.currency,
        left_period=left.period.label if left.period else None,
        right_period=right.period.label if right.period else None,
        left_kind=left.kind,
        right_kind=right.kind,
    )


def _dedupe(items: list[EvidenceConflict]) -> list[EvidenceConflict]:
    seen: set[tuple[str, str, tuple[int, ...], tuple[str, ...]]] = set()
    kept: list[EvidenceConflict] = []
    for item in items:
        key = (item.classification, item.summary, item.document_markers, item.structured_labels)
        if key in seen:
            continue
        seen.add(key)
        kept.append(item)
    return kept
