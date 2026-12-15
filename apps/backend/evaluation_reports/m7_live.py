"""Live M7 checks against the Northstar workspace. Not a unit test."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from relay.main import create_app

WORKSPACE = "6b01b8ce-4ed0-4831-8199-881be1f1093a"
OUT = Path(__file__).with_name("m7_northstar_live.json")

SEQUENCES = {
    "job_levels_directory": [
        "How many job levels are there?",
        "employee_directory",
    ],
    "job_levels_bands": [
        "How many job levels are there?",
        "compensation_bands",
    ],
    "employees_directory": [
        "How many employees are there?",
        "employee_directory",
    ],
    "employees_by_department": [
        "How many employees are in each department?",
        "employee_directory",
    ],
    "purchase_orders": [
        "Show purchase orders by vendor.",
        "Only for 2025.",
        "Break that down by quarter.",
        "Show the top three.",
    ],
    "headcount_conflict": ["How many people do we employ?"],
    "ceo": ["Who's the CEO?"],
    "ceo_email": ["What is the CEO's email?"],
    "procurement_owner": ["Who owns procurement?"],
    "leave_policy": ["What does our leave policy say?"],
    "m6_clarification": [
        "What does our leave policy say?",
        "What are the eligibility requirements for taking time off?",
        "Who approves more than 10 consecutive working days of annual leave?",
        "Who is the department head?",
        "People & Culture",
        "What is the office wifi password?",
    ],
}


def summarize(payload: dict) -> dict:
    structured = payload.get("structured_evidence") or {}
    citations = payload.get("citations") or []
    context = payload.get("conversation_context") or {}
    execution = payload.get("execution") or {}
    intent = context.get("analytical_intent") or {}
    return {
        "status": payload.get("status"),
        "route": payload.get("route"),
        "continuity": execution.get("continuity"),
        "interpreted_intent": payload.get("interpreted_intent"),
        "answer": payload.get("answer"),
        "clarification_question": payload.get("clarification_question"),
        "clarification_options": payload.get("clarification_options"),
        "citation_count": len(citations),
        "citation_files": [item.get("filename") for item in citations],
        "empty_citation_excerpts": sum(1 for item in citations if not str(item.get("excerpt") or "").strip()),
        "limitations": payload.get("limitations"),
        "missing_evidence": payload.get("missing_evidence"),
        "conflicts": payload.get("conflicts"),
        "applied_filters": payload.get("applied_filters"),
        "aggregations": payload.get("aggregations"),
        "matched_record_count": payload.get("matched_record_count"),
        "structured_status": structured.get("status"),
        "structured_intent": structured.get("interpreted_intent"),
        "structured_sources": [item.get("dataset_name") for item in (structured.get("sources") or [])],
        "rows_preview": (structured.get("rows") or [])[:8],
        "original_question": context.get("original_question"),
        "pending_clarification": context.get("pending_clarification"),
        "clarification_dimension": context.get("clarification_dimension"),
        "analytical_attribute": intent.get("attribute") if isinstance(intent, dict) else None,
        "analytical_aggregation": intent.get("aggregation") if isinstance(intent, dict) else None,
        "analytical_metric": intent.get("metric_id") if isinstance(intent, dict) else None,
    }


def run_sequence(client: TestClient, questions: list[str]) -> list[dict]:
    context = None
    turns = []
    for index, question in enumerate(questions, start=1):
        body: dict = {"question": question}
        if context is not None:
            body["conversation_context"] = context
        response = client.post(
            "/api/v1/assistant/query",
            headers={"X-Workspace-Id": WORKSPACE},
            json=body,
        )
        payload = response.json() if response.headers.get("content-type", "").startswith("application/json") else {"raw": response.text}
        item = {
            "turn": index,
            "question": question,
            "http_status": response.status_code,
            **summarize(payload if isinstance(payload, dict) else {}),
        }
        if isinstance(payload, dict):
            context = payload.get("conversation_context")
        turns.append(item)
        print(f"  {index} {response.status_code} {item.get('status')} {item.get('route')} {item.get('continuity')}")
        print("  " + str(item.get("answer") or "")[:320].replace("\n", " "))
        aggregations = item.get("aggregations") or []
        if aggregations:
            print("  agg " + ", ".join(str(item.get("label")) for item in aggregations))
    return turns


def main() -> None:
    client = TestClient(create_app())
    captured = {}
    for name, questions in SEQUENCES.items():
        print(f"== {name} ==")
        captured[name] = run_sequence(client, questions)
    OUT.write_text(json.dumps(captured, indent=2, default=str), encoding="utf-8")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
