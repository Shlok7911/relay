"""Concise document answers and tied maxima read from the rows that were executed."""

from datetime import date
from types import SimpleNamespace
from uuid import uuid4

from relay.assistant.schemas import (
    DocumentEvidenceBundle,
    DocumentEvidenceItem,
    OrchestrationResult,
    RoutingDecision,
    SynthesisDraft,
)
from relay.assistant.synthesis import compose_assistant_answer
from relay.structured.query.catalog import CatalogColumn, CatalogTable, WorkspaceCatalog
from relay.structured.query.intelligence import _ranked, build_plan, understand_question


def _column(table_id, name, inferred_type, role=None, ordinal=0):
    return CatalogColumn(
        id=uuid4(),
        table_id=table_id,
        ordinal=ordinal,
        source_name=name,
        inferred_type=inferred_type,
        semantic_role=role,
        semantic_label=None,
        semantic_confidence=0.9 if role else None,
        semantic_origin="system" if role else "unresolved",
        validation_status="inferred" if role else "unresolved",
        null_count=0,
        distinct_count=4,
        duplicate_count=1,
    )


def _table(name, specs, domain=None):
    table_id = uuid4()
    columns = tuple(
        _column(table_id, spec[0], spec[1], spec[2] if len(spec) > 2 else None, index)
        for index, spec in enumerate(specs)
    )
    return CatalogTable(
        id=table_id,
        dataset_id=uuid4(),
        dataset_name=name,
        version_id=uuid4(),
        version_number=1,
        filename=f"{name}.csv",
        name=name,
        position=0,
        row_count=10,
        column_count=len(columns),
        blank_row_count=0,
        suggested_domain=domain,
        domain_confidence=0.9 if domain else None,
        columns=columns,
    )


def _item(excerpt: str, *, marker: int = 1, filename: str = "policy.md", section: str | None = None) -> DocumentEvidenceItem:
    return DocumentEvidenceItem(
        marker=marker,
        document_id=uuid4(),
        chunk_id=uuid4(),
        filename=filename,
        section=section,
        chunk_index=marker - 1,
        excerpt=excerpt,
        similarity=0.9,
    )


def _documents(question: str, excerpt: str, *, filename: str = "policy.md", section: str | None = None) -> OrchestrationResult:
    return OrchestrationResult(
        question=question,
        routing=RoutingDecision(route="documents", required_capabilities=("documents",), interpreted_intent="Policy"),
        document_evidence=DocumentEvidenceBundle(
            question=question,
            items=(_item(excerpt, filename=filename, section=section),),
        ),
    )


class _Scripted:
    def __init__(self, draft: SynthesisDraft) -> None:
        self._draft = draft

    def synthesize(self, pack, conflicts):
        return self._draft


BENEFITS = """
## 4. Allowance matrix
| Item | Standard allowance | Evidence required | Approver |
|---|---|---|---|
| Laptop | 1 device every 3 years | Asset form | IT |
| Monitor | 2 displays per desk | None | IT |
| Headset | 1 per person | None | IT |
| Keyboard | 1 per person | None | IT |
| Dock | 1 per desk | None | IT |
| Chair | Replaced every 4 years | Ergonomic note | Facilities |

Unused allowance cannot be carried past 31 March unless a local rule requires otherwise.
""".strip()

VISITORS = """
## 2. Visitor entitlement matrix
| Pass | Baseline | Evidence required | Approval |
|---|---|---|---|
| Day pass | 5 visits per quarter | Host confirmation | Reception |
| Week pass | 10 visits per quarter | Host confirmation | Reception |
| Contractor pass | 20 visits per year | Contract reference | Security |
| Resident pass | 40 visits per year | Contract reference | Security |
| Guest pass | 1 visit | Invitation | Reception |

A pass expires on 30 June unless security records an extension.
""".strip()


