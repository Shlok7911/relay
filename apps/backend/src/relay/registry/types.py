"""Canonical registry models.

These descriptions are the source of truth for field mapping. They do not
resolve manager graphs or write database rows.
"""

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class FieldType(str, Enum):
    STRING = "string"
    DECIMAL = "decimal"
    DATE = "date"
    DATETIME = "datetime"
    BOOLEAN = "boolean"
    ENUM = "enum"
    REF = "ref"


class IdentifierRole(str, Enum):
    PRIMARY = "primary"
    NONE = "none"


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"


class DanglingPolicy(str, Enum):
    ERROR = "error"
    WARNING = "warning"


class Cardinality(str, Enum):
    MANY_TO_ONE = "many_to_one"


class CanonicalField(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    data_type: FieldType
    required: bool = False
    identifier_role: IdentifierRole = IdentifierRole.NONE
    synonyms: tuple[str, ...] = ()
    enum_values: tuple[str, ...] = ()
    ref_target: str | None = None
    max_length: int | None = None


class Relationship(BaseModel):
    """A reference to resolve after mapping, not during it."""

    model_config = ConfigDict(frozen=True)

    field: str
    target_entity: str
    cardinality: Cardinality = Cardinality.MANY_TO_ONE
    dangling: DanglingPolicy = DanglingPolicy.ERROR


class RegistryRule(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: str
    severity: Severity
    description: str


class CanonicalEntity(BaseModel):
    model_config = ConfigDict(frozen=True)

    key: str
    fields: tuple[CanonicalField, ...]
    relationships: tuple[Relationship, ...] = ()
    rules: tuple[RegistryRule, ...] = ()

    def field_for(self, name: str) -> CanonicalField:
        for field in self.fields:
            if field.name == name:
                return field
        raise KeyError(name)

    def primary_field(self) -> CanonicalField:
        primaries = [
            field for field in self.fields if field.identifier_role == IdentifierRole.PRIMARY
        ]
        if len(primaries) != 1:
            raise KeyError(self.key)
        return primaries[0]


class Registry(BaseModel):
    model_config = ConfigDict(frozen=True)

    version: str
    entities: tuple[CanonicalEntity, ...]

    def entity_for(self, key: str) -> CanonicalEntity:
        for entity in self.entities:
            if entity.key == key:
                return entity
        raise KeyError(key)

    def keys(self) -> tuple[str, ...]:
        return tuple(entity.key for entity in self.entities)
