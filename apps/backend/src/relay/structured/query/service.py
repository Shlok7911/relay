"""End-to-end orchestration for R3.2 natural-language structured business queries."""

import re
import time
from dataclasses import replace
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from relay.core.config import Settings, get_settings
from relay.core.logging import get_logger
from relay.schemas.structured_query import (
    AggregationDetailView,
    ColumnRefView,
    DatasetSourceRefView,
    DatasetStatusView,
    ExclusionSummaryView,
    ExecutionMetadataView,
    ResultColumnView,
    StructuredQueryResponse,
)
from relay.structured.errors import StructuredError
from relay.structured.query.catalog import WorkspaceCatalog
from relay.structured.query.catalog_loader import load_workspace_catalog
from relay.structured.query.executor import (
    DEFAULT_STATEMENT_TIMEOUT_MS,
    ExecutionResult,
    QueryExecutionError,
    execute_validated_plan,
)
from relay.structured.query.llm import (
    StructuredAnswerExplainer,
    StructuredQueryPlanner,
    align_department_head_decision,
    align_functional_role_plan,
    build_answer_explainer,
    build_query_planner,
    deterministic_explanation,
)
from relay.structured.query.continuity import StructuredMemory
from relay.structured.query.plan import DateOrder
from relay.structured.query.expenditure import try_answer_expenditure_extremes
from relay.structured.query.extremes import interpret_grouped_extreme
from relay.structured.query.intelligence import try_answer_with_intelligence, understand_question
from relay.structured.query.recovery import attempt_recovery
from relay.structured.query.temporal import check_temporal_compatibility
from relay.structured.query.validate import PlanValidationError, ValidatedPlan, validate_plan

logger = get_logger(__name__)