def test_ordinary_policy_answer_states_facts_without_the_matrix_dump():
    answer = compose_assistant_answer(_documents("What does our equipment policy say?", BENEFITS, section="4. Allowance matrix"))
    text = answer.answer
    assert "Laptop is 1 device every 3 years" in text
    assert "Monitor is 2 displays per desk" in text
    assert "Headset is" in text
    assert "Keyboard is" in text
    assert text.lower().count("laptop is") == 1
    assert "Dock" not in text
    assert "Chair" not in text
    assert "Evidence required" not in text
    assert "Approver" not in text
    assert "Allowance matrix" not in text
    assert "unless a local rule requires otherwise" in text
    assert text.lower().count("laptop") == 1
    assert answer.citations
    assert answer.citations[0].excerpt == BENEFITS


def test_a_different_policy_uses_the_same_fact_selection():
    answer = compose_assistant_answer(_documents("What does our visitor policy say?", VISITORS, filename="visitors.md"))
    text = answer.answer
    assert "Day pass is 5 visits per quarter" in text
    assert "Week pass is 10 visits per quarter" in text
    assert "Contractor pass is 20 visits per year" in text
    assert "Resident pass is 40 visits per year" in text
    assert "Guest pass" not in text
    assert "Evidence required" not in text
    assert "Approval" not in text
    assert "unless security records an extension" in text
    assert answer.citations[0].filename == "visitors.md"


def test_a_named_row_does_not_drag_in_the_rest_of_the_matrix():
    answer = compose_assistant_answer(_documents("What is the laptop allowance?", BENEFITS))
    assert "1 device every 3 years" in answer.answer
    assert "Monitor" not in answer.answer
    assert "Evidence required" not in answer.answer


def test_a_detailed_request_keeps_the_unrequested_columns():
    answer = compose_assistant_answer(_documents("Explain the equipment policy in detail", BENEFITS))
    assert "Evidence required" in answer.answer
    assert "Approver" in answer.answer
    assert "Chair" in answer.answer
    assert "unless a local rule requires otherwise" in answer.answer


def test_a_model_that_pastes_the_matrix_is_replaced_with_the_facts():
    dumped = (
        "## 4. Allowance matrix\n"
        "**Laptop**\n"
        "- Standard allowance: 1 device every 3 years\n"
        "- Evidence required: Asset form\n"
        "- Approver: IT\n"
        "## 4. Allowance matrix\n"
        "Unused allowance cannot be carried past 31 March unless a local rule requires otherwise."
    )
    answer = compose_assistant_answer(
        _documents("What does our equipment policy say?", BENEFITS),
        synthesizer=_Scripted(
            SynthesisDraft(
                status="answered",
                answer=dumped,
                used_document_markers=[1],
                inferences=[],
                limitations=[],
                notes="",
            )
        ),
    )
    assert "Evidence required" not in answer.answer
    assert "Allowance matrix" not in answer.answer
    assert "1 device every 3 years" in answer.answer
    assert "unless a local rule requires otherwise" in answer.answer
    assert answer.citations


def test_a_short_grounded_paraphrase_is_kept():
    paraphrase = "Laptop: 1 device every 3 years. [1]"
    answer = compose_assistant_answer(
        _documents("What is the equipment allowance?", BENEFITS),
        synthesizer=_Scripted(
            SynthesisDraft(
                status="answered",
                answer=paraphrase,
                used_document_markers=[1],
                inferences=[],
                limitations=[],
                notes="",
            )
        ),
    )
    assert answer.used_fallback is False
    assert answer.answer == "Laptop: 1 device every 3 years."
    assert "Evidence required" not in answer.answer
    assert answer.citations


def _roster(name: str):
    return _table(
        name,
        [
            ("employee_id", "string", None),
            ("department", "string", "department"),
            ("employee_name", "string", None),
        ],
        domain="employees",
    )


def _understand(question: str, table: CatalogTable):
    found = understand_question(question, WorkspaceCatalog(tables=(table,)), today=date(2026, 6, 1))
    assert found.action == "answer"
    assert found.primary is not None
    return found


def _rows(*rows: dict):
    return SimpleNamespace(rows=rows)


