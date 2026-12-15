"""In-memory paths over approved relationship edges. PostgreSQL remains the source of truth."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

PathStatus = Literal["found", "none", "ambiguous", "too_long", "unsafe"]


@dataclass(frozen=True)
class GraphEdge:
    id: str
    left_table_id: UUID
    right_table_id: UUID
    cardinality: str
    left_column_name: str
    right_column_name: str


@dataclass(frozen=True)
class PathResult:
    status: PathStatus
    paths: tuple[tuple[GraphEdge, ...], ...]
    message: str


def find_paths(
    edges: tuple[GraphEdge, ...],
    starts: set[UUID],
    goals: set[UUID],
    *,
    max_edges: int,
) -> PathResult:
    """Shortest approved paths. Competing shortest paths are ambiguous."""

    if max_edges < 1:
        return PathResult("too_long", (), "Relationship paths are limited to zero edges in this configuration.")
    if not starts or not goals:
        return PathResult("none", (), "The question does not name two datasets that can be connected.")
    unsafe = [edge for edge in edges if edge.cardinality == "many_to_many"]
    usable = tuple(edge for edge in edges if edge.cardinality != "many_to_many")
    if starts & goals:
        return PathResult("found", ((),), "The requested values are already on the same table.")

    adjacency: dict[UUID, list[tuple[UUID, GraphEdge]]] = {}
    for edge in usable:
        adjacency.setdefault(edge.left_table_id, []).append((edge.right_table_id, edge))
        adjacency.setdefault(edge.right_table_id, []).append((edge.left_table_id, edge))

    queue: deque[tuple[UUID, tuple[GraphEdge, ...], frozenset[UUID]]] = deque(
        (start, (), frozenset({start})) for start in starts
    )
    found: list[tuple[GraphEdge, ...]] = []
    best: int | None = None

    while queue:
        node, path, visited = queue.popleft()
        if best is not None and len(path) > best:
            continue
        if node in goals and path:
            best = len(path)
            found.append(path)
            continue
        if len(path) >= max_edges:
            continue
        for nxt, edge in adjacency.get(node, []):
            if nxt in visited:
                continue
            queue.append((nxt, path + (edge,), visited | {nxt}))

    if not found:
        if unsafe and not usable:
            return PathResult(
                "unsafe",
                (),
                "The only relationships between these datasets are many-to-many and cannot be executed.",
            )
        return PathResult(
            "none",
            (),
            "No approved relationship connects these datasets. Relay will not invent a join.",
        )
    unique: list[tuple[GraphEdge, ...]] = []
    signatures: set[tuple[str, ...]] = set()
    for path in found:
        signature = tuple(sorted(edge.id for edge in path))
        if signature in signatures:
            continue
        signatures.add(signature)
        unique.append(path)
    if len(unique) > 1:
        return PathResult(
            "ambiguous",
            tuple(unique),
            "More than one approved relationship path connects these datasets. Choose which join to use.",
        )
    if len(unique[0]) > max_edges:
        return PathResult("too_long", (), f"The relationship path is longer than the limit of {max_edges} joins.")
    return PathResult("found", (unique[0],), "One approved relationship path is available.")
