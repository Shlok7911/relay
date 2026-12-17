"""Execute a validated routing decision against existing knowledge services.

Hybrid document retrieval and structured querying run concurrently. This
layer does not synthesize a combined answer.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from relay.assistant.catalog import load_routing_catalog
from relay.assistant.errors import AssistantError
from relay.assistant.router import CapabilityRouter, decide_route
from relay.assistant.schemas import (
    CapabilityFailure,
    DocumentEvidenceBundle,
    OrchestrationResult,
    RoutingCatalog,
    RoutingDecision,
)
from relay.core.config import Settings, get_settings
from relay.assistant.coverage import retrieve_covered_documents
from relay.knowledge.embeddings import EmbeddingProvider
from relay.knowledge.errors import KnowledgeError
from relay.schemas.structured_query import StructuredQueryResponse
from relay.structured.errors import StructuredError
from relay.structured.query.catalog_loader import load_workspace_catalog
from relay.structured.query.expenditure import (
    can_calculate_expenditure_extreme,
    parse_expenditure_extreme,
)
from relay.structured.query.continuity import StructuredMemory
from relay.structured.query.intelligence import mentions_source_document, structured_route_hint, understand_question
from relay.structured.query.llm import StructuredAnswerExplainer, StructuredQueryPlanner
from relay.structured.query.plan import DateOrder
from relay.structured.query.service import answer_structured_question

_COMPANY_HEADCOUNT = re.compile(
    r"^(?:what(?:'s| is) (?:our|the) (?:total |company )?headcount\b|"
    r"how many (?:people|employees|staff) (?:do we (?:employ|have)|are there|does the company employ))\b",
    re.IGNORECASE,
)


def _company_headcount(question: str) -> bool:
    clause = question.split("\n", 1)[0].strip()
    return _COMPANY_HEADCOUNT.match(clause) is not None


_PROVIDER_ROUTE_CODES = frozenset(
    {
        "assistant_unavailable",
        "assistant_unauthorized",
        "assistant_insufficient_credits",
        "assistant_not_configured",
        "assistant_provider_unsupported",
        "invalid_model_output",
    }
)

DocumentRetrieveFn = Callable[..., DocumentEvidenceBundle]
StructuredQueryFn = Callable[..., StructuredQueryResponse]


def orchestrate_question(
    session: Session,
    workspace_id: UUID,
    question: str,
    *,
    router: CapabilityRouter,
    catalog: RoutingCatalog | None = None,
    embedder: EmbeddingProvider | None = None,
    retrieve_documents: DocumentRetrieveFn | None = None,
    query_structured: StructuredQueryFn | None = None,
    planner: StructuredQueryPlanner | None = None,
    explainer: StructuredAnswerExplainer | None = None,
    settings: Settings | None = None,
    date_order: DateOrder | None = None,
    memory: StructuredMemory | None = None,
    parallel: bool = True,
) -> OrchestrationResult:
    started = time.perf_counter()
    cleaned = question.strip()
    active_catalog = catalog if catalog is not None else load_routing_catalog(session, workspace_id)
    routing = select_route(
        session,
        workspace_id,
        cleaned,
        router=router,
        catalog=active_catalog,
        memory=memory,
    )
    result, _retries = execute_routed(
        session,
        workspace_id,
        cleaned,
        routing,
        embedder=embedder,
        retrieve_documents=retrieve_documents,
        query_structured=query_structured,
        planner=planner,
        explainer=explainer,
        settings=settings,
        date_order=date_order,
        memory=memory,
        parallel=parallel,
    )
    return result.model_copy(update={"duration_ms": _elapsed_ms(started)})


def select_route(
    session: Session,
    workspace_id: UUID,
    question: str,
    *,
    router: CapabilityRouter,
    catalog: RoutingCatalog,
    memory: StructuredMemory | None = None,
) -> RoutingDecision:
    """Choose a catalog-checked route. This does not retrieve evidence or run SQL."""

    cleaned = question.strip()
    from relay.assistant.entities import (
        attribute_of_subject,
        is_profile_question,
        is_role_membership_question,
        latest_clause,
        pronoun_reference,
        requested_attribute,
    )

    clause = latest_clause(cleaned)
    if (
        _policy_approval(clause)
        or _documented_invoice_rule(clause)
        or _policy_approval(cleaned)
        or _documented_invoice_rule(cleaned)
    ):
        return RoutingDecision(
            route="documents",
            interpreted_intent="Documented policy rule",
            required_capabilities=("documents",),
            reasoning_summary=(
                "The question asks for a documented rule, not a total stored in a dataset."
            ),
        )
    if "\nFollow-up:" not in cleaned and "\nUser clarification:" not in cleaned and (
        is_profile_question(clause)
        or is_role_membership_question(clause)
        or (requested_attribute(clause) is not None and pronoun_reference(clause))
        or attribute_of_subject(clause)
    ):
        return RoutingDecision(
            route="hybrid",
            interpreted_intent="Organisational entity",
            required_capabilities=("documents", "structured_data"),
            reasoning_summary=(
                "The question asks about a person, role, department, or vendor. "
                "Documents and structured records are both queried. Contact details are included only when a record contains them."
            ),
        )
    try:
        return (
            _intelligence_routing(session, workspace_id, cleaned, memory=memory)
            or _expenditure_routing(session, workspace_id, cleaned)
            or decide_route(cleaned, catalog, router=router)
        )
    except AssistantError as exc:
        if exc.code not in _PROVIDER_ROUTE_CODES:
            raise
        return RoutingDecision(
            route="unsupported",
            interpreted_intent="The language model is unavailable",
            required_capabilities=(),
            reasoning_summary=(
                "The language model is unavailable, so this question was not routed. "
                "No documents were retrieved and no answer was produced from them. "
                "Retry when the model is available."
            ),
            warnings=("provider_unavailable",),
        )


def execute_routed(
    session: Session,
    workspace_id: UUID,
    question: str,
    routing: RoutingDecision,
    *,
    embedder: EmbeddingProvider | None = None,
    retrieve_documents: DocumentRetrieveFn | None = None,
    query_structured: StructuredQueryFn | None = None,
    planner: StructuredQueryPlanner | None = None,
    explainer: StructuredAnswerExplainer | None = None,
    settings: Settings | None = None,
    date_order: DateOrder | None = None,
    memory: StructuredMemory | None = None,
    parallel: bool = True,
    attempts: int = 1,
) -> tuple[OrchestrationResult, int]:
    """Run the capabilities named on an existing routing decision.

    ``attempts`` bounds retries of a transient failure. Validation and abstention
    errors are not retried. The returned count is extra attempts, not successes.
    """

    started = time.perf_counter()
    cleaned = question.strip()
    active_settings = settings if settings is not None else get_settings()
    if routing.route in {"clarification", "unsupported"}:
        return (
            OrchestrationResult(
                question=cleaned,
                routing=routing,
                duration_ms=_elapsed_ms(started),
            ),
            0,
        )

    run_documents = "documents" in routing.required_capabilities
    run_structured = "structured_data" in routing.required_capabilities
    document_fn = retrieve_documents or _default_document_retriever(
        embedder=embedder,
        settings=active_settings,
        document_ids=routing.candidate_document_ids,
    )
    structured_fn = query_structured or _default_structured_query(
        planner=planner,
        explainer=explainer,
        settings=active_settings,
        dataset_ids=routing.candidate_dataset_ids,
        date_order=date_order,
        memory=memory,
    )

    use_parallel = bool(parallel and run_documents and run_structured)
    isolate = use_parallel and retrieve_documents is None and query_structured is None
    bind = session.get_bind() if isolate else None
    bounded = max(1, attempts)

    document_evidence = None
    structured_result = None
    document_error = None
    structured_error = None
    retries = 0

    if use_parallel:
        with ThreadPoolExecutor(max_workers=2) as pool:
            doc_future = pool.submit(
                _invoke_documents,
                _child_session(bind) if isolate else session,
                workspace_id,
                cleaned,
                document_fn,
                close_session=isolate,
                attempts=bounded,
                bind=bind if isolate else None,
            )
            struct_future = pool.submit(
                _invoke_structured,
                _child_session(bind) if isolate else session,
                workspace_id,
                cleaned,
                structured_fn,
                close_session=isolate,
                attempts=bounded,
                bind=bind if isolate else None,
            )
            document_evidence, document_error, doc_retries = doc_future.result()
            structured_result, structured_error, struct_retries = struct_future.result()
            retries = doc_retries + struct_retries
    else:
        if run_documents:
            document_evidence, document_error, retries = _invoke_documents(
                session,
                workspace_id,
                cleaned,
                document_fn,
                close_session=False,
                attempts=bounded,
            )
        if run_structured:
            structured_result, structured_error, struct_retries = _invoke_structured(
                session,
                workspace_id,
                cleaned,
                structured_fn,
                close_session=False,
                attempts=bounded,
            )
            retries += struct_retries

    return (
        OrchestrationResult(
            question=cleaned,
            routing=routing,
            document_evidence=document_evidence,
            structured_result=structured_result,
            document_error=document_error,
            structured_error=structured_error,
            executed_in_parallel=use_parallel,
            duration_ms=_elapsed_ms(started),
        ),
        retries,
    )


def _documented_invoice_rule(question: str) -> bool:
    """Dispute handling is a policy rule. An invoice total stays on the structured path."""

    text = question.lower()
    if any(token in text for token in ("how many", "how much", "total", "sum of", "headcount", "count")):
        return False
    return any(
        phrase in text
        for phrase in (
            "invoice is disputed",
            "disputed invoice",
            "undisputed portion",
            "when an invoice is disputed",
        )
    )


def _policy_approval(question: str) -> bool:
    """Approval rules live in documents. A total or count stays on the structured path."""

    text = question.lower()
    if any(token in text for token in ("how many", "how much", "total", "sum of", "headcount")):
        return False
    return any(
        phrase in text
        for phrase in ("who must approve", "who should approve", "who can approve", "who has to approve")
    )


def _intelligence_routing(
    session: Session,
    workspace_id: UUID,
    question: str,
    *,
    memory: StructuredMemory | None = None,
) -> RoutingDecision | None:
    """Use structured data when metric compatibility can be decided without the router."""

    clause = question.split("\nFollow-up:", 1)[-1]
    if "\nUser clarification:" in clause:
        clause = clause.split("\nUser clarification:", 1)[-1]
    if mentions_source_document(clause):
        return None
    follow_up = "\nFollow-up:" in question
    if follow_up and memory is not None and memory.relationship_ids:
        return RoutingDecision(
            route="structured_data",
            interpreted_intent="Continue the previous cross-dataset query.",
            required_capabilities=("structured_data",),
            reasoning_summary=(
                "The follow-up keeps the previous approved relationship, metric, and currency. "
                "It does not choose a new join."
            ),
        )
    # Injected unit-test sessions are not queryable. Leave those questions on the router.
    if not hasattr(session, "execute"):
        return None
    catalog = load_workspace_catalog(session, workspace_id)
    if not follow_up and _company_headcount(question):
        return RoutingDecision(
            route="hybrid",
            interpreted_intent="Company headcount",
            required_capabilities=("documents", "structured_data"),
            reasoning_summary=(
                "A company-wide headcount can appear in both structured records and documents. "
                "Both are queried, and a difference is reported instead of choosing one figure."
            ),
        )
    if follow_up:
        understanding = understand_question(question, catalog, memory=memory)
        if understanding.action == "defer":
            return None
        label = understanding.metric_label or "Structured business data"
    else:
        label = structured_route_hint(question, catalog)
        if label is None:
            return None
    return RoutingDecision(
        route="structured_data",
        interpreted_intent=label,
        required_capabilities=("structured_data",),
        reasoning_summary=(
            "The question maps to a structured business metric. "
            "Metric, date, and filter compatibility are checked before any query runs."
        ),
    )


def _expenditure_routing(session: Session, workspace_id: UUID, question: str) -> RoutingDecision | None:
    """Use structured data directly when every source and currency can be calculated."""

    scope = parse_expenditure_extreme(question)
    if scope is None:
        return None
    catalog = load_workspace_catalog(session, workspace_id)
    if not can_calculate_expenditure_extreme(question, catalog):
        return None
    adjective = "Highest" if scope.direction == "max" else "Lowest"
    return RoutingDecision(
        route="structured_data",
        interpreted_intent=(
            f"{adjective} {scope.grain} expenditure, calculated separately for each source and currency."
        ),
        required_capabilities=("structured_data",),
        reasoning_summary=(
            "Grouped expenditure extremes are calculated from validated queries for each "
            "distinguishable source and currency. Amounts are not combined across currencies."
        ),
    )


def _default_document_retriever(
    *,
    embedder: EmbeddingProvider | None,
    settings: Settings,
    document_ids: tuple[UUID, ...],
) -> DocumentRetrieveFn:
    def _run(session: Session, workspace_id: UUID, question: str) -> DocumentEvidenceBundle:
        return retrieve_covered_documents(
            session,
            workspace_id,
            question,
            embedder=embedder,
            settings=settings,
            document_ids=document_ids or None,
        )

    return _run


def _default_structured_query(
    *,
    planner: StructuredQueryPlanner | None,
    explainer: StructuredAnswerExplainer | None,
    settings: Settings,
    dataset_ids: tuple[UUID, ...],
    date_order: DateOrder | None,
    memory: StructuredMemory | None,
) -> StructuredQueryFn:
    def _run(session: Session, workspace_id: UUID, question: str) -> StructuredQueryResponse:
        from relay.assistant.entities import planner_question

        return answer_structured_question(
            session,
            workspace_id,
            planner_question(question),
            dataset_ids=dataset_ids or None,
            date_order=date_order,
            memory=memory,
            planner=planner,
            explainer=explainer,
            settings=settings,
        )

    return _run


def _invoke_documents(
    session: Session,
    workspace_id: UUID,
    question: str,
    fn: DocumentRetrieveFn,
    *,
    close_session: bool,
    attempts: int = 1,
    bind: Any = None,
) -> tuple[DocumentEvidenceBundle | None, CapabilityFailure | None, int]:
    return _invoke_capability(
        "documents",
        session,
        workspace_id,
        question,
        fn,
        close_session=close_session,
        attempts=attempts,
        bind=bind,
    )


def _invoke_structured(
    session: Session,
    workspace_id: UUID,
    question: str,
    fn: StructuredQueryFn,
    *,
    close_session: bool,
    attempts: int = 1,
    bind: Any = None,
) -> tuple[StructuredQueryResponse | None, CapabilityFailure | None, int]:
    return _invoke_capability(
        "structured_data",
        session,
        workspace_id,
        question,
        fn,
        close_session=close_session,
        attempts=attempts,
        bind=bind,
    )


def _invoke_capability(
    capability: str,
    session: Session,
    workspace_id: UUID,
    question: str,
    fn: Any,
    *,
    close_session: bool,
    attempts: int,
    bind: Any,
) -> tuple[Any, CapabilityFailure | None, int]:
    current = session
    owned = close_session
    retries = 0
    try:
        while True:
            try:
                return fn(current, workspace_id, question), None, retries
            except Exception as exc:
                if retries + 1 >= max(1, attempts) or not _transient(exc):
                    return None, _failure(capability, exc), retries
                retries += 1
                if owned and bind is not None:
                    current.close()
                    current = _child_session(bind)
                    owned = True
    finally:
        if owned:
            current.close()


def _transient(exc: BaseException) -> bool:
    """Retry dropped connections only. Validation, abstention, and bad plans are final."""

    if isinstance(exc, (KnowledgeError, StructuredError, AssistantError)):
        return getattr(exc, "code", None) == "assistant_unavailable"
    names = {item.__name__ for item in type(exc).mro()}
    return bool(names & {"OperationalError", "InterfaceError", "TimeoutError", "APITimeoutError", "APIConnectionError"})


def _failure(capability: str, exc: BaseException) -> CapabilityFailure:
    if isinstance(exc, (KnowledgeError, StructuredError, AssistantError)):
        return CapabilityFailure(capability=capability, code=exc.code, message=exc.message)  # type: ignore[arg-type]
    return CapabilityFailure(
        capability=capability,  # type: ignore[arg-type]
        code="capability_failed",
        message="This knowledge source could not be queried.",
    )


def _child_session(bind: Any) -> Session:
    return Session(bind, autoflush=False, expire_on_commit=False)


def _elapsed_ms(started: float) -> float:
    return (time.perf_counter() - started) * 1000
