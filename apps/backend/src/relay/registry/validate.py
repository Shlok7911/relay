"""Structural checks for the code-owned registry."""

from relay.registry.names import normalize_name
from relay.registry.types import CanonicalEntity, FieldType, IdentifierRole, Registry


def ensure_valid(registry: Registry) -> None:
    errors = validate_registry(registry)
    if errors:
        raise ValueError("; ".join(errors))


def validate_registry(registry: Registry) -> list[str]:
    errors: list[str] = []
    seen_keys: set[str] = set()
    keys = set(registry.keys())
    for entity in registry.entities:
        if entity.key in seen_keys:
            errors.append(f"duplicate entity {entity.key}")
        seen_keys.add(entity.key)
        errors.extend(_validate_entity(entity, keys))
    return errors


def _validate_entity(entity: CanonicalEntity, entity_keys: set[str]) -> list[str]:
    errors: list[str] = []
    synonym_owner: dict[str, str] = {}
    primaries = 0
    field_names = {field.name for field in entity.fields}
    for field in entity.fields:
        if field.identifier_role == IdentifierRole.PRIMARY:
            primaries += 1
            if not field.required:
                errors.append(f"{entity.key}.{field.name} primary identifier must be required")
        if field.data_type == FieldType.ENUM and not field.enum_values:
            errors.append(f"{entity.key}.{field.name} enum has no values")
        if field.data_type != FieldType.ENUM and field.enum_values:
            errors.append(f"{entity.key}.{field.name} stores enum values but is not an enum")
        if field.data_type == FieldType.REF and not field.ref_target:
            errors.append(f"{entity.key}.{field.name} reference has no target")
        if field.data_type != FieldType.REF and field.ref_target:
            errors.append(f"{entity.key}.{field.name} names a reference target but is not a ref")
        if field.ref_target and field.ref_target not in entity_keys:
            errors.append(f"{entity.key}.{field.name} target {field.ref_target} is not an entity")
        for label in (field.name, *field.synonyms):
            normalized = normalize_name(label)
            if not normalized:
                errors.append(f"{entity.key}.{field.name} has an empty synonym")
                continue
            owner = synonym_owner.get(normalized)
            if owner is not None and owner != field.name:
                errors.append(
                    f"{entity.key} synonym {label!r} maps to both {owner} and {field.name}"
                )
            synonym_owner[normalized] = field.name
    if primaries != 1:
        errors.append(f"{entity.key} must declare exactly one primary identifier")
    for relationship in entity.relationships:
        if relationship.field not in field_names:
            errors.append(f"{entity.key} relationship {relationship.field} is not a field")
            continue
        field = entity.field_for(relationship.field)
        if field.data_type != FieldType.REF:
            errors.append(f"{entity.key}.{relationship.field} relationship is not a ref field")
        if field.ref_target != relationship.target_entity:
            errors.append(
                f"{entity.key}.{relationship.field} target does not match its relationship"
            )
        if relationship.target_entity not in entity_keys:
            errors.append(
                f"{entity.key}.{relationship.field} relationship target is not an entity"
            )
    return errors