def answer_structured_question(
    session: Session,
    workspace_id: UUID,
    question: str,
    *,
    dataset_ids: tuple[UUID, ...] | None = None,
    date_order: DateOrder | None = None,
    memory: StructuredMemory | None = None,
    planner: StructuredQueryPlanner | None = None,
    explainer: StructuredAnswerExplainer | None = None,
    settings: Settings | None = None,
    timeout_ms: int = DEFAULT_STATEMENT_TIMEOUT_MS,
) -> StructuredQueryResponse:
    started = time.perf_counter()
    cleaned = question.strip()
    if not cleaned:
        raise StructuredError("question_required", "A question is required.", status_code=400)
    if len(cleaned) > 4000:
        raise StructuredError("question_too_long", "The question is too long.", status_code=400)

    catalog = load_workspace_catalog(session, workspace_id, dataset_ids=dataset_ids)
    headcount_dataset_id = None
    headcount_unavailable_reason = None
    reporting_currency_code = None
    if dataset_ids is None:
        from relay.structured.governance import get_reporting_currency, resolve_headcount_source

        headcount_view: dict[str, Any] = {"status": "unconfigured"}
        try:
            resolved = resolve_headcount_source(session, workspace_id)
            if resolved.status == "configured":
                headcount_dataset_id = resolved.dataset_id
                headcount_view = {
                    "status": "configured",
                    "dataset_id": str(resolved.dataset_id),
                    "dataset_name": resolved.dataset_name,
                }
            elif resolved.status == "unavailable":
                headcount_unavailable_reason = resolved.reason
                headcount_view = {"status": "unavailable", "reason": resolved.reason}
        except Exception:
            logger.exception("headcount governance lookup failed")
        try:
            reporting = get_reporting_currency(session, workspace_id)
            if reporting.status == "configured":
                reporting_currency_code = reporting.currency_code
        except Exception:
            logger.exception("reporting currency lookup failed")
        catalog = replace(catalog, workspace_headcount=headcount_view)
    status_views = _status_views(catalog)
    counts = catalog.status_counts()

    # 1. No queryable datasets -> distinguish missing / processing / failed / empty honestly.
    from relay.structured.relationships.questions import interpret_cross_dataset

    cross_memory = None
    forced_plan = None
    cross_scope = None
    cross_grounded = False
    cross = interpret_cross_dataset(
        session,
        workspace_id,
        cleaned,
        catalog,
        memory=memory,
        started=started,
        timeout_ms=timeout_ms,
    )
    if cross is not None:
        cross_scope = cross.scope
        cross_grounded = cross.grounded
        if cross.response is not None:
            return cross.response
        forced_plan = cross.plan
        cross_memory = cross.memory

    if forced_plan is None and not catalog.tables:
        return StructuredQueryResponse(
            status="no_data",
            question=cleaned,
            interpreted_intent=None,
            answer=catalog.availability_overview(),
            dataset_statuses=status_views,
            execution=ExecutionMetadataView(
                duration_ms=_elapsed_ms(started),
                read_only=True,
                statement_timeout_ms=timeout_ms,
                row_limit=0,
                truncated=False,
                dataset_counts=counts,
            ),
        )

    understanding = None
    if forced_plan is not None:
        plan = forced_plan
        if date_order is not None and plan.date_order is None:
            plan = plan.model_copy(update={"date_order": date_order})
        active_settings = settings if settings is not None else get_settings()
    else:
        resolved = _resolve_unforced_plan(
            session,
            workspace_id,
            cleaned,
            catalog,
            memory,
            planner,
            settings,
            started,
            timeout_ms,
            status_views,
            counts,
            headcount_dataset_id,
            headcount_unavailable_reason,
            reporting_currency_code,
            date_order,
        )
        if isinstance(resolved, StructuredQueryResponse):
            return resolved
        plan, understanding = resolved
        active_settings = settings if settings is not None else get_settings()

    # 3. Validate the plan deterministically against the workspace catalog.
    # One recovery attempt may replace an invalid plan when the question is unambiguous.
    recovery_attempted = False
    recovery_applied = False
    try:
        validated = validate_plan(plan, catalog)
        check_temporal_compatibility(cleaned, validated)
    except PlanValidationError as first_error:
        if forced_plan is not None:
            status = "clarification_needed" if first_error.clarification else "unsupported"
            return StructuredQueryResponse(
                status=status,
                question=cleaned,
                interpreted_intent=plan.interpreted_intent,
                answer=first_error.message,
                clarification_question=first_error.message if first_error.clarification else None,
                clarification_options=list(first_error.options),
                query_plan=plan,
                dataset_statuses=status_views,
                query_scope=cross_scope if cross_scope in {"single_dataset", "cross_dataset", "clarification", "unsupported"} else "cross_dataset",
                continuity=cross_memory,
                grounded_answer=cross_grounded,
                execution=ExecutionMetadataView(
                    duration_ms=_elapsed_ms(started),
                    read_only=True,
                    statement_timeout_ms=timeout_ms,
                    row_limit=plan.limit,
                    truncated=False,
                    dataset_counts=counts,
                ),
            )
        outcome = attempt_recovery(cleaned, plan, first_error, catalog, understanding)
        recovery_attempted = outcome.attempted
        logger.info(
            "structured_query_recovery attempted=%s reason=%s code=%s",
            outcome.attempted,
            outcome.reason,
            first_error.code,
        )
        recovered = outcome.candidate
        if recovered is not None:
            try:
                validated = validate_plan(recovered, catalog)
                check_temporal_compatibility(cleaned, validated)
            except PlanValidationError as second_error:
                logger.info("structured_query_recovery still_invalid code=%s", second_error.code)
                recovered = None
                first_error = second_error
            else:
                plan = recovered
                recovery_applied = True
                logger.info("structured_query_recovery applied=true reason=%s", outcome.reason)
        if not recovery_applied:
            message = first_error.message
            clarification = first_error.clarification
            options = first_error.options
            if outcome.message and outcome.reason in {
                "ambiguous_intent",
                "unsupported_date",
                "filter_preserved",
                "currency",
                "ambiguous_dataset",
                "metric_change",
            }:
                message = outcome.message
                clarification = outcome.clarification or clarification
                options = outcome.options or options
            if clarification:
                return StructuredQueryResponse(
                    status="clarification_needed",
                    question=cleaned,
                    interpreted_intent=plan.interpreted_intent,
                    answer=message,
                    clarification_question=message,
                    clarification_options=list(options),
                    query_plan=plan,
                    dataset_statuses=status_views,
                    execution=ExecutionMetadataView(
                        duration_ms=_elapsed_ms(started),
                        read_only=True,
                        statement_timeout_ms=timeout_ms,
                        row_limit=plan.limit,
                        truncated=False,
                        dataset_counts=counts,
                        recovery_attempted=recovery_attempted,
                        recovery_applied=False,
                    ),
                )
            return StructuredQueryResponse(
                status="unsupported",
                question=cleaned,
                interpreted_intent=plan.interpreted_intent,
                answer=message,
                query_plan=plan,
                dataset_statuses=status_views,
                execution=ExecutionMetadataView(
                    duration_ms=_elapsed_ms(started),
                    read_only=True,
                    statement_timeout_ms=timeout_ms,
                    row_limit=plan.limit,
                    truncated=False,
                    dataset_counts=counts,
                    recovery_attempted=recovery_attempted,
                    recovery_applied=False,
                ),
            )

    datasets_used = _datasets_used(validated)
    columns_used = _columns_used(validated)

    # 4. Execute via the dedicated read-only PostgreSQL path.
    try:
        exec_result = execute_validated_plan(
            session,
            workspace_id,
            validated,
            timeout_ms=timeout_ms,
        )
    except QueryExecutionError as exc:
        if exc.clarification:
            return StructuredQueryResponse(
                status="clarification_needed",
                question=cleaned,
                interpreted_intent=plan.interpreted_intent,
                answer=exc.message,
                clarification_question=exc.message,
                clarification_options=list(exc.options),
                query_plan=plan,
                datasets_used=datasets_used,
                columns_used=columns_used,
                applied_filters=list(validated.applied_filters),
                dataset_statuses=status_views,
                execution=ExecutionMetadataView(
                    duration_ms=_elapsed_ms(started),
                    read_only=True,
                    statement_timeout_ms=timeout_ms,
                    row_limit=plan.limit,
                    truncated=False,
                    dataset_counts=counts,
                ),
            )
        raise StructuredError(exc.code, exc.message, status_code=exc.status_code) from exc

    # 5. Assemble audit-grade result views and warnings.
    result_columns = _result_columns(validated)
    aggregation_views = _aggregation_views(validated, exec_result)
    exclusions = ExclusionSummaryView(
        invalid_numeric=exec_result.exclusions.invalid_numeric,
        invalid_date=exec_result.exclusions.invalid_date,
        invalid_boolean=exec_result.exclusions.invalid_boolean,
        formula_cells=exec_result.exclusions.formula_cells,
        null_or_empty=exec_result.exclusions.null_or_empty,
        missing_currency=exec_result.exclusions.missing_currency,
        ambiguous_currency=exec_result.exclusions.ambiguous_currency,
        invalid_currency=exec_result.exclusions.invalid_currency,
        conflicting_currency=exec_result.exclusions.conflicting_currency,
        total_excluded=exec_result.exclusions.total_invalid,
    )

    warnings = list(exec_result.warnings)
    unavailable = catalog.unavailable_datasets()
    if unavailable:
        failed_names = [item.dataset_name for item in unavailable if item.availability == "failed"]
        processing_names = [item.dataset_name for item in unavailable if item.availability == "processing"]
        if failed_names:
            warnings.append(
                f"Excluded failed dataset(s) from querying: {', '.join(failed_names)}."
            )
        if processing_names:
            warnings.append(
                f"Excluded dataset(s) still processing: {', '.join(processing_names)}."
            )

    rows_list = list(exec_result.rows)
    agg_payload = [item.model_dump(mode="json") for item in aggregation_views]

    # 6. Generate concise natural-language explanation grounded in actual results.
    answer = _build_explanation(
        question=cleaned,
        validated=validated,
        exec_result=exec_result,
        rows_list=rows_list,
        agg_payload=agg_payload,
        warnings=warnings,
        exclusions=exclusions,
        explainer=explainer,
        settings=active_settings,
        used_custom_planner=planner is not None,
    )

    if cross_grounded and rows_list:
        answer = _with_cross_facts(answer, rows_list, cross_memory)
    scope = None
    if forced_plan is not None:
        scope = cross_scope if cross_scope in {"single_dataset", "cross_dataset"} else "cross_dataset"
    return StructuredQueryResponse(
        status="answered",
        question=cleaned,
        interpreted_intent=plan.interpreted_intent,
        answer=answer,
        query_plan=plan,
        datasets_used=datasets_used,
        columns_used=columns_used,
        applied_filters=list(validated.applied_filters),
        aggregations=aggregation_views,
        columns=result_columns,
        rows=rows_list,
        row_count=len(rows_list),
        matched_record_count=exec_result.matched_record_count,
        total_row_count=exec_result.total_row_count,
        warnings=list(dict.fromkeys(warnings)),
        exclusions=exclusions,
        dataset_statuses=status_views,
        execution=_execution_meta(
            duration_ms=_elapsed_ms(started),
            timeout_ms=exec_result.statement_timeout_ms,
            row_limit=plan.limit,
            truncated=exec_result.truncated,
            counts=counts,
            recovery_attempted=recovery_attempted,
            recovery_applied=recovery_applied,
            memory=cross_memory,
        ),
        continuity=cross_memory,
        grounded_answer=cross_grounded,
        query_scope=scope,
    )


