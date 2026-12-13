"""Retrieval filters, hybrid ordering, citation checks, and the eval runner."""

import hashlib
from uuid import uuid4

from relay.core.config import Settings
from relay.knowledge.citations import confirm_stored_citations
from relay.knowledge.eval.hashing import HashEmbedder
from relay.knowledge.eval.runner import export_report, ingest_corpus, retrieval_signature, run_evaluation
from relay.knowledge.grounding import INSUFFICIENT_ANSWER, Citation, DraftAnswer, GroundedAnswer
from relay.knowledge.pipeline import delete_document
from relay.knowledge.retrieve import RetrievalFilter, search_chunks
from relay.models.knowledge import EMBEDDING_DIMENSIONS, Document, DocumentChunk
from relay.models.tables import Workspace

LEAVE = (
    "# Parental leave\n\n"
    "Primary caregivers receive 16 weeks of parental leave.\n\n"
    "# Sick leave\n\n"
    "Employees receive 10 days of paid sick leave each year.\n"
)
CANTEEN = "# Tuesday\n\nThe canteen serves grilled fish on Tuesday.\n"


class _Insufficient:
    def complete(self, question, evidence):
        return DraftAnswer(False, "The excerpts do not answer that.", (), ())


def test_top_k_metadata_filters_and_workspace_scope(session, tmp_path):
    settings = _settings()
    owner = _workspace(session, "Owner")
    other = _workspace(session, "Other")
    embedder = HashEmbedder()
    from relay.knowledge.pipeline import ingest_document

    leave = ingest_document(
        session, owner.id, "leave-policy.md", LEAVE.encode(), embedder=embedder, settings=settings, temp_root=tmp_path
    )
    ingest_document(
        session, owner.id, "canteen-menu.md", CANTEEN.encode(), embedder=embedder, settings=settings, temp_root=tmp_path
    )
    assert leave.status == "ready"
    vector = embedder.embed_query("How long is parental leave for primary caregivers?")

    top = search_chunks(session, owner.id, vector, limit=1)
    wider = search_chunks(session, owner.id, vector, limit=3)
    assert len(top) == 1
    assert len(wider) >= 2
    assert "16 weeks" in top[0].content
    assert "grilled fish" not in top[0].content

    sick = search_chunks(
        session,
        owner.id,
        vector,
        limit=5,
        filters=RetrievalFilter(section="Sick leave"),
    )
    assert sick
    assert all("16 weeks" not in hit.content for hit in sick)
    assert all(hit.section == "Sick leave" for hit in sick)

    by_document = search_chunks(
        session,
        owner.id,
        vector,
        limit=5,
        filters=RetrievalFilter(document_ids=(leave.id,), content_types=("text/markdown",)),
    )
    assert by_document
    assert {hit.document_id for hit in by_document} == {leave.id}

    assert search_chunks(
        session,
        owner.id,
        vector,
        limit=5,
        filters=RetrievalFilter(content_types=("application/pdf",)),
    ) == []
    assert search_chunks(session, other.id, vector, limit=5) == []
    assert search_chunks(
        session,
        other.id,
        vector,
        limit=5,
        filters=RetrievalFilter(document_ids=(leave.id,)),
    ) == []


def test_status_and_page_filters_stay_inside_the_workspace(session):
    owner = _workspace(session, "Pages")
    other = _workspace(session, "Elsewhere")
    ready = _document(session, owner.id, "handbook.pdf", "application/pdf")
    processing = _document(session, owner.id, "draft.pdf", "application/pdf", status="processing")
    _store_chunk(session, ready, "Page two covers the Lisbon office.", page=2, chunk_index=0)
    _store_chunk(session, ready, "Page four covers the warehouse.", page=4, chunk_index=1)
    _store_chunk(session, processing, "This draft is not ready.", page=2, chunk_index=0)
    vector = [0.0] * EMBEDDING_DIMENSIONS
    vector[0] = 1.0

    default = search_chunks(session, owner.id, vector, limit=10)
    assert {hit.filename for hit in default} == {"handbook.pdf"}
    page_two = search_chunks(session, owner.id, vector, limit=10, filters=RetrievalFilter(page=2))
    assert [hit.content for hit in page_two] == ["Page two covers the Lisbon office."]
    drafts = search_chunks(
        session,
        owner.id,
        vector,
        limit=10,
        filters=RetrievalFilter(statuses=("processing",)),
    )
    assert [hit.filename for hit in drafts] == ["draft.pdf"]
    assert search_chunks(session, other.id, vector, limit=10, filters=RetrievalFilter(page=2)) == []


