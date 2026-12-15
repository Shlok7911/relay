"""Grouped superlatives name the maximum and any ties from the SQL rows."""

from types import SimpleNamespace

from relay.structured.query.extremes import interpret_grouped_extreme
from relay.structured.query.service import _build_explanation


def test_unique_maximum_names_the_quarter_and_the_figure():
    text = interpret_grouped_extreme(
        "Which quarter had the highest expenditure?",
        [
            {"quarter": "2025-Q1", "total_amount": "100.00"},
            {"quarter": "2025-Q2", "total_amount": "240.50"},
            {"quarter": "2025-Q3", "total_amount": "80"},
            {"quarter": "2025-Q4", "total_amount": "90"},
        ],
        sources=["Expenses version 3"],
    )
    assert text is not None
    assert "2025-Q2" in text
    assert "240.50" in text
    assert "highest" in text
    assert "Expenses version 3" in text
    assert "2025-Q1" not in text
    assert "2025-Q3" not in text


def test_two_way_tie_names_both_groups():
    text = interpret_grouped_extreme(
        "Which quarter had the highest expenditure?",
        [
            {"quarter": "2025-Q1", "total_amount": 100},
            {"quarter": "2025-Q2", "total_amount": 100},
            {"quarter": "2025-Q3", "total_amount": 40},
        ],
        sources=["Invoices version 1"],
    )
    assert text is not None
    assert "tied" in text
    assert "2025-Q1" in text
    assert "2025-Q2" in text
    assert "2025-Q3" not in text
    assert "100" in text


def test_multiple_tied_maxima_are_all_named():
    text = interpret_grouped_extreme(
        "Which month had the highest expenditure?",
        [
            {"month": "Jan", "total_amount": "5"},
            {"month": "Feb", "total_amount": "5"},
            {"month": "Mar", "total_amount": "5"},
        ],
    )
    assert text is not None
    assert "tied" in text
    assert "Jan" in text and "Feb" in text and "Mar" in text


def test_empty_results_do_not_invent_a_winner():
    text = interpret_grouped_extreme("Which quarter had the highest expenditure?", [], sources=["Expenses version 1"])
    assert text is not None
    assert "No grouped results" in text
    assert "cannot be identified" in text


def test_null_aggregation_values_do_not_invent_a_winner():
    text = interpret_grouped_extreme(
        "Which quarter had the highest expenditure?",
        [
            {"quarter": "2025-Q1", "total_amount": None},
            {"quarter": "2025-Q2", "total_amount": None},
        ],
    )
    assert text is not None
    assert "no numeric" in text
    assert "2025-Q1" not in text


def test_explanation_uses_the_rows_and_does_not_call_the_model():
    class Explainer:
        def explain(self, question, summary):
            raise AssertionError("the model must not recompute the maximum")

    text = _build_explanation(
        question="Which quarter had the highest expenditure?",
        validated=SimpleNamespace(active_tables={"ledger": SimpleNamespace(dataset_name="Expenses", version_number=4)}),
        exec_result=None,
        rows_list=[{"quarter": "2025-Q3", "total_amount": "10"}, {"quarter": "2025-Q4", "total_amount": "3"}],
        agg_payload=[],
        warnings=[],
        exclusions=SimpleNamespace(total_excluded=0),
        explainer=Explainer(),
        settings=None,
        used_custom_planner=True,
    )
    assert "2025-Q3" in text
    assert "10" in text
    assert "2025-Q4" not in text
    assert "Expenses version 4" in text
