"""HTTP models for governed relationships. Workspace ids are not accepted or returned."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class RelationshipView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    source_dataset_id: UUID
    source_version_id: UUID
    source_table_id: UUID
    source_column_id: UUID
    target_dataset_id: UUID
    target_version_id: UUID
    target_table_id: UUID
    target_column_id: UUID
    relationship_type: str
    cardinality: str
    discovery_method: str
    confidence: str
    validation_status: str
    approval_status: str
    fan_out_risk: str
    safe_for_execution: bool
    explanation: str | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)
    block_reason: str | None = None
    decision_actor: str | None = None
    decision_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class RelationshipListView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    relationships: list[RelationshipView]


class GraphNodeView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table_id: UUID
    dataset_id: UUID
    dataset_name: str
    table_name: str
    version_id: UUID
    version_number: int


class GraphEdgeView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    source_table_id: UUID
    target_table_id: UUID
    source_column: str
    target_column: str
    cardinality: str
    validation_status: str
    approval_status: str


class RelationshipGraphView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nodes: list[GraphNodeView]
    edges: list[GraphEdgeView]