def test_hybrid_search_promotes_an_exact_identifier_vector_search_ranks_second(session):
    workspace = _workspace(session, "Hybrid")
    distractor = _document(session, workspace.id, "guidance.txt", "text/plain")
    evidence = _document(session, workspace.id, "contract-acme.md", "text/markdown")
    _store_chunk(
        session,
        distractor,
        "General travel guidance for staff.",
        embedding=_axis(0),
    )
    _store_chunk(
        session,
        evidence,
        "Contract CTR-2024-014 notice deadline is 60 days before expiry.",
        embedding=_blend(0, 1, 0.4),
    )
    question = "What is the notice deadline for CTR-2024-014?"
    vector = _axis(0)

    vector_hits = search_chunks(session, workspace.id, vector, limit=1, query_text=question, mode="vector")
    hybrid_hits = search_chunks(
        session,
        workspace.id,
        vector,
        limit=1,
        query_text=question,
        mode="hybrid",
        candidate_pool=5,
    )

    assert "General travel" in vector_hits[0].content
    assert "CTR-2024-014" in hybrid_hits[0].content

    reranked = search_chunks(
        session,
        workspace.id,
        vector,
        limit=2,
        query_text=question,
        mode="vector",
        rerank=True,
        candidate_pool=5,
    )
    assert "CTR-2024-014" in reranked[0].content
    assert reranked[0].rank_after == 1
    assert reranked[0].rank_before > 1
    assert reranked[0].method == "vector"

    hybrid_rerank = search_chunks(
        session,
        workspace.id,
        vector,
        limit=1,
        query_text=question,
        mode="hybrid",
        rerank=True,
        candidate_pool=5,
    )
    assert "CTR-2024-014" in hybrid_rerank[0].content
    assert hybrid_rerank[0].method == "hybrid"


def test_citations_must_match_a_live_chunk_in_this_workspace(session, tmp_path):
    owner = _workspace(session, "Citations")
    other = _workspace(session, "Outside")
    document = _document(session, owner.id, "leave-policy.md", "text/markdown")
    chunk = _store_chunk(session, document, "Primary caregivers receive 16 weeks of parental leave.")
    other_document = _document(session, other.id, "leave-policy.md", "text/markdown")
    other_chunk = _store_chunk(session, other_document, "Primary caregivers receive 16 weeks of parental leave.")
    valid = _answer(chunk, "Primary caregivers receive 16 weeks of parental leave. [1]")
    confirmed = confirm_stored_citations(session, owner.id, valid)

    assert confirmed.insufficient_evidence is False
    assert confirmed.citations[0].chunk_id == chunk.id
    assert confirmed.citations[0].excerpt == chunk.content

    tampered = _answer(chunk, "Primary caregivers receive 16 weeks of parental leave. [1]", excerpt="Invented excerpt.")
    assert confirm_stored_citations(session, owner.id, tampered).insufficient_evidence is True

    unsupported = _answer(chunk, "The secondary caregiver stipend is 9000. [1]")
    rejected = confirm_stored_citations(session, owner.id, unsupported)
    assert rejected.insufficient_evidence is True
    assert "9000" not in rejected.answer

    mismatched = _answer(chunk, valid.answer)
    mismatched = GroundedAnswer(
        answer=mismatched.answer,
        insufficient_evidence=False,
        citations=(
            Citation(
                marker=1,
                document_id=other_document.id,
                chunk_id=chunk.id,
                filename="leave-policy.md",
                page=None,
                section="Parental leave",
                chunk_index=chunk.chunk_index,
                excerpt=chunk.content,
                similarity=0.9,
            ),
        ),
        inferences=(),
        sources_retrieved=1,
    )
    assert confirm_stored_citations(session, owner.id, mismatched).insufficient_evidence is True

    assert confirm_stored_citations(session, owner.id, _answer(other_chunk, valid.answer)).insufficient_evidence is True
    missing = _answer(chunk, valid.answer)
    missing = GroundedAnswer(
        answer=missing.answer,
        insufficient_evidence=False,
        citations=(Citation(
            marker=1,
            document_id=uuid4(),
            chunk_id=uuid4(),
            filename="missing.md",
            page=None,
            section=None,
            chunk_index=0,
            excerpt=chunk.content,
            similarity=0.9,
        ),),
        inferences=(),
        sources_retrieved=1,
    )
    assert confirm_stored_citations(session, owner.id, missing).citations == ()

    delete_document(session, owner.id, document.id, temp_root=tmp_path)
    deleted = confirm_stored_citations(session, owner.id, valid)
    assert deleted.insufficient_evidence is True
    assert deleted.answer == INSUFFICIENT_ANSWER