def _resolve_unforced_plan(
    session: Session,
    workspace_id: UUID,
    cleaned: str,
    catalog: WorkspaceCatalog,
    memory: StructuredMemory | None,
    planner: StructuredQueryPlanner | None,
    settings: Settings | None,
    started: float,
    timeout_ms: int,
    status_views: list[DatasetStatusView],
    counts: dict[str, int],
    headcount_dataset_id: UUID | None,
    headcount_unavailable_reason: str | None,
    reporting_currency_code: str | None,
    date_order: DateOrder | None,
):
    multi_source = try_answer_expenditure_extremes(
        session,
        workspace_id,
        cleaned,
        catalog,
        started=started,
        timeout_ms=timeout_ms,
    )
    if multi_source is not None:
        return multi_source

    understanding = understand_question(
        cleaned,
        catalog,
        memory=memory,
        headcount_dataset_id=headcount_dataset_id,
        headcount_unavailable_reason=headcount_unavailable_reason,
        reporting_currency_code=reporting_currency_code,
    )
    prefer_intelligence = (
        planner is None
        or understanding.metric_id in {"employee_count", "attribute_count"}
        or understanding.reporting_currency is not None
        or understanding.spot_amount is not None
    )
    if prefer_intelligence and understanding.action != "defer":
        direct = try_answer_with_intelligence(
            session,
            workspace_id,
            cleaned,
            catalog,
            started=started,
            timeout_ms=timeout_ms,
            memory=memory,
            headcount_dataset_id=headcount_dataset_id,
            headcount_unavailable_reason=headcount_unavailable_reason,
            reporting_currency_code=reporting_currency_code,
        )
        if direct is not None:
            return direct

    active_settings = settings if settings is not None else get_settings()
    active_planner = planner if planner is not None else build_query_planner(active_settings)
    decision = active_planner.plan(cleaned, catalog, date_order=date_order)
    decision = align_department_head_decision(cleaned, decision, catalog)

    if decision.status == "clarification":
        clarify_text = (decision.clarification_question or "Could you clarify your question?").strip()
        return StructuredQueryResponse(
            status="clarification_needed",
            question=cleaned,
            interpreted_intent=decision.interpreted_intent,
            answer=clarify_text,
            clarification_question=clarify_text,
            clarification_options=list(decision.clarification_options),
            dataset_statuses=status_views,
            execution=ExecutionMetadataView(
                duration_ms=_elapsed_ms(started),
                read_only=True,
                statement_timeout_ms=timeout_ms,
                row_limit=0,
                truncated=False,
                dataset_counts=counts,
            ),
        )

    if decision.status == "unsupported" or decision.plan is None:
        reason = (decision.reason or "The available structured datasets cannot answer that question.").strip()
        return StructuredQueryResponse(
            status="unsupported",
            question=cleaned,
            interpreted_intent=decision.interpreted_intent,
            answer=reason,
            dataset_statuses=status_views,
            execution=ExecutionMetadataView(
                duration_ms=_elapsed_ms(started),
                read_only=True,
                statement_timeout_ms=timeout_ms,
                row_limit=0,
                truncated=False,
                dataset_counts=counts,
            ),
        )

    plan = align_functional_role_plan(cleaned, decision.plan, catalog)
    if date_order is not None and plan.date_order is None:
        plan = plan.model_copy(update={"date_order": date_order})
    return plan, understanding


