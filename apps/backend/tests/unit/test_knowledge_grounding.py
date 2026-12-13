"""Provider configuration and grounded answers, without a live model call."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

import relay.knowledge.embeddings as embedding_providers
from relay.core.config import Settings
from relay.knowledge.errors import KnowledgeConfigError
from relay.knowledge.grounding import (
    INSUFFICIENT_ANSWER,
    DraftAnswer,
    answer_from_hits,
    build_messages,
    evidence_block,
)
from relay.knowledge.retrieve import RetrievedChunk
from relay.models.knowledge import EMBEDDING_DIMENSIONS


class _Boom:
    def complete(self, question, evidence):
        raise AssertionError("the generator should not be called")


class _Script:
    def complete(self, question, evidence):
        return DraftAnswer(
            sufficient=True,
            answer=f"Reports are due within 30 days. [{evidence[0].marker}]",
            used_evidence=(evidence[0].marker, 99),
            inferences=("  The deadline is strict.  ", ""),
        )


def test_a_missing_key_is_a_configuration_error(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    settings = Settings(
        _env_file=None,
        openai_api_key=None,
        openrouter_api_key=None,
        embedding_provider="openai",
        embedding_model="text-embedding-3-small",
    )

    with pytest.raises(KnowledgeConfigError) as exc:
        embedding_providers.build_embedding_provider(settings)

    assert exc.value.code == "embedding_not_configured"


def test_dimensions_must_match_the_vector_column():
    settings = Settings(
        _env_file=None,
        openai_api_key="sk-test",
        embedding_model="text-embedding-3-small",
        embedding_dimensions=3,
    )

    with pytest.raises(KnowledgeConfigError) as exc:
        embedding_providers.build_embedding_provider(settings)

    assert exc.value.code == "embedding_dimension_mismatch"


def test_an_unknown_provider_is_rejected():
    settings = Settings(
        _env_file=None,
        openai_api_key="sk-test",
        embedding_provider="made-up",
        embedding_model="text-embedding-3-small",
    )

    with pytest.raises(KnowledgeConfigError) as exc:
        embedding_providers.build_embedding_provider(settings)

    assert exc.value.code == "embedding_provider_unsupported"


def test_a_short_vector_is_rejected_instead_of_stored():
    settings = Settings(
        _env_file=None,
        openai_api_key="sk-test",
        embedding_model="text-embedding-3-small",
        embedding_dimensions=EMBEDDING_DIMENSIONS,
    )
    provider = embedding_providers.OpenAIEmbeddingProvider(
        settings,
        client=SimpleNamespace(
            embeddings=SimpleNamespace(create=lambda **_kwargs: SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[0.0])]))
        ),
    )

    with pytest.raises(KnowledgeConfigError) as exc:
        provider.embed_query("expense reports")

    assert exc.value.code == "embedding_dimension_mismatch"
    assert len(embedding_providers.require_dimensions([0.0] * EMBEDDING_DIMENSIONS)) == EMBEDDING_DIMENSIONS


def test_low_similarity_does_not_call_the_model_or_invent_a_citation():
    result = answer_from_hits("What is parental leave?", [_hit(0.1)], threshold=0.25, generator=_Boom())

    assert result.insufficient_evidence is True
    assert result.citations == ()
    assert result.answer == INSUFFICIENT_ANSWER


def test_citations_use_retrieved_chunks_and_drop_unknown_numbers():
    hit = _hit(0.9)
    result = answer_from_hits("When are expenses due?", [hit], threshold=0.25, generator=_Script())

    assert result.insufficient_evidence is False
    assert len(result.citations) == 1
    assert result.citations[0].chunk_id == hit.chunk_id
    assert result.citations[0].filename == "hr-policy.txt"
    assert result.citations[0].page == 2
    assert result.citations[0].section == "Expenses"
    assert result.citations[0].excerpt == hit.content
    assert "[1]" in result.answer
    assert result.inferences == ("The deadline is strict.",)


def test_a_sufficient_flag_without_a_real_citation_is_insufficient():
    class _Uncited:
        def complete(self, question, evidence):
            return DraftAnswer(True, "Everyone gets 40 days.", (), ())

    result = answer_from_hits("How much leave?", [_hit(0.8)], threshold=0.25, generator=_Uncited())

    assert result.insufficient_evidence is True
    assert result.citations == ()
    assert result.answer == INSUFFICIENT_ANSWER


def test_the_prompt_mentions_a_page_only_when_extraction_found_one():
    paged = _hit(0.8)
    plain = RetrievedChunk(
        chunk_id=uuid4(),
        document_id=uuid4(),
        chunk_index=1,
        content="The office is closed on Sundays.",
        filename="hours.txt",
        page=None,
        section=None,
        similarity=0.8,
        marker=2,
    )

    messages = build_messages("When is the office closed?", [paged, plain])
    evidence = messages[1]["content"]

    assert "hr-policy.txt, page 2, section Expenses" in evidence
    assert "hours.txt\nThe office is closed on Sundays." in evidence
    assert "hours.txt, page" not in evidence
    assert "Never invent a source" in messages[0]["content"]
    assert "page" not in evidence_block(plain)


def _hit(similarity: float) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid4(),
        document_id=uuid4(),
        chunk_index=0,
        content="Expense reports must be submitted within 30 days.",
        filename="hr-policy.txt",
        page=2,
        section="Expenses",
        similarity=similarity,
        marker=0,
    )
