"""Phase 1 reproduction of the clarification-to-entity failure. Not a unit test."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from relay.main import create_app

WORKSPACE = "6b01b8ce-4ed0-4831-8199-881be1f1093a"
OUT = Path(__file__).with_name("m6_northstar_live.json")

SEQUENCES = {
    "clarification_entity": [
        "What does our leave policy say?",
        "What are the eligibility requirements for taking time off?",
        "Who approves more than 10 consecutive working days of annual leave?",
        "Who is the department head?",
        "People & Culture",
        "What is the office wifi password?",
    ],
    "hr_lead": ["Who is our HR lead?"],
    "purchase_orders": [
        "Show purchase orders by vendor.",
        "Only for 2025.",
    ],
}


def summarize(payload: dict) -> dict:
    structured = payload.get("structured_evidence") or {}
    sources = payload.get("structured_sources") or []
    citations = payload.get("citations") or []
    context = payload.get("conversation_context") or {}
    execution = payload.get("execution") or {}
    return {
        "status": payload.get("status"),
        "route": payload.get("route"),
        "continuity": (execution or {}).get("continuity") or payload.get("continuity"),
        "interpreted_intent": payload.get("interpreted_intent"),
        "answer": payload.get("answer"),
        "clarification_question": payload.get("clarification_question"),
        "clarification_options": payload.get("clarification_options"),
        "citation_count": len(citations),
        "citation_files": [item.get("filename") for item in citations],
        "empty_citation_excerpts": sum(1 for item in citations if not (item.get("excerpt") or "").strip()),
        "limitations": payload.get("limitations"),
        "missing_evidence": payload.get("missing_evidence"),
        "warnings": payload.get("warnings"),
        "applied_filters": payload.get("applied_filters"),
        "aggregations": payload.get("aggregations"),
        "matched_record_count": payload.get("matched_record_count"),
        "structured_status": structured.get("status"),
        "structured_datasets": [item.get("dataset_name") or item.get("provenance_label") for item in sources],
        "rows_preview": (structured.get("rows") or [])[:4],
        "original_question": context.get("original_question"),
        "pending_clarification": context.get("pending_clarification"),
        "subject_label": context.get("subject_label"),
        "subject_kind": context.get("subject_kind"),
        "scope_kind": None,
    }


def run_sequence(client: TestClient, questions: list[str]) -> list[dict]:
    context = None
    turns = []
    for index, question in enumerate(questions, start=1):
        body = {"question": question}
        if context is not None:
            body["conversation_context"] = context
        response = client.post(
            "/api/v1/assistant/query",
            headers={"X-Workspace-Id": WORKSPACE},
            json=body,
        )
        payload = response.json() if response.headers.get("content-type", "").startswith("application/json") else {"raw": response.text}
        item = {"turn": index, "question": question, "http_status": response.status_code, **summarize(payload if isinstance(payload, dict) else {})}
        if isinstance(payload, dict):
            execution = payload.get("execution") or {}
            item["steps"] = execution.get("nodes") or []
            context = payload.get("conversation_context")
        turns.append(item)
        print(f"  {index} {response.status_code} {item.get('status')} {item.get('route')} {item.get('continuity')}")
        print("  " + (item.get("answer") or "")[:280].replace("\n", " "))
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
