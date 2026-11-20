"""JSON copy of the code-owned registry.

``schema_versions.document`` stores this payload. The row is insert-only.
Later edits to the registry become a new version, not an update.
"""

from typing import Any

from relay.registry.types import Registry


def registry_document(registry: Registry) -> dict[str, Any]:
    return registry.model_dump(mode="json")
