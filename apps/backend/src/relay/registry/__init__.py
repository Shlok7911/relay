"""Canonical schema registry."""

from relay.registry.catalog import (
    EMPLOYMENT_STATUSES,
    JOB_LEVELS,
    SCHEMA_VERSION,
    build_registry,
    get_registry,
)
from relay.registry.types import Registry

__all__ = [
    "EMPLOYMENT_STATUSES",
    "JOB_LEVELS",
    "Registry",
    "SCHEMA_VERSION",
    "build_registry",
    "get_registry",
]