def _build_explanation(
    *,
    question: str,
    validated: ValidatedPlan,
    exec_result: ExecutionResult,
    rows_list: list[dict[str, Any]],
    agg_payload: list[dict[str, Any]],
    warnings: list[str],
    exclusions: ExclusionSummaryView,
    explainer: StructuredAnswerExplainer | None,
    settings: Settings,
    used_custom_planner: bool,
) -> str:
    # Superlative grouped questions are read from the SQL rows. That skips a
    # second model call that would otherwise recompute the maximum.
    finding = interpret_grouped_extreme(
        question,
        rows_list,
        sources=[
            f"{table.dataset_name} version {table.version_number}"
            for table in validated.active_tables.values()
        ],
    )
    if finding is not None:
        return finding
    fallback = deterministic_explanation(
        interpreted_intent=validated.plan.interpreted_intent,
        rows=rows_list,
        matched_record_count=exec_result.matched_record_count,
        total_row_count=exec_result.total_row_count,
        aggregations=agg_payload,
        warnings=warnings,
        total_excluded=exclusions.total_excluded,
        question=question,
        applied_filters=list(validated.applied_filters),
        groupings=[item.column.source_name for item in validated.group_by],
    )
    if exec_result.matched_record_count == 0 or not rows_list:
        return fallback
    active_explainer = explainer
    if active_explainer is None and not used_custom_planner:
        try:
            active_explainer = build_answer_explainer(settings)
        except StructuredError:
            return fallback
    if active_explainer is None:
        return fallback
    summary_payload = {
        "interpreted_intent": validated.plan.interpreted_intent,
        "datasets": [table.dataset_name for table in validated.active_tables.values()],
        "applied_filters": list(validated.applied_filters),
        "matched_record_count": exec_result.matched_record_count,
        "total_row_count": exec_result.total_row_count,
        "aggregations": agg_payload,
        "sample_rows": rows_list[:15],
        "warnings": warnings[:5],
        "total_excluded": exclusions.total_excluded,
    }
    try:
        return active_explainer.explain(question, summary_payload)
    except Exception as exc:
        logger.warning("structured query explanation fallback triggered: %s", type(exc).__name__)
        return fallback


