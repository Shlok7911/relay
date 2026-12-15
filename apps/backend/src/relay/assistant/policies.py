"""Explain how policy excerpts relate. Precedence is never inferred."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

_AMOUNT = re.compile(
    r"(?P<currency>USD|EUR|GBP|QAR|AED|US\$|\$)\s*(?P<amount>\d[\d,]*(?:\.\d+)?)",
    re.IGNORECASE,
)
_SUPERSEDE = re.compile(
    r"\b(supersedes|supersede|takes precedence|prevails over|replaces the)\b",
    re.IGNORECASE,
)
_POLICY = re.compile(r"\b(polic(?:y|ies)|approv\w*|threshold|reimburs\w*|procurement)\b", re.IGNORECASE)


@dataclass(frozen=True)
class PolicyRelation:
    kind: str
    text: str


def relate_policies(
    documents: Sequence[tuple[str, str]],
    structured_amounts: Sequence[str] = (),
) -> PolicyRelation:
    """Compare quoted thresholds. Returns kind 'none' when there is nothing to compare."""

    stated = [(name, text, _amounts(text)) for name, text in documents if text.strip()]
    policy_docs = [item for item in stated if item[2] and _POLICY.search(item[1])]
    if len(policy_docs) >= 2:
        return _between_documents(policy_docs)
    if len(policy_docs) == 1 and structured_amounts:
        return _against_records(policy_docs[0], structured_amounts)
    return PolicyRelation("none", "")


def _between_documents(documents: list[tuple[str, str, tuple[str, ...]]]) -> PolicyRelation:
    left_name, left_text, left_amounts = documents[0]
    right_name, right_text, right_amounts = documents[1]
    left_sentence = _amount_sentence(left_text)
    right_sentence = _amount_sentence(right_text)
    supersede = _supersede_sentence(left_name, left_text) or _supersede_sentence(right_name, right_text)
    if left_amounts == right_amounts:
        return PolicyRelation(
            "consistent",
            f"{left_name} and {right_name} state the same figure ({left_amounts[0]}). "
            "Nothing in these excerpts disagrees.",
        )
    detail = (
        f"{left_name} states: {left_sentence} "
        f"{right_name} states: {right_sentence} "
        "The disagreement is between those figures."
    )
    if supersede:
        return PolicyRelation(
            "supersedes",
            f"{detail} Precedence is stated in the excerpts: {supersede}",
        )
    return PolicyRelation(
        "conflict",
        f"{detail} The excerpts do not say which document takes precedence. "
        "They appear inconsistent, and that should be confirmed before either rule is applied.",
    )


def _against_records(
    document: tuple[str, str, tuple[str, ...]],
    structured_amounts: Sequence[str],
) -> PolicyRelation:
    name, text, amounts = document
    recorded = tuple(dict.fromkeys(item.strip() for item in structured_amounts if item and item.strip()))
    if not recorded:
        return PolicyRelation("none", "")
    sentence = _amount_sentence(text)
    if amounts and recorded == amounts:
        return PolicyRelation(
            "consistent",
            f"{name} states {amounts[0]}, and the records show the same figure.",
        )
    shown = ", ".join(recorded)
    return PolicyRelation(
        "records",
        f"{name} states: {sentence} The records show {shown}. "
        "A recorded amount does not decide which policy applies, and these excerpts do not "
        "establish precedence between the document and the records.",
    )


def _amounts(text: str) -> tuple[str, ...]:
    found: list[str] = []
    for match in _AMOUNT.finditer(text):
        currency = match.group("currency").upper().replace("US$", "USD").replace("$", "USD")
        number = match.group("amount").replace(",", "")
        label = f"{currency} {number}"
        if label not in found:
            found.append(label)
    return tuple(found)


def _amount_sentence(text: str) -> str:
    for sentence in _sentences(text):
        if _AMOUNT.search(sentence):
            return sentence
    cleaned = " ".join(text.split())
    return cleaned[:240]


def _supersede_sentence(name: str, text: str) -> str | None:
    for sentence in _sentences(text):
        if _SUPERSEDE.search(sentence):
            return f"{name}: {sentence}"
    return None


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+", " ".join(text.split()))
    return [part.strip() for part in parts if part.strip()]