def test_highest_count_plan_aggregates_the_count_and_a_unique_winner_is_named():
    roster = _roster("staff_register")
    question = "Which department has the highest employee count?"
    found = _understand(question, roster)
    assert found.aggregation == "count"
    assert found.extreme == "max"
    assert "department" in found.group_by
    plan = build_plan(found, found.primary)
    assert plan is not None
    assert [item.alias for item in plan.aggregations] == ["record_count"]
    assert plan.aggregations[0].function == "count"
    answer, winners, columns = _ranked(
        found,
        found.primary,
        _rows(
            {"department": "Alpha", "record_count": 12},
            {"department": "Beta", "record_count": 4},
            {"department": "Gamma", "record_count": 9},
        ),
        per_period=False,
    )
    assert "Alpha" in answer
    assert "had the highest employee count at 12" in answer
    assert "Beta" not in answer
    assert "Gamma" not in answer
    assert "Currencies were not combined" not in answer
    assert "Not recorded" not in answer
    assert "currency" not in answer.lower()
    assert [row["group"] for row in winners] == ["Alpha"]
    assert winners[0]["amount"] == "12"
    assert all(column.key != "currency" for column in columns)


def test_tied_maxima_name_every_winner_from_the_rows():
    roster = _roster("people_roster")
    question = "Which department has the highest headcount?"
    found = _understand(question, roster)
    answer, winners, _columns = _ranked(
        found,
        found.primary,
        _rows(
            {"department": "North", "record_count": 8},
            {"department": "South", "record_count": 8},
            {"department": "West", "record_count": 3},
        ),
        per_period=False,
    )
    assert "North and South are tied for the highest employee count at 8" in answer
    assert "West" not in answer
    assert "Currencies were not combined" not in answer
    assert "Not recorded" not in answer
    assert {row["group"] for row in winners} == {"North", "South"}


def test_a_missing_count_is_not_treated_as_the_winner():
    roster = _roster("crew_list")
    found = _understand("Which department has the highest employee count?", roster)
    answer, winners, _columns = _ranked(
        found,
        found.primary,
        _rows(
            {"department": "Red", "record_count": 6},
            {"department": "Blue", "record_count": None},
            {"department": "Green", "record_count": 6},
        ),
        per_period=False,
    )
    assert "Red and Green are tied for the highest employee count at 6" in answer
    assert "Blue had no recorded employee count" in answer
    assert {row["group"] for row in winners} == {"Red", "Green"}
    assert "Currencies were not combined" not in answer


def test_all_missing_counts_do_not_invent_a_winner_or_a_currency():
    roster = _roster("crew_list")
    found = _understand("Which department has the highest employee count?", roster)
    answer, winners, _columns = _ranked(
        found,
        found.primary,
        _rows(
            {"department": "Red", "record_count": None},
            {"department": "Blue", "record_count": None},
        ),
        per_period=False,
    )
    assert winners == []
    assert "no numeric" in answer
    assert "Red" not in answer
    assert "Blue" not in answer
    assert "Not recorded" not in answer
    assert "Currencies were not combined" not in answer


def test_a_monetary_extreme_still_states_that_currencies_were_not_combined():
    ledger = _table(
        "expense_transactions",
        [
            ("transaction_date", "date", "transaction_date"),
            ("department", "string", "department"),
            ("amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
        domain="expenses",
    )
    found = _understand("Which department had the highest transaction expenditure?", ledger)
    answer, winners, columns = _ranked(
        found,
        found.primary,
        _rows(
            {"department": "Alpha", "currency_code": "USD", "total_amount": "10.00"},
            {"department": "Beta", "currency_code": "USD", "total_amount": "4.00"},
        ),
        per_period=False,
    )
    assert "Alpha" in answer
    assert "highest" in answer
    assert "USD" in answer
    assert "Currencies were not combined" in answer
    assert winners[0]["group"] == "Alpha"
    assert any(column.key == "currency" for column in columns)
