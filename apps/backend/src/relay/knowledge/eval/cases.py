"""Load a structured evaluation dataset.

The built-in file is the synthetic Relay set. A later company corpus can use
the same JSON shape and the same runner; nothing here is wired into the
assistant prompt.
"""

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DATASET_PATH = Path(__file__).resolve().parent / "dataset.json"
CORPUS_DIR = Path(__file__).resolve().parent / "corpus"
DATASET_VERSION = "relay-r2-synthetic-v1.1"
SUPPORTED_SUFFIXES = frozenset({".md", ".markdown", ".txt", ".pdf", ".docx"})

Category = Literal[
    "direct_factual",
    "policy",
    "numerical",
    "multi_document",
    "comparison",
    "historical",
    "procedural",
    "ambiguous",
    "insufficient_evidence",
    "conflict",
]
Behavior = Literal["grounded_answer", "insufficient_evidence", "conflict", "ambiguous", "partial"]
Difficulty = Literal["easy", "medium", "hard"]


class SourceReference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str
    section: str | None = None
    evidence: str | None = None


class EvalCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    test_id: str
    question: str
    expected_answer: str
    expected_document_ids: list[str]
    expected_source_references: list[SourceReference] = Field(default_factory=list)
    expected_behavior: Behavior
    difficulty: Difficulty
    category: Category
    requires_insufficient_evidence: bool = False
    forbidden_claims: list[str] = Field(default_factory=list)


def load_dataset(path: Path | None = None) -> list[EvalCase]:
    dataset = path if path is not None else DATASET_PATH
    payload = json.loads(dataset.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError("The evaluation dataset must be a list of cases.")
    cases = [EvalCase.model_validate(item) for item in payload]
    identifiers = [case.test_id for case in cases]
    if len(identifiers) != len(set(identifiers)):
        raise ValueError("Evaluation test ids must be unique.")
    for case in cases:
        if case.requires_insufficient_evidence != (case.expected_behavior == "insufficient_evidence"):
            raise ValueError(f"{case.test_id} has an inconsistent insufficient-evidence flag.")
        if case.expected_behavior != "insufficient_evidence" and not any(
            reference.evidence for reference in case.expected_source_references
        ):
            raise ValueError(f"{case.test_id} needs an evidence span.")
    return cases


def corpus_files(directory: Path | None = None) -> list[Path]:
    """Knowledge files only. Spreadsheets are left for a later ingestion path."""

    root = directory if directory is not None else CORPUS_DIR
    return sorted(
        path
        for path in root.rglob("*")
        if path.is_file() and path.suffix.lower() in SUPPORTED_SUFFIXES
    )