def _status_views(catalog: WorkspaceCatalog) -> list[DatasetStatusView]:
    return [
        DatasetStatusView(
            dataset_id=entry.dataset_id,
            dataset_name=entry.dataset_name,
            availability=entry.availability,
            version_id=entry.version_id,
            version_number=entry.version_number,
            previous_version_id=entry.previous_version_id,
            filename=entry.filename,
            status=entry.status,
            error_detail=entry.error_detail,
            error_count=entry.error_count,
            warning_count=entry.warning_count,
            reason=entry.reason,
        )
        for entry in catalog.dataset_statuses
    ]


def _execution_meta(
    *,
    duration_ms: float,
    timeout_ms: int,
    row_limit: int,
    truncated: bool,
    counts: dict[str, int],
    recovery_attempted: bool,
    recovery_applied: bool,
    memory: StructuredMemory | None,
) -> ExecutionMetadataView:
    return ExecutionMetadataView(
        duration_ms=duration_ms,
        read_only=True,
        statement_timeout_ms=timeout_ms,
        row_limit=row_limit,
        truncated=truncated,
        dataset_counts=counts,
        recovery_attempted=recovery_attempted,
        recovery_applied=recovery_applied,
        relationship_ids=list(memory.relationship_ids) if memory is not None else [],
        join_path=[memory.join_summary] if memory is not None and memory.join_summary else [],
        aggregation_grain=memory.source_grain if memory is not None else None,
    )