def test_evaluation_report_is_reproducible_and_separates_failure_stages(session, tmp_path):
    workspace = _workspace(session, "Evaluation")
    settings = _settings()
    embedder = HashEmbedder()
    ingest_corpus(session, workspace.id, embedder, settings, temp_root=tmp_path)
    first = run_evaluation(session, workspace.id, embedder, settings=settings, stage="retrieval")
    second = run_evaluation(session, workspace.id, embedder, settings=settings, stage="retrieval")

    class _Boom:
        def complete(self, question, evidence):
            raise AssertionError("retrieval-only evaluation must not call the generator")

    retrieval_only = run_evaluation(
        session, workspace.id, embedder, settings=settings, stage="retrieval", generator=_Boom()
    )
    graded = run_evaluation(session, workspace.id, embedder, settings=settings, generator=_Insufficient(), stage="full")

    assert first["case_count"] >= 50
    assert first["kind"] != "live"
    assert first["stage"] == "retrieval"
    assert retrieval_signature(first) == retrieval_signature(second)
    assert retrieval_signature(retrieval_only) == retrieval_signature(first)
    for mode in ("vector", "hybrid", "vector_rerank", "hybrid_rerank"):
        levels = first["modes"][mode]["levels"]
        for cutoff in ("3", "5", "10"):
            assert levels["document"][cutoff]["cases"] > 0
            assert levels["evidence"][cutoff]["cases"] > 0
            assert levels["evidence"][cutoff]["cases"] == levels["document"][cutoff]["cases"]
        assert first["modes"][mode]["latency_ms"]["average"] >= 0
        assert "p95" in first["modes"][mode]["latency_ms"]
        assert first["modes"][mode]["answers"]["checked"] == 0
    employee = next(item for item in first["cases"] if item["test_id"] == "R2-002")
    retrieved = employee["modes"]["vector"]["retrieved"]
    assert any(hit["evidence_hit"] for hit in retrieved)
    assert any(hit["document_hit"] and not hit["evidence_hit"] for hit in retrieved) or _employee_document_is_broader(session, workspace.id)

    answers = graded["modes"]["vector"]["answers"]
    assert answers["answer_failures"] > 0
    assert answers["retrieval_failures"] > 0
    assert answers["ok"] > 0
    destination = tmp_path / "report.json"
    export_report(first, destination)
    assert '"case_count"' in destination.read_text(encoding="utf-8")


def _employee_document_is_broader(session, workspace_id):
    from relay.knowledge.eval.cases import load_dataset
    from relay.knowledge.eval.runner import _ranked
    from relay.knowledge.pipeline import list_chunks, list_documents

    case = next(item for item in load_dataset() if item.test_id == "R2-002")
    document_id = next(document.id for document, _count in list_documents(session, workspace_id) if document.filename == "hq-guide.md")
    chunks = list_chunks(session, workspace_id, document_id)
    ranked = []
    for chunk in chunks:
        hit = type("Hit", (), {"filename": "hq-guide.md", "content": chunk.content, "section": (chunk.chunk_metadata or {}).get("section")})()
        ranked.append(_ranked(hit, case))
    return any(item.covered_documents and not item.covered_evidence for item in ranked) and any(item.covered_evidence for item in ranked)


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        rag_chunk_size=800,
        rag_chunk_overlap=120,
        rag_top_k=5,
        rag_min_similarity=0.25,
        rag_retrieval_mode="vector",
        rag_rerank=False,
    )


def _workspace(session, name: str) -> Workspace:
    workspace = Workspace(name=name, slug=f"{name.lower()}-{uuid4().hex[:8]}")
    session.add(workspace)
    session.flush()
    return workspace


def _document(session, workspace_id, filename: str, content_type: str, *, status: str = "ready") -> Document:
    document = Document(
        workspace_id=workspace_id,
        filename=filename,
        content_type=content_type,
        file_size=32,
        checksum=hashlib.sha256(filename.encode()).hexdigest(),
        status=status,
    )
    session.add(document)
    session.flush()
    return document


def _store_chunk(session, document: Document, content: str, *, embedding=None, page=None, chunk_index=0) -> DocumentChunk:
    metadata: dict = {"filename": document.filename}
    if page is not None:
        metadata["page"] = page
    chunk = DocumentChunk(
        workspace_id=document.workspace_id,
        document_id=document.id,
        chunk_index=chunk_index,
        content=content,
        chunk_metadata=metadata,
        embedding=embedding if embedding is not None else _axis(0),
    )
    session.add(chunk)
    session.flush()
    return chunk


def _axis(index: int) -> list[float]:
    vector = [0.0] * EMBEDDING_DIMENSIONS
    vector[index] = 1.0
    return vector


def _blend(left: int, right: int, left_weight: float) -> list[float]:
    vector = [0.0] * EMBEDDING_DIMENSIONS
    vector[left] = left_weight
    vector[right] = (1.0 - left_weight ** 2) ** 0.5
    return vector


def _answer(chunk: DocumentChunk, text: str, *, excerpt: str | None = None) -> GroundedAnswer:
    return GroundedAnswer(
        answer=text,
        insufficient_evidence=False,
        citations=(
            Citation(
                marker=1,
                document_id=chunk.document_id,
                chunk_id=chunk.id,
                filename="leave-policy.md",
                page=None,
                section="Parental leave",
                chunk_index=chunk.chunk_index,
                excerpt=chunk.content if excerpt is None else excerpt,
                similarity=0.9,
            ),
        ),
        inferences=(),
        sources_retrieved=1,
    )
