"""Typed Pydantic schema for structured query plans and planner decisions.

Plans reference stable dataset, table, and column UUIDs rather than raw SQL or
fragile header names alone.
"""

import re
from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_LIMIT = 200
FX_CONVERSION_LIMIT = 10000
DEFAULT_LIMIT = 50
MAX_JOINS = 3
MAX_DATASETS = 4
MAX_JOIN_OUTPUT_ROWS = 100_000
MAX_FILTERS = 25
MAX_IN_VALUES = 100
MAX_AGGREGATIONS = 10
MAX_GROUP_BY = 5
MAX_SELECT = 20
MAX_SORT = 5

AggregationFunction = Literal["count", "sum", "avg", "min", "max"]
ComparisonOperator = Literal[
    "eq",
    "neq",
    "gt",
    "gte",
    "lt",
    "lte",
    "contains",
    "starts_with",
    "is_null",
    "is_not_null",
    "in",
]
FilterLogic = Literal["and", "or"]
SortDirection = Literal["asc", "desc"]
TimeGrain = Literal["day", "month", "quarter", "year"]
JoinType = Literal["inner", "left"]
DateOrder = Literal["mdy", "dmy"]

_SAFE_ALIAS = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")


def _validate_alias(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if not _SAFE_ALIAS.fullmatch(cleaned):
        raise ValueError(
            "Alias must start with a letter or underscore and contain only letters, digits, and underscores."
        )
    return cleaned


class TableRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: UUID
    table_id: UUID


class JoinSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    left_table_id: UUID
    left_column_id: UUID
    right_dataset_id: UUID
    right_table_id: UUID
    right_column_id: UUID
    join_type: JoinType = "left"


class FilterCondition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table_id: UUID
    column_id: UUID
    operator: ComparisonOperator
    value: str | int | float | bool | None = None
    values: list[str | int | float | bool] | None = None

    @model_validator(mode="before")
    @classmethod
    def _fold_redundant_values(cls, data: object) -> object:
        """Drop an empty or duplicate values list on scalar operators.

        The planner sometimes emits both value and values for eq. A single
        matching list is the same predicate. Conflicting lists still fail.
        """

        if not isinstance(data, dict):
            return data
        operator = data.get("operator")
        values = data.get("values")
        if operator in {None, "in", "is_null", "is_not_null"} or not isinstance(values, list):
            return data
        folded = dict(data)
        if values == []:
            folded["values"] = None
            return folded
        if len(values) == 1 and data.get("value") in (None, values[0]):
            folded["value"] = values[0]
            folded["values"] = None
            return folded
        return data

    @model_validator(mode="after")
    def _check_operator_operands(self) -> "FilterCondition":
        if self.operator in {"is_null", "is_not_null"}:
            if self.value is not None or self.values is not None:
                raise ValueError(f"Operator '{self.operator}' does not accept a comparison value.")
            return self
        if self.operator == "in":
            if self.value is not None:
                raise ValueError("Operator 'in' must pass a list in 'values', not 'value'.")
            if not self.values:
                raise ValueError("Operator 'in' requires at least one value in 'values'.")
            if len(self.values) > MAX_IN_VALUES:
                raise ValueError(f"Operator 'in' accepts at most {MAX_IN_VALUES} values.")
            return self
        if self.values is not None:
            raise ValueError(f"Operator '{self.operator}' does not accept 'values'.")
        if self.value is None:
            raise ValueError(f"Operator '{self.operator}' requires a value.")
        return self


class FilterSubGroup(BaseModel):
    model_config = ConfigDict(extra="forbid")

    logic: FilterLogic = "and"
    conditions: list[FilterCondition] = Field(default_factory=list, max_length=MAX_FILTERS)


class FilterGroup(BaseModel):
    model_config = ConfigDict(extra="forbid")

    logic: FilterLogic = "and"
    conditions: list[FilterCondition] = Field(default_factory=list, max_length=MAX_FILTERS)
    groups: list[FilterSubGroup] = Field(default_factory=list, max_length=10)

    def all_conditions(self) -> list[FilterCondition]:
        found = list(self.conditions)
        for group in self.groups:
            found.extend(group.conditions)
        return found


class DateRangeFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table_id: UUID
    column_id: UUID
    start: date | None = None
    end: date | None = None
    inclusive: bool = True

    @model_validator(mode="after")
    def _check_bounds(self) -> "DateRangeFilter":
        if self.start is None and self.end is None:
            raise ValueError("Date range filter requires at least a start date or an end date.")
        if self.start is not None and self.end is not None and self.start > self.end:
            raise ValueError("Date range start date must be on or before end date.")
        return self


class ColumnSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table_id: UUID
    column_id: UUID
    alias: str | None = None
    time_grain: TimeGrain | None = None

    @field_validator("alias")
    @classmethod
    def _check_alias(cls, value: str | None) -> str | None:
        return _validate_alias(value)


class AggregationSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    function: AggregationFunction
    table_id: UUID
    column_id: UUID | None = None
    distinct: bool = False
    alias: str

    @field_validator("alias")
    @classmethod
    def _check_alias(cls, value: str) -> str:
        validated = _validate_alias(value)
        if validated is None:
            raise ValueError("Aggregation alias is required.")
        return validated

    @model_validator(mode="after")
    def _check_column_and_distinct(self) -> "AggregationSpec":
        if self.column_id is None and self.function != "count":
            raise ValueError(f"Aggregation '{self.function}' requires a column_id.")
        if self.distinct and self.function != "count":
            raise ValueError("DISTINCT aggregation is only permitted for COUNT.")
        if self.distinct and self.column_id is None:
            raise ValueError("COUNT(DISTINCT ...) requires a column_id.")
        return self


class SortSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: str = Field(min_length=1, max_length=64)
    direction: SortDirection = "asc"


class StructuredQueryPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interpreted_intent: str = Field(min_length=1, max_length=500)
    source: TableRef
    joins: list[JoinSpec] = Field(default_factory=list, max_length=MAX_JOINS)
    select: list[ColumnSelection] = Field(default_factory=list, max_length=MAX_SELECT)
    aggregations: list[AggregationSpec] = Field(default_factory=list, max_length=MAX_AGGREGATIONS)
    filters: FilterGroup | None = None
    date_ranges: list[DateRangeFilter] = Field(default_factory=list, max_length=5)
    group_by: list[ColumnSelection] = Field(default_factory=list, max_length=MAX_GROUP_BY)
    sort: list[SortSpec] = Field(default_factory=list, max_length=MAX_SORT)
    limit: int = Field(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT)
    date_order: DateOrder | None = None

    @field_validator("interpreted_intent")
    @classmethod
    def _trim_intent(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("interpreted_intent is required.")
        return cleaned

    @model_validator(mode="after")
    def _check_non_empty_output(self) -> "StructuredQueryPlan":
        if not self.select and not self.aggregations:
            raise ValueError("Query plan must include at least one selected column or aggregation.")
        return self


class PlannerDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["plan", "clarification", "unsupported"]
    interpreted_intent: str | None = None
    plan: StructuredQueryPlan | None = None
    clarification_question: str | None = None
    clarification_options: list[str] = Field(default_factory=list, max_length=8)
    reason: str | None = None

    @model_validator(mode="after")
    def _check_status_fields(self) -> "PlannerDecision":
        if self.status == "plan" and self.plan is None:
            raise ValueError("Planner decision with status='plan' must include a query plan.")
        if self.status == "clarification" and not (self.clarification_question or "").strip():
            raise ValueError("Planner decision with status='clarification' must include a clarification_question.")
        if self.status == "unsupported" and not (self.reason or "").strip():
            raise ValueError("Planner decision with status='unsupported' must include a reason.")
        return self