def _with_cross_facts(answer: str, rows: list[dict], memory: StructuredMemory | None) -> str:
    """Keep a business sentence. Join paths stay on the execution record, not in the answer."""

    del memory
    if not rows or len(rows) > 3 or re.search(r"\d", answer):
        return answer
    rendered = []
    for row in rows:
        bits = [f"{key}={row[key]}" for key in row if row[key] is not None]
        if bits:
            rendered.append(", ".join(bits))
    if not rendered:
        return answer
    return answer.rstrip() + " Values: " + " | ".join(rendered) + "."


def _datasets_used(validated: ValidatedPlan) -> list[DatasetSourceRefView]:
    return [
        DatasetSourceRefView(
            dataset_id=table.dataset_id,
            dataset_name=table.dataset_name,
            version_id=table.version_id,
            version_number=table.version_number,
            table_id=table.id,
            table_name=table.name,
            filename=table.filename,
        )
        for table in validated.active_tables.values()
    ]


def _columns_used(validated: ValidatedPlan) -> list[ColumnRefView]:
    return [
        ColumnRefView(
            table_id=table.id,
            table_name=table.name,
            column_id=column.id,
            source_name=column.source_name,
            semantic_role=column.semantic_role,
            inferred_type=column.inferred_type,
            validation_status=column.validation_status,
        )
        for table, column in validated.referenced_columns
    ]


def _result_columns(validated: ValidatedPlan) -> list[ResultColumnView]:
    columns: list[ResultColumnView] = []
    for sel in validated.selections:
        data_type = "string" if sel.spec.time_grain else sel.column.inferred_type
        columns.append(
            ResultColumnView(
                key=sel.output_key,
                label=sel.display_label,
                data_type=data_type,
                semantic_role=sel.column.semantic_role,
                is_aggregation=False,
            )
        )
    for agg in validated.aggregations:
        if agg.spec.function == "count":
            agg_type = "integer"
        elif agg.column is not None and agg.column.is_temporal:
            agg_type = "date"
        else:
            agg_type = "decimal"
        columns.append(
            ResultColumnView(
                key=agg.output_key,
                label=agg.display_label,
                data_type=agg_type,
                semantic_role=agg.column.semantic_role if agg.column is not None else None,
                is_aggregation=True,
            )
        )
    return columns


def _aggregation_views(validated: ValidatedPlan, exec_result: ExecutionResult) -> list[AggregationDetailView]:
    if not validated.aggregations:
        return []
    single_row = exec_result.rows[0] if len(exec_result.rows) == 1 else None
    single_currency = (
        exec_result.currencies_observed[0]
        if len(exec_result.currencies_observed) == 1
        else None
    )
    views: list[AggregationDetailView] = []
    for agg in validated.aggregations:
        currency: str | None = None
        if agg.is_financial:
            for check in validated.monetary_checks:
                if check.table.id == agg.table.id and check.amount_column.id == (agg.column.id if agg.column else None):
                    currency = check.currency_filtered_to or single_currency
                    break
        views.append(
            AggregationDetailView(
                alias=agg.output_key,
                label=agg.display_label,
                function=agg.spec.function,
                table_id=agg.table.id,
                table_name=agg.table.name,
                column_id=agg.column.id if agg.column is not None else None,
                column_name=agg.column.source_name if agg.column is not None else None,
                value=single_row.get(agg.output_key) if single_row is not None else None,
                currency=currency,
                excluded_count=exec_result.exclusions.total_invalid,
            )
        )
    return views


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 2)
